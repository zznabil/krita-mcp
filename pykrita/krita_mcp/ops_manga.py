"""Manga operations."""

import math
import os
import random
import struct
import zipfile
import zlib
from xml.sax.saxutils import escape, quoteattr

from .compat import (
    QByteArray,
    QBuffer,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QRect,
    QRectF,
    QtCompat as Qt,
)

from . import imaging
from .imaging import parse_color
from .ops import (
    _check_on_canvas,
    OpError,
    NO_START,
    _abspath,
    _children,
    _insert_node,
    _arg,
    _as_bool,
    _as_float,
    _as_int,
    _documents,
    _ensure_parent_dir,
    _guard_overwrite,
    _krita,
    _refresh,
    _req,
    op,
    resolve_document,
    resolve_node,
)

MM = 25.4


def _num(params, key, default, low, high):
    value = _as_float(_arg(params, key, default), key)
    if not low <= value <= high:  # also rejects NaN
        raise OpError("{0} must be between {1} and {2}".format(key, low, high))
    return value


def _colour(attr, value):
    """SVG paint attributes for `attr` (fill or stroke), keeping its alpha."""
    c = parse_color(value)
    out = '{0}="#{1:02x}{2:02x}{3:02x}"'.format(attr, c.red(), c.green(), c.blue())
    if c.alpha() < 255:
        out += ' {0}-opacity="{1:.3f}"'.format(attr, c.alphaF())
    return out


def _rect(doc, raw, key):
    """[x, y, width, height] from an object; the whole canvas when omitted."""
    if raw is None:
        return 0.0, 0.0, float(doc.width()), float(doc.height())
    if not isinstance(raw, dict):
        raise OpError("{0} must be an object with x, y, width, height".format(key))
    out = []
    for name in ("x", "y", "width", "height"):
        value = _as_float(_req(raw, name), key + "." + name)
        if not -100000 <= value <= 100000:
            raise OpError("{0}.{1} is out of range".format(key, name))
        out.append(value)
    if out[2] < 1 or out[3] < 1:
        raise OpError("{0} needs a width and height of at least 1".format(key))
    return tuple(out)


def _add_vector(doc, params, default, body, under=None):
    """Add SVG drawn in canvas pixels to a vector layer, making it if missing."""
    name = str(_arg(params, "layer", default))
    node = None
    try:
        node = resolve_node(doc, name)
    except OpError as exc:
        if exc.kind != "not_found" or "/" in name or name.startswith(("#", "uuid:")):
            raise
    if node is not None:
        if node.type() != "vectorlayer":
            raise OpError(
                "Layer {0!r} is a {1}, not a vector layer.".format(name, node.type())
            )
        if node.locked():
            raise OpError("Layer {0!r} is locked; unlock it first.".format(name))
    created = node is None
    if created:
        node = doc.createVectorLayer(name)
        root = doc.rootNode()
        names = [n.name() for n in _children(root)]
        if under in names:
            _insert_node(root, node, names.index(under) + 1)
        else:
            root.addChildNode(node, None)
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="{0:.6f}pt" '
        'height="{1:.6f}pt" viewBox="0 0 {2} {3}">{4}</svg>'
    ).format(
        doc.width() * 72.0 / doc.xRes(),
        doc.height() * 72.0 / doc.yRes(),
        doc.width(),
        doc.height(),
        body,
    )
    top = max([s.zIndex() for s in node.shapes()], default=-1)
    added = node.addShapesFromSvg(svg)
    if not added:
        if created:
            node.remove()
        raise OpError("Krita parsed no shapes from the generated SVG.")
    for offset, shape in enumerate(sorted(added, key=lambda s: s.zIndex()), start=1):
        shape.setZIndex(top + offset)
        shape.update()
    doc.setModified(True)
    doc.waitForDone()
    _refresh(doc)
    return node.name()


def _path(points):
    return "M" + " L".join("{0:.2f},{1:.2f}".format(x, y) for x, y in points) + " Z"


# --------------------------------------------------------------------------
# panels
# --------------------------------------------------------------------------


def _weights(raw, key):
    if isinstance(raw, int) and not isinstance(raw, bool):
        raw = [1] * raw if 0 < raw <= 12 else []
    if not isinstance(raw, list) or not 0 < len(raw) <= 12:
        raise OpError("{0} must be a count 1-12 or a list of 1-12 sizes".format(key))
    out = [_as_float(v, key) for v in raw]
    if not all(0 < v <= 100000 for v in out):
        raise OpError("{0} sizes must be positive".format(key))
    return out


