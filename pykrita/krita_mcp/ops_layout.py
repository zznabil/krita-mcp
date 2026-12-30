"""Layout operations: automatic diagrams, redaction, annotation and alignment.
Coordinates in and out are document pixels.
"""

import math
import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

from .compat import QColor, QFont, QFontMetricsF, QPointF, QRectF, QTransform
from .ops import (
    OPS,
    OpError,
    _arg,
    _as_bool,
    _as_float,
    _children,
    _find_shape,
    _refresh,
    _req,
    _repaint,
    _shape_list,
    _shapes,
    _vector_layer,
    _wrap_svg,
    op,
    resolve_document,
    resolve_node,
)
from .ops_diagram import (
    CONNECTOR_PREFIX,
    LABEL_SUFFIX,
    _arrow_head,
    _by_name,
    _layer_key,
    _read_connectors,
    _rect_px,
    _reroute,
    _restack,
    _scale_to_px,
    _write_connectors,
)

_LIMIT = 1e6


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _num(value, key, low=-_LIMIT, high=_LIMIT):
    number = _as_float(value, key)
    if not math.isfinite(number) or not low <= number <= high:
        raise OpError(
            "{0} must be between {1:g} and {2:g}, got {3!r}".format(
                key, low, high, value
            )
        )
    return number


def _clean(text):
    """Text that XML accepts."""
    return re.sub(
        "[^\t\n\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]",
        "",
        str(text).replace("\r\n", "\n"),
    )


def _colour(value, default):
    if value is None:
        return default
    if isinstance(value, (list, tuple)) and len(value) in (3, 4):
        colour = QColor(*[int(_num(v, "colour", 0, 255)) for v in value])
    else:
        colour = QColor(str(value))
    if not colour.isValid():
        raise OpError("Unknown colour {0!r}; use #rrggbb or an SVG name.".format(value))
    return colour.name()


def _text_size(text, size):
    """(width, height) in pixels of Arial text at a pixel size."""
    font = QFont("Arial")
    font.setPixelSize(100)
    metrics = QFontMetricsF(font)
    lines = text.split("\n")
    width = max(metrics.horizontalAdvance(line) for line in lines)
    return width * size / 100.0, len(lines) * size * 1.2


def _show(doc):
    """Make the image current: vector layers repaint from a short timer, which
    needs event-loop time (the same pump the bridge uses after closing)."""
    doc.setModified(True)
    _repaint(doc)


def _order(node, names):
    """Stack the shapes called `names` in that order, above everything else.
    New shapes do not keep the z-index they were given one at a time."""
    rank = {name: i for i, name in enumerate(names)}
    _restack(sorted(_shapes(node), key=lambda s: rank.get(s.name(), -1)))


def _target_layer(doc, params, default):
    """The vector layer to draw on (not yet created when the node is None)."""
    ref = str(_arg(params, "layer", default))
    try:
        node = resolve_node(doc, ref)
    except OpError as exc:
        if (
            exc.kind != "not_found"
            or "/" in ref
            or ref[:1] == "#"
            or ref.startswith("uuid:")
        ):
            raise
        return None, ref
    _require_editable(doc, node)
    return _vector_layer(doc, ref), ref


def _require_editable(doc, node):
    current = node
    while current is not None and current.parentNode() is not None:
        if current.locked():
            raise OpError("Layer {0!r} is locked.".format(current.name()))
        current = current.parentNode()


def _new_layer(doc, name):
    node = doc.createVectorLayer(name)
    doc.rootNode().addChildNode(node, None)
    return node


def _add(doc, node, body, name, z):
    added = node.addShapesFromSvg(_wrap_svg(doc, body))
    if not added:
        raise OpError("Krita could not draw shape {0!r}.".format(name))
    added[0].setName(name)
    added[0].setZIndex(z)
    added[0].update()
    return added[0]


def _top_z(node):
    return max([s.zIndex() for s in node.shapes()], default=-1)


def _text_svg(text, cx, top, size, k, colour="#000000", anchor="middle"):
    """One <text> whose first line starts at `top` (pixels), centred on cx."""
    spans = "".join(
        '<tspan x="%.3f" y="%.3f">%s</tspan>'
        % (cx * k, (top + size * (0.95 + 1.2 * i)) * k, escape(line) or " ")
        for i, line in enumerate(text.split("\n"))
    )
    return (
        '<text font-size="%.3f" text-anchor="%s" font-family="Arial" fill=%s>%s</text>'
        % (size * k, anchor, quoteattr(colour), spans)
    )


