"""Diagram helpers: checkpoints, layout check, shape edits, connectors, icons,
animation frames and dialogs. Coordinates in and out are document pixels.
"""

import json
import math
import os
import re
import tempfile
import time
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

from .compat import QByteArray, QPointF, QRectF, QTimer, QTransform, QtWidgets
from .ops import (
    _text_elements,
    OPS,
    OpError,
    _abspath,
    _arg,
    _as_bool,
    _as_float,
    _as_int,
    _doc_summary,
    _documents,
    _ensure_parent_dir,
    _find_shape,
    _guard_overwrite,
    _krita,
    _refresh,
    _req,
    _restore_text_transforms,
    _repaint,
    _shape_list,
    _shapes,
    _vector_layer,
    _when_idle,
    _wrap_svg,
    op,
    resolve_document,
)

CONNECTOR_NOTE = "krita_mcp/connectors"
CONNECTOR_PREFIX = "mcp-conn-"
LABEL_SUFFIX = "-label"


# --------------------------------------------------------------------------
# checkpoints
# --------------------------------------------------------------------------


def _checkpoint_dir():
    folder = os.path.join(tempfile.gettempdir(), "krita_mcp_checkpoints")
    os.makedirs(folder, exist_ok=True)
    return folder


def _write_checkpoint(doc, label):
    from krita import InfoObject

    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = _checkpoint_dir()
    number = 1
    while os.path.exists(os.path.join(folder, "%s-%d.json" % (stamp, number))):
        number += 1
    ident = "%s-%d" % (stamp, number)
    path = os.path.join(folder, ident + ".kra")
    previous = doc.batchmode()
    doc.setBatchmode(True)
    try:
        doc.waitForDone()
        ok = doc.exportImage(path, InfoObject())
        doc.waitForDone()
    finally:
        doc.setBatchmode(previous)
    if not ok or not os.path.isfile(path):
        raise OpError("Krita could not write the checkpoint {0}.".format(path))
    meta = {
        "id": ident,
        "label": label,
        "document": doc.name(),
        "file": doc.fileName(),
        "path": path,
    }
    with open(os.path.join(folder, ident + ".json"), "w", encoding="utf-8") as handle:
        json.dump(meta, handle)
    return meta


def _checkpoints():
    folder = _checkpoint_dir()
    found = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(folder, name), encoding="utf-8") as handle:
            found.append(json.load(handle))
    found.sort(
        key=lambda m: os.path.getmtime(m["path"]) if os.path.exists(m["path"]) else 0
    )
    return found


@op("checkpoint", timeout=180.0)
def op_checkpoint(params):
    doc = resolve_document(params.get("document"))
    return _write_checkpoint(doc, str(_arg(params, "label", "")))


@op("list_checkpoints", timeout=30.0)
def op_list_checkpoints(params):
    return {"checkpoints": _checkpoints()[-int(_arg(params, "limit", 20)) :]}


def _same_drawing(doc, meta):
    if meta["file"]:
        name = doc.fileName()
        return bool(name) and os.path.normcase(os.path.abspath(name)) == (
            os.path.normcase(os.path.abspath(meta["file"]))
        )
    return doc.name() == meta["document"]


@op("restore_checkpoint", timeout=180.0, mutates=True)
def op_restore_checkpoint(params):
    ident = str(_req(params, "id"))
    meta = next((m for m in _checkpoints() if m["id"] == ident), None)
    if meta is None or not os.path.isfile(meta["path"]):
        raise OpError(
            "No checkpoint {0!r}. See list_checkpoints.".format(ident), kind="not_found"
        )
    # Restoring discards the open document, so only an exact match will do.
    wanted = meta["file"] or meta["document"] or "an unnamed document"
    if params.get("document") is not None:
        doc = resolve_document(params["document"])
        if not _same_drawing(doc, meta):
            raise OpError("That checkpoint was taken of {0}.".format(wanted))
    else:
        matches = [
            d
            for d in _documents()
            if _same_drawing(d, meta) and (meta["file"] or not d.fileName())
        ]
        if len(matches) != 1:
            raise OpError(
                "Open exactly one copy of {0}, or pass document.".format(wanted),
                kind="not_found",
            )
        doc = matches[0]
    undo = _write_checkpoint(doc, "before restoring " + ident)
    original = doc.fileName()

    restored = _krita().openDocument(meta["path"])
    if restored is None:
        raise OpError("Krita could not open the checkpoint; nothing was changed.")
    restored.setBatchmode(True)
    restored.setFileName(original)
    index = next(i for i, d in enumerate(_documents()) if d == doc)
    OPS["close_document"]({"document": index, "discard_changes": True})
    window = _krita().activeWindow()
    if window is not None:
        window.addView(restored)
    _krita().setActiveDocument(restored)
    restored.setModified(True)
    _refresh(restored)
    return {
        "restored": ident,
        "undo_with": undo["id"],
        "document": _doc_summary(restored),
    }


# --------------------------------------------------------------------------
# shared shape helpers
# --------------------------------------------------------------------------


def _scale_to_px(doc):
    return doc.xRes() / 72.0