@op("panel_layout", timeout=120.0, mutates=True)
def op_panel_layout(params):
    doc = resolve_document(params.get("document"))
    rows = _req(params, "rows")
    if not isinstance(rows, list) or not 0 < len(rows) <= 12:
        raise OpError("rows must be a list of 1-12 rows")
    inner = bytes(doc.annotation(_INNER))
    if params.get("area") is None and inner:
        ax, ay, aw, ah = (float(v) for v in inner.split())
    elif params.get("area") is None:
        m = doc.width() * 0.06
        ax, ay, aw, ah = m, m, doc.width() - 2 * m, doc.height() - 2 * m
    else:
        ax, ay, aw, ah = _rect(doc, params["area"], "area")
        _check_on_canvas(doc, ax, ay, aw, ah, "area")
    gx = _num(params, "gutter_x", round(doc.width() * 0.012), 0, 2000)
    gy = _num(params, "gutter_y", round(doc.width() * 0.028), 0, 2000)
    border = _num(params, "border", max(2, round(doc.xRes() * 0.8 / MM)), 0, 500)
    rtl = _as_bool(_arg(params, "right_to_left", True), "right_to_left")

    specs = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            row = {"columns": row}
        unknown = set(row) - {"columns", "height", "slant", "column_slants"}
        if unknown:
            raise OpError("rows[{0}] has unknown keys: {1}".format(
                i, ", ".join(sorted(unknown))))
        columns = _weights(row.get("columns", 1), "rows[{0}].columns".format(i))
        height = _as_float(row.get("height", 1), "height")
        if not 0 < height <= 100000:
            raise OpError("rows[{0}].height must be positive".format(i))
        slants = row.get("column_slants") or []
        if not isinstance(slants, list):
            raise OpError("column_slants must be a list of pixel offsets")
        slants = [_as_float(v, "column_slants") for v in slants]
        slants += [0.0] * (len(columns) - 1 - len(slants))
        specs.append((height, columns, _as_float(row.get("slant", 0), "slant"), slants))

    usable_h = ah - gy * (len(specs) - 1)
    total_h = sum(s[0] for s in specs)
    if usable_h <= 0:
        raise OpError("The gutters leave no room for the rows.")

    panels = []
    top, top_slant = ay, 0.0
    for r, (height, columns, slant, slants) in enumerate(specs):
        h = usable_h * height / total_h
        bottom = top + h
        if r == len(specs) - 1:
            slant = 0.0
        # A row edge is y = mid + slant * (position across the area - 1/2).
        edges = ((top, top_slant), (bottom, slant))

        def y_at(edge, x):
            mid, s = edges[edge]
            return mid + s * ((x - ax) / aw - 0.5)

        usable_w = aw - gx * (len(columns) - 1)
        if usable_w <= 0:
            raise OpError("The gutters leave no room for the columns.")
        # Dividers: (x at the row's middle, x shift from bottom to top).
        lefts, rights, x = [(ax, 0.0)], [], ax
        for c, weight in enumerate(columns):
            x += usable_w * weight / sum(columns)
            if c < len(columns) - 1:
                rights.append((x, slants[c]))
                x += gx
                lefts.append((x, slants[c]))
        rights.append((ax + aw, 0.0))

        def corner(edge, divider):
            mid_x, shift = divider
            px = mid_x + (shift / 2.0 if edge == 0 else -shift / 2.0)
            return (px, y_at(edge, px))

        row_panels = []
        for left, right in zip(lefts, rights):
            quad = [corner(0, left), corner(0, right), corner(1, right), corner(1, left)]
            if (
                quad[1][0] - quad[0][0] < 4
                or quad[2][0] - quad[3][0] < 4
                or quad[3][1] - quad[0][1] < 4
                or quad[2][1] - quad[1][1] < 4
            ):
                raise OpError("A panel in row {0} would be empty; reduce the "
                              "slant or gutters.".format(r))
            row_panels.append(quad)
        panels.extend(reversed(row_panels) if rtl else row_panels)
        top, top_slant = bottom + gy, slant

    body = "".join(
        '<path id="panel-{0}" d="{1}" fill="none" {2} '
        'stroke-width="{3}" stroke-linejoin="miter"/>'.format(
            i, _path(q), _colour("stroke", _arg(params, "color", "#000000")), border
        )
        for i, q in enumerate(panels, start=1)
    )
    layer = _add_vector(doc, params, "Panels", body)
    out = []
    for i, quad in enumerate(panels, start=1):
        xs, ys = [p[0] for p in quad], [p[1] for p in quad]
        out.append({
            "number": i,
            "x": round(min(xs)),
            "y": round(min(ys)),
            "width": round(max(xs) - min(xs)),
            "height": round(max(ys) - min(ys)),
            "points": [[round(x), round(y)] for x, y in quad],
        })
    return {"layer": layer, "right_to_left": rtl, "panels": out}


# --------------------------------------------------------------------------
# speech balloons
# --------------------------------------------------------------------------