def _line_svg(name, points, colour, width, k, head):
    """A connector-style group: a polyline with an arrow head at its end."""
    pts = [QPointF(x * k, y * k) for x, y in points]
    size = max(10.0, width * 4.0) * k
    parts = []
    line = list(pts)
    if head:
        tip, tail = pts[-1], pts[-2]
        parts.append(_arrow_head(tip, tail, size, colour))
        length = math.hypot(tip.x() - tail.x(), tip.y() - tail.y())
        if length > size * 0.7:
            t = size * 0.7 / length
            line[-1] = QPointF(
                tip.x() + (tail.x() - tip.x()) * t, tip.y() + (tail.y() - tip.y()) * t
            )
    d = "M" + " L".join("%.2f %.2f" % (p.x(), p.y()) for p in line)
    return '<g id=%s><path d="%s" fill="none" stroke=%s stroke-width="%.3f"/>%s</g>' % (
        quoteattr(name),
        d,
        quoteattr(colour),
        width * k,
        "".join(parts),
    )


# --------------------------------------------------------------------------
# build_diagram
# --------------------------------------------------------------------------


def _parse_graph(params):
    raw = _req(params, "nodes")
    if not isinstance(raw, list) or not raw:
        raise OpError("nodes must be a non-empty list")
    if len(raw) > 150:
        raise OpError("At most 150 nodes; split the diagram.")
    nodes, index = [], {}
    for item in raw:
        if not isinstance(item, dict):
            raise OpError("every node must be an object with an id")
        ident = _clean(_arg(item, "id", "")).strip()
        if not ident:
            raise OpError("every node needs a non-empty id")
        if ident in index:
            raise OpError("Two nodes have the id {0!r}.".format(ident))
        if ident.startswith(CONNECTOR_PREFIX):
            raise OpError(
                "Node id {0!r} uses the reserved connector prefix.".format(ident)
            )
        index[ident] = len(nodes)
        nodes.append(
            dict(item, id=ident, label=_clean(_arg(item, "label", ident)).strip())
        )
    names = [n["id"] for n in nodes] + [n["id"] + LABEL_SUFFIX for n in nodes]
    if len(set(names)) != len(names):
        raise OpError("Node ids must not equal another id plus '-label'.")
    edges, ignored, seen = [], [], set()
    raw_edges = _arg(params, "edges", [])
    if len(raw_edges) > 400:
        raise OpError("At most 400 edges.")
    for edge in raw_edges:
        if not isinstance(edge, (list, tuple)) or len(edge) != 2:
            raise OpError("every edge must be [from, to], got {0!r}".format(edge))
        ends = []
        for end in edge:
            key = str(end).strip()
            if key not in index:
                raise OpError(
                    "Edge {0!r} names unknown node {1!r}. Nodes: {2}".format(
                        list(edge), key, ", ".join(index)
                    ),
                    kind="not_found",
                )
            ends.append(index[key])
        if ends[0] == ends[1] or tuple(ends) in seen:
            ignored.append([str(e) for e in edge])
            continue
        seen.add(tuple(ends))
        edges.append(tuple(ends))
    return nodes, edges, ignored


def _layers(count, edges):
    """Longest-path layer per node; edges closing a cycle are flipped."""
    out = [[] for _ in range(count)]
    for number, (a, b) in enumerate(edges):
        out[a].append((b, number))
    state, order, back = [0] * count, [], set()
    indegree = [0] * count
    for _a, b in edges:
        indegree[b] += 1
    for root in sorted(range(count), key=lambda i: (indegree[i] > 0, i)):
        if state[root]:
            continue
        state[root] = 1
        stack = [(root, iter(out[root]))]
        while stack:
            current, rest = stack[-1]
            for target, number in rest:
                if state[target] == 1:
                    back.add(number)
                elif not state[target]:
                    state[target] = 1
                    stack.append((target, iter(out[target])))
                    break
            else:
                state[current] = 2
                order.append(current)
                stack.pop()
    down = [(b, a) if n in back else (a, b) for n, (a, b) in enumerate(edges)]
    after = [[] for _ in range(count)]
    for a, b in down:
        after[a].append(b)
    # Flipping the DFS back edges leaves the finishing order topological.
    rank = [0] * count
    for current in reversed(order):
        for target in after[current]:
            rank[target] = max(rank[target], rank[current] + 1)
    return rank, down, back


def _place(rows, up, under, main, cross, port, gap, layer_gap):
    """Order each layer, then give every item a main and cross position."""

    def mean(values, fallback):
        return sum(values) / len(values) if values else fallback

    for sweep in range(8):
        near = up if sweep % 2 == 0 else under
        sequence = rows if sweep % 2 == 0 else rows[::-1]
        where = {i: (p + 0.5) / len(r) for r in rows for p, i in enumerate(r)}
        for row in sequence[1:]:
            row.sort(key=lambda i: mean([where[j] for j in near[i]], where[i]))
            for p, i in enumerate(row):
                where[i] = (p + 0.5) / len(row)

    spans = [sum(cross[i] for i in r) + gap * (len(r) - 1) for r in rows]
    start = {}
    for row, span in zip(rows, spans):
        at = (max(spans) - span) / 2.0
        for i in row:
            start[i] = at
            at += cross[i] + gap
    for sweep in range(7):
        near = up if sweep % 2 == 0 else under
        for row in rows if sweep % 2 == 0 else rows[::-1]:
            want = [
                mean([start[j] + port[j] - port[i] for j in near[i]], start[i])
                for i in row
            ]
            got, end = [], None
            for i, target in zip(row, want):
                at = target if end is None else max(target, end + gap)
                got.append(at)
                end = at + cross[i]
            shift = mean([w - g for w, g in zip(want, got)], 0.0)
            for i, at in zip(row, got):
                start[i] = at + shift
    low = min(start.values())
    for i in start:
        start[i] -= low
    begin, at = [], 0.0
    for row in rows:
        thick = max(main[i] for i in row)
        begin.append((at, at + thick))
        at += thick + layer_gap
    return start, begin


