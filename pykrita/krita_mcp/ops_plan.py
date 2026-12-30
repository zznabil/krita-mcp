"""Plan operations: floor plans and dimensions drawn to a paper scale."""

import math
from xml.sax.saxutils import escape

from .ops_trade import _remember_scale
from .ops import OpError, _repaint, _wrap_svg, op, resolve_document, _add_to_vector

_SCALES = (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000)
_PT = 72.0 / 25.4  # points per paper millimetre


def _num(value, name, positive=False):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise OpError("{0} must be a number".format(name))
    if not math.isfinite(number) or abs(number) > 1e9 or (positive and number <= 0):
        raise OpError("{0} is out of range".format(name))
    return number


def _points(value, name, least):
    if not isinstance(value, list) or len(value) < least:
        raise OpError("{0} needs at least {1} [x, y] points".format(name, least))
    out = []
    for p in value:
        if not isinstance(p, list) or len(p) != 2:
            raise OpError("{0}: each point is [x, y]".format(name))
        out.append((_num(p[0], name), _num(p[1], name)))
    return out


def _line(a, b, width=0.25):
    return ('<path d="M{0:.3f} {1:.3f}L{2:.3f} {3:.3f}" fill="none" stroke="#000000" '
            'stroke-width="{4:.3f}"/>').format(a[0], a[1], b[0], b[1], width * _PT)


def _text(x, y, value, size=3.0, angle=0.0):
    return ('<text transform="translate({0:.3f} {1:.3f}) rotate({2:.2f})" font-family="Arial" '
            'font-size="{3:.3f}" text-anchor="middle" fill="#000000">{4}</text>').format(
                x, y, angle, size * _PT, escape(str(value)))


def _layer(doc, name, body):
    node = doc.createVectorLayer(name)
    doc.rootNode().addChildNode(node, None)
    if not node.addShapesFromSvg(_wrap_svg(doc, body)):
        node.remove()
        raise OpError("Krita parsed no shapes")
    doc.setModified(True)
    _repaint(doc)
    return node


