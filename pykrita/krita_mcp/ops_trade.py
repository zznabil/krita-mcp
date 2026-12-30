"""Trade operations: plan symbols, pipe and wire runs, quantity take-off.

For electricians, plumbers, interior designers, quantity surveyors and
contractors. Positions are canvas pixels; `scale` is the drawing scale (50 for
1:50), read with the document's resolution to turn pixels into real lengths.
"""

import csv as csvlib
import math
import os

from .compat import QByteArray
from .ops import OpError, _guard_overwrite, op, resolve_document
from .ops import _hide_layers
from .ops_edu import _Svg, _number, draw_table

# --------------------------------------------------------------------------
# Symbol shapes, in millimetres around (0, 0).
# --------------------------------------------------------------------------


def _line(*points):
    return ("path", list(points), False, "none")


def _poly(*points, fill="#ffffff"):
    return ("path", list(points), True, fill)


def _rect(x, y, w, h, fill="#ffffff"):
    return _poly((x, y), (x + w, y), (x + w, y + h), (x, y + h), fill=fill)


def _oval(cx, cy, rx, ry=None, fill="#ffffff"):
    ry = rx if ry is None else ry
    return _poly(
        *[
            (cx + rx * math.cos(a * math.pi / 16), cy + ry * math.sin(a * math.pi / 16))
            for a in range(32)
        ],
        fill=fill,
    )


def _label(value, size, y=0.0):
    return ("text", value, size, y)


def _bed(width, length, pillows):
    w, h = width / 2.0, length / 2.0
    shapes = [_rect(-w, -h, width, length), _line((-w, -h + 600), (w, -h + 600))]
    each = width / pillows
    for i in range(pillows):
        shapes.append(_rect(-w + each * i + 100, -h + 120, each - 200, 380))
    return shapes


def _seat(width, depth, seats):
    w, h = width / 2.0, depth / 2.0
    shapes = [
        _rect(-w, -h, width, depth),
        _line((-w + 180, -h + 220), (w - 180, -h + 220)),
        _line((-w + 180, h), (-w + 180, -h)),
        _line((w - 180, h), (w - 180, -h)),
    ]
    inner = (width - 360) / seats
    for i in range(1, seats):
        x = -w + 180 + inner * i
        shapes.append(_line((x, -h + 220), (x, h)))
    return shapes