@op("build_diagram", timeout=180.0, mutates=True)
def op_build_diagram(params):
    doc = resolve_document(params.get("document"))
    nodes, edges, ignored = _parse_graph(params)
    direction = str(_arg(params, "direction", "down"))
    if direction not in ("down", "right"):
        raise OpError("direction is down or right")
    down_way = direction == "down"
    size = _num(_arg(params, "font_size", 16), "font_size", 6, 200)
    icon_size = _num(_arg(params, "icon_size", 64), "icon_size", 8, 1000)
    box_w = _num(_arg(params, "node_width", 120), "node_width", 10, 2000)
    box_h = _num(_arg(params, "node_height", 48), "node_height", 10, 2000)
    gap = _num(_arg(params, "node_gap", 36), "node_gap", 4, 2000)
    layer_gap = _num(_arg(params, "layer_gap", 56), "layer_gap", 20, 2000)
    stroke = _colour(params.get("stroke"), "#333333")
    line_width = _num(_arg(params, "stroke_width", 2), "stroke_width", 0.5, 50)

    node_layer, layer_name = _target_layer(doc, params, "Diagram")
    existing = _shapes(node_layer) if node_layer is not None else []
    taken = {s.name() for s in existing}
    clash = [
        n["id"] for n in nodes if n["id"] in taken or n["id"] + LABEL_SUFFIX in taken
    ]
    if clash:
        raise OpError(
            "Layer {0!r} already has shapes named {1}; use another layer "
            "or other ids.".format(layer_name, ", ".join(clash)),
            kind="exists",
        )

    count = len(nodes)
    for item in nodes:
        label = item["label"]
        text_w, text_h = _text_size(label, size) if label else (0.0, 0.0)
        item["fill"] = _colour(item.get("fill"), "#ffffff")
        if item.get("icon"):
            root = ET.fromstring(str(_req(item, "svg")))
            box = (root.get("viewBox") or "").replace(",", " ").split()
            # The same size place_icon reads when there is no view box.
            vw, vh = (
                [float(n) for n in box[2:]]
                if len(box) == 4
                else [
                    float(re.match(r"[\d.]+", root.get(a, "64")).group())
                    for a in ("width", "height")
                ]
            )
            item["pw"] = icon_size * min(1.0, vw / vh)
            item["ph"] = icon_size * min(1.0, vh / vw)
            item["w"] = max(item["pw"], text_w + 8)
            item["h"] = item["ph"] + (text_h + 6 if label else 0)
        else:
            item["w"] = item["pw"] = max(box_w, text_w + 24)
            item["h"] = item["ph"] = max(box_h, text_h + 16)

    rank, down, back = _layers(count, edges)
    main = [n["h"] if down_way else n["w"] for n in nodes]
    cross = [n["w"] if down_way else n["h"] for n in nodes]
    port = [n["w"] / 2.0 if down_way else n["ph"] / 2.0 for n in nodes]
    rows = [[] for _ in range(max(rank) + 1)]
    for i in range(count):
        rows[rank[i]].append(i)
    # Long edges get a thin lane item in every layer they pass through.
    chains = []
    for a, b in down:
        chain = [a]
        for level in range(rank[a] + 1, rank[b]):
            rows[level].append(len(main))
            chain.append(len(main))
            main.append(0.0)
            cross.append(8.0)
            port.append(4.0)
        chains.append(chain + [b])
    up = [[] for _ in main]
    under = [[] for _ in main]
    for chain in chains:
        for a, b in zip(chain, chain[1:]):
            up[b].append(a)
            under[a].append(b)
    start, spans = _place(rows, up, under, main, cross, port, gap, layer_gap)

    # Fit the drawing to the canvas.
    total_main = spans[-1][1]
    total_cross = max(start[i] + cross[i] for i in start)
    total_w, total_h = (
        (total_cross, total_main) if down_way else (total_main, total_cross)
    )
    x0 = None if params.get("x") is None else _num(params["x"], "x")
    y0 = None if params.get("y") is None else _num(params["y"], "y")
    margin = 12.0
    room_w = doc.width() - (margin * 2 if x0 is None else x0 + margin)
    room_h = doc.height() - (margin * 2 if y0 is None else y0 + margin)
    factor = 1.0
    if _as_bool(_arg(params, "fit", True), "fit"):
        factor = min(1.0, room_w / total_w, room_h / total_h)
        if factor * size < 6:
            raise OpError(
                "The diagram needs about {0}x{1} px and the canvas is {2}x{3}. "
                "Enlarge the canvas, try the other direction, or use fit=false.".format(
                    int(total_w + 2 * margin),
                    int(total_h + 2 * margin),
                    doc.width(),
                    doc.height(),
                )
            )
    if x0 is None:
        x0 = max(margin, (doc.width() - total_w * factor) / 2.0)
    if y0 is None:
        y0 = max(margin, (doc.height() - total_h * factor) / 2.0)

    def xy(main_at, cross_at):
        px, py = (cross_at, main_at) if down_way else (main_at, cross_at)
        return (x0 + px * factor, y0 + py * factor)

    if node_layer is None:
        node_layer = _new_layer(doc, layer_name)
    k = 1.0 / _scale_to_px(doc)
    z = _top_z(node_layer)
    ref = "uuid:" + _layer_key(node_layer).strip("{}")
    # Connectors are drawn after the nodes but stacked underneath them.
    node_z = z + len(edges) + 1
    bounds = []
    for i, item in enumerate(nodes):
        cell_main = (
            spans[rank[i]][0] + (spans[rank[i]][1] - spans[rank[i]][0] - main[i]) / 2.0
        )
        left, top = xy(cell_main, start[i])
        w, h = item["w"] * factor, item["h"] * factor
        pw, ph = item["pw"] * factor, item["ph"] * factor
        name = item["id"]
        if item.get("icon"):
            OPS["place_icon"](
                {
                    "document": params.get("document"),
                    "layer": ref,
                    "svg": item["svg"],
                    "x": left + (w - pw) / 2.0,
                    "y": top,
                    "width": pw,
                    "name": name,
                }
            )
            shape = _by_name(_shapes(node_layer), name)
            shape.setZIndex(node_z)
            shape.update()
            text_top = top + ph + 4 * factor
        else:
            body = (
                '<rect x="%.3f" y="%.3f" width="%.3f" height="%.3f" rx="%.3f" '
                'fill=%s stroke=%s stroke-width="%.3f"/>'
            ) % (
                left * k,
                top * k,
                w * k,
                h * k,
                6 * factor * k,
                quoteattr(item["fill"]),
                quoteattr(stroke),
                line_width * factor * k,
            )
            shape = _add(doc, node_layer, body, name, node_z)
            text_top = top + (h - _text_size(item["label"], size * factor)[1]) / 2.0
        node_z += 1
        if item["label"]:
            _add(
                doc,
                node_layer,
                _text_svg(item["label"], left + w / 2.0, text_top, size * factor, k),
                name + LABEL_SUFFIX,
                node_z,
            )
            node_z += 1
        doc.waitForDone()
        # Icons rarely fill their view box; a box's bounds include its stroke.
        rect = _rect_px(doc, shape) if item.get("icon") else QRectF(left, top, w, h)
        bounds.append((rect, top + h))

    def along(i, side, flipped):
        """(main, cross) of a node's entry (-1) or exit (+1) port."""
        if i >= count:
            return None
        rect, bottom = bounds[i]
        side_length = rect.width() if down_way else rect.height()
        offset = side_length * 0.25 if flipped else 0.0
        if down_way:
            return (bottom if side > 0 else rect.top(), rect.center().x() + offset)
        return (rect.right() if side > 0 else rect.left(), rect.center().y() + offset)

    origin_main = y0 if down_way else x0
    origin_cross = x0 if down_way else y0
    connectors, entries = [], []
    used = {s.name() for s in _shapes(node_layer)}
    number = 1
    for edge_number, chain in enumerate(chains):
        flipped = edge_number in back
        first = along(chain[0], 1, flipped)
        path = [first]
        for a, b in zip(chain, chain[1:]):
            level = rank[chain[0]] + chain.index(a)
            if b < count:
                next_cross = along(b, -1, flipped)[1]
            else:
                next_cross = origin_cross + (start[b] + 4.0) * factor
            here = path[-1][1]
            if abs(next_cross - here) >= 2:
                mid = (
                    origin_main
                    + (spans[level][1] + layer_gap * (0.7 if flipped else 0.5)) * factor
                )
                path += [(mid, here), (mid, next_cross)]
            if b >= count:
                path.append((origin_main + spans[level + 1][1] * factor, next_cross))
        end = along(chain[-1], -1, flipped)
        path.append((end[0], path[-1][1]))
        points = [(c, m) if down_way else (m, c) for m, c in path]
        if flipped:
            points.reverse()
        while "%s%d" % (CONNECTOR_PREFIX, number) in used:
            number += 1
        name = "%s%d" % (CONNECTOR_PREFIX, number)
        used.add(name)
        _add(
            doc,
            node_layer,
            _line_svg(name, points, stroke, line_width * factor, k, True),
            name,
            z + 1 + edge_number,
        )
        a, b = edges[edge_number]
        entries.append(
            {
                "id": name,
                "layer": _layer_key(node_layer),
                "from": nodes[a]["id"],
                "to": nodes[b]["id"],
                "route": "loop" if flipped else "elbow",
                "arrow": "end",
                "stroke": stroke,
                "width": line_width * factor,
            }
        )
        connectors.append({"name": name, "from": nodes[a]["id"], "to": nodes[b]["id"]})
    if entries:
        names = {e["id"] for e in entries}
        key = _layer_key(node_layer)
        _write_connectors(
            doc,
            [
                e
                for e in _read_connectors(doc)
                if not (e["layer"] == key and e["id"] in names)
            ]
            + entries,
        )
    doc.setActiveNode(node_layer)
    drawn = [c["name"] for c in connectors]
    for item in nodes:
        drawn += [item["id"], item["id"] + LABEL_SUFFIX]
    _order(node_layer, drawn)
    _show(doc)
    check = OPS["layout_check"]({"document": params.get("document"), "layer": ref})
    result = {
        "layer": node_layer.name(),
        "nodes": [
            {
                "id": n["id"],
                "shape": n["id"],
                "label_shape": n["id"] + LABEL_SUFFIX if n["label"] else None,
                "x": round(bounds[i][0].x(), 1),
                "y": round(bounds[i][0].y(), 1),
                "width": round(bounds[i][0].width(), 1),
                "height": round(bounds[i][0].height(), 1),
            }
            for i, n in enumerate(nodes)
        ],
        "connectors": connectors,
        "scale": round(factor, 3),
        "layout_check": check,
    }
    if ignored:
        result["ignored_edges"] = ignored
    return result


