"""Story operations: storyboard sheets, timelines / Gantt charts, book covers.

Each one creates new documents. Text and boxes are editable vector shapes;
pictures and backgrounds are paint layers. Layout is in document pixels.
"""

import datetime
import math
import os
import re
from xml.sax.saxutils import escape

from . import imaging
from .compat import QColor, QFont, QFontMetricsF, QImage, QPainter, QRect, QRectF
from .ops import (
    OpError,
    NO_START,
    _abspath,
    _arg,
    _as_bool,
    _as_float,
    _as_int,
    _documents,
    _krita,
    _repaint,
    op,
)

_INK = "#151515"
_GREY = "#5f6368"
_PALETTE = ["#2f6db5", "#d9731a", "#2e8b57", "#8e4fb0", "#c0392b", "#1a8a99"]


# --------------------------------------------------------------------------
# input
# --------------------------------------------------------------------------


def _num(value, key, low, high):
    if isinstance(value, bool):
        raise OpError("{0} must be a number, got {1!r}".format(key, value))
    number = _as_float(value, key)
    if not math.isfinite(number) or not low <= number <= high:
        raise OpError(
            "{0} must be between {1:g} and {2:g}, got {3!r}".format(key, low, high, value)
        )
    return number


def _str(value, key, limit=2000):
    """Text that XML accepts; "" when not given."""
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    text = re.sub("[^\n\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", text).strip()
    if len(text) > limit:
        raise OpError("{0} is longer than {1} characters".format(key, limit))
    return text


def _list(params, key, limit):
    items = params.get(key)
    if not isinstance(items, list) or not items:
        raise OpError("{0} must be a non-empty list".format(key))
    if len(items) > limit:
        raise OpError("{0} has {1} entries; the limit is {2}".format(key, len(items), limit))
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise OpError("{0}[{1}] must be an object".format(key, i))
    return items


def _choice(params, key, default, choices):
    value = str(_arg(params, key, default)).lower()
    if value not in choices:
        raise OpError("{0} must be one of {1}".format(key, ", ".join(choices)))
    return value


def _colour(value, default):
    if value is None:
        return default
    colour = imaging.parse_color(value)
    return colour.name()


def _load_image(path, key):
    path = _abspath(path, key)
    if not os.path.isfile(path):
        raise OpError("{0}: no file at {1}".format(key, path), kind="not_found")
    image = QImage(path)
    if image.isNull():
        raise OpError("{0}: {1} is not a readable image".format(key, path))
    return image


def _name(params, default):
    name = _str(_arg(params, "name", default), "name", 120)
    if not name or "\n" in name:
        raise OpError("name must be one non-empty line")
    return name


def _require_free(names):
    taken = set()
    for doc in _documents():
        base = os.path.basename(doc.fileName())
        taken.update((doc.name(), base, os.path.splitext(base)[0]))
    for name in names:
        if name in taken:
            raise OpError(
                "A document named {0!r} is already open; pass another name.".format(name),
                kind="exists",
            )


# --------------------------------------------------------------------------
# text and shapes
# --------------------------------------------------------------------------


def _measure(size, bold=False):
    font = QFont("Arial")
    font.setPixelSize(100)
    font.setBold(bold)
    metrics = QFontMetricsF(font)

    def measure(text):
        # Krita draws CJK and emoji from fallback fonts a full em wide, whatever
        # Qt reports for Arial.
        wide = sum(1 for char in text if ord(char) > 0x2E7F)
        if wide:
            text = "".join(char for char in text if ord(char) <= 0x2E7F)
        return (metrics.horizontalAdvance(text) / 100.0 + wide * 1.02) * size

    return measure


def _wrap(text, width, size, bold=False, max_lines=None):
    """(lines, truncated): greedy wrap; over-long words break anywhere."""
    if not text:
        return [], False
    if max_lines is not None and max_lines < 1:
        return [], True
    measure = _measure(size, bold)
    lines = []
    for paragraph in text.split("\n"):
        line = ""
        for word in paragraph.split():
            trial = line + " " + word if line else word
            if measure(trial) <= width:
                line = trial
                continue
            if line:
                lines.append(line)
                line = ""
            for char in word:
                if line and measure(line + char) > width:
                    carry = len(line) > 1 and char in NO_START
                    lines.append(line[:-1] if carry else line)
                    line = line[-1] if carry else ""
                line += char
        lines.append(line)
        if max_lines is not None and len(lines) > max_lines:
            break
    if max_lines is None or len(lines) <= max_lines:
        return lines, False
    lines = lines[:max_lines]
    last = lines[-1].rstrip()
    while last and measure(last + "\u2026") > width:
        last = last[:-1]
    lines[-1] = last + "\u2026"
    return lines, True


def _text(lines, x, y, size, colour=_INK, anchor="start", bold=False, italic=False,
          name=None, leading=1.25, transform=None):
    """One editable <text>; y is the top of the first line."""
    spans = "".join(
        '<tspan x="%.2f" y="%.2f">%s</tspan>'
        % (x, y + size * (0.9 + leading * i), escape(line))
        for i, line in enumerate(lines)
        if line
    )
    if not spans:
        return ""
    return (
        '<text%s font-family="Arial" font-size="%.2f" text-anchor="%s" '
        'font-weight="%s" font-style="%s" fill="%s"%s>%s</text>'
        % (
            ' id="%s"' % name if name else "",
            size,
            anchor,
            "bold" if bold else "normal",
            "italic" if italic else "normal",
            colour,
            ' transform="%s"' % transform if transform else "",
            spans,
        )
    )


