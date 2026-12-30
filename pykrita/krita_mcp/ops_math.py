"""Maths figures and QR codes, each as one editable vector layer."""

import math

from .imaging import parse_color
from .ops import OpError, op, resolve_document
from .ops_edu import _box, _fit, _number, _Svg, _ticks, _label, compile_expression

_BLUE = "#0072b2"


def _pair(value, name):
    if not isinstance(value, list) or len(value) != 2:
        raise OpError("{0} is [x, y]".format(name))
    return _number(value[0], name), _number(value[1], name)


def _pairs(value, name, least):
    if not isinstance(value, list) or not least <= len(value) <= 500:
        raise OpError("{0} needs {1} to 500 [x, y] points".format(name, least))
    return [_pair(p, name) for p in value]


def _range(value, name):
    low, high = _pair(value, name)
    if high <= low:
        raise OpError("{0} is [low, high]".format(name))
    return low, high


def _figure_points(item):
    """The corner points an item was given, in figure units."""
    points = list(item.get("points") or [])
    points += [item[k] for k in ("at", "from", "to", "centre", "center")
               if isinstance(item.get(k), list)]
    return points


def _fit_ranges(items):
    """Ranges around a geometry figure; [-10, 10] when graphs need the range."""
    default = ([-10, 10], [-10, 10])
    xs, ys = [], []
    try:
        for item in items:
            if item.get("type") in ("line", "area", "curve", "function"):
                return default
            points = _figure_points(item)
            centre = item.get("centre", item.get("center"))
            if centre is not None and item.get("radius") is not None:
                (x, y), r = centre, float(item["radius"])
                points += [[x - r, y - r], [x + r, y + r]]
            for point in points:
                xs.append(float(point[0]))
                ys.append(float(point[1]))
    except (TypeError, ValueError, IndexError, KeyError):
        return default  # the item checks report what is wrong
    if not xs:
        return default
    pad = 0.18 * (max(max(xs) - min(xs), max(ys) - min(ys)) or 5.0)
    return ([min(xs) - pad, max(xs) + pad], [min(ys) - pad, max(ys) + pad])