# --------------------------------------------------------------------------
# redact
# --------------------------------------------------------------------------


def _regions(doc, params):
    raw = _req(params, "regions")
    if not isinstance(raw, list) or not raw:
        raise OpError("regions must be a non-empty list of {x, y, width, height}")
    out = []
    for region in raw:
        if not isinstance(region, dict):
            raise OpError("every region must be {x, y, width, height}")
        x, y = _num(_req(region, "x"), "x"), _num(_req(region, "y"), "y")
        w = _num(_req(region, "width"), "width")
        h = _num(_req(region, "height"), "height")
        if w <= 0 or h <= 0:
            raise OpError("width and height must be above zero")
        # Round outwards: a partly covered pixel is covered.
        left, top = max(0, int(math.floor(x))), max(0, int(math.floor(y)))
        right = min(doc.width(), int(math.ceil(x + w)))
        bottom = min(doc.height(), int(math.ceil(y + h)))
        if right <= left or bottom <= top:
            raise OpError(
                "Region {0} lies outside the {1}x{2} canvas.".format(
                    region, doc.width(), doc.height()
                )
            )
        out.append((left, top, right - left, bottom - top))
    return out


def _meets(bounds, regions):
    return any(
        bounds.x() < x + w
        and x < bounds.x() + bounds.width()
        and bounds.y() < y + h
        and y < bounds.y() + bounds.height()
        for x, y, w, h in regions
    )