def _outline(cx, cy, rx, ry, angle, power):
    """Point of a superellipse in the direction of parameter `angle`."""
    c, s = math.cos(angle), math.sin(angle)
    return (
        cx + rx * math.copysign(abs(c) ** (2.0 / power), c),
        cy + ry * math.copysign(abs(s) ** (2.0 / power), s),
    )


def _balloon_path(shape, cx, cy, rx, ry, target, seed):
    power = 4.5 if shape == "rounded" else 2.0
    toward = None
    if target:
        toward = math.atan2((target[1] - cy) / ry, (target[0] - cx) / rx)
    gap = 0.17
    start = toward + gap if target else 0.0
    sweep = 2 * math.pi - (2 * gap if target else 0.0)
    if shape == "thought":
        bumps = 13
        d = "M{0:.2f},{1:.2f}".format(*_outline(cx, cy, rx, ry, 0, 2))
        for i in range(bumps):
            a0, a1 = 2 * math.pi * i / bumps, 2 * math.pi * (i + 1) / bumps
            c = _outline(cx, cy, rx * 1.24, ry * 1.24, (a0 + a1) / 2, 2)
            p = _outline(cx, cy, rx, ry, a1, 2)
            d += " Q{0:.2f},{1:.2f} {2:.2f},{3:.2f}".format(c[0], c[1], p[0], p[1])
        return d + " Z"
    points = []
    if shape == "shout":
        rng = random.Random(seed)
        spikes = 18
        for i in range(spikes * 2 + 1):
            a = start + sweep * i / (spikes * 2)
            k = 1.28 + rng.uniform(-0.08, 0.14) if i % 2 else 1.02
            points.append(_outline(cx, cy, rx * k, ry * k, a, 2))
    else:
        for i in range(97):
            points.append(_outline(cx, cy, rx, ry, start + sweep * i / 96, power))
    if target:
        points.append(target)
    return _path(points)


def _wrap(metrics, text, width):
    """Greedy wrap; words wider than the line (and CJK runs) break anywhere."""
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split(" "):
            trial = (line + " " + word) if line else word
            if metrics.horizontalAdvance(trial) <= width:
                line = trial
                continue
            cjk = any(ord(ch) > 0x2E7F for ch in word)
            if line and not cjk:
                lines.append(line)
                line, trial = "", word
            if metrics.horizontalAdvance(trial) <= width:
                line = trial
                continue
            if not cjk:
                return None  # a word that does not fit: use a smaller size
            if line:
                line += " "
            for ch in word:
                if line and metrics.horizontalAdvance(line + ch) > width:
                    carry = len(line) > 1 and ch in NO_START
                    lines.append(line[: -1 if carry else None].rstrip())
                    line = line[-1] if carry else ""
                line += ch
        lines.append(line)
    return lines


def _columns(text, per_column):
    """Split vertical text into columns, keeping closing punctuation attached."""
    out = []
    for paragraph in text.split("\n"):
        while len(paragraph) > per_column:
            cut = per_column
            while cut > 1 and (
                paragraph[cut] in "、。！？…」』）】〕ー!?.,"
                or paragraph[cut - 1] in "「『（【〔("
                or (paragraph[cut - 1].isdigit()
                    and paragraph[cut] in "月日年時分秒円人個歳%％")
                or (paragraph[cut - 1 : cut + 1].isascii()
                    and paragraph[cut - 1 : cut + 1].isalnum())
            ):
                cut -= 1
            if cut == 1:  # one long run: split it anyway
                cut = per_column
            out.append(paragraph[:cut])
            paragraph = paragraph[cut:]
        out.append(paragraph)
    return out


def _fit_text(params, cx, cy, width, height, vertical):
    text = str(_arg(params, "text", "")).replace("\r\n", "\n").replace("\r", "\n")
    text = text.strip()
    if not text:
        return "", 0, []
    if len(text) > 1000:
        raise OpError("text is limited to 1000 characters")
    family = str(_arg(params, "font", "Yu Gothic" if vertical else "Comic Sans MS"))
    fitted = min(2000, max(8, min(width, height) / 3.5))
    largest = int(_num(params, "font_size", fitted, 4, 2000))
    size = largest
    # Shrink rather than rewrap when the writer's columns nearly fit.
    paragraphs = text.split("\n")
    keep = max(map(len, paragraphs)) * largest * 0.6 * 1.05 <= height
    while size >= 4:
        if vertical:
            columns = _columns(text, max(1, int(height / (size * 1.05))))
            if len(columns) * size * 1.35 <= width and (
                not keep or len(columns) == len(paragraphs)
            ):
                lines = columns
                break
        else:
            font = QFont(family)
            font.setPixelSize(size)
            lines = _wrap(QFontMetricsF(font), text, width * 0.94)
            if lines is not None and len(lines) * size * 1.25 <= height:
                break
        size = int(size * 0.93)
    else:
        raise OpError("The text does not fit; make the balloon bigger or shorten it.")

    attrs = 'font-family={0} font-size="{1}" {2}'.format(
        quoteattr(family), size,
        _colour("fill", _arg(params, "text_color", "#000000"))
    )
    spans = []
    if vertical:
        pitch = size * 1.35
        x = cx + pitch * (len(lines) - 1) / 2.0
        tallest = max(len(line) for line in lines)
        y = cy - tallest * size / 2.0
        for i, line in enumerate(lines):
            spans.append('<tspan x="{0:.2f}" y="{1:.2f}">{2}</tspan>'.format(
                x - i * pitch, y, escape(line)))
        body = ('<text {0} style="writing-mode: vertical-rl" '
                'writing-mode="vertical-rl">{1}</text>').format(attrs, "".join(spans))
    else:
        pitch = size * 1.25
        y = cy - pitch * len(lines) / 2.0 + size * 0.95
        for i, line in enumerate(lines):
            spans.append('<tspan x="{0:.2f}" y="{1:.2f}">{2}</tspan>'.format(
                cx, y + i * pitch, escape(line)))
        body = '<text {0} text-anchor="middle">{1}</text>'.format(attrs, "".join(spans))
    return body, size, lines


