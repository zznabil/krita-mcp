"""Planning and marketing operations: month calendar, kanban board, ad sets.

Positions and sizes are canvas pixels. The calendar and board each add one
editable vector layer; ad_set writes PNG files without opening documents.
"""

import calendar
import datetime
import os
import re

from . import imaging
from .compat import QColor, QFont, QFontMetricsF, QImage, QPainter, QPointF, QRectF, Qt
from .ops import OpError, _abspath, _as_bool, _guard_overwrite, op, resolve_document
from .ops import NO_START, _hide_layers
from .ops_edu import _box, _number, _Svg

_PALETTE = ("#0072b2", "#e69f00", "#009e73", "#d55e00", "#cc79a7", "#56b4e9")
_INK = "#1f2430"
_MUTED = "#6b7280"
_GRID = "#c9ced6"
_WARNING = "#b00020"


def _str(value, name, limit=300):
    if not isinstance(value, str) or not value.strip():
        raise OpError("{0} must be non-empty text".format(name))
    if len(value) > limit:
        raise OpError("{0}: at most {1} characters".format(name, limit))
    return " ".join(value.split())


def _items(value, name, limit, empty=False):
    if not isinstance(value, list) or (not value and not empty):
        raise OpError("{0} must be a non-empty list".format(name))
    if len(value) > limit:
        raise OpError("{0}: at most {1}".format(name, limit))
    if not all(isinstance(item, dict) for item in value):
        raise OpError("{0} must be a list of objects".format(name))
    return value


def _qcolour(value, name):
    try:
        colour = imaging.parse_color(value)
    except imaging.ImagingError as exc:
        raise OpError("{0}: {1}".format(name, exc))
    colour.setAlpha(255)
    return colour


def _luminance(colour):
    def linear(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * linear(colour.redF())
        + 0.7152 * linear(colour.greenF())
        + 0.0722 * linear(colour.blueF())
    )


def _contrast(a, b):
    """WCAG contrast ratio of two relative luminances."""
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def _on(fill):
    """Black or white, whichever reads better on `fill`."""
    lum = _luminance(QColor(fill))
    return "#ffffff" if _contrast(lum, 1.0) >= _contrast(lum, 0.0) else "#000000"


def _font(size, bold):
    font = QFont("Arial")
    font.setPixelSize(int(size))
    font.setBold(bold)
    return font


def _measure(size, bold=False):
    """Width of a text in a vector layer at a (fractional) pixel size."""
    metrics = QFontMetricsF(_font(100, bold))

    def measure(text):
        # Krita draws CJK and emoji from fallback fonts a full em wide, whatever
        # Qt reports for Arial.
        wide = sum(1 for char in text if ord(char) > 0x2E7F)
        if wide:
            text = "".join(char for char in text if ord(char) <= 0x2E7F)
        return (metrics.horizontalAdvance(text) / 100.0 + wide * 1.02) * size

    return measure


def _ellipsis(text, width, measure):
    while text and measure(text + "\u2026") > width:
        text = text[:-1]
    return text.rstrip() + "\u2026"


def _wrap(text, width, measure, max_lines=None, break_words=True):
    """(lines, truncated). With break_words=False an over-long word gives
    (None, True) instead of being split. CJK may break between any two
    characters."""
    tokens = []
    for word in text.split():
        space = True
        for part in re.findall(r"[\u2e80-\U0010ffff]|[^\u2e80-\U0010ffff]+", word):
            tokens.append((space, part))
            space = False
    lines, line = [], ""
    for space, part in tokens:
        joined = line + (" " if space and line else "") + part
        if measure(joined) <= width:
            line = joined
            continue
        if line:
            lines.append(line)
        line = part
        # CJK may not start a line with closing punctuation; ".NET" may.
        if (part[0] in NO_START and not part[0].isascii()
                and lines and len(lines[-1]) > 1):
            line, lines[-1] = lines[-1][-1] + part, lines[-1][:-1].rstrip()
        while measure(line) > width:
            if not break_words:
                return None, True
            cut = len(line) - 1
            while cut > 1 and measure(line[:cut]) > width:
                cut -= 1
            lines.append(line[:cut])
            line = line[cut:]
    if line:
        lines.append(line)
    if max_lines and len(lines) > max_lines:
        kept = lines[:max_lines]
        kept[-1] = _ellipsis(kept[-1], width, measure)
        return kept, True
    return lines, False