def _rect_px(doc, shape):
    box = shape.boundingBox()
    k = _scale_to_px(doc)
    return QRectF(box.x() * k, box.y() * k, box.width() * k, box.height() * k)


def _restack(shapes):
    for z_index, shape in enumerate(shapes):
        shape.setZIndex(z_index)
        shape.update()


def _unique_name(shapes, base):
    taken = {s.name() for s in shapes}
    number = 1
    while "%s%d" % (base, number) in taken:
        number += 1
    return "%s%d" % (base, number)


def _named(shapes, shape):
    """Name of a shape, giving it one first if it has none or shares it."""
    name = shape.name()
    if not name or sum(1 for s in shapes if s.name() == name) > 1:
        name = _unique_name(shapes, "shape-")
        shape.setName(name)
    return name


def _by_name(shapes, name):
    return next((s for s in shapes if s.name() == name), None)


def _finish(doc, node):
    doc.setModified(True)
    _repaint(doc)
    return {"layer": node.name(), "shapes": _shape_list(doc, node)}


def _refs(params, shapes):
    refs = _req(params, "shapes")
    if not isinstance(refs, list) or not refs:
        raise OpError("shapes must be a non-empty list of names or indexes")
    return [_find_shape(shapes, ref) for ref in refs]


# --------------------------------------------------------------------------
# connectors
# --------------------------------------------------------------------------


def _read_connectors(doc):
    raw = bytes(doc.annotation(CONNECTOR_NOTE) or b"")
    return json.loads(raw.decode("utf-8")) if raw else []


def _write_connectors(doc, entries):
    doc.setAnnotation(
        CONNECTOR_NOTE,
        "MCP connectors",
        QByteArray(json.dumps(entries).encode("utf-8")),
    )


def _layer_key(node):
    return str(node.uniqueId().toString())


def _clip(rect, target):
    """Point where the line from the centre of rect towards target leaves it."""
    c = rect.center()
    dx, dy = target.x() - c.x(), target.y() - c.y()
    if not dx and not dy:
        return c
    tx = rect.width() / 2.0 / abs(dx) if dx else float("inf")
    ty = rect.height() / 2.0 / abs(dy) if dy else float("inf")
    t = min(tx, ty, 1.0)
    return QPointF(c.x() + dx * t, c.y() + dy * t)


def _route(a, b, route):
    ca, cb = a.center(), b.center()
    if route == "straight":
        return [_clip(a, cb), _clip(b, ca)]
    gap_x = max(b.left() - a.right(), a.left() - b.right())
    gap_y = max(b.top() - a.bottom(), a.top() - b.bottom())
    if route == "loop":  # a cycle's return edge stays clear of the forward row
        clear = max(16.0, min(a.height(), b.height()) * 0.4)
        if gap_x >= gap_y:
            y = max(a.bottom(), b.bottom()) + clear
            return [QPointF(ca.x(), a.bottom()), QPointF(ca.x(), y),
                    QPointF(cb.x(), y), QPointF(cb.x(), b.bottom())]
        x = max(a.right(), b.right()) + clear
        return [QPointF(a.right(), ca.y()), QPointF(x, ca.y()),
                QPointF(x, cb.y()), QPointF(b.right(), cb.y())]
    if gap_x >= gap_y:
        right = cb.x() >= ca.x()
        p = QPointF(a.right() if right else a.left(), ca.y())
        q = QPointF(b.left() if right else b.right(), cb.y())
        mid = (p.x() + q.x()) / 2.0
        points = [p, QPointF(mid, p.y()), QPointF(mid, q.y()), q]
    else:
        down = cb.y() >= ca.y()
        p = QPointF(ca.x(), a.bottom() if down else a.top())
        q = QPointF(cb.x(), b.top() if down else b.bottom())
        mid = (p.y() + q.y()) / 2.0
        points = [p, QPointF(p.x(), mid), QPointF(q.x(), mid), q]
    # A nearly aligned pair gets one straight line, not a tiny jog.
    if abs(p.y() - q.y()) < 4:
        level = (p.y() + q.y()) / 2.0
        return [QPointF(p.x(), level), QPointF(q.x(), level)]
    if abs(p.x() - q.x()) < 4:
        level = (p.x() + q.x()) / 2.0
        return [QPointF(level, p.y()), QPointF(level, q.y())]
    return points


def _arrow_head(tip, tail, size, colour):
    angle = math.atan2(tip.y() - tail.y(), tip.x() - tail.x())
    corners = [tip]
    for side in (-1, 1):
        corners.append(
            QPointF(
                tip.x() - size * math.cos(angle + side * 0.45),
                tip.y() - size * math.sin(angle + side * 0.45),
            )
        )
    d = "M" + " L".join("%.2f %.2f" % (p.x(), p.y()) for p in corners) + " Z"
    return '<path d="%s" fill=%s stroke="none"/>' % (d, quoteattr(colour))