# name: (group, description, drawn at real size?, shapes)
SYMBOLS = {
    "socket": (
        "electrical",
        "Socket outlet",
        False,
        [
            _oval(0, 0, 3),
            _line((-1, -1.5), (-1, 1.5)),
            _line((1, -1.5), (1, 1.5)),
            _line((0, 3), (0, 5)),
        ],
    ),
    "switch": (
        "electrical",
        "Switch",
        False,
        [
            _oval(-1.5, 1.5, 1.3),
            _line((-0.6, 0.6), (3, -3)),
            _line((3, -3), (4.5, -1.5)),
        ],
    ),
    "light": (
        "electrical",
        "Ceiling light",
        False,
        [
            _oval(0, 0, 3),
            _line((-2.1, -2.1), (2.1, 2.1)),
            _line((-2.1, 2.1), (2.1, -2.1)),
        ],
    ),
    "downlight": (
        "electrical",
        "Downlight",
        False,
        [_oval(0, 0, 2), _oval(0, 0, 0.6, fill="#000000")],
    ),
    "fan": (
        "electrical",
        "Ceiling fan",
        False,
        [
            _line((0, 0), (5 * math.cos(a), 5 * math.sin(a)))
            for a in (-math.pi / 2, math.pi / 6, 5 * math.pi / 6)
        ]
        + [_oval(0, 0, 1.2)],
    ),
    "db": (
        "electrical",
        "Distribution board",
        False,
        [_rect(-5, -2, 10, 4), _poly((-5, 2), (5, -2), (5, 2), fill="#000000")],
    ),
    "data": (
        "electrical",
        "Data outlet",
        False,
        [_poly((-3.5, 2.5), (3.5, 2.5), (0, -3.5)), _label("D", 2.4, 1.6)],
    ),
    "tv": (
        "electrical",
        "TV outlet",
        False,
        [_poly((-4, 3), (4, 3), (0, -4)), _label("TV", 2.4, 2.1)],
    ),
    "aircon": (
        "electrical",
        "Air conditioner point",
        False,
        [_rect(-5, -2.2, 10, 4.4), _label("AC", 2.8, 1.0)],
    ),
    "smoke_detector": (
        "electrical",
        "Smoke detector",
        False,
        [_oval(0, 0, 3), _label("SD", 2.5, 0.9)],
    ),
    "wc": (
        "plumbing",
        "Water closet",
        True,
        [_rect(-240, -350, 480, 200), _oval(0, 110, 180, 250)],
    ),
    "basin": (
        "plumbing",
        "Wash basin",
        True,
        [_rect(-250, -210, 500, 420), _oval(0, 20, 190, 140), _oval(0, -160, 30)],
    ),
    "sink": (
        "plumbing",
        "Kitchen sink",
        True,
        [
            _rect(-450, -250, 900, 500),
            _rect(-390, -180, 360, 370),
            _rect(30, -180, 360, 370),
            _oval(0, -215, 25),
        ],
    ),
    "shower": (
        "plumbing",
        "Shower",
        True,
        [
            _rect(-450, -450, 900, 900),
            _line((-450, -450), (450, 450)),
            _line((-450, 450), (450, -450)),
            _oval(0, 0, 60),
        ],
    ),
    "bathtub": (
        "plumbing",
        "Bathtub",
        True,
        [_rect(-850, -375, 1700, 750), _oval(0, 0, 760, 300), _oval(-600, 0, 40)],
    ),
    "floor_trap": (
        "plumbing",
        "Floor trap",
        False,
        [
            _rect(-2.5, -2.5, 5, 5),
            _oval(0, 0, 1.8),
            _line((-1.8, 0), (1.8, 0)),
            _line((0, -1.8), (0, 1.8)),
        ],
    ),
    "valve": (
        "plumbing",
        "Valve",
        False,
        [_poly((-3.5, -2), (3.5, 2), (3.5, -2), (-3.5, 2))],
    ),
    "water_meter": (
        "plumbing",
        "Water meter",
        False,
        [_oval(0, 0, 3), _label("M", 3, 1.1)],
    ),
    "tap": (
        "plumbing",
        "Tap",
        False,
        [_oval(0, 0, 1.5), _line((0, -1.5), (0, -4)), _line((-2, -4), (2, -4))],
    ),
    "water_heater": (
        "plumbing",
        "Water heater",
        False,
        [_oval(0, 0, 4), _label("WH", 3, 1.1)],
    ),
    "sofa": ("furniture", "Sofa, 3 seats", True, _seat(2100, 900, 3)),
    "armchair": ("furniture", "Armchair", True, _seat(900, 900, 1)),
    "bed_single": ("furniture", "Single bed", True, _bed(900, 1900, 1)),
    "bed_queen": ("furniture", "Queen bed", True, _bed(1525, 2030, 2)),
    "bed_king": ("furniture", "King bed", True, _bed(1830, 2030, 2)),
    "table_round": ("furniture", "Round table", True, [_oval(0, 0, 500)]),
    "table_rect": ("furniture", "Dining table", True, [_rect(-800, -450, 1600, 900)]),
    "chair": (
        "furniture",
        "Chair",
        True,
        [_rect(-225, -225, 450, 450), _rect(-225, -225, 450, 80)],
    ),
    "desk": ("furniture", "Desk", True, [_rect(-700, -350, 1400, 700)]),
    "wardrobe": (
        "furniture",
        "Wardrobe",
        True,
        [
            _rect(-900, -300, 1800, 600),
            _line((-900, -300), (0, 300)),
            _line((0, -300), (900, 300)),
            _line((0, -300), (0, 300)),
        ],
    ),
    "fridge": (
        "furniture",
        "Refrigerator",
        True,
        [
            _rect(-350, -350, 700, 700),
            _line((-350, 250), (350, 250)),
            _label("REF", 200, 50),
        ],
    ),
    "stove": (
        "furniture",
        "Cooker",
        True,
        [_rect(-300, -300, 600, 600)]
        + [_oval(x, y, 100) for x in (-140, 140) for y in (-140, 140)],
    ),
    "washer": (
        "furniture",
        "Washing machine",
        True,
        [_rect(-300, -300, 600, 600), _oval(0, 30, 200), _label("WM", 150, 80)],
    ),
}