def _box(x, y, w, h, fill="none", stroke="none", width=1.0, name=None,
         opacity=1.0, dash=None):
    return (
        '<rect%s x="%.2f" y="%.2f" width="%.2f" height="%.2f" fill="%s" '
        'fill-opacity="%.2f" stroke="%s" stroke-width="%.2f"%s/>'
        % (
            ' id="%s"' % name if name else "",
            x, y, w, h, fill, opacity, stroke, width,
            ' stroke-dasharray="%s"' % dash if dash else "",
        )
    )


def _line(x1, y1, x2, y2, colour, width):
    return (
        '<path d="M %.2f %.2f L %.2f %.2f" fill="none" stroke="%s" stroke-width="%.2f"/>'
        % (x1, y1, x2, y2, colour, width)
    )


# --------------------------------------------------------------------------
# documents and layers
# --------------------------------------------------------------------------


def _new_doc(name, width, height, dpi, colour):
    krita = _krita()
    doc = krita.createDocument(width, height, name, "RGBA", "U8", "", float(dpi))
    if doc is None:
        raise OpError("Krita could not create a {0}x{1} document.".format(width, height))
    doc.setBatchmode(True)
    node = doc.activeNode() or doc.rootNode().childNodes()[0]
    node.setName("Background")
    image = QImage(width, height, QImage.Format_ARGB32)
    image.fill(QColor(colour))
    imaging.write_node_image(node, QRect(0, 0, width, height), image)
    window = krita.activeWindow()
    if window is not None:
        window.addView(doc)
    return doc


def _paint(doc, name, image=None):
    node = doc.createNode(name, "paintlayer")
    doc.rootNode().addChildNode(node, None)
    if image is not None:
        imaging.write_node_image(node, QRect(0, 0, doc.width(), doc.height()), image)
    return node


def _vector(doc, name, parts, visible=True):
    node = doc.createVectorLayer(name)
    doc.rootNode().addChildNode(node, None)
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="%.6fpt" height="%.6fpt" '
        'viewBox="0 0 %d %d">%s</svg>'
        % (
            doc.width() * 72.0 / doc.xRes(),
            doc.height() * 72.0 / doc.yRes(),
            doc.width(),
            doc.height(),
            "".join(parts),
        )
    )
    if not node.addShapesFromSvg(svg):
        raise OpError("Krita parsed no shapes for layer {0!r}.".format(name))
    if not visible:
        node.setVisible(False)
    return node


def _canvas(width, height):
    image = QImage(width, height, QImage.Format_ARGB32)
    image.fill(0)
    return image


def _draw_picture(painter, picture, x, y, w, h, cover):
    pw, ph = float(picture.width()), float(picture.height())
    if cover:
        scale = max(w / pw, h / ph)
        source = QRectF((pw - w / scale) / 2, (ph - h / scale) / 2, w / scale, h / scale)
        target = QRectF(x, y, w, h)
    else:
        scale = min(w / pw, h / ph)
        source = QRectF(0, 0, pw, ph)
        target = QRectF(x + (w - pw * scale) / 2, y + (h - ph * scale) / 2,
                        pw * scale, ph * scale)
    painter.drawImage(target, picture, source)


def _painter(image):
    painter = QPainter(image)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    painter.setRenderHint(QPainter.Antialiasing)
    return painter


def _finish(doc, result, preview):
    doc.setModified(True)
    _repaint(doc)
    if preview:
        image = doc.projection(0, 0, doc.width(), doc.height())
        result["png_base64"] = imaging.qimage_to_png_b64(
            imaging.scale_to_fit(image, 1400)[0]
        )
    return result


# --------------------------------------------------------------------------
# storyboard
# --------------------------------------------------------------------------

_PAPER = {"a4": (210, 297), "a3": (297, 420), "letter": (215.9, 279.4)}


def _aspect(value):
    if isinstance(value, str) and ":" in value:
        left, _, right = value.partition(":")
        value = _num(left, "aspect", 0.01, 1000) / _num(right, "aspect", 0.01, 1000)
    return _num(value, "aspect", 0.2, 5)