def _past(points, label):
    """Move the first point beyond a label its first segment would cross."""
    p, q = points[0], points[1]
    box = label.adjusted(-3, -3, 3, 3)
    enter, leave = 0.0, 1.0
    for start, delta, low, high in (
        (p.x(), q.x() - p.x(), box.left(), box.right()),
        (p.y(), q.y() - p.y(), box.top(), box.bottom()),
    ):
        if delta:
            near, far = sorted(((low - start) / delta, (high - start) / delta))
            enter, leave = max(enter, near), min(leave, far)
        elif not low <= start <= high:
            return points
    if enter >= leave or leave >= 1.0:
        return points
    moved = QPointF(p.x() + (q.x() - p.x()) * leave, p.y() + (q.y() - p.y()) * leave)
    return [moved] + points[1:]


def _connector_svg(doc, entry, start, end, labels):
    k = 1.0 / _scale_to_px(doc)
    points = _route(start, end, entry["route"])
    if labels[0] is not None:
        points = _past(points, labels[0])
    if labels[1] is not None:
        points = _past(points[::-1], labels[1])[::-1]
    points = [QPointF(p.x() * k, p.y() * k) for p in points]
    width = entry["width"] * k
    size = max(10.0, entry["width"] * 4.0) * k
    colour = entry["stroke"]
    heads = []
    line = list(points)
    # Stop the line inside the head so its square end does not poke out.
    for end_index, prev_index, wanted in (
        (-1, -2, entry["arrow"] in ("end", "both")),
        (0, 1, entry["arrow"] == "both"),
    ):
        if not wanted:
            continue
        tip, tail = points[end_index], points[prev_index]
        heads.append(_arrow_head(tip, tail, size, colour))
        length = math.hypot(tip.x() - tail.x(), tip.y() - tail.y())
        if length > size * 0.7:
            t = size * 0.7 / length
            line[end_index] = QPointF(
                tip.x() + (tail.x() - tip.x()) * t, tip.y() + (tail.y() - tip.y()) * t
            )
    d = "M" + " L".join("%.2f %.2f" % (p.x(), p.y()) for p in line)
    body = '<g id=%s><path d="%s" fill="none" stroke=%s stroke-width="%.3f"/>%s</g>' % (
        quoteattr(entry["id"]),
        d,
        quoteattr(colour),
        width,
        "".join(heads),
    )
    return _wrap_svg(doc, body)


def _draw_connector(doc, node, entry):
    """Add or redraw one connector. False when an end is missing."""
    shapes = _shapes(node)
    a, b = _by_name(shapes, entry["from"]), _by_name(shapes, entry["to"])
    if a is None or b is None:
        return False
    old = _by_name(shapes, entry["id"])
    labels = [
        None if text is None else _rect_px(doc, text)
        for text in (
            _by_name(shapes, entry["from"] + LABEL_SUFFIX),
            _by_name(shapes, entry["to"] + LABEL_SUFFIX),
        )
    ]
    svg = _connector_svg(doc, entry, _rect_px(doc, a), _rect_px(doc, b), labels)
    position = shapes.index(old) if old is not None else 0
    if old is not None:
        shapes.remove(old)
        old.remove()
    else:
        # New connectors go underneath the boxes, but above any backdrop.
        position = min(shapes.index(a), shapes.index(b))
    added = node.addShapesFromSvg(svg)
    if not added:
        raise OpError("Krita could not draw the connector.")
    added[0].setName(entry["id"])
    shapes.insert(position, added[0])
    _restack(shapes)
    return True


def _reroute(doc, node):
    """Redraw this layer's connectors; drop those whose line was deleted."""
    entries = _read_connectors(doc)
    key = _layer_key(node)
    kept, updated, orphaned = [], [], []
    for entry in entries:
        if entry["layer"] != key:
            kept.append(entry)
        elif _by_name(_shapes(node), entry["id"]) is None:
            continue
        else:
            kept.append(entry)
            (updated if _draw_connector(doc, node, entry) else orphaned).append(
                entry["id"]
            )
    if entries:
        _write_connectors(doc, kept)
    return updated, orphaned


@op("connect_shapes", timeout=120.0, mutates=True)
def op_connect_shapes(params):
    doc = resolve_document(params.get("document"))
    node = _vector_layer(doc, params.get("layer"))
    shapes = _shapes(node)
    a = _find_shape(shapes, _req(params, "from"))
    b = _find_shape(shapes, _req(params, "to"))
    if a == b:
        raise OpError("from and to must be different shapes")
    route = str(_arg(params, "route", "elbow"))
    arrow = str(_arg(params, "arrow", "end"))
    if route not in ("straight", "elbow") or arrow not in ("none", "end", "both"):
        raise OpError("route is straight or elbow; arrow is none, end or both")
    name = str(_arg(params, "name", "")) or _unique_name(shapes, CONNECTOR_PREFIX)
    if _by_name(shapes, name) is not None:
        raise OpError("A shape named {0!r} already exists.".format(name))
    entry = {
        "id": name,
        "layer": _layer_key(node),
        "from": _named(shapes, a),
        "to": _named(shapes, b),
        "route": route,
        "arrow": arrow,
        "stroke": str(_arg(params, "stroke", "#333333")),
        "width": _as_float(_arg(params, "stroke_width", 2), "stroke_width"),
    }
    _draw_connector(doc, node, entry)
    _write_connectors(
        doc,
        [
            e
            for e in _read_connectors(doc)
            if (e["layer"], e["id"]) != (entry["layer"], name)
        ]
        + [entry],
    )
    result = _finish(doc, node)
    result["connector"] = name
    return result