# service: (code, description, colour, dash)
SERVICES = {
    "cold_water": ("CW", "Cold water pipe", "#0072b2", ""),
    "hot_water": ("HW", "Hot water pipe", "#d55e00", ""),
    "waste": ("W", "Waste pipe", "#6b4423", "8 4"),
    "vent": ("V", "Vent pipe", "#555555", "2 3"),
    "gas": ("G", "Gas pipe", "#b07800", "10 3 2 3"),
    "power": ("P", "Power wiring", "#c00000", "8 4"),
    "lighting": ("L", "Lighting wiring", "#007a5a", "2 3"),
    "data": ("D", "Data cabling", "#7b2cbf", "10 3 2 3"),
    "duct": ("DUCT", "Duct", "#777777", ""),
}


def _scale(doc, params, required):
    """The drawing scale: given, or measured from a known length on the page."""
    calibrate = params.get("calibrate")
    if calibrate:
        points = calibrate.get("points") if isinstance(calibrate, dict) else None
        if not isinstance(points, list) or len(points) != 2:
            raise OpError("calibrate is {points: [[x, y], [x, y]], length_mm}")
        a, b = _points(points, "calibrate.points", 2)
        known = _number(calibrate.get("length_mm"), "calibrate.length_mm")
        paper = math.dist(a, b) / doc.xRes() * 25.4
        if paper <= 0 or known <= 0:
            raise OpError("calibrate needs two different points and a length")
        return known / paper
    if params.get("scale") is None:
        if required:
            raise OpError("Give scale (50 for 1:50) or calibrate")
        return None
    scale = _number(params["scale"], "scale")
    if not 0 < scale <= 100000:
        raise OpError("scale is above 0 and at most 100000")
    return scale


_SCALE = "krita_mcp/scale"


def _remember_scale(doc, scale):
    """Note the scale things were drawn at, so takeoff can catch a mismatch."""
    doc.setAnnotation(_SCALE, "drawing scale", QByteArray(repr(scale).encode()))


def _points(value, name, least):
    if not isinstance(value, list) or len(value) < least:
        raise OpError("{0} needs at least {1} [x, y] points".format(name, least))
    out = []
    for point in value:
        if not isinstance(point, list) or len(point) != 2:
            raise OpError("{0}: each point is [x, y]".format(name))
        out.append((_number(point[0], name), _number(point[1], name)))
    return out


def _walk(node):
    for child in node.childNodes():
        if child.visible():
            yield child
            yield from _walk(child)


def _drawn(doc):
    """(kind, type, paper millimetres) of symbols and runs on visible layers."""
    for node in _walk(doc.rootNode()):
        if node.type() != "vectorlayer":
            continue
        for shape in node.shapes():
            parts = shape.name().split(":")
            if len(parts) == 3 and parts[0] == "sym" and parts[1] in SYMBOLS:
                yield "sym", parts[1], 0.0, ""
            elif len(parts) in (4, 5) and parts[0] == "run" and parts[1] in SERVICES:
                try:  # run:service:length[:size]:number
                    size = parts[3] if len(parts) == 5 else ""
                    yield "run", parts[1], float(parts[2]), size
                except ValueError:
                    continue


def _next_index(doc):
    """A number no symbol or run in the document has yet."""
    highest = 0
    for node in doc.rootNode().findChildNodes("", True):
        if node.type() == "vectorlayer":
            for shape in node.shapes():
                parts = shape.name().split(":")
                if parts[0] in ("sym", "run") and parts[-1].isdigit():
                    highest = max(highest, int(parts[-1]))
    return highest + 1