@op("math_figure", timeout=60.0, mutates=True)
def math_figure(params):
    doc = resolve_document(params.get("document"))
    items = params.get("items")
    if (
        not isinstance(items, list)
        or not 0 < len(items) <= 200
        or not all(isinstance(i, dict) for i in items)
    ):
        raise OpError("items: 1 to 200 objects with a type")
    # With axes the usual -10..10 is expected; a bare figure fills its box.
    fitted = (([-10, 10], [-10, 10]) if params.get("axes", True)
              else _fit_ranges(items))
    x_low, x_high = _range(params.get("x_range", fitted[0]), "x_range")
    y_low, y_high = _range(params.get("y_range", fitted[1]), "y_range")
    x0, y0, w, h = _box(doc, params)
    size = max(8.0, min(w, h) / 40.0)
    margin = size * 2.2
    # One unit is as long across as down, so circles and angles stay true.
    unit = min((w - 2 * margin) / (x_high - x_low), (h - 2 * margin) / (y_high - y_low))
    if unit <= 0:
        raise OpError("The figure area is too small")
    left = x0 + (w - unit * (x_high - x_low)) / 2
    top = y0 + (h - unit * (y_high - y_low)) / 2
    right, bottom = left + unit * (x_high - x_low), top + unit * (y_high - y_low)

    def at(p):
        return left + (p[0] - x_low) * unit, bottom - (p[1] - y_low) * unit

    def inside(p):
        return (
            x_low - 1e-9 <= p[0] <= x_high + 1e-9
            and y_low - 1e-9 <= p[1] <= y_high + 1e-9
        )

    svg = _Svg(doc)
    thin = max(0.7, size / 16)
    line = max(1.2, size / 8)
    grid = bool(params.get("grid", True))
    axes = bool(params.get("axes", True))
    step_x = _ticks(x_low, x_high, 10)
    step_y = _ticks(y_low, y_high, 10)
    if grid:
        for t in step_x:
            if x_low <= t <= x_high:
                svg.path([at((t, y_low)), at((t, y_high))], "#dddddd", thin)
        for t in step_y:
            if y_low <= t <= y_high:
                svg.path([at((x_low, t)), at((x_high, t))], "#dddddd", thin)
    ticks = []  # drawn after the items, so shading cannot hide them
    if axes:
        if y_low <= 0 <= y_high:
            svg.path([at((x_low, 0)), at((x_high, 0))], width=line)
            for t in step_x:
                if t and x_low <= t <= x_high:
                    x, y = at((t, 0))
                    svg.path([(x, y - size / 4), (x, y + size / 4)], width=thin)
                    ticks.append((x, y + size * 1.15, _label(t), size * 0.8))
            svg.text(right + size * 0.8, at((0, 0))[1] + size * 0.3, "x", size)
        if x_low <= 0 <= x_high:
            svg.path([at((0, y_low)), at((0, y_high))], width=line)
            for t in step_y:
                if t and y_low <= t <= y_high:
                    x, y = at((0, t))
                    svg.path([(x - size / 4, y), (x + size / 4, y)], width=thin)
                    ticks.append(
                        (x - size * 0.5, y + size * 0.3, _label(t), size * 0.8, "end")
                    )
            svg.text(at((0, 0))[0], top - size * 0.6, "y", size)

    measures = []

    def name(entry, p, dx=0.5, dy=-0.5, fill="#000000"):
        if entry.get("label"):
            x, y = at(p)
            svg.text(
                x + size * dx,
                y + size * dy,
                entry["label"],
                size,
                "start" if dx >= 0 else "end",
                fill=fill,
            )

    try:
        spots = {(float(q[0]), float(q[1])) for i in items for q in _figure_points(i)}
    except (TypeError, ValueError, IndexError, KeyError):
        spots = set()  # the item checks below report what is wrong
    heart = (
        at((sum(q[0] for q in spots) / len(spots),
            sum(q[1] for q in spots) / len(spots)))
        if len(spots) > 2 else None
    )

    def outward(entry, p, run=None, fill="#000000"):
        """Label pixel point `p` on the side facing out of the figure."""
        if not entry.get("label"):
            return
        ux, uy = (p[0] - heart[0], p[1] - heart[1]) if heart else (1.0, -1.0)
        if run:  # square to the segment
            nx, ny = run[1], -run[0]
            if nx * ux + ny * uy < 0 or (nx * ux + ny * uy == 0 and ny > 0):
                nx, ny = -nx, -ny
            ux, uy = nx, ny
        length = math.hypot(ux, uy) or 1.0
        ux, uy = ux / length, uy / length
        svg.text(
            p[0] + size * 0.6 * ux,
            p[1] + size * (0.6 * uy + 0.35),
            entry["label"],
            size,
            "start" if ux > 0.35 else "end" if ux < -0.35 else "middle",
            fill=fill,
        )

    def require(points):
        for p in points:
            if not inside(p):
                raise OpError(
                    "Point ({0:g}, {1:g}) is outside x_range or y_range".format(*p)
                )

    for item in items:
        kind = item.get("type")
        colour = str(item.get("colour") or _BLUE)
        dash = "6 4" if item.get("dashed") else ""
        if kind == "point":
            p = _pair(item.get("at"), "at")
            require([p])
            svg.dot(*at(p), max(2.5, size * 0.28), colour)
            outward(item, at(p))
        elif kind in ("segment", "vector", "line"):
            a, b = _pair(item.get("from"), "from"), _pair(item.get("to"), "to")
            require([a, b])
            if a == b:
                raise OpError("from and to must differ")
            start, end = a, b
            if kind == "line":  # extend to the edges of the range
                d = (b[0] - a[0], b[1] - a[1])
                spans = []
                for low, high, origin, delta in (
                    (x_low, x_high, a[0], d[0]),
                    (y_low, y_high, a[1], d[1]),
                ):
                    if delta:
                        spans.append(
                            sorted(((low - origin) / delta, (high - origin) / delta))
                        )
                near = max(s[0] for s in spans)
                far = min(s[1] for s in spans)
                start = (a[0] + d[0] * near, a[1] + d[1] * near)
                end = (a[0] + d[0] * far, a[1] + d[1] * far)
            svg.path([at(start), at(end)], colour, line * 1.3, dash)
            if kind == "vector":
                (ax, ay), (bx, by) = at(a), at(b)
                turn = math.atan2(by - ay, bx - ax)
                head = size * 0.8
                svg.path(
                    [(bx, by)]
                    + [
                        (bx - head * math.cos(turn + s), by - head * math.sin(turn + s))
                        for s in (0.4, -0.4)
                    ],
                    colour,
                    thin,
                    fill=colour,
                    close=True,
                )
            (ax, ay), (bx, by) = at(a), at(b)
            outward(item, ((ax + bx) / 2, (ay + by) / 2), (bx - ax, by - ay), colour)
            if kind != "line":
                measures.append(
                    {
                        "type": kind,
                        "label": item.get("label"),
                        "length": math.dist(a, b),
                    }
                )
        elif kind == "polygon":
            points = _pairs(item.get("points"), "points", 3)
            require(points)
            pairs = list(zip(points, points[1:] + points[:1]))
            svg.path(
                [at(p) for p in points],
                colour,
                line * 1.3,
                dash,
                str(item.get("fill") or "none"),
                True,
            )
            name(
                item,
                (
                    sum(p[0] for p in points) / len(points),
                    sum(p[1] for p in points) / len(points),
                ),
                0,
                0.3,
            )
            measures.append(
                {
                    "type": kind,
                    "label": item.get("label"),
                    "area": abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in pairs)) / 2,
                    "perimeter": sum(math.dist(a, b) for a, b in pairs),
                }
            )
        elif kind == "circle":
            c = _pair(item.get("centre", item.get("center")), "centre")
            radius = _number(item.get("radius"), "radius")
            require([(c[0] - radius, c[1] - radius), (c[0] + radius, c[1] + radius)])
            if radius <= 0:
                raise OpError("radius must be above zero")
            svg.path(
                [
                    at(
                        (
                            c[0] + radius * math.cos(a * math.pi / 90),
                            c[1] + radius * math.sin(a * math.pi / 90),
                        )
                    )
                    for a in range(180)
                ],
                colour,
                line * 1.3,
                dash,
                str(item.get("fill") or "none"),
                True,
            )
            name(item, c)
            measures.append(
                {
                    "type": kind,
                    "label": item.get("label"),
                    "area": math.pi * radius**2,
                    "circumference": 2 * math.pi * radius,
                }
            )
        elif kind == "angle":
            v = _pair(item.get("at"), "at")
            a, b = _pair(item.get("from"), "from"), _pair(item.get("to"), "to")
            require([v])
            if v in (a, b):
                raise OpError("An angle needs from and to away from its corner")
            first = math.atan2(a[1] - v[1], a[0] - v[0])
            sweep = (math.atan2(b[1] - v[1], b[0] - v[0]) - first + math.pi) % (
                2 * math.pi
            ) - math.pi
            degrees = abs(math.degrees(sweep))
            vx, vy = at(v)
            reach = size * 1.6

            def ray(angle, r):
                return vx + r * math.cos(angle), vy - r * math.sin(angle)

            if abs(degrees - 90) < 1e-6:
                corner = reach * 0.7
                svg.path(
                    [
                        ray(first, corner),
                        ray(first + sweep / 2, corner * math.sqrt(2)),
                        ray(first + sweep, corner),
                    ],
                    colour,
                    line,
                )
            else:
                svg.path(
                    [ray(first + sweep * i / 30, reach) for i in range(31)],
                    colour,
                    line,
                )
            x, y = ray(first + sweep / 2, reach + size * 1.3)
            svg.text(
                x,
                y + size * 0.3,
                item.get("label") or "{0:.4g}\u00b0".format(degrees),
                size * 0.9,
                fill=colour,
            )
            measures.append(
                {"type": kind, "label": item.get("label"), "degrees": degrees}
            )
        elif kind == "area":
            function = compile_expression(str(item.get("expression") or ""))
            a, b = _number(item.get("from"), "from"), _number(item.get("to"), "to")
            if not x_low <= a < b <= x_high:
                raise OpError("area: from < to, both inside x_range")
            count = 400
            try:
                ys = [function(a + (b - a) * i / count) for i in range(count + 1)]
                if not all(math.isfinite(y) for y in ys):
                    raise ValueError
            except (ValueError, ZeroDivisionError, OverflowError, TypeError):
                raise OpError("The function has no value somewhere in that interval")
            curve = [
                at((a + (b - a) * i / count, min(max(y, y_low), y_high)))
                for i, y in enumerate(ys)
            ]
            base = min(max(0.0, y_low), y_high)
            svg.path(
                [at((a, base))] + curve + [at((b, base))],
                "none",
                line,
                fill="#bcd9ec",
                close=True,
            )
            # Outline only the curve itself, not where the range clipped it.
            run = []
            for point, y in zip(curve + [None], ys + [None]):
                if y is not None and y_low <= y <= y_high:
                    run.append(point)
                    continue
                if len(run) > 1:
                    svg.path(run, colour, line)
                run = []
            integral = (
                (b - a)
                / count
                / 3
                * (
                    ys[0]
                    + ys[-1]
                    + sum((4 if i % 2 else 2) * ys[i] for i in range(1, count))
                )
            )
            name(item, ((a + b) / 2, base), 0, -1.0)
            measures.append(
                {"type": kind, "label": item.get("label"), "integral": integral}
            )
        elif kind == "curve":
            fx = compile_expression(str(item.get("x") or ""), "t")
            fy = compile_expression(str(item.get("y") or ""), "t")
            a, b = _range(item.get("t", [0, 2 * math.pi]), "t")
            run = []

            def flush():
                if len(run) > 1:
                    svg.path(run, colour, line * 1.3, dash)
                del run[:]

            for i in range(721):
                t = a + (b - a) * i / 720
                try:
                    p = (fx(t), fy(t))
                    ok = inside(p)
                except (ValueError, ZeroDivisionError, OverflowError, TypeError):
                    ok = False
                if ok:
                    run.append(at(p))
                else:
                    flush()
            flush()
        elif kind == "text":
            p = _pair(item.get("at"), "at")
            require([p])
            x, y = at(p)
            svg.text(x, y, _fit(item.get("text") or "", size, w), size)
        else:
            raise OpError(
                "type is point, segment, line, vector, polygon, "
                "circle, angle, area, curve or text"
            )
    for tick in ticks:
        svg.text(*tick)
    layer, _shapes = svg.layer("maths figure")
    return {"layer": layer, "measures": measures, "unit_pixels": round(unit, 3)}


