"""Teaching and data operations: charts, function plots, tables, labelled diagrams.

Positions and sizes are canvas pixels. Each call adds one editable vector layer.
"""

import ast
import csv as csvlib
import math
import operator
import re
import statistics
from xml.sax.saxutils import escape

from .imaging import parse_color
from .ops import OpError, _check_on_canvas, _hide_layers, _repaint, _wrap_svg, op, resolve_document
from .ops_layout import _text_size

# Okabe and Ito's colour-blind safe set.
_COLOURS = (
    "#0072b2",
    "#e69f00",
    "#009e73",
    "#d55e00",
    "#cc79a7",
    "#56b4e9",
    "#000000",
    "#f0e442",
)
_GREYS = ("#333333", "#8a8a8a", "#bdbdbd", "#5c5c5c", "#a3a3a3", "#d6d6d6")
_DASHES = ("", "8 4", "2 3", "10 3 2 3")
_KINDS = ("bar", "line", "pie", "scatter", "histogram", "box")


_GROUPED = re.compile(r"[+-]?\d{1,3}(,\d{3})+(\.\d*)?")


def _plain(text):
    """`text` without its thousands separators; "1,5" stays unreadable."""
    text = str(text).strip()
    return text.replace(",", "") if _GROUPED.fullmatch(text) else text


def _number(value, name):
    try:
        number = float(_plain(value))
    except (TypeError, ValueError):
        raise OpError("{0}: {1!r} is not a number".format(name, value))
    if not math.isfinite(number) or abs(number) > 1e15:
        raise OpError("{0} is out of range (at most 1e15)".format(name))
    return number


def _numbers(values, name, limit=5000):
    if not isinstance(values, list) or not values:
        raise OpError("{0} must be a non-empty list of numbers".format(name))
    if len(values) > limit:
        raise OpError("{0}: at most {1} numbers".format(name, limit))
    return [_number(v, name) for v in values]


def _is_number(text):
    try:
        return math.isfinite(float(_plain(text)))
    except ValueError:
        return False


def read_csv(path, limit=5000):
    """(header, rows) of a CSV file; short rows are padded."""
    try:
        with open(str(path), newline="", encoding="utf-8-sig") as handle:
            head = handle.readline()
            handle.seek(0)
            # Spreadsheets in decimal-comma locales separate with ";".
            delimiter = next(
                (d for d in ";\t" if d in head and "," not in head), ",")
            rows = []
            for row in csvlib.reader(handle, delimiter=delimiter):
                if delimiter == ";":
                    row = [c.replace(",", ".")
                           if re.fullmatch(r"\s*[+-]?\d+,\d+\s*", c) else c
                           for c in row]
                if any(cell.strip() for cell in row):
                    rows.append(row)
                if len(rows) > limit + 1:
                    raise OpError("CSV has more than {0} rows".format(limit))
    except (OSError, UnicodeError, csvlib.Error) as exc:
        raise OpError("Cannot read CSV {0}: {1}".format(path, exc))
    if len(rows) < 2:
        raise OpError("CSV needs a header row and at least one data row")
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    return rows[0], rows[1:]


def _box(doc, params):
    rect = params.get("rect")
    if rect is None:
        return 0.0, 0.0, float(doc.width()), float(doc.height())
    if not isinstance(rect, list) or len(rect) != 4:
        raise OpError("rect is [x, y, width, height]")
    x, y, w, h = [_number(v, "rect") for v in rect]
    if w < 40 or h < 40:
        raise OpError("rect must be at least 40 pixels wide and high")
    _check_on_canvas(doc, x, y, w, h, "rect")
    return x, y, w, h