@op("floor_plan", timeout=60.0, mutates=True)
def op_floor_plan(params):
    doc = resolve_document(params.get("document"))
    scale = _num(params.get("scale"), "scale", True)
    _remember_scale(doc, scale)
    thick = _num(params.get("thickness", 200), "thickness", True)
    margin = max(0.0, _num(params.get("margin", 15), "margin"))
    walls = params.get("walls")
    if not isinstance(walls, list) or not walls:
        raise OpError("walls must be a non-empty list of polylines in mm")
    walls = [_points(w, "walls", 2) for w in walls]

    xs = [p[0] for w in walls for p in w]
    ys = [p[1] for w in walls for p in w]
    x0, y0 = min(xs) - thick / 2, min(ys) - thick / 2
    real_w, real_h = max(xs) + thick / 2 - x0, max(ys) + thick / 2 - y0
    page_w = doc.width() / doc.xRes() * 25.4
    page_h = doc.height() / doc.yRes() * 25.4
    room_w, room_h = page_w - 2 * margin, page_h - 2 * margin
    if real_w / scale > room_w or real_h / scale > room_h:
        fits = next((s for s in _SCALES if real_w / s <= room_w and real_h / s <= room_h), None)
        raise OpError("Plan needs {0:.0f} x {1:.0f} mm of paper at 1:{2:g}, only {3:.0f} x {4:.0f} mm "
                      "is free. {5}".format(real_w / scale, real_h / scale, scale, room_w, room_h,
                      "Use 1:{0}.".format(fits) if fits else "No standard scale fits."))
    ox = (page_w - real_w / scale) / 2
    oy = (page_h - real_h / scale) / 2

    def pt(p):
        return ((ox + (p[0] - x0) / scale) * _PT, (oy + (p[1] - y0) / scale) * _PT)

    width = thick / scale * _PT
    body = []
    for wall in walls:
        closed = len(wall) > 3 and wall[0] == wall[-1]
        path = "M" + "L".join("{0:.3f} {1:.3f}".format(*pt(p)) for p in (wall[:-1] if closed else wall))
        body.append('<path d="{0}" fill="none" stroke="#000000" stroke-width="{1:.3f}" '
                    'stroke-linejoin="miter" stroke-linecap="{2}"/>'.format(
                        path + ("Z" if closed else ""), width, "butt" if closed else "square"))

    cut = {}  # (wall, segment) -> the spans already opened
    for item in params.get("openings") or []:
        if not isinstance(item, dict) or item.get("type") not in ("door", "window"):
            raise OpError("each opening needs type door or window")
        index = int(_num(item.get("wall", 0), "wall"))
        segment = int(_num(item.get("segment", 0), "segment"))
        if not 0 <= index < len(walls) or not 0 <= segment < len(walls[index]) - 1:
            raise OpError("opening wall/segment does not exist")
        a, b = walls[index][segment], walls[index][segment + 1]
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        at = _num(item.get("at"), "at")
        span = _num(item.get("width", 900), "width", True)
        if at < 0 or at + span > length + 1e-6:
            raise OpError("opening at {0:g} width {1:g} exceeds the {2:g} mm segment".format(at, span, length))
        spans = cut.setdefault((index, segment), [])
        if any(at < end and start < at + span for start, end in spans):
            raise OpError("opening at {0:g} width {1:g} overlaps another opening".format(at, span))
        spans.append((at, at + span))
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        side = -1 if item.get("flip") else 1
        nx, ny = -uy * side, ux * side

        def rel(along, across):
            return pt((a[0] + ux * along + nx * across, a[1] + uy * along + ny * across))

        half = thick / 2
        quad = [rel(at, -half * 1.04), rel(at + span, -half * 1.04),
                rel(at + span, half * 1.04), rel(at, half * 1.04)]
        body.append('<path d="M{0}Z" fill="#ffffff" stroke="none"/>'.format(
            "L".join("{0:.3f} {1:.3f}".format(*q) for q in quad)))
        body.append(_line(rel(at, -half), rel(at, half)))
        body.append(_line(rel(at + span, -half), rel(at + span, half)))
        if item["type"] == "window":
            for across in (-half, 0, half):
                body.append(_line(rel(at, across), rel(at + span, across)))
        else:
            hinge, leaf, jamb = rel(at, half), rel(at, half + span), rel(at + span, half)
            body.append(_line(hinge, leaf, 0.35))
            radius = span / scale * _PT
            body.append('<path d="M{0:.3f} {1:.3f}A{2:.3f} {2:.3f} 0 0 {3} {4:.3f} {5:.3f}" fill="none" '
                        'stroke="#000000" stroke-width="{6:.3f}"/>'.format(
                            jamb[0], jamb[1], radius, 1 if side > 0 else 0, leaf[0], leaf[1], 0.18 * _PT))

    areas = []
    for room in params.get("rooms") or []:
        if not isinstance(room, dict):
            raise OpError("each room is {name, points}")
        poly = _points(room.get("points"), "room points", 3)
        area = abs(sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(poly, poly[1:] + poly[:1]))) / 2e6
        cx, cy = pt((sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly)))
        name = str(room.get("name", "Room"))
        body.append(_text(cx, cy, name, 3.5))
        body.append(_text(cx, cy + 4.5 * _PT, "{0:.1f} m\u00b2".format(area), 2.8))
        areas.append({"name": name, "area_m2": round(area, 2)})

    node = _layer(doc, str(params.get("name") or "floor plan"), "".join(body))
    k = doc.xRes() / 25.4
    return {"layer": node.name(), "scale": scale, "rooms": areas,
            "origin_px": [round((ox - x0 / scale) * k, 2), round((oy - y0 / scale) * k, 2)],
            "px_per_real_mm": k / scale}


@op("add_dimension", timeout=30.0, mutates=True)
def op_add_dimension(params):
    doc = resolve_document(params.get("document"))
    scale = _num(params.get("scale"), "scale", True)
    a, b = _points([params.get("from"), params.get("to")], "from/to", 2)
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    if length < 1:
        raise OpError("from and to are the same point")
    offset = _num(params.get("offset", 8), "offset")  # paper mm
    k = doc.xRes() / 25.4
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    nx, ny = uy, -ux
    sign = 1 if offset >= 0 else -1

    def pt(p, along, across):
        return ((p[0] / k + ux * along + nx * across) * _PT, (p[1] / k + uy * along + ny * across) * _PT)

    body = [_line(pt(a, 0, sign), pt(a, 0, offset + 2 * sign)),
            _line(pt(b, 0, sign), pt(b, 0, offset + 2 * sign)),
            _line(pt(a, 0, offset), pt(b, 0, offset))]
    for p in (a, b):
        body.append(_line(pt(p, -1.2, offset - 1.2), pt(p, 1.2, offset + 1.2), 0.5))
    real = length / k * scale
    label = "{0:.0f}".format(real)
    angle = math.degrees(math.atan2(uy, ux))
    if angle > 90 or angle <= -90:
        angle += 180
    up = math.radians(angle - 90)
    mx, my = pt(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2), 0, offset)
    body.append(_text(mx + math.cos(up) * 1.2 * _PT, my + math.sin(up) * 1.2 * _PT, label, 2.8, angle))
    # One layer per name, so a plan's dimensions do not pile up as layers.
    node, _shapes = _add_to_vector(
        doc, str(params.get("name") or "dimension"), _wrap_svg(doc, "".join(body)))
    if node is None:
        raise OpError("Krita parsed no shapes")
    doc.setModified(True)
    _repaint(doc)
    return {"layer": node.name(), "real_mm": round(real, 1), "label": label}