def _draw_symbol(svg, kind, x, y, factor, angle, line):
    """`factor` turns the symbol's millimetres into pixels."""
    cos, sin = math.cos(angle), math.sin(angle)

    def place(p):
        return (
            x + (p[0] * cos - p[1] * sin) * factor,
            y + (p[0] * sin + p[1] * cos) * factor,
        )

    for shape in SYMBOLS[kind][3]:
        if shape[0] == "path":
            _tag, points, close, fill = shape
            svg.path(
                [place(p) for p in points], "#000000", line, fill=fill, close=close
            )
        else:
            _tag, value, size, offset = shape
            tx, ty = place((0, offset))
            svg.text(tx, ty, value, size * factor)


def _grouped(doc, svg, layer, groups):
    """Add one named group per entry of `groups` (name, svg elements)."""
    from .ops import _add_to_vector, _repaint, _wrap_svg

    body = svg.body
    for name, elements in groups:
        svg.body = ["<g>"] + elements + ["</g>"]
        node, added = _add_to_vector(doc, layer, _wrap_svg(doc, "".join(svg.body)))
        if node is None:
            raise OpError("Krita could not draw {0}".format(name))
        added[0].setName(name)
    svg.body = body
    doc.setModified(True)
    _repaint(doc)
    return layer


@op("place_symbols", timeout=120.0, mutates=True)
def place_symbols(params):
    doc = resolve_document(params.get("document"))
    items = params.get("symbols")
    if (
        not isinstance(items, list)
        or not 0 < len(items) <= 300
        or not all(isinstance(i, dict) for i in items)
    ):
        raise OpError("symbols: 1 to 300 of {type, x, y, rotation, label}")
    for item in items:
        if item.get("type") not in SYMBOLS:
            raise OpError(
                "Unknown symbol {0!r}; use one of {1}".format(
                    item.get("type"), ", ".join(sorted(SYMBOLS))
                )
            )
    real = any(SYMBOLS[i["type"]][2] for i in items)
    scale = _scale(doc, params, real)
    pixels = doc.xRes() / 25.4  # per paper millimetre
    size = _number(params.get("symbol_size", 1), "symbol_size")
    if not 0.1 <= size <= 20:
        raise OpError("symbol_size is 0.1 to 20")
    svg = _Svg(doc)
    line = max(1.0, 0.25 * pixels)
    index = _next_index(doc)
    groups, counts = [], {}
    for item in items:
        kind = item["type"]
        x, y = _number(item.get("x"), "x"), _number(item.get("y"), "y")
        if not (0 <= x <= doc.width() and 0 <= y <= doc.height()):
            raise OpError("Symbol at {0:g}, {1:g} is off the canvas".format(x, y))
        angle = math.radians(_number(item.get("rotation", 0), "rotation"))
        factor = pixels / scale if SYMBOLS[kind][2] else pixels * size
        svg.body = []
        _draw_symbol(svg, kind, x, y, factor, angle, line)
        if item.get("label"):
            svg.text(
                x + 4 * pixels * size,
                y - 3 * pixels * size,
                str(item["label"]),
                2.5 * pixels * size,
                "start",
            )
        groups.append(("sym:{0}:{1}".format(kind, index), svg.body))
        index += 1
        counts[kind] = counts.get(kind, 0) + 1

    result = {
        "layer": _grouped(doc, svg, str(params.get("layer") or "symbols"), groups),
        "counts": counts,
    }
    legend = params.get("legend_at")
    if legend is not None:
        x, y = _points([legend], "legend_at", 1)[0]
        svg.body = []
        step = 9 * pixels
        width = 62 * pixels
        height = step * (len(counts) + 1)
        svg.rect(x, y, width, height, "#ffffff", "#000000", line)
        svg.text(
            x + 3 * pixels, y + step * 0.65, "Legend", 3.5 * pixels, "start", bold=True
        )
        for row, (kind, count) in enumerate(sorted(counts.items()), 1):
            shapes = SYMBOLS[kind][3]
            reach = max(
                max(abs(v) for p in s[1] for v in p) for s in shapes if s[0] == "path"
            )
            middle = y + step * (row + 0.5)
            _draw_symbol(
                svg, kind, x + 7 * pixels, middle, 3.5 * pixels / reach, 0.0, line
            )
            svg.text(
                x + 14 * pixels,
                middle + 1.1 * pixels,
                SYMBOLS[kind][1],
                3 * pixels,
                "start",
            )
            svg.text(
                x + width - 3 * pixels, middle + 1.1 * pixels, count, 3 * pixels, "end"
            )
        result["legend_layer"] = svg.layer("legend")[0]
    return result