class _Svg:
    """Collects elements given in pixels, written in the points Krita reads."""

    def __init__(self, doc):
        self.doc = doc
        self.k = 72.0 / doc.xRes()
        self.body = []
        self.ink = "#000000"  # default text colour
        self.truncated = []

    def fit(self, text, size, width):
        """`text` shortened to `width`, remembering what had to be cut."""
        shown = _fit(text, size, width)
        if shown != str(text).replace("\n", " "):
            self.truncated.append(str(text))
        return shown

    def rect(self, x, y, w, h, fill, stroke="none", width=1.0):
        self.body.append(
            '<rect x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="%s" '
            'stroke="%s" stroke-width="%.2f"/>'
            % (
                x * self.k,
                y * self.k,
                max(w, 0.01) * self.k,
                max(h, 0.01) * self.k,
                fill,
                stroke,
                width * self.k,
            )
        )

    def path(
        self, points, stroke="#000000", width=1.0, dash="", fill="none", close=False
    ):
        d = (
            "M"
            + "L".join("%.2f %.2f" % (x * self.k, y * self.k) for x, y in points)
            + ("Z" if close else "")
        )
        extra = ""
        if dash:
            extra = ' stroke-dasharray="%s"' % " ".join(
                "%.2f" % (float(v) * width / 2 * self.k) for v in dash.split()
            )
        self.body.append(
            '<path d="%s" fill="%s" stroke="%s" stroke-width="%.2f"%s/>'
            % (d, fill, stroke, width * self.k, extra)
        )

    def dot(self, x, y, r, fill):
        self.body.append(
            '<circle cx="%.2f" cy="%.2f" r="%.2f" fill="%s"/>'
            % (x * self.k, y * self.k, r * self.k, fill)
        )

    def text(
        self, x, y, value, size, anchor="middle", fill=None, bold=False, rotate=0.0
    ):
        """`y` is the baseline."""
        place = 'x="%.2f" y="%.2f"' % (x * self.k, y * self.k)
        if rotate:
            place = 'transform="translate(%.2f %.2f) rotate(%.1f)"' % (
                x * self.k,
                y * self.k,
                rotate,
            )
        self.body.append(
            '<text %s font-family="Arial" font-size="%.2f" text-anchor="%s" '
            'font-weight="%s" fill="%s">%s</text>'
            % (
                place,
                size * self.k,
                anchor,
                "bold" if bold else "normal",
                fill or self.ink,
                escape(str(value)),
            )
        )

    def layer(self, name):
        taken = {n.name() for n in self.doc.rootNode().childNodes() if n.visible()}
        base, number = name, 1
        while name in taken:
            number += 1
            name = "{0} {1}".format(base, number)
        node = self.doc.createVectorLayer(name)
        self.doc.rootNode().addChildNode(node, None)
        added = node.addShapesFromSvg(_wrap_svg(self.doc, "".join(self.body)))
        if not added:
            node.remove()
            raise OpError("Krita could not draw the {0}".format(name))
        self.doc.setModified(True)
        _repaint(self.doc)
        return node.name(), len(added)


def _fit(text, size, width):
    """`text`, shortened with an ellipsis until it is at most `width` wide."""
    text = str(text).replace("\n", " ")
    if _text_size(text, size)[0] <= width:
        return text
    while text and _text_size(text + "\u2026", size)[0] > width:
        text = text[:-1]
    return text + "\u2026"


def _ticks(low, high, count=5):
    if high <= low:
        high = low + (abs(low) or 1.0)
    raw = (high - low) / count
    power = 10.0 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw * 0.999)
    first = math.floor(low / step + 1e-9)
    last = math.ceil(high / step - 1e-9)
    return [round(i * step, 10) for i in range(int(first), int(last) + 1)]


def _label(value):
    return "{0:,.10g}".format(round(value, 12))


def _chart_data(params, kind, skipped):
    """(labels, [(name, values)]) or, for scatter, (None, [(name, points)])."""
    if params.get("csv"):
        header, rows = read_csv(params["csv"])

        def column(ref):
            if isinstance(ref, str) and ref in header:
                return header.index(ref)
            try:
                index = int(ref)
            except (TypeError, ValueError):
                index = -1
            if not 0 <= index < len(header):
                raise OpError(
                    "No CSV column {0!r}; columns are {1}".format(
                        ref, ", ".join(header)
                    )
                )
            return index

        numeric = [
            i
            for i in range(len(header))
            if all(_is_number(r[i]) for r in rows if r[i].strip())
            and any(r[i].strip() for r in rows)
        ]
        if params.get("columns"):
            picked = [column(c) for c in params["columns"]]
        else:
            picked = [
                i for i in numeric if kind in ("scatter", "histogram", "box") or i != 0
            ]
        # A column left out for one stray cell must not vanish silently.
        for i in range(len(header)):
            filled = [r[i] for r in rows if r[i].strip()]
            bad = [c for c in filled if not _is_number(c)]
            if (bad and len(bad) * 2 <= len(filled) and i not in picked
                    and not params.get("columns")):
                skipped.append({"column": header[i], "not_a_number": bad[0]})
        if not picked:
            bad = next(((header[i], r[i]) for i in range(len(header)) if i or
                        len(header) == 1 for r in rows
                        if r[i].strip() and not _is_number(r[i])), None)
            raise OpError("The CSV has no numeric columns to plot" + (
                "; {0}: {1!r} is not a number (use a dot for decimals)"
                .format(*bad) if bad else ""))

        def cells(i):
            return [_number(r[i], header[i]) for r in rows if r[i].strip()]

        if kind == "scatter":
            if params.get("label_column") is not None:
                x = column(params["label_column"])
                picked = [x] + [i for i in picked if i != x]
            if len(picked) < 2:
                raise OpError("A scatter chart needs two numeric columns")
            x = picked[0]
            return None, [
                (
                    header[y],
                    [
                        (_number(r[x], header[x]), _number(r[y], header[y]))
                        for r in rows
                        if r[x].strip() and r[y].strip()
                    ],
                )
                for y in picked[1:]
            ]
        if kind in ("histogram", "box"):
            return None, [(header[i], cells(i)) for i in picked]
        label = column(params.get("label_column", 0))
        picked = [i for i in picked if i != label]
        if not picked:
            raise OpError("The CSV needs a numeric column besides the labels")
        return (
            [r[label] for r in rows],
            [
                (header[i], [
                    _number(r[i], header[i]) if r[i].strip() else None
                    for r in rows
                ])
                for i in picked
            ],
        )

    series = params.get("series")
    if series is not None:
        if (
            not isinstance(series, list)
            or not series
            or not all(isinstance(s, dict) for s in series)
        ):
            raise OpError("series is a list of {name, values}")
    elif kind == "scatter":
        series = [{"values": params.get("points")}]
    else:
        series = [{"values": params.get("values")}]
    out = []
    for i, entry in enumerate(series):
        name = str(entry.get("name") or "Series {0}".format(i + 1))
        values = entry.get("values", entry.get("points"))
        if kind == "scatter":
            if (
                not isinstance(values, list)
                or not values
                or len(values) > 5000
                or not all(isinstance(p, list) and len(p) == 2 for p in values)
            ):
                raise OpError("points: 1 to 5000 [x, y] pairs")
            out.append(
                (
                    name,
                    [(_number(x, "points"), _number(y, "points")) for x, y in values],
                )
            )
        else:
            out.append((name, _numbers(values, "values")))
    if kind in ("scatter", "histogram", "box"):
        return None, out
    count = len(out[0][1])
    if any(len(v) != count for _n, v in out):
        raise OpError("All series need the same number of values")
    labels = [str(s) for s in params.get("labels") or range(1, count + 1)]
    if len(labels) != count:
        raise OpError("labels and values differ in length")
    return labels, out