@op("update_connectors", timeout=120.0, mutates=True)
def op_update_connectors(params):
    doc = resolve_document(params.get("document"))
    node = _vector_layer(doc, params.get("layer"))
    updated, orphaned = _reroute(doc, node)
    result = _finish(doc, node)
    result.update(updated=updated, orphaned=orphaned)
    return result


# --------------------------------------------------------------------------
# move / resize / rotate / restyle
# --------------------------------------------------------------------------


@op("transform_shapes", timeout=120.0, mutates=True)
def op_transform_shapes(params):
    doc = resolve_document(params.get("document"))
    node = _vector_layer(doc, params.get("layer"))
    shapes = _shapes(node)
    targets = _refs(params, shapes)
    connectors = {
        e["id"] for e in _read_connectors(doc) if e["layer"] == _layer_key(node)
    }
    if any(s.name() in connectors for s in targets):
        raise OpError("Connectors follow their ends; move the shapes they join.")

    def number(key, default):
        return _as_float(_arg(params, key, default), key)

    union = targets[0].boundingBox()
    for shape in targets[1:]:
        union = union.united(shape.boundingBox())
    k = 1.0 / _scale_to_px(doc)
    dx, dy = number("dx", 0) * k, number("dy", 0) * k
    scale = number("scale", 1)
    sx, sy = number("scale_x", scale), number("scale_y", scale)
    if sx <= 0 or sy <= 0:
        raise OpError("scale must be above zero")
    angle = number("rotate", 0)
    # x/y name the top-left of the result, so size around the top-left then;
    # otherwise size and turn around the centre.
    anchor = union.center()
    if params.get("x") is not None or params.get("y") is not None:
        anchor = union.topLeft()
    change = QTransform()
    change.translate(anchor.x() + dx, anchor.y() + dy)
    change.rotate(angle)
    change.scale(sx, sy)
    change.translate(-anchor.x(), -anchor.y())
    # x/y say where the result's box starts, whatever the turn or size.
    box = change.mapRect(union)
    change = change * QTransform().translate(
        0 if params.get("x") is None else number("x", 0) * k - box.x(),
        0 if params.get("y") is None else number("y", 0) * k - box.y(),
    )

    # Icon labels travel with their icon but keep their size.
    labels = []
    for shape in targets:
        label = _by_name(shapes, shape.name() + LABEL_SUFFIX)
        if label is not None and label not in targets:
            centre = shape.boundingBox().center()
            bottom = shape.boundingBox().bottom()
            moved = change.mapRect(shape.boundingBox())
            labels.append(
                (label, moved.center().x() - centre.x(), moved.bottom() - bottom)
            )
    # update() before as well as after, or the old place is not repainted.
    for shape in targets:
        shape.update()
        shape.setTransformation(shape.transformation() * change)
        shape.update()
    for label, lx, ly in labels:
        label.update()
        label.setTransformation(label.transformation() * QTransform().translate(lx, ly))
        label.update()
    doc.waitForDone()
    updated, _orphaned = _reroute(doc, node)
    result = _finish(doc, node)
    result["connectors_updated"] = updated
    return result


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _restyle(element, changes):
    """Apply fill/stroke/font changes to an element and its painted children."""
    for child in element.iter():
        if _local(child.tag) not in (
            "g",
            "path",
            "rect",
            "circle",
            "ellipse",
            "polygon",
            "polyline",
            "text",
            "tspan",
        ):
            continue
        top = child is element

        def painted(key):
            # Inside a group, unpainted parts and white details stay as drawn.
            value = child.get(key)
            return top or (
                value is not None
                and value.lower() not in ("none", "#fff", "#ffffff", "white")
            )

        if "fill" in changes and painted("fill"):
            child.set("fill", changes["fill"])
            child.attrib.pop("fill-opacity", None)
        if "stroke" in changes and painted("stroke"):
            child.set("stroke", changes["stroke"])
            child.set("stroke-opacity", "1")
        if ("stroke" in changes or "stroke_width" in changes) and (
            top or child.get("stroke-width") is not None
        ):
            if "stroke_width" in changes:
                child.set("stroke-width", changes["stroke_width"])
                child.set("stroke-opacity", "1")
            elif float(child.get("stroke-width") or 0) == 0:
                child.set("stroke-width", "1")
        if "font_size" in changes and _local(child.tag) in ("text", "tspan"):
            style = re.sub(r"font-size\s*:[^;]*;?", "", child.get("style", "")).strip()
            child.attrib.pop("font-size", None)
            if top or child.get("style") is not None:
                child.set("style", "font-size: %s; %s" % (changes["font_size"], style))