@op("speech_balloon", timeout=120.0, mutates=True)
def op_speech_balloon(params):
    doc = resolve_document(params.get("document"))
    shape = str(_arg(params, "shape", "ellipse"))
    if shape not in ("ellipse", "rounded", "thought", "shout"):
        raise OpError("shape must be ellipse, rounded, thought or shout")
    x, y, w, h = _rect(doc, {k: _req(params, k) for k in
                             ("x", "y", "width", "height")}, "balloon")
    if w < 20 or h < 20:
        raise OpError("A balloon needs at least 20 x 20 pixels.")
    _check_on_canvas(doc, x, y, w, h, "balloon")
    cx, cy, rx, ry = x + w / 2.0, y + h / 2.0, w / 2.0, h / 2.0
    target = params.get("tail_to")
    if target is not None:
        if not isinstance(target, list) or len(target) != 2:
            raise OpError("tail_to must be [x, y]")
        target = tuple(_as_float(v, "tail_to") for v in target)
        if not all(-100000 <= v <= 100000 for v in target):
            raise OpError("tail_to is out of range")
        if ((target[0] - cx) / rx) ** 2 + ((target[1] - cy) / ry) ** 2 <= 1.1:
            raise OpError("tail_to is inside the balloon; point it outside.")
    vertical = _as_bool(_arg(params, "vertical", False), "vertical")
    stroke = _num(params, "border", max(2, round(doc.xRes() * 0.5 / MM)), 0, 500)
    inner = {"ellipse": (0.70, 0.70), "rounded": (0.82, 0.80),
             "thought": (0.72, 0.72), "shout": (0.72, 0.70)}[shape]
    text, size, lines = _fit_text(
        params, cx, cy, w * inner[0], h * inner[1], vertical)

    paint = '{0} {1} stroke-width="{2}"'.format(
        _colour("fill", _arg(params, "fill", "#ffffff")),
        _colour("stroke", _arg(params, "color", "#000000")), stroke)
    body = '<path d="{0}" {1} stroke-linejoin="miter"/>'.format(
        _balloon_path(shape, cx, cy, rx, ry, target if shape != "thought" else None,
                      _as_int(_arg(params, "seed", 1), "seed")),
        paint)
    if shape == "thought" and target:
        angle = math.atan2((target[1] - cy) / ry, (target[0] - cx) / rx)
        sx, sy = _outline(cx, cy, rx * 1.12, ry * 1.12, angle, 2)
        base = min(rx, ry)
        for t, k in ((0.22, 0.13), (0.55, 0.09), (0.88, 0.055)):
            body += '<circle cx="{0:.2f}" cy="{1:.2f}" r="{2:.2f}" {3}/>'.format(
                sx + (target[0] - sx) * t, sy + (target[1] - sy) * t, base * k, paint)
    layer = _add_vector(doc, params, "Balloons", body + text)
    result = {"layer": layer, "shape": shape, "vertical": vertical,
              "font_size": size, "lines": lines}
    if lines and size < 8:
        result["note"] = ("text is too small to read; use a larger balloon "
                          "or shorter text")
    return result


# --------------------------------------------------------------------------
# effect lines
# --------------------------------------------------------------------------


def _clip_polygon(points, x0, y0, x1, y1):
    for axis, limit, sign in ((0, x0, 1), (0, x1, -1), (1, y0, 1), (1, y1, -1)):
        out = []
        for i, b in enumerate(points):
            a = points[i - 1]
            a_in = (a[axis] - limit) * sign >= 0
            b_in = (b[axis] - limit) * sign >= 0
            if a_in != b_in:
                t = (limit - a[axis]) / (b[axis] - a[axis])
                out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
            if b_in:
                out.append(b)
        points = out
        if not points:
            break
    return points