@op("draw_run", timeout=60.0, mutates=True)
def draw_run(params):
    doc = resolve_document(params.get("document"))
    service = params.get("service")
    if service not in SERVICES:
        raise OpError("service is one of " + ", ".join(sorted(SERVICES)))
    points = _points(params.get("points"), "points", 2)
    scale = _scale(doc, params, False)
    if scale:
        _remember_scale(doc, scale)
    code, _name, colour, dash = SERVICES[service]
    if params.get("greyscale"):
        colour = "#000000"
    pixels = doc.xRes() / 25.4
    width = pixels * (1.6 if service == "duct" else 0.5)
    segments = list(zip(points, points[1:]))
    length = sum(math.dist(a, b) for a, b in segments)
    if length <= 0:
        raise OpError("The run has no length")
    svg = _Svg(doc)
    svg.path(points, colour, width, dash)
    a, b = max(segments, key=lambda s: math.dist(*s))
    angle = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
    if angle > 90 or angle <= -90:
        angle += 180 if angle <= -90 else -180
    normal = math.radians(angle - 90)
    size = 2.5 * pixels
    text = "{0} {1}".format(code, params.get("size") or "").strip()
    svg.text(
        (a[0] + b[0]) / 2 + math.cos(normal) * size * 0.45,
        (a[1] + b[1]) / 2 + math.sin(normal) * size * 0.45,
        text,
        size,
        fill=colour,
        rotate=angle,
    )
    paper = length / pixels
    size = str(params.get("size") or "").strip().replace(":", " ")
    name = "run:{0}:{1:.3f}:{2}{3}".format(
        service, paper, size + ":" if size else "", _next_index(doc))
    layer = _grouped(doc, svg, str(params.get("layer") or service), [(name, svg.body)])
    result = {"layer": layer, "service": service}
    if scale:
        result["length_m"] = round(paper * scale / 1000.0, 3)
    return result


def _area(points):
    return (
        abs(
            sum(
                a[0] * b[1] - b[0] * a[1]
                for a, b in zip(points, points[1:] + points[:1])
            )
        )
        / 2
    )


def _csv_cell(cell):
    """Plain numbers for spreadsheets; text that looks like a formula is quoted."""
    plain = cell.replace(",", "")
    try:
        float(plain)
        return plain
    except ValueError:
        return "'" + cell if cell[:1] and cell[0] in "=+-@" else cell