@op("style_shapes", timeout=120.0, mutates=True)
def op_style_shapes(params):
    doc = resolve_document(params.get("document"))
    node = _vector_layer(doc, params.get("layer"))
    shapes = _shapes(node)
    targets = _refs(params, shapes)
    k = 1.0 / _scale_to_px(doc)
    changes = {}
    for key in ("fill", "stroke"):
        if params.get(key) is not None:
            changes[key] = str(params[key])
    sizes = {}
    for key in ("stroke_width", "font_size"):
        if params.get(key) is not None:
            sizes[key] = _as_float(params[key], key) * k
    if not changes and not sizes:
        raise OpError("Give at least one of fill, stroke, stroke_width, font_size.")

    entries = _read_connectors(doc)
    key = _layer_key(node)
    joined = {e["id"]: e for e in entries if e["layer"] == key}
    plans = []
    for shape in targets:
        if shape.name() in joined:
            continue
        svg = shape.toSvg()
        if "url(#" in svg:
            raise OpError(
                "Shape {0!r} is painted with a gradient or pattern, which "
                "restyling would lose. Remove it and add it again.".format(shape.name())
            )
        root = ET.fromstring(_wrap_svg(doc, svg))
        element = next(e for e in root if not e.tag.endswith("defs"))
        _restore_text_transforms(shape, element, QTransform())
        # Sizes are written in the shape's own units, so undo its scaling.
        m = shape.absoluteTransformation()
        own = math.sqrt(abs(m.m11() * m.m22() - m.m12() * m.m21())) or 1.0
        _restyle(
            element, dict(changes, **{n: "%.3f" % (v / own) for n, v in sizes.items()})
        )
        if "stroke" in changes or "stroke_width" in sizes:
            # Outline behind the letters; over them a wide stroke hides the text.
            for text in _text_elements(element):
                text.set("paint-order", "stroke")
                text.set("stroke-linejoin", "round")
        plans.append((shapes.index(shape), ET.tostring(root, encoding="unicode")))

    for position, svg in plans:
        old = shapes[position]
        name = old.name()
        added = node.addShapesFromSvg(svg)
        if not added:
            raise OpError("Krita could not rebuild shape {0!r}.".format(name))
        old.remove()
        added[0].setName(name)
        shapes[position] = added[0]
    _restack(shapes)

    connector_hits = [joined[s.name()] for s in targets if s.name() in joined]
    for entry in connector_hits:
        if "stroke" in changes:
            entry["stroke"] = changes["stroke"]
        if "stroke_width" in sizes:
            entry["width"] = _as_float(params["stroke_width"], "stroke_width")
        _draw_connector(doc, node, entry)
    if connector_hits:
        _write_connectors(doc, entries)
    doc.waitForDone()
    _reroute(doc, node)
    return _finish(doc, node)


# --------------------------------------------------------------------------
# layout check
# --------------------------------------------------------------------------


def _walk_layers(node):
    for child in node.childNodes():
        if not child.visible():
            continue
        if child.type() == "vectorlayer":
            yield child
        elif child.type() == "grouplayer":
            for inner in _walk_layers(child):
                yield inner


def _segments(doc, shape):
    """Line segments of an open straight-edged path, or None for other shapes."""
    if shape.type() != "KoPathShape":
        return None
    svg = shape.toSvg()
    match = re.search(r'<path[^>]*?\sd="([^"]*)"', svg)
    if not match or re.search(r"[^MLml0-9eE.,+\-\s]", match.group(1)):
        return None
    numbers = [
        float(n) for n in re.findall(r"-?\d+(?:\.\d+)?(?:[eE]-?\d+)?", match.group(1))
    ]
    transform = shape.absoluteTransformation()
    k = _scale_to_px(doc)
    points = []
    for i in range(0, len(numbers) - 1, 2):
        p = transform.map(QPointF(numbers[i], numbers[i + 1]))
        points.append((p.x() * k, p.y() * k))
    return list(zip(points, points[1:]))


def _segment_hits(segment, rect):
    """Liang-Barsky: does the segment pass through the rectangle?"""
    (x0, y0), (x1, y1) = segment
    dx, dy = x1 - x0, y1 - y0
    low, high = 0.0, 1.0
    for p, q in (
        (-dx, x0 - rect.left()),
        (dx, rect.right() - x0),
        (-dy, y0 - rect.top()),
        (dy, rect.bottom() - y0),
    ):
        if p == 0:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            low = max(low, t)
        else:
            high = min(high, t)
        if low > high:
            return False
    return True


def _collect(doc, layer_name, shape, out, connectors):
    if shape.name() in connectors:
        for part in shape.children():
            segments = _segments(doc, part)
            if segments:
                out["lines"].append((layer_name, shape.name(), segments))
        return
    if shape.type() == "groupshape":
        out["items"].append(
            (layer_name, shape.name() or "group", "box", _rect_px(doc, shape))
        )
        return
    if shape.type() == "KoSvgTextShapeID":
        out["items"].append(
            (layer_name, shape.name() or "text", "text", _rect_px(doc, shape))
        )
        return
    segments = _segments(doc, shape)
    if segments is not None:
        out["lines"].append((layer_name, shape.name() or "line", segments))
    else:
        out["items"].append(
            (layer_name, shape.name() or "shape", "box", _rect_px(doc, shape))
        )