def _clock(seconds):
    tenths = int(round(seconds * 10))
    hours, rest = divmod(tenths, 36000)
    minutes, rest = divmod(rest, 600)
    secs = "%02d" % (rest // 10) + (".%d" % (rest % 10) if rest % 10 else "")
    if hours:
        return "%d:%02d:%s" % (hours, minutes, secs)
    return "%d:%s" % (minutes, secs)


@op("storyboard_sheet", timeout=180.0, mutates=True)
def op_storyboard_sheet(params):
    items = _list(params, "frames", 120)
    name = _name(params, "storyboard")
    title = _str(params.get("title"), "title", 200).replace("\n", " ")
    columns = _as_int(_arg(params, "columns", 3), "columns")
    rows = _as_int(_arg(params, "rows", 2), "rows")
    if not (1 <= columns <= 6 and 1 <= rows <= 6):
        raise OpError("columns and rows must be between 1 and 6")
    aspect = _aspect(_arg(params, "aspect", "16:9"))
    paper = _choice(params, "paper", "a4", ("a4", "a3", "letter"))
    orientation = _choice(params, "orientation", "landscape", ("landscape", "portrait"))
    cover = _choice(params, "fit", "contain", ("contain", "cover")) == "cover"
    dpi = _as_int(_arg(params, "dpi", 150), "dpi")
    if not 72 <= dpi <= 300:
        raise OpError("dpi must be between 72 and 300")
    preview = _as_bool(_arg(params, "preview", True), "preview")

    frames, total = [], 0.0
    for i, item in enumerate(items):
        key = "frames[{0}]".format(i)
        duration = item.get("duration")
        if duration is not None:
            duration = _num(duration, key + ".duration (seconds)", 0, 86400)
            total += duration
        frames.append({
            "shot": _str(item.get("shot"), key + ".shot", 40).replace("\n", " ")
            or str(i + 1),
            "type": _str(item.get("type"), key + ".type", 120).replace("\n", " "),
            "action": _str(item.get("action"), key + ".action"),
            "dialogue": _str(item.get("dialogue"), key + ".dialogue"),
            "duration": duration,
            "total": total,
            "image": _load_image(item["image"], key + ".image")
            if item.get("image") else None,
        })

    mm = dpi / 25.4
    short, long_ = _PAPER[paper]
    pw, ph = (long_, short) if orientation == "landscape" else (short, long_)
    width, height = int(round(pw * mm)), int(round(ph * mm))
    margin, gap, header = 10 * mm, 5 * mm, 10 * mm
    head_size, note_size, title_size = 3.2 * mm, 2.9 * mm, 5 * mm
    label_h, line_h = head_size * 1.6, note_size * 1.25
    cell_w = (width - 2 * margin - (columns - 1) * gap) / columns
    cell_h = (height - 2 * margin - header - (rows - 1) * gap) / rows
    frame_h = min(cell_w / aspect, cell_h - label_h - 3.4 * line_h)
    frame_w = frame_h * aspect
    if frame_h < 12 * mm or frame_w < 20 * mm:
        raise OpError("This grid leaves no room for the frames: use fewer rows/columns "
                      "or a bigger paper.")

    per_page = columns * rows
    pages = (len(frames) + per_page - 1) // per_page
    names = [name] if pages == 1 else ["%s-p%d" % (name, p + 1) for p in range(pages)]
    _require_free(names)

    truncated, documents, first = [], [], None
    for page, doc_name in enumerate(names):
        parts = []
        right = "Page %d/%d" % (page + 1, pages)
        if any(f["duration"] is not None for f in frames):
            right += " | Running time " + _clock(total)
        room = width - 2 * margin - _measure(head_size)(right) - gap
        parts.append(_text(_wrap(title, room, title_size, True, 1)[0], margin, margin,
                           title_size, bold=True, name="title"))
        parts.append(_text([right], width - margin, margin + 1.5 * mm, head_size,
                           _GREY, "end", name="page"))
        pictures = None
        for slot, frame in enumerate(frames[page * per_page:(page + 1) * per_page]):
            row, column = divmod(slot, columns)
            cx = margin + column * (cell_w + gap)
            cy = margin + header + row * (cell_h + gap)
            fx, fy = cx + (cell_w - frame_w) / 2, cy + label_h
            tag = "shot-%d" % (page * per_page + slot + 1)
            cut = False

            timing = ""
            if frame["duration"] is not None:
                timing = "%gs | %s" % (round(frame["duration"], 1), _clock(frame["total"]))
            head = " \u00b7 ".join(v for v in (frame["shot"], frame["type"]) if v)
            room = frame_w - _measure(head_size)(timing) - 2 * mm
            head_lines, was_cut = _wrap(head, room, head_size, True, 1)
            cut |= was_cut
            parts.append(_box(fx, fy, frame_w, frame_h, stroke=_INK,
                              width=0.35 * mm, name=tag + "-frame"))
            parts.append(_text(head_lines, fx, cy + 0.2 * mm, head_size, bold=True,
                               name=tag + "-head"))
            parts.append(_text([timing], fx + frame_w, cy + 0.2 * mm, head_size, _GREY,
                               "end", name=tag + "-time"))

            top = fy + frame_h + 1.2 * mm
            count = int((cy + cell_h - top) / line_h)
            action = _wrap(frame["action"], frame_w, note_size)[0]
            dialogue = _wrap(frame["dialogue"], frame_w, note_size)[0]
            if len(action) + len(dialogue) > count:
                keep = max(0, min(len(action), count - min(len(dialogue), count // 2)))
                action, _ = _wrap(frame["action"], frame_w, note_size, False, keep)
                dialogue, _ = _wrap(frame["dialogue"], frame_w, note_size, False,
                                    count - len(action))
                cut = True
            parts.append(_text(action, fx, top, note_size, name=tag + "-action"))
            parts.append(_text(dialogue, fx, top + len(action) * line_h, note_size,
                               "#1d4e89", italic=True, name=tag + "-dialogue"))
            if cut:
                truncated.append(frame["shot"])

            if frame["image"] is not None:
                if pictures is None:
                    pictures = _canvas(width, height)
                    painter = _painter(pictures)
                _draw_picture(painter, frame["image"], fx, fy, frame_w, frame_h, cover)

        doc = _new_doc(doc_name, width, height, dpi, "#ffffff")
        if pictures is not None:
            painter.end()
            _paint(doc, "Images", pictures)
        _paint(doc, "Sketch")
        _vector(doc, "Storyboard", parts)
        documents.append(doc_name)
        if page == 0:
            first = doc
        else:
            doc.setModified(True)
            _repaint(doc)

    result = {
        "documents": documents,
        "pages": pages,
        "frames": len(frames),
        "page_size": {"width": width, "height": height, "dpi": dpi},
        "frame_size": {"width": round(frame_w), "height": round(frame_h)},
        "total_seconds": round(total, 3),
        "running_time": _clock(total),
        "truncated_shots": truncated,
    }
    return _finish(first, result, preview)


# --------------------------------------------------------------------------
# timeline and Gantt chart
# --------------------------------------------------------------------------


def _when(value, key):
    """("date", day ordinal) or ("number", value)."""
    if isinstance(value, (int, float)):
        return "number", _num(value, key, -1e12, 1e12)
    match = re.match(r"^\s*(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?\s*$", str(value))
    if match:
        year, month, day = (int(v) if v else 1 for v in match.groups())
        try:
            return "date", datetime.date(year, month, day).toordinal()
        except ValueError:
            pass
    raise OpError(
        "{0} must be YYYY, YYYY-MM, YYYY-MM-DD or a plain number, got {1!r}".format(
            key, value))


def _one_kind(kinds):
    if len(kinds) > 1:
        raise OpError("Do not mix dates and plain numbers on one axis; write "
                      "years as strings, e.g. \"1971\".")


def _horizontal(events, width, unit, proportional):
    """Flag layout. Placing right to left, each flag takes the lane above every
    flag it reaches over, so no label or leader ever crosses another label."""
    margin, box, gap = 40 * unit, 230 * unit, 10 * unit
    x0, span = margin, width - 2 * margin - box
    count = len(events)
    if proportional:
        low, high = events[0]["at"], events[-1]["at"]
    for i, event in enumerate(events):
        if count == 1 or (proportional and high == low):
            event["x"] = (width - box) / 2
        elif proportional:
            event["x"] = x0 + span * (event["at"] - low) / (high - low)
        else:
            event["x"] = x0 + span * i / (count - 1)
    placed = ([], [])
    for i in range(count - 1, -1, -1):
        event = events[i]
        best = None
        for side in (i % 2, 1 - i % 2):
            lane = 1 + max(
                [l for x, l in placed[side] if x < event["x"] + box + gap], default=-1)
            if best is None or lane < best[1]:
                best = (side, lane)
        event["side"], event["lane"] = best
        placed[best[0]].append((event["x"], best[1]))
    offsets = []
    for side in (0, 1):
        heights = [0.0] * (1 + max([l for _, l in placed[side]], default=-1))
        for event in events:
            if event["side"] == side:
                heights[event["lane"]] = max(heights[event["lane"]], event["h"])
        edge, starts = 28 * unit, []
        for tall in heights:
            starts.append(edge)
            edge += tall + gap
        offsets.append((starts, edge))
    return offsets


@op("timeline", timeout=180.0, mutates=True)
def op_timeline(params):
    if bool(params.get("events")) == bool(params.get("tasks")):
        raise OpError("Give either events (timeline) or tasks (Gantt chart).")
    name = _name(params, "timeline")
    title = _str(params.get("title"), "title", 200).replace("\n", " ")
    dpi = _as_int(_arg(params, "dpi", 150), "dpi")
    if not 72 <= dpi <= 300:
        raise OpError("dpi must be between 72 and 300")
    width = params.get("width")
    if width is not None:
        width = int(_num(width, "width", 800, 8000))
    preview = _as_bool(_arg(params, "preview", True), "preview")
    _require_free([name])
    build = _gantt if params.get("tasks") else _events
    height, width, parts, result = build(params, title, width, dpi / 150.0)
    if height > 30000 or width * height > 6e7:
        raise OpError("The chart would be {0}x{1} px. Split it, or lower dpi.".format(
            width, height))
    doc = _new_doc(name, width, height, dpi, "#ffffff")
    _vector(doc, "Timeline", parts)
    result.update({"document": name, "width": width, "height": height})
    return _finish(doc, result, preview)


def _events(params, title, width, unit):
    items = _list(params, "events", 300)
    wanted = _choice(params, "orientation", "auto", ("auto", "horizontal", "vertical"))
    spacing = _choice(params, "spacing", "proportional", ("proportional", "even"))
    events, kinds = [], set()
    for i, item in enumerate(items):
        key = "events[{0}]".format(i)
        label = _str(item.get("label"), key + ".label", 500)
        if not label:
            raise OpError(key + ".label must not be empty")
        event = {"label": label, "note": _str(item.get("note"), key + ".note"),
                 "date": "", "at": i}
        date = item.get("date")
        if date is not None and date != "":
            kind, event["at"] = _when(date, key + ".date")
            kinds.add(kind)
            event["date"] = _str(date, key + ".date", 40)
        events.append(event)
    dated = sum(1 for e in events if e["date"])
    if dated and dated != len(events):
        raise OpError("Give every event a date, or none (plain order).")
    _one_kind(kinds)
    events.sort(key=lambda e: e["at"])
    proportional = bool(dated) and spacing == "proportional"

    size, small = 17 * unit, 14 * unit
    margin, title_size = 40 * unit, 30 * unit
    head = margin + (title_size * 1.8 if title else 0)
    truncated = []

    def body(event, room):
        date = _wrap(event["date"], room, size, True, 1)[0]
        label, cut_a = _wrap(event["label"], room, size, False, 4)
        note, cut_b = _wrap(event["note"], room, small, False, 3)
        if cut_a or cut_b:
            truncated.append(event["label"][:40])
        event["lines"] = (date, label, note)
        event["h"] = (len(date) + len(label)) * size * 1.25 + len(note) * small * 1.25 \
            + 8 * unit

    def block(event, x, y, colour, tag):
        date, label, note = event["lines"]
        y += 4 * unit
        out = [_text(date, x, y, size, colour, bold=True, name=tag + "-date")]
        y += len(date) * size * 1.25
        out.append(_text(label, x, y, size, name=tag + "-label"))
        y += len(label) * size * 1.25
        out.append(_text(note, x, y, small, _GREY, name=tag + "-note"))
        return "".join(out)

    orientation = wanted
    offsets = None
    if wanted != "vertical":
        wide = width or 1754
        for event in events:
            body(event, 214 * unit)
        if wide < 310 * unit:
            raise OpError("width is too small for this dpi")
        offsets = _horizontal(events, wide, unit, proportional)
        height = int(math.ceil(head + offsets[0][1] + offsets[1][1] + margin))
        orientation = "horizontal"
        if wanted == "auto" and (len(events) > 30 or height > wide * 1.2):
            orientation = "vertical"

    parts = []
    if orientation == "horizontal":
        width = wide
        axis = head + offsets[0][1]
        parts.append(_line(margin / 2, axis, width - margin / 2, axis, _INK, 3 * unit))
        leaders, labels = [], []
        for i, event in enumerate(events):
            side, x = event["side"], event["x"]
            edge = offsets[side][0][event["lane"]]
            colour = _PALETTE[i % len(_PALETTE)]
            if side == 0:
                top = axis - edge - event["h"]
                far = top
            else:
                top = axis + edge
                far = top + event["h"]
            leaders.append(_line(x, axis, x, far, colour, 1.5 * unit))
            leaders.append('<circle cx="%.2f" cy="%.2f" r="%.2f" fill="%s"/>'
                           % (x, axis, 6 * unit, colour))
            labels.append(block(event, x + 8 * unit, top, colour, "event-%d" % (i + 1)))
        parts += leaders + labels
    else:
        width = width or 1200
        truncated.clear()
        probe = _measure(size, True)
        date_w = min(max(probe(e["date"]) for e in events), 220 * unit)
        axis = margin + date_w + (18 * unit if dated else 0)
        room = min(width - axis - 24 * unit - margin, 800 * unit)
        if room < 150 * unit:
            raise OpError("width is too small for this dpi")
        y, centres, labels = head, [], []
        for i, event in enumerate(events):
            date = event["date"]
            event["date"] = ""
            body(event, room)
            colour = _PALETTE[i % len(_PALETTE)]
            centre = y + 4 * unit + size * 0.6
            centres.append((centre, colour))
            labels.append(_text(_wrap(date, date_w, size, True, 1)[0], axis - 18 * unit,
                                y + 4 * unit, size, colour, "end", True,
                                name="event-%d-date" % (i + 1)))
            labels.append(block(event, axis + 24 * unit, y, colour, "event-%d" % (i + 1)))
            y += event["h"] + 14 * unit
        height = int(math.ceil(y + margin))
        parts.append(_line(axis, head, axis, y, _INK, 3 * unit))
        parts += ['<circle cx="%.2f" cy="%.2f" r="%.2f" fill="%s"/>'
                  % (axis, c, 6 * unit, colour) for c, colour in centres]
        parts += labels
        proportional = False

    if title:
        parts.append(_text(_wrap(title, width - 2 * margin, title_size, True, 1)[0],
                           margin, margin / 2, title_size, bold=True, name="title"))
    return height, width, parts, {
        "mode": "events",
        "orientation": orientation,
        "spacing": "proportional" if proportional else "even",
        "events": len(events),
        "order": [e["label"][:60] for e in events],
        "truncated": truncated,
    }


def _ticks(low, high, scale, dated, label_w):
    """[(value, label)] far enough apart that the labels cannot touch."""
    if not dated:
        raw = label_w / scale
        base = 10 ** math.floor(math.log10(raw))
        step = next(base * m for m in (1, 2, 5, 10) if base * m >= raw)
        first = math.ceil(low / step - 1e-9)
        return [(k * step, "%g" % (k * step))
                for k in range(first, int(math.floor(high / step + 1e-9)) + 1)]
    for days in (1, 2, 7, 14):
        if days * scale >= label_w:
            out = []
            for value in range(int(math.ceil(low)), int(high) + 1, days):
                date = datetime.date.fromordinal(value)
                out.append((value, "%d %s" % (date.day, date.strftime("%b"))))
            return out
    for months in (1, 2, 3, 6, 12, 24, 60, 120, 300, 600, 1200, 6000, 12000):
        if months * 30.4 * scale >= label_w:
            break
    start = datetime.date.fromordinal(int(low))
    index = (start.year * 12 + start.month - 1) // months * months
    out = []
    while index < 120000:
        year, month = divmod(index, 12)
        index += months
        if year < 1:
            continue
        date = datetime.date(year, month + 1, 1)
        if date.toordinal() > high:
            break
        if date.toordinal() >= low:
            out.append((date.toordinal(),
                        str(year) if months >= 12 else date.strftime("%b %Y")))
    return out


def _gantt(params, title, width, unit):
    items = _list(params, "tasks", 200)
    width = width or 1754
    tasks, kinds, groups = [], set(), []
    for i, item in enumerate(items):
        key = "tasks[{0}]".format(i)
        label = _str(item.get("label"), key + ".label", 500).replace("\n", " ")
        if not label:
            raise OpError(key + ".label must not be empty")
        if item.get("start") is None:
            raise OpError(key + ".start is required")
        kind, start = _when(item["start"], key + ".start")
        kinds.add(kind)
        has_end = item.get("end") is not None
        if has_end == (item.get("duration") is not None):
            raise OpError(key + " needs exactly one of end or duration")
        if has_end:
            kind, end = _when(item["end"], key + ".end")
            kinds.add(kind)
            if end < start:
                raise OpError("{0}: end is before start (negative duration)".format(key))
        else:
            end = start + _num(item["duration"], key + ".duration", 0, 1e9)
            if kind == "date" and (end != int(end) or end > 3652000):
                raise OpError(key + ".duration must be a whole number of days")
        group = _str(item.get("group"), key + ".group", 100).replace("\n", " ")
        if group not in groups:
            groups.append(group)
        tasks.append({"label": label, "start": start, "end": end, "group": group})
    _one_kind(kinds)
    dated = kinds == {"date"}

    size, small = 16 * unit, 14 * unit
    margin, title_size = 40 * unit, 30 * unit
    measure = _measure(size)
    label_w = max(130 * unit, min(width * 0.3, max(
        max(measure(t["label"]) for t in tasks) + 20 * unit,
        max(_measure(size, True)(g) for g in groups) + 20 * unit)))
    for task in tasks:
        span = task["end"] - task["start"]
        if span:
            task["note"] = "%g d" % span if dated else "%g" % round(span, 3)
        elif dated:
            day = datetime.date.fromordinal(int(task["start"]))
            task["note"] = "%d %s" % (day.day, day.strftime("%b %Y"))
        else:
            task["note"] = "%g" % task["start"]
    tail = max(_measure(small)(t["note"]) for t in tasks) + 20 * unit
    left, right = margin + label_w, width - margin - tail
    if right - left < 200 * unit:
        raise OpError("width is too small for these labels")
    low = min(t["start"] for t in tasks)
    high = max(t["end"] for t in tasks)
    if high <= low:
        low, high = low - 1, high + 1
    scale = (right - left) / float(high - low)
    ticks = _ticks(low, high, scale, dated,
                   _measure(small)("00 Mmm 0000") + 14 * unit)

    head = margin + (title_size * 1.8 if title else 0) + 30 * unit
    y, rows, grouped, current, truncated = head, [], len(groups) > 1 or groups[0], None, []
    for i, task in enumerate(tasks):
        if grouped and task["group"] != current:
            current = task["group"]
            if current:
                rows.append(_text(_wrap(current, width - 2 * margin, size, True, 1)[0],
                                  margin, y + 8 * unit, size, bold=True))
                y += 32 * unit
        lines, cut = _wrap(task["label"], label_w - 14 * unit, size, False, 2)
        if cut:
            truncated.append(task["label"][:40])
        row_h = max(34 * unit, len(lines) * size * 1.25 + 12 * unit)
        colour = _PALETTE[groups.index(task["group"]) % len(_PALETTE)]
        tag = "task-%d" % (i + 1)
        mid = y + row_h / 2
        rows.append(_line(margin, y + row_h, width - margin, y + row_h, "#e4e4e4", unit))
        rows.append(_text(lines, margin, mid - len(lines) * size * 0.625, size,
                          name=tag + "-label"))
        x = left + (task["start"] - low) * scale
        if task["end"] == task["start"]:
            r = 10 * unit
            rows.append(
                '<path id="%s-milestone" d="M %.2f %.2f L %.2f %.2f L %.2f %.2f '
                'L %.2f %.2f Z" fill="%s"/>'
                % (tag, x, mid - r, x + r, mid, x, mid + r, x - r, mid, _INK))
            end = x + r
        else:
            w = max((task["end"] - task["start"]) * scale, 2 * unit)
            rows.append(_box(x, mid - 10 * unit, w, 20 * unit, fill=colour,
                             name=tag + "-bar"))
            end = x + w
        rows.append(_text([task["note"]], end + 6 * unit, mid - small * 0.6, small,
                          _GREY, name=tag + "-note"))
        y += row_h

    parts = []
    for value, label in ticks:
        x = left + (value - low) * scale
        parts.append(_line(x, head - 6 * unit, x, y, "#d5d5d5", unit))
        parts.append(_text([label], x, head - 28 * unit, small, _GREY, "middle"))
    parts.append(_line(left, head - 6 * unit, right, head - 6 * unit, _INK, 1.5 * unit))
    parts += rows
    if title:
        parts.append(_text(_wrap(title, width - 2 * margin, title_size, True, 1)[0],
                           margin, margin / 2, title_size, bold=True, name="title"))
    return int(math.ceil(y + margin)), width, parts, {
        "mode": "gantt",
        "tasks": len(tasks),
        "milestones": sum(1 for t in tasks if t["end"] == t["start"]),
        "span": round(max(t["end"] for t in tasks) - min(t["start"] for t in tasks), 3),
        "unit": "days" if dated else "units",
        "chart": {"left": round(left, 1), "right": round(right, 1)},
        "truncated": truncated,
    }


# --------------------------------------------------------------------------
# book cover
# --------------------------------------------------------------------------

_TRIMS = {
    "5x8": (127.0, 203.2), "5.5x8.5": (139.7, 215.9), "6x9": (152.4, 228.6),
    "8.5x11": (215.9, 279.4), "a5": (148.0, 210.0), "a4": (210.0, 297.0),
    "b5": (176.0, 250.0), "b-format": (129.0, 198.0),
}


def _fit(text, width, height, size, floor, bold=False, max_lines=6):
    """Largest size <= `size` at which the text fits the box without breaking a
    word: (lines, size, truncated)."""
    words = text.split()
    while True:
        lines, _ = _wrap(text, width, size, bold)
        measure = _measure(size, bold)
        if (len(lines) <= max_lines and len(lines) * size * 1.2 <= height
                and all(measure(w) <= width for w in words)):
            return lines, size, False
        if size <= floor:
            count = max(0, min(max_lines, int(height / (size * 1.2))))
            lines, cut = _wrap(text, width, size, bold, count)
            return lines, size, cut
        size = max(floor, size * 0.93)


@op("book_cover", timeout=180.0, mutates=True)
def op_book_cover(params):
    name = _name(params, "book-cover")
    title = _str(params.get("title"), "title", 300)
    if not title:
        raise OpError("title must not be empty")
    subtitle = _str(params.get("subtitle"), "subtitle", 300)
    author = _str(params.get("author"), "author", 200)
    blurb = _str(params.get("back_text"), "back_text", 4000)
    spine_text = params.get("spine_text")
    if spine_text is None:
        spine_text = " \u00b7 ".join(v for v in (title, author) if v)
    spine_text = _str(spine_text, "spine_text", 600).replace("\n", " ")

    preset = _choice(params, "trim", "6x9", tuple(sorted(_TRIMS)))
    trim_w = _num(_arg(params, "trim_width_mm", _TRIMS[preset][0]), "trim_width_mm", 50, 450)
    trim_h = _num(_arg(params, "trim_height_mm", _TRIMS[preset][1]), "trim_height_mm", 50, 500)
    pages = params.get("pages")
    if pages is not None:
        pages = int(_num(pages, "pages", 1, 3000))
    sheet = _num(_arg(params, "paper_thickness_mm", 0.1144), "paper_thickness_mm", 0.02, 1)
    spine = params.get("spine_mm")
    if spine is not None:
        spine = _num(spine, "spine_mm", 0, 200)
    elif pages is not None:
        spine = math.ceil(pages / 2.0) * sheet
    else:
        raise OpError("Give pages (with paper_thickness_mm) or spine_mm.")
    bleed = _num(_arg(params, "bleed_mm", 3.175), "bleed_mm", 0, 20)
    safe = _num(_arg(params, "safe_mm", 6.35), "safe_mm", 0, 25)
    dpi = _as_int(_arg(params, "dpi", 300), "dpi")
    if not 72 <= dpi <= 600:
        raise OpError("dpi must be between 72 and 600")
    background = _colour(params.get("background"), "#1f3a5f")
    c = QColor(background)
    dark = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue() < 140
    ink = _colour(params.get("color"), "#ffffff" if dark else _INK)
    front = _load_image(params["front_image"], "front_image") \
        if params.get("front_image") else None
    back = _load_image(params["back_image"], "back_image") \
        if params.get("back_image") else None
    barcode = _as_bool(_arg(params, "barcode", False), "barcode")
    show = _as_bool(_arg(params, "show_guides", False), "show_guides")
    preview = _as_bool(_arg(params, "preview", True), "preview")

    mm = dpi / 25.4
    pt = dpi / 72.0
    width = int(round((2 * bleed + 2 * trim_w + spine) * mm))
    height = int(round((2 * bleed + trim_h) * mm))
    if width * height > 1e8:
        raise OpError("The cover would be {0}x{1} px; lower dpi.".format(width, height))
    _require_free([name])

    b, s = bleed * mm, safe * mm
    spine_left = (bleed + trim_w) * mm
    spine_right = spine_left + spine * mm
    front_right = spine_right + trim_w * mm
    bottom = (bleed + trim_h) * mm
    warnings, parts = [], []

    # front
    fx, fw = spine_right + s, front_right - spine_right - 2 * s
    top, tall = b + s, trim_h * mm - 2 * s
    middle = fx + fw / 2
    title_lines, title_size, cut = _fit(
        title, fw, tall * 0.4, max(12 * pt, fw * 0.13), 12 * pt, True, 5)
    if cut:
        warnings.append("title did not fit and was truncated")
    y = top + tall * 0.07
    title_h = len(title_lines) * title_size * 1.2
    sub_lines, sub_size, cut = _fit(
        subtitle, fw, tall * 0.15, max(9 * pt, title_size * 0.45), 9 * pt, False, 3)
    if cut:
        warnings.append("subtitle was truncated")
    block_h = title_h + (sub_size + len(sub_lines) * sub_size * 1.2 if sub_lines else 0)
    author_lines, author_size, cut = _fit(
        author, fw, tall * 0.12, max(9 * pt, fw * 0.065), 9 * pt, False, 2)
    if cut:
        warnings.append("author was truncated")
    author_h = len(author_lines) * author_size * 1.2
    author_y = top + tall - author_h
    if front is not None:
        pad = min(s, 4 * mm)
        parts.append(_box(spine_right, y - pad, width - spine_right, block_h + 2 * pad,
                          fill=background, opacity=0.65, name="title-band"))
        if author_lines:
            parts.append(_box(spine_right, author_y - pad, width - spine_right,
                              author_h + 2 * pad, fill=background, opacity=0.65,
                              name="author-band"))
    parts.append(_text(title_lines, middle, y, title_size, ink, "middle", True,
                       name="front-title", leading=1.2))
    if sub_lines:
        parts.append(_text(sub_lines, middle, y + title_h + sub_size, sub_size, ink,
                           "middle", italic=True, name="front-subtitle", leading=1.2))
    parts.append(_text(author_lines, middle, author_y, author_size, ink, "middle",
                       name="front-author", leading=1.2))

    # back
    bx, bw = b + s, spine_left - b - 2 * s
    low = bottom - s
    code = None
    if barcode:
        cw, ch = 50.8 * mm, 30.5 * mm
        if cw <= bw and ch <= tall:
            code = (bx + bw - cw, low - ch, cw, ch)
            low = code[1] - 5 * mm
        else:
            warnings.append("the back cover is too small for a barcode box")
    if blurb:
        lines, size, cut = _fit(blurb, bw, max(0, low - top), 11 * pt, 7.5 * pt, False, 200)
        if cut:
            warnings.append("back_text did not fit and was truncated")
        if back is not None and lines:
            pad = 3 * mm
            parts.append(_box(bx - pad, top - pad, bw + 2 * pad,
                              len(lines) * size * 1.25 + 2 * pad, fill=background,
                              opacity=0.72, name="back-band"))
        parts.append(_text(lines, bx, top, size, ink, name="back-text"))
    if code:
        parts.append(_box(*code, fill="#ffffff", name="barcode-box"))

    # spine: reads top to bottom
    side = min(1.6 * mm, spine * mm * 0.15)
    size = min((spine * mm - 2 * side), 24 * pt)
    spine_done = False
    if spine_text:
        if size < 5 * pt:
            warnings.append(
                "spine is {0:.1f} mm: too thin for text, left blank".format(spine))
        else:
            room = trim_h * mm - 2 * s
            natural = _measure(size, True)(spine_text)
            if natural > room:
                size = max(5 * pt, size * room / natural)
            lines, cut = _wrap(spine_text, room, size, True, 1)
            if cut:
                warnings.append("spine_text was truncated")
            parts.append(_text(
                lines, 0, -size * 0.55, size, ink, "middle", True, name="spine-text",
                transform="translate(%.2f %.2f) rotate(90)"
                % ((spine_left + spine_right) / 2, b + trim_h * mm / 2)))
            spine_done = True
            if pages is not None and pages < 79:
                warnings.append("many printers disallow spine text under 79 pages")

    doc = _new_doc(name, width, height, dpi, background)
    if front is not None or back is not None:
        art = _canvas(width, height)
        painter = _painter(art)
        if back is not None:
            _draw_picture(painter, back, 0, 0, spine_left, height, True)
        if front is not None:
            _draw_picture(painter, front, spine_right, 0, width - spine_right, height, True)
        painter.end()
        _paint(doc, "Art", art)
    _vector(doc, "Cover text", parts)

    thin = max(1.0, 0.25 * mm)
    guides = [_box(b, b, front_right - b, bottom - b, stroke="#ff2d55", width=thin,
                   name="trim")]
    for x in (spine_left, spine_right):
        guides.append(_line(x, 0, x, height, "#00b7ff", thin))
    for x, w in ((bx, bw), (fx, fw)):
        guides.append(_box(x, top, w, tall, stroke="#34c759", width=thin, name="safe",
                           dash="%.1f %.1f" % (3 * mm, 2 * mm)))
    _vector(doc, "Cover guides", guides, visible=show)

    vertical = sorted({round(v, 1) for v in (
        b, b + s, spine_left - s, spine_left, spine_right, spine_right + s,
        front_right - s, front_right)})
    horizontal = sorted({round(v, 1) for v in (b, b + s, bottom - s, bottom)})
    doc.setVerticalGuides([float(v) for v in vertical])
    doc.setHorizontalGuides([float(v) for v in horizontal])
    doc.setGuidesVisible(True)

    def panel(x0, x1):
        return {"x": round(x0), "y": round(b), "width": round(x1 - x0),
                "height": round(trim_h * mm)}

    return _finish(doc, {
        "document": name,
        "width": width,
        "height": height,
        "dpi": dpi,
        "width_mm": round(2 * bleed + 2 * trim_w + spine, 3),
        "height_mm": round(2 * bleed + trim_h, 3),
        "spine_mm": round(spine, 3),
        "back": panel(b, spine_left),
        "spine": panel(spine_left, spine_right),
        "front": panel(spine_right, front_right),
        "spine_text": spine_done,
        "vertical_guides": vertical,
        "horizontal_guides": horizontal,
        "warnings": warnings,
    }, preview)