@op("takeoff", timeout=120.0, mutates=True)
def takeoff(params):
    doc = resolve_document(params.get("document"))
    scale = _scale(doc, params, True)
    drawn_at = bytes(doc.annotation(_SCALE)).decode()
    real = scale / doc.xRes() * 25.4 / 1000.0  # metres per pixel
    paper = scale / 1000.0  # metres per paper millimetre
    totals, order = {}, []

    def add(item, quantity, unit):
        key = (item, unit)
        if key not in totals:
            totals[key] = 0
            order.append(key)
        totals[key] += quantity

    sized = {}  # drawn item with a pipe or cable size -> its service
    if params.get("include_drawn", True):
        for kind, name, length, size in _drawn(doc):
            if kind == "sym":
                add(SYMBOLS[name][1], 1, "nr")
            else:  # each cable or pipe size is its own line
                item = " ".join(filter(None, (SERVICES[name][1], size)))
                if size:
                    sized[item] = SERVICES[name][1]
                add(item, length * paper, "m")
    for measure in params.get("measures") or []:
        if not isinstance(measure, dict) or not measure.get("name"):
            raise OpError("measures: {name, kind, points}")
        kind = measure.get("kind", "length")
        name = str(measure["name"])
        if kind == "length":
            points = _points(measure.get("points"), name, 2)
            add(
                name,
                sum(math.dist(a, b) for a, b in zip(points, points[1:])) * real,
                "m",
            )
        elif kind == "area":
            points = _points(measure.get("points"), name, 3)
            add(name, _area(points) * real * real, "m\u00b2")
        elif kind == "count":
            add(name, len(_points(measure.get("points"), name, 1)), "nr")
        else:
            raise OpError("kind is length, area or count")
    if not order:
        raise OpError("Nothing to measure: draw symbols or runs, or give measures")

    rates = params.get("rates") or {}
    if not isinstance(rates, dict):
        raise OpError("rates is {item name: price per unit}")
    # A rate for the service covers every size not priced by itself.
    for item, base in sized.items():
        if item not in rates and base in rates:
            rates = dict(rates, **{item: rates[base]})
    unknown = set(rates) - {item for item, _unit in order} - set(sized.values())
    if unknown:
        raise OpError(
            "No item called {0}; items are {1}".format(
                ", ".join(sorted(unknown)), ", ".join(i for i, _u in order)
            )
        )
    priced = bool(rates)
    header = ["Item", "Quantity", "Unit"] + (["Rate", "Amount"] if priced else [])
    rows, items, total = [header], [], 0.0
    for item, unit in order:
        quantity = totals[(item, unit)]
        quantity = int(quantity) if unit == "nr" else round(quantity, 2)
        entry = {"item": item, "quantity": quantity, "unit": unit}
        row = [
            item,
            str(quantity) if unit == "nr" else "{0:,.2f}".format(quantity),
            unit,
        ]
        if priced:
            if item in rates:
                rate = _number(rates[item], "rate")
                entry.update(rate=rate, amount=round(rate * quantity, 2))
                total += entry["amount"]
                row += ["{0:,.2f}".format(rate), "{0:,.2f}".format(entry["amount"])]
            else:
                row += ["", ""]
        rows.append(row)
        items.append(entry)
    if priced:
        rows.append(["Total", "", "", "", "{0:,.2f}".format(total)])

    result = {"scale": round(scale, 3), "items": items}
    if priced:
        result["total"] = round(total, 2)
    target = params.get("csv")
    if target:
        target = os.path.abspath(str(target))
        if not target.lower().endswith(".csv"):
            raise OpError("csv must end in .csv")
        _guard_overwrite(target, params)
    rect = params.get("table_rect")
    svg = None
    if rect is not None:
        if not isinstance(rect, list) or len(rect) != 4:
            raise OpError("table_rect is [x, y, width, height]")
        box = [_number(v, "table_rect") for v in rect]
        svg = _Svg(doc)
        draw_table(svg, rows, box, True, None, priced)

    if target:
        try:
            with open(target, "w", encoding="utf-8-sig", newline="") as handle:
                # A leading = + - @ would run as a formula in a spreadsheet.
                csvlib.writer(handle).writerows(
                    [[_csv_cell(c) for c in row] for row in rows])
        except OSError as exc:
            raise OpError("Cannot write {0}: {1}".format(target, exc))
        result["csv"] = target
    if drawn_at and abs(float(drawn_at) - scale) > scale / 100:
        result["warning"] = ("The drawing was made at 1:{0:g} but is measured "
                             "at 1:{1:g}".format(float(drawn_at), scale))
    if svg is not None:
        hidden = _hide_layers(doc, "quantities")
        if hidden:
            result["hidden"] = hidden
        result["layer"] = svg.layer("quantities")[0]
    return result