@op("effect_lines", timeout=180.0, mutates=True)
def op_effect_lines(params):
    doc = resolve_document(params.get("document"))
    kind = str(_arg(params, "kind", "focus"))
    if kind not in ("focus", "speed"):
        raise OpError("kind must be focus or speed")
    x, y, w, h = _rect(doc, params.get("panel"), "panel")
    count = _as_int(_arg(params, "count", 160 if kind == "focus" else 80), "count")
    if not 1 <= count <= 2000:
        raise OpError("count must be between 1 and 2000")
    jitter = _num(params, "jitter", 0.5, 0, 1)
    thickness = _num(params, "thickness", max(2.0, min(w, h) / 70.0), 0.5, 2000)
    rng = random.Random(_as_int(_arg(params, "seed", 1), "seed"))
    reach = math.hypot(w, h)
    triangles = []
    if kind == "focus":
        centre = params.get("center") or [x + w / 2.0, y + h / 2.0]
        if not isinstance(centre, list) or len(centre) != 2:
            raise OpError("center must be [x, y]")
        cx, cy = (_as_float(v, "center") for v in centre)
        if not (x <= cx <= x + w and y <= cy <= y + h):
            raise OpError("center must lie inside the panel")
        clear = _num(params, "clear", 0.3, 0, 0.95)
        rx, ry = w / 2.0 * clear, h / 2.0 * clear
        for i in range(count):
            a = 2 * math.pi * (i + rng.uniform(-0.5, 0.5) * jitter) / count
            c, s = math.cos(a), math.sin(a)
            grow = 1 + rng.random() * jitter * 0.9
            tip = (cx + rx * c * grow, cy + ry * s * grow)
            far = 2 * reach
            half = thickness * (1 - rng.random() * jitter * 0.7) / 2.0
            # thickness is the width where the line leaves the panel's middle
            half *= far / (reach / 2.0)
            bx, by = cx + c * far, cy + s * far
            triangles.append([tip, (bx - s * half, by + c * half),
                              (bx + s * half, by - c * half)])
    else:
        a = math.radians(_num(params, "angle", 0, -360, 360))
        c, s = math.cos(a), math.sin(a)
        cx, cy = x + w / 2.0, y + h / 2.0
        along = abs(c) * w + abs(s) * h
        across = abs(s) * w + abs(c) * h
        length = _num(params, "length", 0.6, 0.02, 1)
        for i in range(count):
            off = ((i + 0.5 + rng.uniform(-0.5, 0.5) * 2 * jitter) / count - 0.5) * across
            run = along * length * (1 - rng.random() * jitter * 0.8)
            # Lines enter from the trailing edge: angle is the motion direction.
            start = -along / 2.0 - rng.random() * jitter * run * 0.5
            start += rng.random() * jitter * (along - run)
            half = thickness * (1 - rng.random() * jitter * 0.7) / 2.0

            def at(d, side, off=off):
                return (cx + c * d - s * (off + side), cy + s * d + c * (off + side))

            triangles.append([at(start, 0), at(start + run * 0.6, -half),
                              at(start + run, 0), at(start + run * 0.6, half)])
    pieces = [_clip_polygon(t, x, y, x + w, y + h) for t in triangles]
    pieces = [p for p in pieces if len(p) > 2]
    if not pieces:
        raise OpError("No line falls inside the panel with these settings.")
    body = '<path d="{0}" {1} stroke="none"/>'.format(
        " ".join(_path(p) for p in pieces),
        _colour("fill", _arg(params, "color", "#000000")))
    default = "Focus lines" if kind == "focus" else "Speed lines"
    layer = _add_vector(doc, params, default, body, under="Balloons")
    return {"layer": layer, "kind": kind, "lines": len(pieces)}


# --------------------------------------------------------------------------
# screentone
# --------------------------------------------------------------------------