# --------------------------------------------------------------------------
# QR codes (ISO/IEC 18004, byte mode, versions 1 to 20)
# --------------------------------------------------------------------------

_LEVELS = "LMQH"
_FORMAT_BITS = {"L": 1, "M": 0, "Q": 3, "H": 2}
_ECC = {
    "L": (
        7,
        10,
        15,
        20,
        26,
        18,
        20,
        24,
        30,
        18,
        20,
        24,
        26,
        30,
        22,
        24,
        28,
        30,
        28,
        28,
    ),
    "M": (
        10,
        16,
        26,
        18,
        24,
        16,
        18,
        22,
        22,
        26,
        30,
        22,
        22,
        24,
        24,
        28,
        28,
        26,
        26,
        26,
    ),
    "Q": (
        13,
        22,
        18,
        26,
        18,
        24,
        18,
        22,
        20,
        24,
        28,
        26,
        24,
        20,
        30,
        24,
        28,
        28,
        26,
        30,
    ),
    "H": (
        17,
        28,
        22,
        16,
        22,
        28,
        26,
        26,
        24,
        28,
        24,
        28,
        22,
        24,
        24,
        30,
        28,
        28,
        26,
        28,
    ),
}
_BLOCKS = {
    "L": (1, 1, 1, 1, 1, 2, 2, 2, 2, 4, 4, 4, 4, 4, 6, 6, 6, 6, 7, 8),
    "M": (1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10, 10, 11, 13, 14, 16),
    "Q": (1, 1, 2, 2, 4, 4, 6, 6, 8, 8, 8, 10, 12, 16, 12, 17, 16, 18, 21, 20),
    "H": (1, 1, 2, 4, 4, 4, 5, 6, 8, 8, 11, 11, 16, 16, 18, 16, 19, 21, 25, 25),
}