def _summary(values):
    return {
        "count": len(values),
        "mean": statistics.fmean(values),
        "median": statistics.median(values),
        "min": min(values),
        "max": max(values),
        "stdev": statistics.stdev(values) if len(values) > 1 else 0.0,
    }


def _notes(result, svg, skipped):
    if skipped:
        result["skipped_columns"] = skipped
    if svg.truncated:
        result["truncated"] = svg.truncated[:40]


@op("plot_chart", timeout=60, mutates=True)
def plot_chart(params):
    doc = resolve_document(params.get("document"))
    kind = str(params.get("kind") or "bar")
    if kind not in _KINDS:
        raise OpError("kind is one of " + ", ".join(_KINDS))
    skipped = []
    labels, series = _chart_data(params, kind, skipped)
    x0, y0, w, h = _box(doc, params)
    svg = _Svg(doc)
    size = max(8.0, min(w, h) / 32.0)
    if params.get("font_size") is not None:
        size = _number(params["font_size"], "font_size")
        if not 4 <= size <= 500:
            raise OpError("font_size is 4 to 500 pixels")
    if params.get("text_color"):  # white text for a dark slide
        svg.ink = parse_color(params["text_color"]).name()
    grey = bool(params.get("greyscale"))
    colours = _GREYS if grey else _COLOURS
    result = {"kind": kind}

    top = y0 + size * 1.2
    title = str(params.get("title") or "")
    if title:
        big = size * 1.5
        # Bold runs about a tenth wider than the measure; shrink before cutting.
        room = (w - size) / 1.1
        big = max(size, min(big, big * room / max(1.0, _text_size(title, big)[0])))
        svg.text(
            x0 + w / 2,
            top + size,
            svg.fit(title, big, room),
            big,
            bold=True,
        )
        top += size * 2.4

    # A box plot already names each box on its axis.
    named = len(series) > 1 and kind != "box"
    legend = [n for n, _v in series] if named else []
    if kind == "pie":
        if len(series) != 1:
            raise OpError("A pie chart takes one series")
        values = [v or 0.0 for v in series[0][1]]
        series = [(series[0][0], values)]
        if len(values) > 12 or min(values) < 0 or sum(values) <= 0:
            raise OpError("pie: 1 to 12 values, none negative, not all zero")
        legend = [
            "{0}  {1:.1f}%".format(n, 100.0 * v / sum(values))
            for n, v in zip(labels, values)
        ]
    if legend and len(legend) > 12:
        raise OpError("At most 12 series")
    legend_width = 0.0
    if legend:
        legend_width = min(
            w * 0.35, max(_text_size(n, size)[0] for n in legend) + size * 2.4
        )
        for i, name in enumerate(legend):
            y = top + size * 1.6 * i
            svg.rect(
                x0 + w - legend_width,
                y,
                size,
                size,
                colours[i % len(colours)],
                "#000000",
                0.5,
            )
            svg.text(
                x0 + w - legend_width + size * 1.5,
                y + size * 0.85,
                svg.fit(name, size, legend_width - size * 2),
                size,
                "start",
            )

    if kind == "pie":
        radius = min(w - legend_width - size * 2, y0 + h - top - size) / 2
        if radius < 20:
            raise OpError("The chart area is too small")
        cx, cy = x0 + (w - legend_width) / 2, top + radius
        angle = -math.pi / 2
        total = sum(series[0][1])
        for i, value in enumerate(series[0][1]):
            if value <= 0:
                continue
            sweep = 2 * math.pi * value / total
            steps = max(2, int(sweep * 40))
            points = [
                (
                    cx + radius * math.cos(angle + sweep * s / steps),
                    cy + radius * math.sin(angle + sweep * s / steps),
                )
                for s in range(steps + 1)
            ]
            if value < total:
                points.insert(0, (cx, cy))
            svg.path(
                points,
                "#ffffff",
                max(1.0, size / 8),
                fill=colours[i % len(colours)],
                close=True,
            )
            angle += sweep
        _notes(result, svg, skipped)
        result["layer"], result["shapes"] = svg.layer("chart")
        return result

    # Axis ranges.
    x_values = None
    if kind == "scatter":
        x_values = [p[0] for _n, v in series for p in v]
        y_values = [p[1] for _n, v in series for p in v]
    elif kind == "histogram":
        if len(series) != 1:
            raise OpError("A histogram takes one series")
        data = series[0][1]
        bins = int(
            _number(params.get("bins") or math.ceil(math.log2(len(data)) + 1), "bins")
        )
        if not 1 <= bins <= 100:
            raise OpError("bins is 1 to 100")
        low, high = min(data), max(data)
        width = (high - low) / bins or 1.0
        counts = [0] * bins
        for value in data:
            counts[min(int((value - low) / width), bins - 1)] += 1
        y_values = counts + [0]
        result.update(bins=bins, counts=counts, statistics=_summary(data))
    else:
        y_values = [v for _n, vals in series for v in vals if v is not None] or [0.0]
        if kind == "bar":
            y_values = y_values + [0.0]

    y_ticks = _ticks(min(y_values), max(y_values))
    low, high = y_ticks[0], y_ticks[-1]
    y_title = str(params.get("y_title") or ("Count" if kind == "histogram" else ""))
    x_title = str(params.get("x_title") or "")
    left = x0 + max(_text_size(_label(t), size)[0] for t in y_ticks) + size * 1.2
    if y_title:
        left += size * 1.6
        svg.text(
            x0 + size * 1.4,
            (top + y0 + h) / 2,
            _fit(y_title, size, h * 0.6),
            size,
            rotate=-90,
        )
    right = x0 + w - (legend_width + size if legend else size * 1.5)
    bottom = y0 + h - size * 2.4 - (size * 1.6 if x_title else 0)
    if right - left < 40 or bottom - top < 40:
        raise OpError("The chart area is too small for its labels")
    if x_title:
        svg.text(
            (left + right) / 2,
            y0 + h - size * 0.7,
            _fit(x_title, size, right - left),
            size,
        )

    def py(v):
        return bottom - (bottom - top) * (v - low) / (high - low)

    for tick in y_ticks:
        svg.path([(left, py(tick)), (right, py(tick))], "#d0d0d0", max(0.7, size / 16))
        svg.text(left - size * 0.5, py(tick) + size * 0.35, _label(tick), size, "end")

    if kind in ("scatter", "histogram"):
        if kind == "scatter":
            x_ticks = _ticks(min(x_values), max(x_values))
            x_low, x_high = x_ticks[0], x_ticks[-1]
        else:
            x_low = min(series[0][1])
            x_high = x_low + width * bins
            x_ticks = [x_low + width * i for i in range(0, bins + 1, max(1, bins // 8))]

        def px(v):
            return left + (right - left) * (v - x_low) / (x_high - x_low)

        for tick in x_ticks:
            svg.text(px(tick), bottom + size * 1.5, "{0:,.4g}".format(tick), size)
        if kind == "histogram":
            for i, count in enumerate(counts):
                svg.rect(
                    px(x_low + width * i),
                    py(count),
                    (right - left) / bins,
                    py(0) - py(count),
                    colours[0],
                    "#ffffff",
                    max(0.7, size / 16),
                )
        else:
            for i, (name, points) in enumerate(series):
                colour = colours[i % len(colours)]
                for x, y in points:
                    svg.dot(px(x), py(y), max(2.0, size * 0.28), colour)
                if params.get("trend") and len(points) > 1:
                    xs, ys = [p[0] for p in points], [p[1] for p in points]
                    if min(xs) == max(xs):
                        raise OpError("trend needs at least two different x")
                    slope, intercept = statistics.linear_regression(xs, ys)
                    r2 = (
                        statistics.correlation(xs, ys) ** 2
                        if min(ys) != max(ys)
                        else 1.0
                    )
                    ends = []
                    for x in (min(xs), max(xs)):
                        ends.append(
                            (px(x), py(min(max(slope * x + intercept, low), high)))
                        )
                    svg.path(ends, colour, max(1.0, size / 9), "8 4")
                    result.setdefault("trend", []).append(
                        {
                            "series": name,
                            "slope": slope,
                            "intercept": intercept,
                            "r_squared": r2,
                        }
                    )
    else:
        groups = [n for n, _v in series] if kind == "box" else labels
        step = (right - left) / len(groups)
        # Thin the labels until neighbours cannot collide.
        every = max(1, int(math.ceil((size * 3.5) / step)))
        for i, name in enumerate(groups):
            if i % every == 0:
                svg.text(
                    left + step * (i + 0.5),
                    bottom + size * 1.5,
                    svg.fit(name, size, step * every - size * 0.3),
                    size,
                )
        if kind == "bar":
            slot = step * 0.76 / len(series)
            for s, (_name, values) in enumerate(series):
                for i, value in enumerate(values):
                    if value is None:
                        continue
                    a, b = py(max(value, 0)), py(min(value, 0))
                    svg.rect(
                        left + step * (i + 0.12) + slot * s,
                        a,
                        slot,
                        b - a,
                        colours[s % len(colours)],
                    )
        elif kind == "line":
            for s, (_name, values) in enumerate(series):
                colour = colours[s % len(colours)]
                # A missing value breaks the line instead of diving to zero.
                runs = [[]]
                for i, v in enumerate(values):
                    if v is None:
                        runs.append([])
                    else:
                        runs[-1].append((left + step * (i + 0.5), py(v)))
                for run in runs:
                    if len(run) > 1:
                        svg.path(
                            run,
                            colour,
                            max(1.5, size / 6),
                            _DASHES[s % len(_DASHES)] if grey else "",
                        )
                points = [p for run in runs for p in run]
                if len(points) <= 60:
                    for x, y in points:
                        svg.dot(x, y, max(2.0, size * 0.25), colour)
        else:
            result["statistics"] = []
            for i, (name, values) in enumerate(series):
                stats = _summary(values)
                q1, median, q3 = (
                    statistics.quantiles(values, n=4, method="inclusive")
                    if len(values) > 1
                    else values * 3
                )
                reach = 1.5 * (q3 - q1)
                inside = [v for v in values if q1 - reach <= v <= q3 + reach]
                outliers = [v for v in values if v not in inside]
                cx, half = left + step * (i + 0.5), min(step * 0.3, size * 3)
                line = max(1.0, size / 9)
                for end, quartile in ((min(inside), q1), (max(inside), q3)):
                    svg.path([(cx, py(quartile)), (cx, py(end))], width=line)
                    svg.path(
                        [(cx - half / 2, py(end)), (cx + half / 2, py(end))], width=line
                    )
                svg.rect(
                    cx - half,
                    py(q3),
                    half * 2,
                    py(q1) - py(q3),
                    "#d6d6d6" if grey else "#a9cde8",
                    "#000000",
                    line,
                )
                svg.path(
                    [(cx - half, py(median)), (cx + half, py(median))], width=line * 2
                )
                for value in outliers:
                    svg.dot(cx, py(value), max(2.0, size * 0.22), "#000000")
                stats.update(series=name, q1=q1, q3=q3, outliers=outliers)
                result["statistics"].append(stats)

    svg.path([(left, top), (left, bottom), (right, bottom)], width=max(1.0, size / 9))
    _notes(result, svg, skipped)
    result["layer"], result["shapes"] = svg.layer("chart")
    return result


# --------------------------------------------------------------------------
# plot_function
# --------------------------------------------------------------------------

_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
}
_FUNCTIONS = {
    name: getattr(math, name)
    for name in (
        "sin",
        "cos",
        "tan",
        "asin",
        "acos",
        "atan",
        "sinh",
        "cosh",
        "tanh",
        "sqrt",
        "exp",
        "log",
        "log10",
        "log2",
        "floor",
        "ceil",
    )
}
_FUNCTIONS["abs"] = math.fabs
_FUNCTIONS["ln"] = math.log
_CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


def compile_expression(text, variable="x"):
    """A function of `variable` for a maths expression; nothing else can be named."""
    if len(text) > 200:
        raise OpError("An expression is at most 200 characters")
    try:
        tree = ast.parse(text.replace("^", "**").strip(), mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        hint = ("unbalanced parentheses" if text.count("(") != text.count(")")
                else "multiply with *, as in 2*x")
        raise OpError("Cannot read expression {0!r}; {1}".format(text, hint))

    def build(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            # Floats only: a huge power overflows instead of hanging Krita.
            value = float(node.value)
            return lambda x: value
        if isinstance(node, ast.Name) and node.id == variable:
            return lambda x: x
        if isinstance(node, ast.Name) and node.id in _CONSTANTS:
            value = _CONSTANTS[node.id]
            return lambda x: value
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            run, a, b = _BINARY[type(node.op)], build(node.left), build(node.right)
            return lambda x: run(a(x), b(x))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            inner = build(node.operand)
            sign = -1.0 if isinstance(node.op, ast.USub) else 1.0
            return lambda x: sign * inner(x)
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _FUNCTIONS
            and len(node.args) == 1
            and not node.keywords
        ):
            run, inner = _FUNCTIONS[node.func.id], build(node.args[0])
            return lambda x: run(inner(x))
        raise OpError(
            "{0!r}: use {2}, numbers, + - * / ^, pi, e and {1}".format(
                text, ", ".join(sorted(_FUNCTIONS)), variable
            )
        )

    return build(tree)


def _value(function, x):
    try:
        y = function(x)
        return float(y) if isinstance(y, (int, float)) and math.isfinite(y) else None
    except (ValueError, ZeroDivisionError, OverflowError, TypeError):
        return None


@op("plot_function", timeout=60, mutates=True)
def plot_function(params):
    doc = resolve_document(params.get("document"))
    expressions = params.get("expressions")
    if isinstance(expressions, str):
        expressions = [expressions]
    if not isinstance(expressions, list) or not 0 < len(expressions) <= 6:
        raise OpError("expressions: 1 to 6 strings in x")
    functions = [compile_expression(str(e)) for e in expressions]
    x_low = _number(params.get("x_min", -10), "x_min")
    x_high = _number(params.get("x_max", 10), "x_max")
    if x_high <= x_low:
        raise OpError("x_max must be greater than x_min")
    xs = [x_low + (x_high - x_low) * i / 800 for i in range(801)]
    curves = [[_value(f, x) for x in xs] for f in functions]
    finite = sorted(y for c in curves for y in c if y is not None)
    if not finite:
        raise OpError("No expression has a value in this x range")
    # Leave out the far 2% so an asymptote does not flatten everything else.
    cut = len(finite) // 50
    y_low = _number(params.get("y_min", finite[cut]), "y_min")
    y_high = _number(params.get("y_max", finite[-1 - cut]), "y_max")
    if y_high <= y_low:
        if params.get("y_min") is not None and params.get("y_max") is not None:
            raise OpError("y_max must be greater than y_min")
        y_low, y_high = y_low - 1, y_low + 1

    x0, y0, w, h = _box(doc, params)
    svg = _Svg(doc)
    size = max(8.0, min(w, h) / 34.0)
    grey = bool(params.get("greyscale"))
    colours = _GREYS if grey else _COLOURS
    y_ticks = _ticks(y_low, y_high, 8)
    x_ticks = _ticks(x_low, x_high, 8)
    y_low, y_high = y_ticks[0], y_ticks[-1]
    top = y0 + size * 1.5
    title = str(params.get("title") or "")
    if title:
        svg.text(
            x0 + w / 2,
            top + size * 0.6,
            svg.fit(title, size * 1.4, (w - size) / 1.1),
            size * 1.4,
            bold=True,
        )
        top += size * 2
    left = x0 + max(_text_size(_label(t), size)[0] for t in y_ticks) + size
    right, bottom = x0 + w - size * 1.5, y0 + h - size * (2.4 + 1.5 * len(expressions))
    if right - left < 40 or bottom - top < 40:
        raise OpError("The chart area is too small")

    def px(v):
        return left + (right - left) * (v - x_low) / (x_high - x_low)

    def py(v):
        return bottom - (bottom - top) * (v - y_low) / (y_high - y_low)

    thin = max(0.7, size / 16)
    for tick in x_ticks:
        if x_low <= tick <= x_high:
            svg.path([(px(tick), top), (px(tick), bottom)], "#d8d8d8", thin)
            svg.text(px(tick), bottom + size * 1.3, _label(tick), size)
    for tick in y_ticks:
        svg.path([(left, py(tick)), (right, py(tick))], "#d8d8d8", thin)
        svg.text(left - size * 0.4, py(tick) + size * 0.35, _label(tick), size, "end")
    if y_low <= 0 <= y_high:
        svg.path([(left, py(0)), (right, py(0))], width=thin * 2)
    if x_low <= 0 <= x_high:
        svg.path([(px(0), top), (px(0), bottom)], width=thin * 2)

    for i, ys in enumerate(curves):
        colour = colours[i % len(colours)]
        dash = _DASHES[i % len(_DASHES)] if grey else ""
        run = []

        def flush():
            if len(run) > 1:
                svg.path(run, colour, max(1.5, size / 6), dash)
            del run[:]

        for j in range(800):
            a, b = ys[j], ys[j + 1]
            # A jump across the whole plot is an asymptote, not a line.
            if a is None or b is None or abs(b - a) > (y_high - y_low):
                flush()
                continue
            if abs(b - a) > (y_high - y_low) / 200:
                # A step function: the value halfway sits on one side.
                middle = _value(functions[i], (xs[j] + xs[j + 1]) / 2)
                if middle is None or min(
                    abs(middle - a), abs(middle - b)
                ) < 0.02 * abs(b - a):
                    flush()
                    continue
            start, end = 0.0, 1.0
            if a != b:
                t1, t2 = sorted(((y_low - a) / (b - a), (y_high - a) / (b - a)))
                start, end = max(0.0, t1), min(1.0, t2)
            elif not y_low <= a <= y_high:
                start, end = 1.0, 0.0
            if start > end:
                flush()
                continue
            step = xs[j + 1] - xs[j]
            first = (px(xs[j] + step * start), py(a + (b - a) * start))
            if not run or start > 0:
                flush()
                run.append(first)
            run.append((px(xs[j] + step * end), py(a + (b - a) * end)))
            if end < 1:
                flush()
        flush()
        y = bottom + size * (2.8 + 1.5 * i)
        svg.path(
            [(left, y - size * 0.3), (left + size * 2, y - size * 0.3)],
            colour,
            max(1.5, size / 6),
            dash,
        )
        svg.text(
            left + size * 2.6,
            y,
            _fit("y = " + str(expressions[i]), size, right - left - size * 3),
            size,
            "start",
        )
    layer, shapes = svg.layer("function plot")
    return {"layer": layer, "shapes": shapes, "y_range": [y_low, y_high]}


# --------------------------------------------------------------------------
# add_table
# --------------------------------------------------------------------------


def draw_table(svg, rows, box, header=True, font=None, bold_last=False, cut=None):
    """Draw rows of strings into box=(x, y, width, max height); returns height."""
    x0, y0, width, height = box
    columns = len(rows[0])
    row_factor = 1.8
    size = font or min(width / 40.0, height / (len(rows) * row_factor))
    widest = [
        max(_text_size(row[c], 100)[0] for row in rows) / 100.0 for c in range(columns)
    ]
    # Cell padding is one text size in all.
    natural = sum(w + 1.0 for w in widest)
    if not font:
        size = min(size, width / natural)
        size = max(size, 7.0)
    if len(rows) * size * row_factor > height + 0.5:
        raise OpError(
            "{0} rows do not fit in {1:.0f} pixels of height at this size".format(
                len(rows), height
            )
        )
    need = [(w + 1.0) * size for w in widest]
    if natural * size <= width:
        widths = [n * width / (natural * size) for n in need]
    else:  # only the widest columns give up room, so short cells survive
        left, rest = width, columns
        for n in sorted(need):
            if n > left / rest:
                break
            left, rest = left - n, rest - 1
        widths = [min(n, left / max(rest, 1)) for n in need]
    blanks = ("", "-", "\u2013", "\u2014", "N/A", "n/a")
    numeric = []
    for c in range(columns):
        cells = [r[c] for r in rows[int(header) :] if r[c].strip() not in blanks]
        numeric.append(
            bool(cells) and all(_is_number(v.lstrip("$RM ")) for v in cells))
    line = max(0.7, size / 14)
    step = size * row_factor
    svg.rect(x0, y0, width, step * len(rows), "#ffffff")  # readable over art
    for r, row in enumerate(rows):
        y = y0 + step * r
        strong = (header and r == 0) or (bold_last and r == len(rows) - 1)
        if header and r == 0:
            svg.rect(x0, y, width, step, "#d9e2ec")
        elif r % 2 == 0:
            svg.rect(x0, y, width, step, "#f4f4f4")
        x = x0
        for c, cell in enumerate(row):
            inner = widths[c] - size * 0.8
            shown = _fit(cell, size, inner)
            if cut is not None and shown != cell:
                cut.append({"row": r, "column": c, "text": cell})
            if numeric[c] and not (header and r == 0):
                svg.text(
                    x + widths[c] - size * 0.45,
                    y + size * 1.25,
                    shown,
                    size,
                    "end",
                    bold=strong,
                )
            else:
                svg.text(
                    x + size * 0.45, y + size * 1.25, shown, size, "start", bold=strong
                )
            x += widths[c]
    total = step * len(rows)
    for r in range(len(rows) + 1):
        svg.path([(x0, y0 + step * r), (x0 + width, y0 + step * r)], "#555555", line)
    x = x0
    for c in range(columns + 1):
        svg.path([(x, y0), (x, y0 + total)], "#555555", line)
        x += widths[c] if c < columns else 0
    return total


@op("add_table", timeout=60, mutates=True)
def add_table(params):
    doc = resolve_document(params.get("document"))
    if params.get("csv"):
        head, body = read_csv(params["csv"], 200)
        rows = [head] + body
    else:
        rows = params.get("rows")
        if (
            not isinstance(rows, list)
            or not rows
            or not all(isinstance(r, list) and r for r in rows)
        ):
            raise OpError("Give rows (a list of lists) or a csv path")
    columns = max(len(r) for r in rows)
    if len(rows) > 201 or columns > 20:
        raise OpError("A table is at most 200 rows and 20 columns")
    rows = [
        [
            ("" if c is None else str(c)).replace("\n", " ")
            for c in list(r) + [""] * (columns - len(r))
        ]
        for r in rows
    ]
    header = bool(params.get("header", True))
    totals = bool(params.get("totals"))
    if totals:
        data = rows[int(header) :]
        line = ["Total"]
        for c in range(1, columns):
            cells = [r[c] for r in data if r[c]]
            if cells and all(_is_number(v) for v in cells):
                numbers = [float(_plain(v)) for v in cells]
                places = 0 if all(v.is_integer() for v in numbers) else 2
                line.append("{0:,.{1}f}".format(sum(numbers), places))
            else:
                line.append("")
        rows.append(line)
    if params.get("rect") is None:
        margin = doc.width() * 0.05
        box = (margin, margin, doc.width() - 2 * margin, doc.height() - 2 * margin)
    else:
        box = _box(doc, params)
    font = params.get("font_size")
    if font is not None:
        font = _number(font, "font_size")
        if not 4 <= font <= 500:
            raise OpError("font_size is 4 to 500 pixels")
    svg = _Svg(doc)
    cut = []
    height = draw_table(svg, rows, box, header, font, totals, cut)
    layer, _shapes = svg.layer("table")
    result = {
        "layer": layer,
        "rows": len(rows),
        "columns": columns,
        "height": round(height),
    }
    if cut:  # use a wider rect, a smaller font_size or shorter text
        result["truncated"] = cut[:40]
    return result


# --------------------------------------------------------------------------
# label_diagram
# --------------------------------------------------------------------------


@op("label_diagram", timeout=60, mutates=True)
def label_diagram(params):
    doc = resolve_document(params.get("document"))
    items = params.get("labels")
    if (
        not isinstance(items, list)
        or not 0 < len(items) <= 40
        or not all(isinstance(i, dict) for i in items)
    ):
        raise OpError("labels: 1 to 40 of {x, y, text}")
    width, height = doc.width(), doc.height()
    points = []
    for item in items:
        x, y = _number(item.get("x"), "x"), _number(item.get("y"), "y")
        if not (0 <= x <= width and 0 <= y <= height):
            raise OpError("Point {0:g}, {1:g} is outside the canvas".format(x, y))
        text = str(item.get("text") or "").strip().replace("\n", " ")
        if not text:
            raise OpError("Every label needs text")
        points.append((x, y, text))
    size = max(8.0, min(width, height) / 36.0)
    if params.get("font_size") is not None:
        size = _number(params["font_size"], "font_size")
    blank = bool(params.get("blank"))
    # Numbers run top to bottom, so a worksheet and its key agree.
    order = sorted(range(len(points)), key=lambda i: (points[i][1], points[i][0]))
    step = size * 2.0
    margin = size * 0.8
    sides = {"left": [], "right": []}
    for number, i in enumerate(order, 1):
        sides["left" if points[i][0] < width / 2 else "right"].append(
            (number, points[i])
        )
    svg = _Svg(doc)
    for side, entries in sides.items():
        if len(entries) * step > height:
            raise OpError(
                "Too many labels for the {0} side; reduce font_size".format(side)
            )
        rows = []
        for _number_, (_x, y, _t) in entries:
            rows.append(max(y, rows[-1] + step if rows else step / 2))
        limit = height - step / 2
        for i in range(len(rows) - 1, -1, -1):
            rows[i] = min(rows[i], limit)
            limit = rows[i] - step
        for (number, (x, y, text)), row in zip(entries, rows):
            shown = (
                "{0}.  ____________".format(number)
                if blank
                else svg.fit(text, size, width * 0.3)
            )
            wide = _text_size(shown, size)[0]
            start = margin if side == "left" else width - margin - wide
            edge = start + wide + size * 0.3 if side == "left" else start - size * 0.3
            svg.path([(edge, row), (x, y)], "#222222", max(1.0, size / 12))
            svg.dot(x, y, max(2.0, size * 0.22), "#222222")
            svg.rect(
                start - size * 0.3,
                row - size * 0.75,
                wide + size * 0.6,
                size * 1.5,
                "#ffffff",
            )
            svg.text(start, row + size * 0.35, shown, size, "start")
    hidden = _hide_layers(doc, "labels" if blank else "worksheet labels")
    layer, _shapes = svg.layer("worksheet labels" if blank else "labels")
    result = {
        "layer": layer,
        "labels": len(points),
        "key": [{"number": n, "text": points[i][2]} for n, i in enumerate(order, 1)],
    }
    _notes(result, svg, [])
    if hidden:
        result["hidden"] = hidden
    return result