@op("layout_check", timeout=120.0)
def op_layout_check(params):
    doc = resolve_document(params.get("document"))
    if params.get("layer"):
        layers = [_vector_layer(doc, params["layer"])]
    else:
        layers = list(_walk_layers(doc.rootNode()))
    tolerance = _as_float(_arg(params, "tolerance", 1.0), "tolerance")
    connectors = {(e["layer"], e["id"]) for e in _read_connectors(doc)}
    found = {"items": [], "lines": []}
    for node in layers:
        mine = {name for layer, name in connectors if layer == _layer_key(node)}
        for index, shape in enumerate(_shapes(node)):
            before = len(found["items"])
            _collect(doc, node.name(), shape, found, mine)
            # Unnamed shapes are reported by their list_shapes index.
            if not shape.name() and len(found["items"]) > before:
                layer, _n, kind, rect = found["items"][-1]
                found["items"][-1] = (layer, "#%d" % index, kind, rect)

    canvas = QRectF(0, 0, doc.width(), doc.height())
    grown = canvas.adjusted(-tolerance, -tolerance, tolerance, tolerance)
    problems = []

    def report(kind, *names):
        problems.append({"problem": kind, "shapes": list(names)})

    items = found["items"]
    for layer, name, kind, rect in items:
        # A full-canvas backdrop is fine; anything else must sit inside.
        if not grown.contains(rect) and not rect.contains(canvas):
            report("off_canvas", "%s/%s" % (layer, name))

    def overlaps(a, b):
        both = a.intersected(b)
        return both.width() > tolerance and both.height() > tolerance

    def inside(inner, outer):
        return outer.adjusted(-tolerance, -tolerance, tolerance, tolerance).contains(
            inner
        )

    for i, (layer_a, name_a, kind_a, a) in enumerate(items):
        for layer_b, name_b, kind_b, b in items[i + 1 :]:
            if not overlaps(a, b):
                continue
            pair = ("%s/%s" % (layer_a, name_a), "%s/%s" % (layer_b, name_b))
            if kind_a == "text" and kind_b == "text":
                report("text_overlaps_text", *pair)
            elif kind_a == "text" or kind_b == "text":
                text, box = (a, b) if kind_a == "text" else (b, a)
                if not inside(text, box):
                    report("text_crosses_box_edge", *pair)
            # Panel rows may slant and thought trails touch their balloon.
            elif layer_a == layer_b and layer_a in ("Panels", "Balloons"):
                continue
            elif not inside(a, b) and not inside(b, a):
                report("boxes_partly_overlap", *pair)
    for layer, name, segments in found["lines"]:
        for text_layer, text_name, kind, rect in items:
            if kind != "text":
                continue
            core = rect.adjusted(tolerance, tolerance, -tolerance, -tolerance)
            if any(_segment_hits(s, core) for s in segments):
                report(
                    "line_through_text",
                    "%s/%s" % (layer, name),
                    "%s/%s" % (text_layer, text_name),
                )
    return {
        "checked": len(items) + len(found["lines"]),
        "problem_count": len(problems),
        "problems": problems,
    }


# --------------------------------------------------------------------------
# icons
# --------------------------------------------------------------------------


@op("place_icon", timeout=120.0, mutates=True)
def op_place_icon(params):
    doc = resolve_document(params.get("document"))
    root = ET.fromstring(str(_req(params, "svg")))
    box = (root.get("viewBox") or "").replace(",", " ").split()
    if len(box) == 4:
        vx, vy, vw, vh = [float(n) for n in box]
    else:
        vx = vy = 0.0
        vw, vh = [
            float(re.match(r"[\d.]+", root.get(a, "64")).group())
            for a in ("width", "height")
        ]
    k = 1.0 / _scale_to_px(doc)
    width = _as_float(_arg(params, "width", 96), "width")
    scale = width * k / vw
    x, y = _as_float(_req(params, "x"), "x") * k, _as_float(_req(params, "y"), "y") * k

    ref = params.get("layer")
    node = None
    if ref:
        try:
            node = _vector_layer(doc, ref)
        except OpError as exc:
            if exc.kind != "not_found" or "/" in ref:
                raise
    else:
        active = doc.activeNode()
        if active is not None and active.type() == "vectorlayer":
            node = active
    if node is None:
        node = doc.createVectorLayer(str(ref or "Vector"))
        doc.rootNode().addChildNode(node, None)

    shapes = _shapes(node)
    name = str(_arg(params, "name", "")) or _unique_name(
        shapes, str(_arg(params, "icon", "icon")) + "-"
    )
    if _by_name(shapes, name) is not None:
        raise OpError("A shape named {0!r} already exists.".format(name))
    # Keep the root's inherited paint (fill, stroke...) on the group.
    paint = "".join(
        " %s=%s" % (k_, quoteattr(v))
        for k_, v in root.attrib.items()
        if k_.startswith(("fill", "stroke", "color", "opacity", "style", "font"))
    )
    inner = "".join(
        ET.tostring(child, encoding="unicode")
        for child in root
        if _local(child.tag) not in ("title", "desc", "metadata")
    )
    body = (
        '<g id=%s transform="translate(%.4f %.4f) scale(%.6f) translate(%g %g)">'
        "<g%s>%s</g></g>"
    ) % (quoteattr(name), x, y, scale, -vx, -vy, paint, inner)
    top = max([s.zIndex() for s in shapes], default=-1)
    added = node.addShapesFromSvg(_wrap_svg(doc, body))
    if not added:
        raise OpError("Krita parsed no shapes from that icon.")
    added[0].setName(name)
    added[0].setZIndex(top + 1)
    added[0].update()
    label = params.get("label")
    if label:
        size = (
            _as_float(
                _arg(params, "font_size", max(14, round(width * 0.2))), "font_size"
            )
            * k
        )
        body = (
            '<text id=%s x="%.3f" y="%.3f" font-size="%.3f" text-anchor="middle" font-family="Arial" '
            'fill="#000000">%s</text>'
        ) % (
            quoteattr(name + LABEL_SUFFIX),
            x + width * k / 2.0,
            y + vh * scale + size * 1.2,
            size,
            str(label).replace("&", "&amp;").replace("<", "&lt;"),
        )
        text = node.addShapesFromSvg(_wrap_svg(doc, body))
        if text:
            text[0].setName(name + LABEL_SUFFIX)
            text[0].setZIndex(top + 2)
            text[0].update()
    doc.setActiveNode(node)
    result = _finish(doc, node)
    result["icon_shape"] = name
    return result