@op("screentone", timeout=300.0, mutates=True)
def op_screentone(params):
    doc = resolve_document(params.get("document"))
    if doc.colorModel() != "RGBA" or doc.colorDepth() != "U8":
        raise OpError("screentone needs an RGBA/U8 document; this one is {0}/{1}."
                      .format(doc.colorModel(), doc.colorDepth()))
    # The default stays printable at low resolutions.
    lpi = _num(params, "lpi", max(5, min(60, int(doc.xRes() / 3))), 5, 200)
    pitch = doc.xRes() / lpi
    if pitch < 3:
        raise OpError(
            "{0} lpi at {1} dpi gives dots under 3 px apart; use at most {2} lpi."
            .format(lpi, int(doc.xRes()), int(doc.xRes() / 3)))
    density = _num(params, "density", 0.3, 0, 1)
    end = params.get("density_end")
    end = density if end is None else _num(params, "density_end", end, 0, 1)
    angle = math.radians(_num(params, "angle", 45, -360, 360))
    gradient = math.radians(_num(params, "gradient_angle", 90, -360, 360))

    keys = ("x", "y", "width", "height")
    given = [k for k in keys if params.get(k) is not None]
    selection = None
    canvas = QRect(0, 0, doc.width(), doc.height())
    if given:
        rx, ry, rw, rh = _rect(doc, {k: _req(params, k) for k in keys}, "rectangle")
        rect = QRect(round(rx), round(ry), round(rw), round(rh))
    else:
        selection = doc.selection()
        if selection is None:
            raise OpError("Give x, y, width, height or make a selection first.")
        rect = QRect(selection.x(), selection.y(),
                     selection.width(), selection.height())
    rect = rect.intersected(canvas)
    if rect.isEmpty():
        raise OpError("The area to tone is outside the canvas.")
    w, h = rect.width(), rect.height()
    if w * h / (pitch * pitch) > 1500000:
        raise OpError("Too many dots; tone a smaller area or lower lpi.")

    name = str(_arg(params, "layer", "Screentone"))
    try:
        resolve_node(doc, name)
    except OpError as exc:
        if exc.kind != "not_found":
            raise
    else:
        raise OpError("A layer named {0!r} already exists; screentone makes a "
                      "new one.".format(name), kind="exists")

    image = QImage(w, h, QImage.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.setPen(Qt.NoPen)
    black, clear = QColor(0, 0, 0, 255), QColor(0, 0, 0, 0)
    c, s = math.cos(angle), math.sin(angle)
    gc, gs = math.cos(gradient), math.sin(gradient)
    span = abs(gc) * w + abs(gs) * h
    # Lattice anchored at the canvas origin, so neighbouring tones line up.
    us, vs = [], []
    for px, py in ((rect.x(), rect.y()), (rect.x() + w, rect.y()),
                   (rect.x(), rect.y() + h), (rect.x() + w, rect.y() + h)):
        us.append((px * c + py * s) / pitch)
        vs.append((-px * s + py * c) / pitch)

    def lattice(shift):
        for i in range(int(math.floor(min(us))) - 1, int(math.ceil(max(us))) + 2):
            for j in range(int(math.floor(min(vs))) - 1, int(math.ceil(max(vs))) + 2):
                u, v = (i + shift) * pitch, (j + shift) * pitch
                px, py = u * c - v * s - rect.x(), u * s + v * c - rect.y()
                if -pitch <= px <= w + pitch and -pitch <= py <= h + pitch:
                    t = ((px - w / 2.0) * gc + (py - h / 2.0) * gs) / span + 0.5
                    yield px, py, density + (end - density) * min(1.0, max(0.0, t))

    def dot(px, py, coverage):
        r = pitch * math.sqrt(coverage / math.pi)
        painter.drawEllipse(QRectF(px - r, py - r, 2 * r, 2 * r))

    # Dark tones are drawn as black with transparent holes, so they stay true
    # to their density instead of clogging.
    if min(density, end) > 0.5:
        painter.fillRect(0, 0, w, h, black)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.setBrush(clear)
        for px, py, d in lattice(0.5):
            if d < 0.999:
                dot(px, py, 1 - d)
    else:
        painter.setBrush(black)
        for px, py, d in lattice(0.0):
            if d > 0.001:
                dot(px, py, d)
    if selection is not None:
        mask = bytes(selection.pixelData(rect.x(), rect.y(), w, h))
        mask = mask.translate(bytes(0 if i < 128 else 255 for i in range(256)))
        alpha = QImage(mask, w, h, w, QImage.Format_Alpha8)
        painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        painter.drawImage(0, 0, alpha)
    painter.end()

    node = doc.createNode(name, "paintlayer")
    doc.rootNode().addChildNode(node, None)
    imaging.write_node_image(node, rect, image)
    doc.setModified(True)
    doc.waitForDone()
    _refresh(doc)
    return {"layer": name, "x": rect.x(), "y": rect.y(), "width": w, "height": h,
            "dot_pitch_px": round(pitch, 2), "lpi": lpi}


# --------------------------------------------------------------------------
# manuscript template
# --------------------------------------------------------------------------

_INNER = "krita_mcp/inner-frame"

# paper, trim (finished page), inner frame in millimetres
_SIZES = {
    "b4": ((257, 364), (182, 257), (150, 220)),
    "a4": ((210, 297), (182, 257), (150, 220)),
    "a4_a5": ((210, 297), (148, 210), (120, 180)),
}


@op("manga_template", timeout=180.0, mutates=True)
def op_manga_template(params):
    size = str(_arg(params, "size", "b4")).lower()
    if size not in _SIZES:
        raise OpError("size must be one of " + ", ".join(sorted(_SIZES)))
    dpi = _as_int(_arg(params, "dpi", 600), "dpi")
    if not 72 <= dpi <= 1200:
        raise OpError("dpi must be between 72 and 1200")
    bleed = _num(params, "bleed_mm", 3, 0, 10)
    name = str(_arg(params, "name", "manga-page")).strip()
    if not name:
        raise OpError("name must not be empty")
    if any(name in (d.name(), os.path.basename(d.fileName())) for d in _documents()):
        raise OpError("A document named {0!r} is already open.".format(name),
                      kind="exists")
    paper, trim, inner = _SIZES[size]
    px = lambda mm: int(round(mm * dpi / MM))
    width, height = px(paper[0]), px(paper[1])

    krita = _krita()
    doc = krita.createDocument(width, height, name, "RGBA", "U8", "", float(dpi))
    if doc is None:
        raise OpError("Krita could not create the page.")
    doc.setBatchmode(True)
    node = doc.activeNode() or doc.rootNode().childNodes()[0]
    white = QImage(width, height, QImage.Format_ARGB32)
    white.fill(QColor(255, 255, 255))
    imaging.write_node_image(node, QRect(0, 0, width, height), white)
    window = krita.activeWindow()
    if window is not None:
        window.addView(doc)

    boxes = {}
    for key, (bw, bh) in (("trim", trim), ("inner", inner),
                          ("bleed", (trim[0] + 2 * bleed, trim[1] + 2 * bleed))):
        boxes[key] = {"x": px((paper[0] - bw) / 2.0), "y": px((paper[1] - bh) / 2.0),
                      "width": px(bw), "height": px(bh)}
    vertical = sorted({v for b in boxes.values() for v in (b["x"], b["x"] + b["width"])})
    horizontal = sorted({v for b in boxes.values() for v in (b["y"], b["y"] + b["height"])})
    doc.setVerticalGuides([float(v) for v in vertical])
    doc.setHorizontalGuides([float(v) for v in horizontal])
    doc.setGuidesVisible(True)
    frame = " ".join(str(boxes["inner"][k]) for k in ("x", "y", "width", "height"))
    doc.setAnnotation(_INNER, "manga inner frame", QByteArray(frame.encode()))
    doc.waitForDone()
    _refresh(doc)
    return {"name": name, "width": width, "height": height, "dpi": dpi,
            "trim": boxes["trim"], "bleed": boxes["bleed"], "inner": boxes["inner"],
            "vertical_guides": vertical, "horizontal_guides": horizontal}


# --------------------------------------------------------------------------
# book export
# --------------------------------------------------------------------------


def _png_dpi(data):
    at = data.find(b"pHYs")
    if at < 0:
        return None
    x, _, unit = struct.unpack(">IIB", data[at + 4:at + 13])
    return x * 0.0254 if unit == 1 and x else None


def _page(item):
    """(QImage, dpi) for a file path or the name of an open document."""
    if not isinstance(item, str) or not item.strip():
        raise OpError("pages must be file paths or open document names")
    path = os.path.expanduser(item.strip())
    if os.path.isfile(path):
        if path.lower().endswith(".kra"):
            try:
                with zipfile.ZipFile(path) as archive:
                    data = archive.read("mergedimage.png")
            except (zipfile.BadZipFile, KeyError):
                raise OpError("{0} is not a readable .kra file".format(path))
        else:
            with open(path, "rb") as handle:
                data = handle.read()
        image = QImage()
        if not image.loadFromData(data):
            raise OpError("Could not read an image from {0}".format(path))
        dpi = _png_dpi(data) or image.dotsPerMeterX() * 0.0254
        return image, dpi if 30 <= dpi <= 2400 else 300.0
    if os.path.isabs(path):
        raise OpError("No file at {0}".format(path), kind="not_found")
    try:
        doc = resolve_document(item)
    except OpError as exc:
        if exc.kind != "not_found":
            raise
        raise OpError("No open document or file matches {0!r}; file paths must "
                      "be absolute.".format(item), kind="not_found")
    doc.waitForDone()
    _refresh(doc)
    doc.waitForDone()
    image = doc.projection(0, 0, doc.width(), doc.height())
    return image, float(doc.xRes())


def _flat(image):
    """On white; grayscale when the page has no colour."""
    flat = QImage(image.width(), image.height(), QImage.Format_RGB32)
    flat.fill(QColor(255, 255, 255))
    painter = QPainter(flat)
    painter.drawImage(0, 0, image)
    painter.end()
    gray = flat.allGray()
    return flat.convertToFormat(
        QImage.Format_Grayscale8 if gray else QImage.Format_RGB888), gray


def _pixels(image, gray):
    w, h, stride = image.width(), image.height(), image.bytesPerLine()
    bits = image.constBits()
    bits.setsize(stride * h)
    raw = bytes(bits)
    row = w * (1 if gray else 3)
    if row != stride:
        raw = b"".join(raw[i * stride:i * stride + row] for i in range(h))
    return raw


def _encode(image, dpi, keys):
    """A page compressed for each format in `keys`; raw pages would not all fit
    in memory (a 600 dpi B4 page is 200 MB)."""
    flat, gray = _flat(image)
    out = {"width": flat.width(), "height": flat.height(), "gray": gray, "dpi": dpi}
    if "pdf" in keys:
        out["pdf"] = zlib.compress(_pixels(flat, gray), 6)
    if "cbz" in keys:
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QBuffer.WriteOnly)
        flat.save(buffer, "PNG")
        buffer.close()
        out["cbz"] = bytes(data)
    return out