@op("title_block", timeout=30.0, mutates=True)
def op_title_block(params):
    doc = resolve_document(params.get("document"))
    page_w = doc.width() / doc.xRes() * 25.4
    page_h = doc.height() / doc.yRes() * 25.4
    if page_w < 120 or page_h < 80:
        raise OpError("Page is {0:.0f} x {1:.0f} mm; a title block needs 120 x 80 mm.".format(page_w, page_h))
    rows = (("Title", "title"), ("Project", "project"), ("Drawn by", "drawn_by"),
            ("Date", "date"), ("Scale", "scale"), ("Sheet", "sheet"))
    border, width, height = 7.0, 90.0, 7.0
    left, top = page_w - border - width, page_h - border - height * len(rows)

    def mm(x, y):
        return (x * _PT, y * _PT)

    def box(x, y, w, h, stroke):
        return ('<rect x="{0:.3f}" y="{1:.3f}" width="{2:.3f}" height="{3:.3f}" fill="none" '
                'stroke="#000000" stroke-width="{4:.3f}"/>').format(
                    x * _PT, y * _PT, w * _PT, h * _PT, stroke * _PT)

    body = [box(border, border, page_w - 2 * border, page_h - 2 * border, 0.6),
            box(left, top, width, height * len(rows), 0.5),
            _line(mm(left + 22, top), mm(left + 22, page_h - border))]
    for i, (label, key) in enumerate(rows):
        y = top + i * height
        if i:
            body.append(_line(mm(left, y), mm(left + width, y)))
        value = str(params.get(key) or "")
        # 65 mm value cell; shrink long text so it stays inside.
        size = min(3.5, 65.0 / (0.6 * max(1, len(value))))
        if size < 1.5:
            raise OpError("{0} is too long for the title block".format(key))
        body.append(_text((left + 11) * _PT, (y + 4.8) * _PT, label, 2.5))
        if value:
            body.append(_text((left + 56) * _PT, (y + 4.9) * _PT, value, size))
    node = _layer(doc, "title block", "".join(body))
    k = doc.xRes() / 25.4
    return {"layer": node.name(), "block_px": [round(v * k) for v in (left, top, width, height * len(rows))]}


@op("scale_bar", timeout=30.0, mutates=True)
def op_scale_bar(params):
    doc = resolve_document(params.get("document"))
    scale = _num(params.get("scale"), "scale", True)
    x = _num(params.get("x"), "x")
    y = _num(params.get("y"), "y")
    real = _num(params.get("length", 5000), "length", True)
    k = doc.xRes() / 25.4
    paper = real / scale
    if not 20 <= paper <= doc.width() / k:
        raise OpError("A {0:g} mm bar is {1:.0f} mm on paper; use 20 mm up to the page width.".format(real, paper))
    north = params.get("north")
    end = x / k + paper + (20 if north is not None else 0)
    if x < 0 or y < 0 or end > doc.width() / k or y / k + 8 > doc.height() / k:
        raise OpError("The scale bar does not fit on the page at that position.")
    left, top = x / k * _PT, y / k * _PT
    part = paper / 4 * _PT
    body = []
    for i in range(4):
        body.append('<rect x="{0:.3f}" y="{1:.3f}" width="{2:.3f}" height="{3:.3f}" fill="{4}" '
                    'stroke="#000000" stroke-width="0.5"/>'.format(
                        left + i * part, top, part, 2 * _PT, "#000000" if i % 2 == 0 else "#ffffff"))
    for i in range(5):
        body.append(_text(left + i * part, top + 6 * _PT, "{0:g}".format(real / 1000 * i / 4), 2.5))
    body.append(_text(left + paper * _PT + 4 * _PT, top + 2 * _PT, "m", 2.5))
    if north is not None:
        angle = math.radians(_num(north, "north"))  # clockwise from page up
        cx, cy = left + (paper + 14) * _PT, top - 2 * _PT

        def turn(u, v):
            return (cx + (u * math.cos(angle) - v * math.sin(angle)) * _PT,
                    cy + (u * math.sin(angle) + v * math.cos(angle)) * _PT)

        body.append('<path d="M{0}Z" fill="#000000"/>'.format("L".join(
            "{0:.3f} {1:.3f}".format(*turn(*p)) for p in ((0, -6), (3, 5), (0, 2.5), (-3, 5)))))
        nx, ny = turn(0, -9)
        body.append(_text(nx, ny + 1.2 * _PT, "N", 3.5))
    node = _layer(doc, "scale bar", "".join(body))
    return {"layer": node.name(), "bar_px": round(paper * k, 1)}