def _font_size(params, default):
    if params.get("font_size") is None:
        return default
    size = _number(params["font_size"], "font_size")
    if not 6 <= size <= 400:
        raise OpError("font_size is 6 to 400 pixels")
    return size


# --------------------------------------------------------------------------
# month calendar
# --------------------------------------------------------------------------


def _date(value, name):
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        try:
            return datetime.date.fromisoformat(value)
        except ValueError:
            pass
    raise OpError("{0}: {1!r} is not a YYYY-MM-DD date".format(name, value))


def _events(params):
    events = []
    for index, item in enumerate(
        _items(params.get("events") or [], "events", 500, empty=True)
    ):
        start = _date(item.get("date"), "events date")
        end = start if item.get("end") is None else _date(item["end"], "events end")
        if end < start:
            raise OpError("Event end {0} is before its date {1}".format(end, start))
        colour = _PALETTE[index % len(_PALETTE)]
        if item.get("colour") is not None:
            colour = _qcolour(item["colour"], "events colour").name()
        events.append((start, end, _str(item.get("text"), "events text"), colour))
    return events


@op("calendar_page", timeout=60, mutates=True)
def calendar_page(params):
    doc = resolve_document(params.get("document"))
    year = int(_number(params.get("year"), "year"))
    month = int(_number(params.get("month"), "month"))
    if not 1900 <= year <= 2200 or not 1 <= month <= 12:
        raise OpError("year is 1900 to 2200 and month 1 to 12")
    first = str(params.get("first_day") or "monday").lower()
    if first not in ("monday", "sunday"):
        raise OpError("first_day is monday or sunday")
    events = _events(params)
    x0, y0, w, h = _box(doc, params)
    weeks = calendar.Calendar(0 if first == "monday" else 6).monthdatescalendar(
        year, month
    )
    size = _font_size(params, max(8.0, min(w / 7 / 11.0, h / len(weeks) / 7.5)))
    title_size = size * 2.0
    title_h, head_h = title_size * 1.7, size * 2.0
    cell_w, cell_h = w / 7.0, (h - title_h - head_h) / len(weeks)
    pad, line_h = size * 0.3, size * 1.3
    number_h = line_h + pad
    max_lines = int((cell_h - number_h - pad) // line_h)
    if cell_w < size * 4 or max_lines < 1:
        raise OpError(
            "The calendar does not fit {0:.0f}x{1:.0f} pixels at font size "
            "{2:.0f}; use a larger rect or smaller font_size".format(w, h, size)
        )

    svg = _Svg(doc)
    svg.rect(x0, y0, w, h, "#ffffff")
    title = str(params.get("title") or "").strip() or "{0} {1}".format(
        calendar.month_name[month], year
    )
    title = _wrap(title, w - pad * 2, _measure(title_size, True), 1)[0][0]
    svg.text(x0 + w / 2, y0 + title_size * 1.15, title, title_size, bold=True)
    grid_top = y0 + title_h + head_h
    svg.rect(x0, y0 + title_h, w, head_h, _INK)
    for col, day in enumerate(weeks[0]):
        svg.text(
            x0 + cell_w * (col + 0.5),
            y0 + title_h + size * 1.35,
            calendar.day_abbr[day.weekday()],
            size,
            fill="#ffffff",
            bold=True,
        )
    for row, week in enumerate(weeks):
        for col, day in enumerate(week):
            cx, cy = x0 + col * cell_w, grid_top + row * cell_h
            inside = day.month == month
            if not inside:
                fill = "#f1f2f4"
            else:
                fill = "#f8f9fb" if day.weekday() >= 5 else "#ffffff"
            svg.rect(cx, cy, cell_w, cell_h, fill, _GRID, 1.0)
            svg.text(
                cx + pad,
                cy + size * 1.15,
                day.day,
                size,
                "start",
                fill=_INK if inside else "#a7adb8",
                bold=inside,
            )

    month_start = datetime.date(year, month, 1)
    month_end = datetime.date(year, month, calendar.monthrange(year, month)[1])
    outside = [
        {"date": s.isoformat(), "text": t}
        for s, e, t, _c in events
        if e < month_start or s > month_end
    ]
    # Multi-day events first so their bars stay in one line across the week.
    order = sorted(events, key=lambda ev: (ev[0] == ev[1], ev[0], ev[0] - ev[1]))
    hidden = {}
    not_fit, truncated = {}, []
    drawn = 0
    measure = _measure(size)
    for row, week in enumerate(weeks):
        used = [set() for _ in range(7)]
        for index, (start, end, text, colour) in enumerate(order):
            cols = [
                c
                for c, day in enumerate(week)
                if day.month == month and start <= day <= end
            ]
            if not cols:
                continue
            width = cell_w * len(cols) - pad * 2
            single = len(cols) == 1 and start == end
            lines, cut = _wrap(text, width - pad * 2, measure, 2 if single else 1)
            spot = None
            while spot is None:
                for line in range(max_lines - len(lines) + 1):
                    need = range(line, line + len(lines))
                    if not any(n in used[c] for c in cols for n in need):
                        spot = line
                        break
                if spot is None:
                    if len(lines) == 1:
                        break
                    lines, cut = _wrap(text, width - pad * 2, measure, 1)
            if spot is None:
                entry = not_fit.setdefault(
                    index,
                    {"date": start.isoformat(), "text": text, "hidden_on": []},
                )
                for c in cols:
                    entry["hidden_on"].append(week[c].isoformat())
                    hidden[(row, c)] = hidden.get((row, c), 0) + 1
                continue
            for c in cols:
                used[c].update(range(spot, spot + len(lines)))
            if cut and text not in truncated:
                truncated.append(text)
            left = x0 + cols[0] * cell_w + pad
            top = grid_top + row * cell_h + number_h + spot * line_h
            svg.rect(left, top, width, len(lines) * line_h - size * 0.15, colour)
            for n, part in enumerate(lines):
                svg.text(
                    left + pad,
                    top + size * 0.93 + n * line_h,
                    part,
                    size,
                    "start",
                    fill=_on(colour),
                )
            drawn += 1
    for (row, col), count in hidden.items():
        svg.text(
            x0 + (col + 1) * cell_w - pad,
            grid_top + row * cell_h + size * 1.15,
            "+{0} more".format(count),
            size * 0.85,
            "end",
            fill=_WARNING,
            bold=True,
        )
    name, shapes = svg.layer("calendar {0}-{1:02d}".format(year, month))
    return {
        "layer": name,
        "shapes": shapes,
        "weeks": len(weeks),
        "bars_drawn": drawn,
        "not_fit": list(not_fit.values()),
        "truncated": truncated,
        "outside_month": outside,
    }


# --------------------------------------------------------------------------
# kanban board
# --------------------------------------------------------------------------


def _columns(params):
    columns = []
    for column in _items(params.get("columns"), "columns", 12):
        name = _str(column.get("name"), "columns name", 80)
        limit = column.get("limit")
        if limit is not None:
            limit = _number(limit, "limit")
            if limit < 1 or limit != int(limit):
                raise OpError("limit is a whole number of cards, 1 or more")
            limit = int(limit)
        cards = []
        for card in _items(column.get("cards") or [], "cards", 200, empty=True):
            colour = None
            if card.get("colour") is not None:
                colour = _qcolour(card["colour"], "cards colour").name()
            meta = [str(card["owner"])] if card.get("owner") else []
            if card.get("due"):
                meta.append("due {0}".format(card["due"]))
            cards.append(
                (
                    _str(card.get("title"), "cards title"),
                    " \u00b7 ".join(" ".join(m.split()) for m in meta),
                    colour,
                )
            )
        columns.append((name, limit, cards))
    return columns


@op("kanban_board", timeout=60, mutates=True)
def kanban_board(params):
    doc = resolve_document(params.get("document"))
    columns = _columns(params)
    x0, y0, w, h = _box(doc, params)
    count = len(columns)
    size = _font_size(params, max(9.0, min(w / count / 17.0, h / 40.0, 40.0)))
    gap, pad, line_h = size * 0.7, size * 0.55, size * 1.25
    title = str(params.get("title") or "").strip()
    title_h = size * 2.8 if title else 0.0
    col_w = (w - gap * (count + 1)) / count
    head_h = line_h * 2 + pad * 2
    top = y0 + title_h + gap
    bottom = y0 + h - gap
    if col_w < size * 7 or bottom - top - head_h < line_h * 4:
        raise OpError(
            "{0} columns do not fit {1:.0f}x{2:.0f} pixels at font size "
            "{3:.0f}; use a larger rect or smaller font_size".format(
                count, w, h, size
            )
        )
    svg = _Svg(doc)
    svg.rect(x0, y0, w, h, "#ffffff")
    if title:
        big = size * 1.6
        title = _wrap(title, w - gap * 2, _measure(big, True), 1)[0][0]
        svg.text(x0 + gap, y0 + big * 1.35, title, big, "start", fill=_INK, bold=True)

    bold, plain = _measure(size, True), _measure(size)
    small = _measure(size * 0.85)
    not_fit, over_limit, truncated = [], [], []
    drawn = 0
    for index, (name, limit, cards) in enumerate(columns):
        x = x0 + gap + index * (col_w + gap)
        over = limit is not None and len(cards) > limit
        accent = _PALETTE[index % len(_PALETTE)]
        svg.rect(x, top, col_w, bottom - top, "#eceef2")
        svg.rect(x, top, col_w, head_h, _WARNING if over else _INK)
        total = (
            str(len(cards)) if limit is None else "{0}/{1}".format(len(cards), limit)
        )
        room = col_w - pad * 3 - bold(total)
        head = _wrap(name, room, bold, 1)[0][0]
        baseline = top + pad + size
        svg.text(x + pad, baseline, head, size, "start", fill="#ffffff", bold=True)
        svg.text(
            x + col_w - pad, baseline, total, size, "end", fill="#ffffff", bold=True
        )
        if over:
            over_limit.append({"column": name, "cards": len(cards), "limit": limit})
            note = _wrap("Over WIP limit", col_w - pad * 2, small, 1)[0][0]
            svg.text(
                x + pad,
                baseline + line_h,
                note,
                size * 0.85,
                "start",
                fill="#ffffff",
            )
        y = top + head_h + pad
        inner = col_w - pad * 2
        strip = size * 0.35
        for n, (card, meta, colour) in enumerate(cards):
            lines, cut = _wrap(card, inner - pad * 2 - strip, plain, 4)
            card_h = pad * 2 + line_h * len(lines) + (line_h if meta else 0)
            # Keep a line free for "+N more" unless this is the last card.
            reserve = line_h if n + 1 < len(cards) else 0.0
            if y + card_h + reserve > bottom - pad * 0.5:
                rest = cards[n:]
                not_fit += [{"column": name, "title": c[0]} for c in rest]
                svg.text(
                    x + col_w / 2,
                    y + size,
                    "+{0} more".format(len(rest)),
                    size,
                    fill=_WARNING,
                    bold=True,
                )
                break
            if cut:
                truncated.append(card)
            svg.rect(x + pad, y, inner, card_h, "#ffffff", _GRID, 1.0)
            svg.rect(x + pad, y, strip, card_h, colour or accent)
            left = x + pad * 2 + strip
            for i, part in enumerate(lines):
                svg.text(
                    left,
                    y + pad + size * 0.95 + line_h * i,
                    part,
                    size,
                    "start",
                    fill=_INK,
                )
            if meta:
                svg.text(
                    left,
                    y + pad + size * 0.95 + line_h * len(lines),
                    _wrap(meta, inner - pad * 2 - strip, small, 1)[0][0],
                    size * 0.85,
                    "start",
                    fill=_MUTED,
                )
            drawn += 1
            y += card_h + pad
    hidden = _hide_layers(doc, "kanban")  # a new board replaces the old one
    name, shapes = svg.layer("kanban")
    return {
        "hidden": hidden,
        "layer": name,
        "shapes": shapes,
        "cards_drawn": drawn,
        "not_fit": not_fit,
        "over_limit": over_limit,
        "truncated": truncated,
    }


# --------------------------------------------------------------------------
# ad set
# --------------------------------------------------------------------------

_SIZES = {
    "square": (1080, 1080),
    "story": (1080, 1920),
    "landscape": (1200, 628),
    "portrait": (1080, 1350),
    "leaderboard": (728, 90),
    "rectangle": (300, 250),
    "skyscraper": (160, 600),
}
_MIN_HEADLINE, _MIN_SMALL = 11, 9


def _sizes(value):
    if value is None:
        value = list(_SIZES)
    if not isinstance(value, list) or not 1 <= len(value) <= 20:
        raise OpError("sizes is a list of 1 to 20 presets or {width, height}")
    out = []
    for item in value:
        if isinstance(item, str):
            if item not in _SIZES:
                raise OpError(
                    "Unknown size {0!r}; presets are {1}".format(
                        item, ", ".join(_SIZES)
                    )
                )
            out.append((item,) + _SIZES[item])
        elif isinstance(item, dict):
            w = int(_number(item.get("width"), "width"))
            h = int(_number(item.get("height"), "height"))
            if not (32 <= w <= 4096 and 32 <= h <= 4096):
                raise OpError("A custom size is 32 to 4096 pixels a side")
            name = str(item.get("name") or "{0}x{1}".format(w, h))
            if not re.fullmatch(r"[\w\-]{1,60}", name):
                raise OpError("A size name is letters, digits, - and _")
            out.append((name, w, h))
        else:
            raise OpError("Each size is a preset name or {width, height, name?}")
    if len({s[0].lower() for s in out}) != len(out):
        raise OpError("Two sizes have the same name")
    return out


def _variants(params):
    base = {
        key: (None if params.get(key) is None else _str(params[key], key))
        for key in ("headline", "subtext", "cta")
    }
    if params.get("variants") is None:
        variants = [("", base)]
    else:
        items = _items(params["variants"], "variants", 6)
        variants = []
        for index, item in enumerate(items):
            texts = dict(base)
            for key, value in item.items():
                if key not in base:
                    raise OpError("A variant takes headline, subtext and cta")
                texts[key] = None if value is None else _str(value, key)
            variants.append(("ABCDEF"[index], texts))
    if any(not texts["headline"] for _n, texts in variants):
        raise OpError("Every ad needs a headline")
    return variants


def _ad_lines(text, width, size, bold, max_lines):
    metrics = QFontMetricsF(_font(size, bold))
    lines, cut = _wrap(
        text, width, metrics.horizontalAdvance, max_lines, break_words=False
    )
    if lines is None or cut:
        return None
    # Narrow the measure while the line count holds, so no word is left alone.
    for step in range(1, 12) if len(lines) > 1 else ():
        trial, cut = _wrap(
            text,
            width * (1 - step * 0.04),
            metrics.horizontalAdvance,
            len(lines),
            break_words=False,
        )
        if trial is None or cut:
            break
        lines = trial
    return lines


def _text_block(lines, size, bold, x, y, width, align):
    """Lines placed below `y`, each with the box it covers."""
    metrics = QFontMetricsF(_font(size, bold))
    step = int(round(size * 1.18))
    placed = []
    for n, line in enumerate(lines):
        advance = metrics.horizontalAdvance(line)
        left = x if align == "left" else x + (width - advance) / 2.0
        top = y + n * step
        placed.append((line, left, top + metrics.ascent(), advance, top, step))
    left = min(p[1] for p in placed)
    return {
        "lines": placed,
        "size": size,
        "bold": bold,
        "box": [left, y, max(p[1] + p[3] for p in placed) - left, step * len(placed)],
    }


def _logo_box(logo, max_w, max_h):
    scale = min(max_w / logo.width(), max_h / logo.height())
    return logo.width() * scale, logo.height() * scale


def _safe_area(name, width, height):
    margin = max(5, int(round(min(width, height) * 0.06)))
    top, bottom = margin, height - margin
    if name == "story" or abs(width / float(height) - 9 / 16.0) < 0.005:
        top = max(margin, int(round(250 * height / 1920.0)))
        bottom = height - max(margin, int(round(340 * height / 1920.0)))
    return margin, top, width - margin * 2, bottom - top


def _cta_box(text, size, x, y):
    advance = QFontMetricsF(_font(size, True)).horizontalAdvance(text)
    return [x, y, advance + size * 2.0, int(round(size * 2.1))]


def _stack(texts, logo, area, size, align, narrow):
    """Logo, headline, subtext and button from top to bottom, or None."""
    ax, ay, aw, ah = area
    small = max(_MIN_SMALL, int(round(size * 0.52)))
    cta_size = max(_MIN_SMALL, int(round(size * 0.5)))
    head = _ad_lines(texts["headline"], aw, size, True, 6 if narrow else 4)
    if head is None:
        return None
    sub = []
    if texts["subtext"]:
        sub = _ad_lines(texts["subtext"], aw, small, False, 8 if narrow else 4)
        if sub is None:
            return None
    cta = None
    if texts["cta"]:
        cta = _cta_box(texts["cta"], cta_size, 0, 0)
        if cta[2] > aw:
            return None
    head_h = len(head) * int(round(size * 1.18))
    sub_h = len(sub) * int(round(small * 1.18))
    sub_gap = size * 0.4 if sub else 0
    cta_gap = size * 0.7 if cta else 0
    total = head_h + sub_gap + sub_h + cta_gap + (cta[3] if cta else 0)
    layout = {}
    logo_used = 0.0
    if logo is not None:
        lw, lh = _logo_box(logo, aw * 0.6, ah * 0.16)
        left = ax if align == "left" else ax + (aw - lw) / 2.0
        layout["logo"] = [left, ay, lw, lh]
        logo_used = lh + max(size * 0.6, ah * 0.03)
    if total > ah - logo_used:
        return None
    y = ay + logo_used + (ah - logo_used - total) / 2.0
    layout["headline"] = _text_block(head, size, True, ax, y, aw, align)
    y += head_h + sub_gap
    if sub:
        layout["subtext"] = _text_block(sub, small, False, ax, y, aw, align)
        y += sub_h
    if cta:
        cta[0] = ax if align == "left" else ax + (aw - cta[2]) / 2.0
        cta[1] = y + cta_gap
        layout["cta"] = {"box": cta, "size": cta_size, "text": texts["cta"]}
    return layout


def _banner(texts, logo, area, size):
    """Logo, text and button from left to right, or None."""
    ax, ay, aw, ah = area
    small = max(_MIN_SMALL, int(round(size * 0.55)))
    cta_size = max(_MIN_SMALL, int(round(size * 0.6)))
    gap = max(8.0, ah * 0.15)
    left, right = ax, ax + aw
    layout = {}
    if logo is not None:
        lw, lh = _logo_box(logo, aw * 0.18, ah)
        layout["logo"] = [left, ay + (ah - lh) / 2.0, lw, lh]
        left += lw + gap
    if texts["cta"]:
        cta = _cta_box(texts["cta"], cta_size, 0, 0)
        if cta[2] > aw * 0.35 or cta[3] > ah:
            return None
        cta[0], cta[1] = right - cta[2], ay + (ah - cta[3]) / 2.0
        layout["cta"] = {"box": cta, "size": cta_size, "text": texts["cta"]}
        right = cta[0] - gap
    width = right - left
    if width < 20:
        return None
    head = _ad_lines(texts["headline"], width, size, True, 2)
    sub = []
    if texts["subtext"]:
        sub = _ad_lines(texts["subtext"], width, small, False, 2)
    if head is None or sub is None:
        return None
    head_h = len(head) * int(round(size * 1.18))
    sub_h = len(sub) * int(round(small * 1.18))
    sub_gap = size * 0.1 if sub else 0
    total = head_h + sub_gap + sub_h
    if total > ah:
        return None
    y = ay + (ah - total) / 2.0
    layout["headline"] = _text_block(head, size, True, left, y, width, "left")
    if sub:
        layout["subtext"] = _text_block(
            sub, small, False, left, y + head_h + sub_gap, width, "left"
        )
    return layout


def _layout(name, width, height, texts, logo):
    """The largest headline at which everything fits."""
    area = _safe_area(name, width, height)
    ratio = width / float(height)
    largest = max(_MIN_HEADLINE, int((width * height) ** 0.5 * 0.1))
    for size in range(largest, _MIN_HEADLINE - 1, -1):
        if ratio >= 2.5:
            layout = _banner(texts, logo, area, size)
        else:
            align = "left" if ratio >= 1.3 else "center"
            layout = _stack(texts, logo, area, size, align, ratio < 0.5)
        if layout is not None:
            return layout
    raise OpError(
        "The text does not fit the {0} size ({1}x{2}) legibly; shorten the "
        "headline, subtext or cta, or leave that size out".format(name, width, height)
    )


def _backing(image, box):
    """Luminances of a grid of pixels under `box`."""
    x, y, w, h = box
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1 = min(image.width() - 1, int(x + w))
    y1 = min(image.height() - 1, int(y + h))
    return [
        _luminance(image.pixelColor(px, py))
        for px in range(x0, x1 + 1, max(1, (x1 - x0) // 48))
        for py in range(y0, y1 + 1, max(1, (y1 - y0) // 16))
    ]


def _paint_picture(painter, picture, x, y, w, h):
    painter.drawImage(QRectF(x, y, w, h), picture, QRectF(picture.rect()))


def _render(width, height, layout, logo, background, colours):
    """(image, {element: (contrast, needed)})."""
    image = QImage(width, height, QImage.Format_ARGB32)
    photo = isinstance(background, QImage)
    image.fill(colours["primary"] if photo else background)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.setRenderHint(QPainter.Antialiasing)
    texts = [key for key in ("headline", "subtext") if key in layout]
    if photo:
        scale = max(width / background.width(), height / background.height())
        sw, sh = width / scale, height / scale
        source = QRectF(
            (background.width() - sw) / 2, (background.height() - sh) / 2, sw, sh
        )
        painter.drawImage(QRectF(0, 0, width, height), background, source)
        # A panel of the brand colour keeps the text readable on any picture.
        boxes = [layout[key]["box"] for key in texts]
        pad = layout["headline"]["size"] * 0.35
        left = min(b[0] for b in boxes) - pad
        top = min(b[1] for b in boxes) - pad
        right = max(b[0] + b[2] for b in boxes) + pad
        bottom = max(b[1] + b[3] for b in boxes) + pad
        panel = QColor(colours["primary"])
        panel.setAlpha(215)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(panel)
        painter.drawRoundedRect(
            QRectF(left, top, right - left, bottom - top), pad, pad
        )
    if "logo" in layout:
        _paint_picture(painter, logo, *layout["logo"])
    painter.end()

    samples = {
        key: [v for line in layout[key]["lines"]
              for v in _backing(image, [line[1], line[4], line[3], line[5]])]
        for key in texts
    }
    ink = colours["text"]
    if ink is None:
        every = [v for values in samples.values() for v in values]
        ink = QColor(
            "#ffffff"
            if min(_contrast(1.0, v) for v in every)
            >= min(_contrast(0.0, v) for v in every)
            else "#000000"
        )
    report = {}
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.TextAntialiasing)
    for key in texts:
        block = layout[key]
        painter.setFont(_font(block["size"], block["bold"]))
        painter.setPen(ink)
        for line, left, baseline, _advance, _top, _step in block["lines"]:
            painter.drawText(QPointF(left, baseline), line)
        large = block["size"] >= (18.66 if block["bold"] else 24)
        worst = min(_contrast(_luminance(ink), v) for v in samples[key])
        report[key] = (worst, 3.0 if large else 4.5)
    if "cta" in layout:
        cta = layout["cta"]
        x, y, w, h = cta["box"]
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colours["accent"])
        painter.drawRoundedRect(QRectF(x, y, w, h), h * 0.25, h * 0.25)
        label = QColor(_on(colours["accent"]))
        font = _font(cta["size"], True)
        metrics = QFontMetricsF(font)
        painter.setFont(font)
        painter.setPen(label)
        painter.drawText(
            QPointF(
                x + (w - metrics.horizontalAdvance(cta["text"])) / 2,
                y + (h - metrics.ascent() - metrics.descent()) / 2 + metrics.ascent(),
            ),
            cta["text"],
        )
        report["cta"] = (
            _contrast(_luminance(label), _luminance(colours["accent"])),
            3.0 if cta["size"] >= 18.66 else 4.5,
        )
    painter.end()
    return image, report


def _picture(value, key):
    path = _abspath(value, key)
    if not os.path.isfile(path):
        raise OpError("{0}: no file at {1}".format(key, path), kind="not_found")
    image = QImage(path)
    if image.isNull():
        raise OpError("{0}: {1} is not a readable image".format(key, path))
    return image


def _brand(params):
    given = params.get("colours") or {}
    if not isinstance(given, dict) or set(given) - {"primary", "accent", "text"}:
        raise OpError("colours takes primary, accent and text")
    colours = {
        "primary": _qcolour(given.get("primary") or "#14213d", "primary"),
        "accent": _qcolour(given.get("accent") or "#fca311", "accent"),
        "text": None,
    }
    if given.get("text"):
        colours["text"] = _qcolour(given["text"], "text")
    background = params.get("background")
    if background is None:
        return colours, colours["primary"]
    if isinstance(background, str) and QColor(background.strip()).isValid():
        return colours, _qcolour(background.strip(), "background")
    return colours, _picture(background, "background")


@op("ad_set", timeout=180, mutates=True)
def ad_set(params):
    folder = _abspath(params.get("folder"), "folder")
    if os.path.exists(folder) and not os.path.isdir(folder):
        raise OpError("folder: {0} is a file".format(folder))
    name = str(params.get("name") or "ad")
    if not re.fullmatch(r"[\w\-]{1,60}", name):
        raise OpError("name is letters, digits, - and _")
    sizes = _sizes(params.get("sizes"))
    variants = _variants(params)
    colours, background = _brand(params)
    logo = _picture(params["logo"], "logo") if params.get("logo") else None
    overwrite = _as_bool(params.get("overwrite") or False, "overwrite")

    # Lay out every ad and check every file before writing the first one.
    jobs = []
    for variant, texts in variants:
        for size_name, width, height in sizes:
            path = os.path.join(
                folder,
                "_".join(p for p in (name, size_name, variant) if p) + ".png",
            )
            _guard_overwrite(path, {"overwrite": overwrite})
            layout = _layout(size_name, width, height, texts, logo)
            jobs.append((path, variant, size_name, width, height, layout))
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        raise OpError("Cannot create folder {0}: {1}".format(folder, exc))

    files, low, small = [], [], []
    for path, variant, size_name, width, height, layout in jobs:
        image, report = _render(width, height, layout, logo, background, colours)
        if not image.save(path, "PNG"):
            raise OpError("Could not write {0}".format(path))
        entry = {
            "path": path,
            "size": size_name,
            "width": width,
            "height": height,
            "headline_px": layout["headline"]["size"],
            "boxes": {
                key: [
                    round(v, 1)
                    for v in (value if key == "logo" else value["box"])
                ]
                for key, value in layout.items()
            },
            "contrast": {k: round(v[0], 2) for k, v in report.items()},
        }
        if variant:
            entry["variant"] = variant
        files.append(entry)
        small += [
            {"path": path, "element": k, "px": v["size"]}
            for k, v in layout.items()
            if k != "logo" and v["size"] < 10
        ]
        low += [
            {"path": path, "element": k, "ratio": round(v[0], 2), "needs": v[1]}
            for k, v in report.items()
            if v[0] < v[1]
        ]
    result = {"files": files, "low_contrast": low}
    if small:  # unreadable at 1x: shorten the text or drop it for that size
        result["tiny_text"] = small
    return result