def _reach(region, canvas, bounds):
    """A region that touches a canvas edge runs on to the end of the layer:
    pixels kept off the canvas reappear when the layer moves."""
    x, y, w, h = region
    right, bottom = x + w, y + h
    if x <= 0:
        x = min(x, bounds[0])
    if y <= 0:
        y = min(y, bounds[1])
    if right >= canvas[0]:
        right = max(right, bounds[2])
    if bottom >= canvas[1]:
        bottom = max(bottom, bounds[3])
    return x, y, right - x, bottom - y


def _layer_regions(doc, node, regions):
    b = node.bounds()
    bounds = (b.x(), b.y(), b.x() + b.width(), b.y() + b.height())
    canvas = (doc.width(), doc.height())
    return [_reach(region, canvas, bounds) for region in regions]


def _has_pixels(node, regions):
    for region in regions:
        data = bytes(node.pixelData(*region))
        if data.count(0) != len(data):
            return True
    return False


def _survey(doc, node, regions, clear, blocked, locked):
    """Whether this subtree shows or stores content in a region; fills `clear`
    with the paint layers to erase and `blocked` with what cannot be."""
    kind, name = node.type(), node.name()
    locked = locked or node.locked()
    masks, content, inside = [], False, False
    for child in _children(node):
        if child.type().endswith("mask"):
            masks.append(child)
        else:
            inside = _survey(doc, child, regions, clear, blocked, locked) or inside

    if kind == "grouplayer":
        content = inside
    elif kind == "paintlayer":
        if node.animated():
            blocked.append(
                "{0!r} (animated: other frames keep the content)".format(name)
            )
            content = True
        elif _has_pixels(node, _layer_regions(doc, node, regions)):
            content = True
            if locked:
                blocked.append("{0!r} (locked)".format(name))
            else:
                clear.append(node)
    elif kind == "vectorlayer":
        for shape in node.shapes():
            rect = _rect_px(doc, shape).adjusted(-2, -2, 2, 2)
            if any(
                rect.left() < x + w
                and x < rect.right()
                and rect.top() < y + h
                and y < rect.bottom()
                for x, y, w, h in (
                    _reach(r, (doc.width(), doc.height()),
                           (-1e9, -1e9, 1e9, 1e9))
                    for r in regions
                )
            ):
                content = True
                blocked.append(
                    "{0!r} (vector layer: shape {1!r} is in the region)".format(
                        name, shape.name() or "unnamed"
                    )
                )
                break
    elif _meets(node.bounds(), regions):
        content = True
        blocked.append("{0!r} ({1})".format(name, kind))

    for mask in masks:
        if content or inside or _meets(mask.bounds(), regions):
            blocked.append(
                "{0!r} ({1} on {2!r} can keep the content)".format(
                    mask.name(), mask.type(), name
                )
            )
            content = True
    return content or inside