def _multiply(a, b):
    result = 0
    for i in range(7, -1, -1):
        result = (result << 1) ^ ((result >> 7) * 0x11D)
        result ^= ((b >> i) & 1) * a
    return result


def _remainder(data, degree):
    """Reed-Solomon error correction bytes for `data`."""
    divisor = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            divisor[j] = _multiply(divisor[j], root)
            if j + 1 < degree:
                divisor[j] ^= divisor[j + 1]
        root = _multiply(root, 2)
    result = [0] * degree
    for byte in data:
        factor = byte ^ result.pop(0)
        result.append(0)
        for i, coefficient in enumerate(divisor):
            result[i] ^= _multiply(coefficient, factor)
    return result


def _raw_modules(version):
    result = (16 * version + 128) * version + 64
    if version >= 2:
        align = version // 7 + 2
        result -= (25 * align - 10) * align - 55
        if version >= 7:
            result -= 36
    return result


def qr_matrix(data, level="M"):
    """Rows of booleans (True is dark) for the bytes `data`."""
    for version in range(1, 21):
        ecc, blocks = _ECC[level][version - 1], _BLOCKS[level][version - 1]
        capacity = _raw_modules(version) // 8 - ecc * blocks
        count_bits = 8 if version < 10 else 16
        if 4 + count_bits + 8 * len(data) <= capacity * 8:
            break
    else:
        raise OpError(
            "Too long for a QR code: shorten the text or lower the "
            "error correction level"
        )

    bits = "0100" + format(len(data), "0{0}b".format(count_bits))
    bits += "".join(format(b, "08b") for b in data)
    bits += "0" * min(4, capacity * 8 - len(bits))
    bits += "0" * (-len(bits) % 8)
    words = [int(bits[i : i + 8], 2) for i in range(0, len(bits), 8)]
    words += [(0xEC, 0x11)[i % 2] for i in range(capacity - len(words))]

    total = _raw_modules(version) // 8
    short_blocks = blocks - total % blocks
    short_len = total // blocks - ecc
    parts, offset = [], 0
    for i in range(blocks):
        length = short_len + (0 if i < short_blocks else 1)
        part = words[offset : offset + length]
        parts.append((part, _remainder(part, ecc)))
        offset += length
    stream = [p[0][i] for i in range(short_len + 1) for p in parts if i < len(p[0])]
    stream += [p[1][i] for i in range(ecc) for p in parts]

    size = version * 4 + 17
    dark = [[False] * size for _ in range(size)]
    fixed = [[False] * size for _ in range(size)]

    def put(x, y, value):
        dark[y][x] = bool(value)
        fixed[y][x] = True

    for i in range(size):
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    put(x, y, max(abs(dx), abs(dy)) not in (2, 4))
    if version >= 2:
        count = version // 7 + 2
        step = (version * 4 + count * 2 + 1) // (count * 2 - 2) * 2
        positions = [6] + sorted(size - 7 - i * step for i in range(count - 1))
        for i, cx in enumerate(positions):
            for j, cy in enumerate(positions):
                if (i, j) in ((0, 0), (0, count - 1), (count - 1, 0)):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        put(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)
    if version >= 7:
        rem = version
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        value = version << 12 | rem
        for i in range(18):
            a, b = size - 11 + i % 3, i // 3
            put(a, b, (value >> i) & 1)
            put(b, a, (value >> i) & 1)

    def format_info(mask):
        value = _FORMAT_BITS[level] << 3 | mask
        rem = value
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        value = (value << 10 | rem) ^ 0x5412
        bit = [(value >> i) & 1 for i in range(15)]
        for i in range(6):
            put(8, i, bit[i])
        put(8, 7, bit[6])
        put(8, 8, bit[7])
        put(7, 8, bit[8])
        for i in range(9, 15):
            put(14 - i, 8, bit[i])
        for i in range(8):
            put(size - 1 - i, 8, bit[i])
        for i in range(8, 15):
            put(8, size - 15 + i, bit[i])
        put(8, size - 8, True)

    format_info(0)  # reserve the cells before the data goes in
    index = 0
    for right in range(size - 1, 0, -2):
        if right <= 6:
            right -= 1
        for vertical in range(size):
            for j in range(2):
                x = right - j
                upward = (right + 1) & 2 == 0
                y = size - 1 - vertical if upward else vertical
                if not fixed[y][x] and index < len(stream) * 8:
                    dark[y][x] = bool((stream[index >> 3] >> (7 - (index & 7))) & 1)
                    index += 1

    masks = (
        lambda x, y: (x + y) % 2,
        lambda x, y: y % 2,
        lambda x, y: x % 3,
        lambda x, y: (x + y) % 3,
        lambda x, y: (x // 3 + y // 2) % 2,
        lambda x, y: x * y % 2 + x * y % 3,
        lambda x, y: (x * y % 2 + x * y % 3) % 2,
        lambda x, y: ((x + y) % 2 + x * y % 3) % 2,
    )

    def masked(mask):
        format_info(mask)
        return [
            [
                dark[y][x] ^ (not fixed[y][x] and masks[mask](x, y) == 0)
                for x in range(size)
            ]
            for y in range(size)
        ]

    def penalty(grid):
        score = 0
        for rows in (grid, list(zip(*grid))):
            for row in rows:
                text = "".join("1" if v else "0" for v in row)
                run = 1
                for a, b in zip(text, text[1:] + " "):
                    if a == b:
                        run += 1
                    else:
                        score += run - 2 if run >= 5 else 0
                        run = 1
                score += 40 * (text.count("10111010000") + text.count("00001011101"))
        for y in range(size - 1):
            for x in range(size - 1):
                if grid[y][x] == grid[y][x + 1] == grid[y + 1][x] == grid[y + 1][x + 1]:
                    score += 3
        share = sum(map(sum, grid)) * 100 / (size * size)
        return score + int(abs(share - 50) // 5) * 10

    best = min(range(8), key=lambda m: penalty(masked(m)))
    return masked(best)


@op("add_qr_code", timeout=60.0, mutates=True)
def add_qr_code(params):
    doc = resolve_document(params.get("document"))
    text = str(params.get("text") or "")
    if not text:
        raise OpError("text is the link or message to encode")
    level = str(params.get("error_correction") or "M").upper()
    if level not in _LEVELS:
        raise OpError("error_correction is L, M, Q or H")
    grid = qr_matrix(text.encode("utf-8"), level)
    modules = len(grid) + 8  # four quiet modules on each side
    side = _number(params.get("size") or min(doc.width(), doc.height()) / 4, "size")
    x = _number(params.get("x", (doc.width() - side) / 2), "x")
    y = _number(params.get("y", (doc.height() - side) / 2), "y")
    if x < 0 or y < 0 or x + side > doc.width() or y + side > doc.height():
        raise OpError("The code does not fit on the canvas there")
    cell = int(side // modules)
    if cell < 2:
        raise OpError(
            "size must be at least {0} pixels for this text".format(modules * 2)
        )
    real = cell * modules
    colour = parse_color(params.get("colour") or "#000000")
    light = 0.0
    for part, weight in ((colour.redF(), 0.2126), (colour.greenF(), 0.7152),
                         (colour.blueF(), 0.0722)):
        light += weight * (part / 12.92 if part <= 0.04045
                           else ((part + 0.055) / 1.055) ** 2.4)
    if 1.05 / (light + 0.05) < 3:
        raise OpError("colour is too light for a scanner to read on white")
    dark = colour.name()
    svg = _Svg(doc)
    svg.rect(x, y, real, real, "#ffffff")
    d = []
    k = svg.k
    for row, values in enumerate(grid):
        column = 0
        while column < len(values):
            if not values[column]:
                column += 1
                continue
            end = column
            while end < len(values) and values[end]:
                end += 1
            left, top = x + (column + 4) * cell, y + (row + 4) * cell
            d.append(
                "M%.3f %.3fh%.3fv%.3fh%.3fZ"
                % (
                    left * k,
                    top * k,
                    (end - column) * cell * k,
                    cell * k,
                    -(end - column) * cell * k,
                )
            )
            column = end
    svg.body.append('<path d="%s" fill="%s" stroke="none"/>' % ("".join(d), dark))
    layer, _shapes = svg.layer("QR code")
    return {
        "layer": layer,
        "x": x,
        "y": y,
        "size": real,
        "modules": len(grid),
        "error_correction": level,
    }