# --------------------------------------------------------------------------
# animation
# --------------------------------------------------------------------------


@op("import_animation", timeout=180.0, mutates=True)
def op_import_animation(params):
    doc = resolve_document(params.get("document"))
    files = [_abspath(f, "files") for f in _req(params, "files")]
    missing = [f for f in files if not os.path.isfile(f)]
    if not files or missing:
        raise OpError(
            "Missing frame file(s): {0}".format(", ".join(missing) or "none given"),
            kind="not_found",
        )
    first = _as_int(_arg(params, "first_frame", 0), "first_frame")
    step = _as_int(_arg(params, "step", 1), "step")
    if step < 1:
        raise OpError("step must be 1 or more")
    before = {str(n.uniqueId().toString()) for n in doc.rootNode().childNodes()}
    animated = any(n.animated() for n in doc.rootNode().findChildNodes("", True, True))
    previous = doc.batchmode()
    doc.setBatchmode(True)
    try:
        ok = doc.importAnimation(files, first, step)
        doc.waitForDone()
    finally:
        doc.setBatchmode(previous)
    new = [
        n
        for n in doc.rootNode().childNodes()
        if str(n.uniqueId().toString()) not in before
    ]
    if not ok or not new:
        raise OpError("Krita could not import those frames.")
    last = first + step * (len(files) - 1)
    if params.get("name"):
        new[0].setName(str(params["name"]))
    if last > doc.fullClipRangeEndTime() or _as_bool(
        _arg(params, "set_range", True), "set_range"
    ):
        doc.setFullClipRangeStartTime(min(first, doc.fullClipRangeStartTime()))
        end = last + step - 1
        # Never cut short an animation that was already there.
        if animated:
            end = max(end, doc.fullClipRangeEndTime())
        doc.setFullClipRangeEndTime(end)
    _refresh(doc)
    if params.get("fps") is not None:
        doc.setFramesPerSecond(_as_int(params["fps"], "fps"))
        doc.waitForDone()
    return {
        "layer": new[0].name(),
        "keyframes": [t for t in range(first, last + 1) if new[0].hasKeyframeAtTime(t)],
        "last_frame": doc.fullClipRangeEndTime(),
        "fps": doc.framesPerSecond(),
    }


@op("set_frame", timeout=30.0)
def op_set_frame(params):
    doc = resolve_document(params.get("document"))
    frame = _as_int(_req(params, "frame"), "frame")
    if not 0 <= frame <= 100000:
        raise OpError("frame must be 0 to 100000")
    doc.setCurrentTime(frame)
    _refresh(doc)
    return {
        "frame": doc.currentTime(),
        "first": doc.fullClipRangeStartTime(),
        "last": doc.fullClipRangeEndTime(),
    }


@op("export_frames", timeout=600.0)
def op_export_frames(params):
    from krita import InfoObject

    doc = resolve_document(params.get("document"))
    folder = _abspath(_req(params, "folder"), "folder")
    first = _as_int(
        _arg(params, "first_frame", doc.fullClipRangeStartTime()), "first_frame"
    )
    last = _as_int(_arg(params, "last_frame", doc.fullClipRangeEndTime()), "last_frame")
    if last < first or last - first > 999:
        raise OpError("Ask for 1 to 1000 frames.")
    targets = [
        os.path.join(folder, "frame%04d.png" % t) for t in range(first, last + 1)
    ]
    for target in targets:
        _guard_overwrite(target, params)
    _ensure_parent_dir(targets[0])
    current = doc.currentTime()
    previous = doc.batchmode()
    doc.setBatchmode(True)
    try:
        for time_, target in zip(range(first, last + 1), targets):
            doc.setCurrentTime(time_)
            _refresh(doc)
            if not doc.exportImage(target, InfoObject()):
                raise OpError("Krita could not write {0}.".format(target))
            doc.waitForDone()
    finally:
        doc.setCurrentTime(current)
        doc.setBatchmode(previous)
        _refresh(doc)
    return {"frames": len(targets), "folder": folder}