@op("redact", timeout=180.0, mutates=True)
def op_redact(params):
    doc = resolve_document(params.get("document"))
    regions = _regions(doc, params)
    colour = QColor(_colour(params.get("color"), "#000000"))
    value = params.get("color")
    if isinstance(value, (list, tuple)) and len(value) == 4 and value[3] != 255:
        raise OpError("The cover colour must be opaque.")
    _refresh(doc)
    clear, blocked = [], []
    for child in _children(doc.rootNode()):
        if child.type() == "selectionmask":
            continue  # the current selection; it holds no picture content
        if child.type().endswith("mask"):
            if _meets(child.bounds(), regions):
                blocked.append("{0!r} ({1})".format(child.name(), child.type()))
        else:
            _survey(doc, child, regions, clear, blocked, False)
    if blocked:
        raise OpError(
            "Nothing was changed. These cannot be redacted safely: {0}. Rasterise, "
            "flatten, unlock or delete them first.".format("; ".join(blocked)),
            kind="refused",
        )

    areas = [_layer_regions(doc, node, regions) for node in clear]
    for node, area in zip(clear, areas):
        for x, y, w, h in area:
            pixel = len(bytes(node.pixelData(x, y, 1, 1)))
            node.setPixelData(bytes(w * h * pixel), x, y, w, h)
    doc.waitForDone()
    left = [n.name() for n, area in zip(clear, areas) if _has_pixels(n, area)]
    if left:
        raise OpError(
            "Krita did not erase layer(s) {0}; do not share this document.".format(
                ", ".join(left)
            )
        )

    names = {c.name() for c in _children(doc.rootNode())}
    name, number = "Redaction", 2
    while name in names:
        name, number = "Redaction %d" % number, number + 1
    cover = doc.createNode(name, "paintlayer")
    doc.rootNode().addChildNode(cover, None)
    model, depth, profile = cover.colorModel(), cover.colorDepth(), cover.colorProfile()
    native = (model, depth) == ("RGBA", "U8")
    if not native and not cover.setColorSpace("RGBA", "U8", "sRGB-elle-V2-srgbtrc.icc"):
        raise OpError("The content was erased but no cover could be painted.")
    bgra = bytes((colour.blue(), colour.green(), colour.red(), 255))
    for x, y, w, h in regions:
        cover.setPixelData(bgra * (w * h), x, y, w, h)
    if not native:
        cover.setColorSpace(model, depth, profile)
    doc.setModified(True)
    _refresh(doc)
    return {
        "redacted": [
            {"x": x, "y": y, "width": w, "height": h} for x, y, w, h in regions
        ],
        "erased_layers": [n.name() for n in clear],
        "cover_layer": cover.name(),
        "warnings": [
            "Only the open document changed: save it. The old file, Krita's "
            "backup (file~), autosaves, checkpoints and earlier exports still "
            "hold the content; delete them before sharing."
        ],
    }


# --------------------------------------------------------------------------
# annotate
# --------------------------------------------------------------------------


def _point(item, key):
    value = item.get(key)
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise OpError("{0} needs {1}: [x, y]".format(item.get("type"), key))
    return _num(value[0], key), _num(value[1], key)