def _write_pdf(path, pages, rtl):
    """One lossless image per page, at its physical size."""
    offsets = {}
    with open(path, "wb") as out:
        def obj(number, body, stream=None):
            offsets[number] = out.tell()
            out.write("{0} 0 obj\n".format(number).encode())
            out.write(body.encode())
            if stream is not None:
                out.write(b"\nstream\n" + stream + b"\nendstream")
            out.write(b"\nendobj\n")

        out.write(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
        kids = []
        for index, source in enumerate(pages):
            page, content, picture = 3 + index * 3, 4 + index * 3, 5 + index * 3
            kids.append("{0} 0 R".format(page))
            scale = 72.0 / source["dpi"]
            w, h = source["width"] * scale, source["height"] * scale
            obj(page, "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {0:.3f} {1:.3f}] "
                      "/Resources << /XObject << /P {2} 0 R >> >> /Contents {3} 0 R >>"
                .format(w, h, picture, content))
            draw = "q {0:.3f} 0 0 {1:.3f} 0 0 cm /P Do Q".format(w, h).encode()
            obj(content, "<< /Length {0} >>".format(len(draw)), draw)
            data = source["pdf"]
            obj(picture, "<< /Type /XObject /Subtype /Image /Width {0} /Height {1} "
                         "/ColorSpace /{2} /BitsPerComponent 8 /Filter /FlateDecode "
                         "/Length {3} >>".format(
                             source["width"], source["height"],
                             "DeviceGray" if source["gray"] else "DeviceRGB",
                             len(data)), data)
        obj(1, "<< /Type /Catalog /Pages 2 0 R{0} >>".format(
            " /ViewerPreferences << /Direction /R2L >> /PageLayout /TwoPageRight"
            if rtl else ""))
        obj(2, "<< /Type /Pages /Count {0} /Kids [{1}] >>".format(
            len(kids), " ".join(kids)))
        start, total = out.tell(), 3 + len(pages) * 3
        out.write("xref\n0 {0}\n0000000000 65535 f \n".format(total).encode())
        for number in range(1, total):
            out.write("{0:010d} 00000 n \n".format(offsets[number]).encode())
        out.write("trailer\n<< /Size {0} /Root 1 0 R >>\nstartxref\n{1}\n%%EOF\n"
                  .format(total, start).encode())


def _write_cbz(path, pages, rtl, title):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
        for index, source in enumerate(pages, start=1):
            archive.writestr("{0:04d}.png".format(index), source["cbz"])
        archive.writestr("ComicInfo.xml", (
            '<?xml version="1.0" encoding="utf-8"?>\n<ComicInfo><Title>{0}</Title>'
            "<PageCount>{1}</PageCount><Manga>{2}</Manga></ComicInfo>\n").format(
                escape(title), len(pages), "YesAndRightToLeft" if rtl else "No"))


@op("export_book", timeout=600.0)
def op_export_book(params):
    items = _req(params, "pages")
    if not isinstance(items, list) or not 0 < len(items) <= 500:
        raise OpError("pages must be a list of 1-500 files or document names")
    rtl = _as_bool(_arg(params, "right_to_left", True), "right_to_left")
    targets = []
    for key, ext in (("pdf", ".pdf"), ("cbz", ".cbz")):
        if params.get(key) is not None:
            target = _abspath(params[key], key)
            if not target.lower().endswith(ext):
                raise OpError("{0} must end in {1}".format(key, ext))
            _guard_overwrite(target, params)
            targets.append((key, target))
    if not targets:
        raise OpError("Give a `pdf` path, a `cbz` path, or both.")
    keys = [key for key, _ in targets]
    # Every page is read before writing.
    pages = [_encode(*_page(item), keys) for item in items]
    result = {"pages": len(pages), "right_to_left": rtl}
    for key, target in targets:
        _ensure_parent_dir(target)
        part = target + ".part"
        try:
            if key == "pdf":
                _write_pdf(part, pages, rtl)
            else:
                title = os.path.splitext(os.path.basename(target))[0]
                _write_cbz(part, pages, rtl, title)
            os.replace(part, target)
        finally:
            if os.path.exists(part):
                os.remove(part)
        result[key] = {"path": target, "bytes": os.path.getsize(target)}
    return result