# --------------------------------------------------------------------------
# Krita menus and dialogs
# --------------------------------------------------------------------------


@op("list_actions", timeout=30.0)
def op_list_actions(params):
    query = str(_arg(params, "query", "")).lower()
    found = []
    for action in _krita().actions():
        ident = action.objectName()
        text = action.text().replace("&", "")
        if ident and (query in ident.lower() or query in text.lower()):
            found.append({"id": ident, "text": text, "enabled": action.isEnabled()})
    found.sort(key=lambda a: a["id"])
    return {"matches": len(found), "actions": found[:100]}


def _dialog():
    app = QtWidgets.QApplication
    return app.activeModalWidget() or app.activePopupWidget()


def _controls(dialog):
    qt = QtWidgets
    kinds = (
        qt.QAbstractButton,
        qt.QAbstractSpinBox,
        qt.QLineEdit,
        qt.QComboBox,
        qt.QAbstractSlider,
        qt.QLabel,
    )
    found = []
    for widget in dialog.findChildren(qt.QWidget):
        if not widget.isVisible() or not isinstance(widget, kinds):
            continue
        # The line edit inside a spin box or combo is not a control of its own.
        if isinstance(widget, qt.QLineEdit) and isinstance(
            widget.parent(), (qt.QAbstractSpinBox, qt.QComboBox)
        ):
            continue
        found.append(widget)
    return found


def _describe_control(index, widget):
    qt = QtWidgets
    entry = {"index": index, "name": widget.objectName()}
    if isinstance(widget, qt.QAbstractButton):
        entry.update(type="button", text=widget.text().replace("&", ""))
        if widget.isCheckable():
            entry.update(type="toggle", value=widget.isChecked())
    elif isinstance(widget, qt.QLabel):
        entry.update(type="label", text=widget.text())
    elif isinstance(widget, qt.QComboBox):
        entry.update(
            type="choice",
            value=widget.currentText(),
            choices=[widget.itemText(i) for i in range(min(widget.count(), 50))],
        )
    elif isinstance(widget, qt.QLineEdit):
        entry.update(type="text", value=widget.text())
    elif isinstance(widget, qt.QAbstractSlider):
        entry.update(type="slider", value=widget.value())
    else:
        entry.update(type="number", value=widget.text())
    if not widget.isEnabled():
        entry["enabled"] = False
    return entry


@op("inspect_dialog", timeout=30.0)
def op_inspect_dialog(params):
    dialog = _dialog()
    if dialog is None:
        return {"open": False}
    return {
        "open": True,
        "title": dialog.windowTitle(),
        "controls": [_describe_control(i, w) for i, w in enumerate(_controls(dialog))],
    }


def _set_control(widget, value):
    qt = QtWidgets
    if not widget.isEnabled():
        raise OpError("That control is disabled.")
    if isinstance(widget, qt.QAbstractButton):
        # A push button may open a modal window; only `button` defers safely.
        if not widget.isCheckable():
            raise OpError("Press that button with `button`, not `set`.")
        if widget.isChecked() != _as_bool(value, "value"):
            widget.click()
    elif isinstance(widget, qt.QComboBox):
        index = widget.findText(str(value))
        if index < 0:
            raise OpError("No choice {0!r}.".format(value))
        widget.setCurrentIndex(index)
    elif isinstance(widget, qt.QLineEdit):
        widget.setText(str(value))
    elif isinstance(widget, qt.QDoubleSpinBox):
        widget.setValue(_as_float(value, "value"))
    elif isinstance(widget, (qt.QSpinBox, qt.QAbstractSlider)):
        widget.setValue(_as_int(value, "value"))
    else:
        raise OpError("That control cannot be set.")


@op("answer_dialog", timeout=30.0, mutates=True)
def op_answer_dialog(params):
    dialog = _dialog()
    if dialog is None:
        raise OpError("No dialog is open.", kind="not_found")
    controls = _controls(dialog)
    for change in _arg(params, "set", []):
        index = _as_int(change.get("index"), "index")
        if not 0 <= index < len(controls):
            raise OpError("No control {0}. See inspect_dialog.".format(index))
        _set_control(controls[index], change.get("value"))
    button = params.get("button")
    if button is None:
        return op_inspect_dialog({})
    wanted = str(button).strip().lower()
    qt = QtWidgets
    matches = [
        w
        for i, w in enumerate(controls)
        if isinstance(w, qt.QAbstractButton)
        and (w.text().replace("&", "").lower() == wanted or str(i) == wanted)
    ]
    if matches:
        if not matches[0].isEnabled():
            raise OpError("Button {0!r} is disabled.".format(button))
        _when_idle(matches[0].click)
    elif wanted in ("accept", "reject") and hasattr(dialog, wanted):
        _when_idle(getattr(dialog, wanted))
    else:
        raise OpError(
            "No button {0!r}; use its text, index, accept or reject.".format(button),
            kind="not_found",
        )
    return {"pressed": str(button)}