@op("annotate", timeout=120.0, mutates=True)
def op_annotate(params):
    doc = resolve_document(params.get("document"))
    items = _req(params, "items")
    if not isinstance(items, list) or not items:
        raise OpError("items must be a non-empty list")
    if len(items) > 200:
        raise OpError("At most 200 items.")
    base = _colour(params.get("color"), "#e5202a")
    size = _num(
        _arg(params, "font_size", max(14, round(doc.width() / 60.0))),
        "font_size",
        6,
        400,
    )
    node, layer_name = _target_layer(doc, params, "Annotations")
    k = 1.0 / _scale_to_px(doc)
    stroke = max(2.0, size / 6.0)

    def inside(x, y, w, h):
        return (max(0.0, min(x, doc.width() - w)), max(0.0, min(y, doc.height() - h)))

    from .ops_biz import _wrap  # ops_biz imports this module first

    def note(x, y, text, colour):
        # Long notes wrap instead of running off the picture.
        room = max(size * 8, min(doc.width() * 0.45, doc.width() - size))
        text = "\n".join(
            line for part in text.split("\n")
            for line in _wrap(part, room, lambda t: _text_size(t, size)[0])[0] or [""]
        ) or text
        w, h = _text_size(text, size)
        w, h = w + size * 0.8, h + size * 0.4
        x, y = inside(x, y, w, h)
        body = (
            '<rect x="%.3f" y="%.3f" width="%.3f" height="%.3f" fill="#ffffff" '
            'stroke=%s stroke-width="%.3f"/>'
        ) % (x * k, y * k, w * k, h * k, quoteattr(colour), stroke / 2.0 * k)
        label = _text_svg(text, x + w / 2.0, y + size * 0.2, size, k)
        return body, label

    # Check and build everything before the first shape is drawn.
    plans, next_number = [], 1
    for position, item in enumerate(items):
        if not isinstance(item, dict):
            raise OpError("every item must be an object with a type")
        kind = item.get("type")
        colour = _colour(item.get("color"), base)
        text = _clean(_arg(item, "text", "")).strip()
        if kind == "box":
            x, y = _num(_req(item, "x"), "x"), _num(_req(item, "y"), "y")
            w = _num(_req(item, "width"), "width", 1)
            h = _num(_req(item, "height"), "height", 1)
            parts = [
                (
                    '<rect x="%.3f" y="%.3f" width="%.3f" height="%.3f" fill=%s '
                    'fill-opacity="0.12" stroke=%s stroke-width="%.3f"/>'
                )
                % (
                    x * k,
                    y * k,
                    w * k,
                    h * k,
                    quoteattr(colour),
                    quoteattr(colour),
                    stroke * k,
                )
            ]
            if text:
                th = _text_size(text, size)[1] + size * 0.4
                parts += note(x, y - th - 2 if y >= th + 2 else y + h + 2, text, colour)
        elif kind == "arrow":
            tail, tip = _point(item, "from"), _point(item, "to")
            if math.hypot(tip[0] - tail[0], tip[1] - tail[1]) < 2:
                raise OpError("arrow from and to are the same point")
            parts = [_line_svg("a", [tail, tip], colour, stroke, k, True)]
            if text:
                tw, th = _text_size(text, size)
                tw, th = tw + size * 0.8, th + size * 0.4
                left = tail[0] - tw if tip[0] >= tail[0] else tail[0]
                parts += note(left, tail[1] - th / 2.0, text, colour)
        elif kind == "callout":
            x, y = _num(_req(item, "x"), "x"), _num(_req(item, "y"), "y")
            number = item.get("number")
            number = (
                next_number if number is None else int(_num(number, "number", 0, 999))
            )
            next_number = number + 1
            r = size * 0.9
            parts = [
                '<circle cx="%.3f" cy="%.3f" r="%.3f" fill=%s stroke="#ffffff" '
                'stroke-width="%.3f"/>'
                % (x * k, y * k, r * k, quoteattr(colour), 2 * k),
                _text_svg(str(number), x, y - size * 0.6, size, k, "#ffffff"),
            ]
            if text:
                tw, th = _text_size(text, size)
                tw, th = tw + size * 0.8, th + size * 0.4
                left = x + r + 4
                if left + tw > doc.width():
                    left = x - r - 4 - tw
                parts += note(left, y - th / 2.0, text, colour)
        elif kind == "note":
            if not text:
                raise OpError("note needs text")
            parts = list(
                note(
                    _num(_req(item, "x"), "x"), _num(_req(item, "y"), "y"), text, colour
                )
            )
        else:
            raise OpError(
                "Item {0}: type is box, arrow, callout or note, got {1!r}".format(
                    position, kind
                )
            )
        plans.append((kind, parts))

    if node is None:
        node = _new_layer(doc, layer_name)
    taken = {s.name() for s in node.shapes()}
    z = _top_z(node)
    made, counters = [], {}
    for kind, parts in plans:
        while True:
            counters[kind] = counters.get(kind, 0) + 1
            name = "ann-%s-%d" % (kind, counters[kind])
            suffixes = [""]
            if kind in ("box", "arrow"):
                suffixes += ["-note", "-note" + LABEL_SUFFIX]
            elif kind == "callout":
                suffixes += [LABEL_SUFFIX, "-note", "-note" + LABEL_SUFFIX]
            else:
                suffixes += [LABEL_SUFFIX]
            suffixes = suffixes[: len(parts)]
            if not any(name + s in taken for s in suffixes):
                break
        for suffix, body in zip(suffixes, parts):
            z += 1
            _add(doc, node, body, name + suffix, z)
            taken.add(name + suffix)
        made.append({"type": kind, "shapes": [name + s for s in suffixes]})
    doc.setActiveNode(node)
    _order(node, [name for entry in made for name in entry["shapes"]])
    _show(doc)
    return {"layer": node.name(), "items": made}


# --------------------------------------------------------------------------
# align_shapes
# --------------------------------------------------------------------------


@op("align_shapes", timeout=120.0, mutates=True)
def op_align_shapes(params):
    doc = resolve_document(params.get("document"))
    node = _vector_layer(doc, params.get("layer"))
    _require_editable(doc, node)
    align = params.get("align")
    distribute = params.get("distribute")
    if not align and not distribute:
        raise OpError("Give align, distribute or both.")
    if align and align not in (
        "left",
        "right",
        "top",
        "bottom",
        "center_x",
        "center_y",
    ):
        raise OpError("align is left, right, top, bottom, center_x or center_y")
    if distribute and distribute not in ("horizontal", "vertical"):
        raise OpError("distribute is horizontal or vertical")
    gap = None if params.get("gap") is None else _num(params["gap"], "gap", 0, 1e5)
    if gap is not None and not distribute:
        raise OpError("gap goes with distribute.")
    horizontal = distribute == "horizontal"
    if align and distribute and horizontal == (align in ("left", "right", "center_x")):
        raise OpError(
            "align {0} and distribute {1} move along the same axis and would "
            "undo each other.".format(align, distribute)
        )

    shapes = _shapes(node)
    refs = _req(params, "shapes")
    if not isinstance(refs, list) or not refs:
        raise OpError("shapes must be a non-empty list of names or indexes")
    targets = []
    for ref in refs:
        shape = _find_shape(shapes, ref)
        if shape not in targets:
            targets.append(shape)
    key = _layer_key(node)
    joined = {e["id"] for e in _read_connectors(doc) if e["layer"] == key}
    if any(s.name() in joined for s in targets):
        raise OpError("Connectors follow their ends; align the shapes they join.")
    # A label listed next to its owner travels with the owner.
    owners = {s.name() + LABEL_SUFFIX for s in targets if s.name()}
    targets = [s for s in targets if s.name() not in owners]
    if len(targets) < 2:
        raise OpError("Need at least two shapes.")

    units = []
    for shape in targets:
        label = _by_name(shapes, shape.name() + LABEL_SUFFIX) if shape.name() else None
        box = _rect_px(doc, shape)
        whole = box if label is None else box.united(_rect_px(doc, label))
        units.append(
            {
                "shape": shape,
                "label": label,
                "box": box,
                "whole": whole,
                "dx": 0.0,
                "dy": 0.0,
            }
        )

    if align:
        union = units[0]["box"]
        for unit in units[1:]:
            union = union.united(unit["box"])
        for unit in units:
            box = unit["box"]
            if align == "left":
                unit["dx"] = union.left() - box.left()
            elif align == "right":
                unit["dx"] = union.right() - box.right()
            elif align == "center_x":
                unit["dx"] = union.center().x() - box.center().x()
            elif align == "top":
                unit["dy"] = union.top() - box.top()
            elif align == "bottom":
                unit["dy"] = union.bottom() - box.bottom()
            else:
                unit["dy"] = union.center().y() - box.center().y()

    if distribute:

        def low(u):
            return u["whole"].left() if horizontal else u["whole"].top()

        def extent(u):
            return u["whole"].width() if horizontal else u["whole"].height()

        order = sorted(units, key=lambda u: low(u) + extent(u) / 2.0)
        space = gap
        if space is None:
            end = max(low(u) + extent(u) for u in order)
            space = (end - low(order[0]) - sum(extent(u) for u in order)) / (
                len(order) - 1
            )
        at = low(order[0])
        for unit in order:
            unit["dx" if horizontal else "dy"] = at - low(unit)
            at += extent(unit) + space

    k = 1.0 / _scale_to_px(doc)
    for unit in units:
        move = QTransform().translate(unit["dx"] * k, unit["dy"] * k)
        for shape in (unit["shape"], unit["label"]):
            if shape is not None:
                shape.update()  # repaint where it was, too
                shape.setTransformation(shape.transformation() * move)
                shape.update()
    doc.waitForDone()
    updated, _orphaned = _reroute(doc, node)
    _show(doc)
    result = {
        "layer": node.name(),
        "shapes": _shape_list(doc, node),
        "connectors_updated": updated,
    }
    if distribute:
        result["gap"] = round(space, 2)
    return result
