"""Studio operations."""

import math
import os
from array import array
from collections import Counter

from . import imaging
from .compat import (QByteArray, QColor, QFont, QImage, QPainter, QRect,
                     QtCompat as Qt)
from .imaging import parse_color
from .ops import (OpError, op, _abspath, _arg, _as_bool, _as_int, _describe,
                  _ensure_parent_dir, _guard_overwrite, _krita, _parent_of,
                  _req, op_create_document, resolve_document, resolve_node)

_PALETTE = [(230, 25, 75), (60, 180, 75), (255, 225, 25), (0, 130, 200),
            (245, 130, 48), (145, 30, 180), (70, 240, 240), (240, 50, 230),
            (210, 245, 60), (250, 190, 212), (0, 128, 128), (170, 110, 40)]
_PRESETS = {"square": (1080, 1080), "story": (1080, 1920),
            "landscape": (1920, 1080), "portrait": (1080, 1350)}


def _range(params, key, default, low, high):
    value = _as_int(_arg(params, key, default), key)
    if not low <= value <= high:
        raise OpError("{0} must be between {1} and {2}".format(key, low, high))
    return value


def _rgb(value):
    c = QColor(parse_color(value))
    return c.red(), c.green(), c.blue()


def _bytes(img):
    """Tight BGRA bytes of an image."""
    img = img.convertToFormat(QImage.Format_ARGB32)
    ptr = img.constBits()
    ptr.setsize(img.width() * img.height() * 4)
    return bytes(ptr)


def _image(raw, w, h):
    return QImage(bytes(raw), w, h, w * 4, QImage.Format_ARGB32).copy()


def _merged(doc):
    if doc.width() * doc.height() > 50000000:
        raise OpError("The canvas is too large (over 50 megapixels).")
    doc.waitForDone()
    doc.refreshProjection()
    doc.waitForDone()
    return doc.projection(0, 0, doc.width(), doc.height())


def _save(img, path):
    _ensure_parent_dir(path)
    if not img.save(path):
        raise OpError("Could not write {0}".format(path))


def _dilate(mask, w, h, radius):
    """Grow a 0/1 byte mask by `radius` pixels (square), a row at a time."""
    full = (1 << (8 * w)) - 1
    rows = []
    for y in range(h):
        v = int.from_bytes(mask[y * w:y * w + w], "little")
        for _ in range(radius):
            v = (v | (v << 8) | (v >> 8)) & full
        rows.append(v)
    out = []
    for y in range(h):
        v = 0
        for other in rows[max(0, y - radius):y + radius + 1]:
            v |= other
        out.append(v.to_bytes(w, "little"))
    return bytearray(b"".join(out))


def _fill(free, w, start):
    """Scanline flood over bytes equal to 1; clears them, returns spans."""
    n, spans, stack = len(free), [], [start]
    while stack:
        i = stack.pop()
        if not free[i]:
            continue
        row = i - i % w
        left = free.rfind(0, row, i) + 1 or row
        right = free.find(0, i, row + w)
        right = row + w if right < 0 else right
        free[left:right] = bytes(right - left)
        spans.append((left, right))
        for d in (-w, w):
            a, end = left + d, right + d
            if a < 0 or end > n:
                continue
            a = free.find(1, a, end)
            while a >= 0:
                stack.append(a)
                stop = free.find(0, a, end)
                a = free.find(1, stop, end) if stop >= 0 else -1
    return spans


def _grow(out, done, allowed, frontier, w, steps):
    """Spread colours from `frontier` into allowed, uncoloured pixels."""
    n = len(done)
    for _ in range(steps):
        new = []
        for i in frontier:
            x = i % w
            # 8 neighbours, matching the square dilation used for gaps
            columns = (-1 if x else 0, 0, 1 if x < w - 1 else 0)
            for j in [i + row + dx for row in (-w, 0, w) for dx in columns]:
                if 0 <= j < n and not done[j] and allowed[j]:
                    done[j] = 1
                    out[4 * j:4 * j + 4] = out[4 * i:4 * i + 4]
                    new.append(j)
        frontier = new


@op("flat_fill", timeout=240.0, mutates=True)
def op_flat_fill(params):
    doc = resolve_document(params.get("document"))
    lines = resolve_node(doc, _req(params, "layer"))
    imaging.require_pixel_ops(lines)
    w, h = doc.width(), doc.height()
    if w * h > 60000000:
        raise OpError("flat_fill handles canvases up to 60 megapixels.")
    gap = _range(params, "gap", 0, 0, 40)
    expand = _range(params, "expand", 2, 0, 20)
    min_area = _range(params, "min_area", 20, 1, w * h)
    cut = _range(params, "threshold", 128, 1, 255)
    seeds = _arg(params, "seeds")
    if seeds is not None and (not isinstance(seeds, list) or not seeds):
        raise OpError("seeds must be a non-empty list, or omitted to fill all.")
    colors = [_rgb(c) for c in _arg(params, "colors", [])] or _PALETTE

    doc.waitForDone()
    doc.refreshProjection()
    doc.waitForDone()
    raw = bytes(lines.projectionPixelData(0, 0, w, h))
    alpha = raw[3::4]
    opaque = 0 not in alpha
    if opaque:  # scanned art on white: dark pixels are the lines
        grey = _image(raw, w, h).convertToFormat(QImage.Format_Grayscale8)
        ptr = grey.constBits()
        ptr.setsize(grey.bytesPerLine() * h)
        data, stride = bytes(ptr), grey.bytesPerLine()
        values = b"".join(data[y * stride:y * stride + w] for y in range(h))
        wall = values.translate(bytes(1 if v < cut else 0 for v in range(256)))
    else:
        wall = alpha.translate(bytes(1 if v >= cut else 0 for v in range(256)))
    if 1 not in wall:
        raise OpError("Layer {0!r} has no line pixels.".format(lines.name()))
    close = (gap + 1) // 2
    barrier = _dilate(wall, w, h, close) if close else bytearray(wall)
    free = bytearray(barrier.translate(bytes([1, 0]) + bytes(254)))

    regions = []  # (spans, rgb)
    skipped = 0
    repeats = []
    if seeds is not None:
        for k, seed in enumerate(seeds):
            if isinstance(seed, dict):
                point, color = seed.get("at"), seed.get("color")
            else:
                point, color = seed, None
            if not isinstance(point, list) or len(point) != 2:
                raise OpError("seeds[{0}] must be [x, y] or {{at, color}}".format(k))
            x, y = _as_int(point[0], "x"), _as_int(point[1], "y")
            if not (0 <= x < w and 0 <= y < h):
                raise OpError("seeds[{0}] lies outside the canvas".format(k))
            i = y * w + x
            if barrier[i]:
                raise OpError("seeds[{0}] is on a line (or within the gap "
                              "closing distance of one)".format(k))
            if not free[i]:
                skipped += 1  # same region as an earlier seed
                repeats.append(k)
                continue
            rgb = _rgb(color) if color else colors[len(regions) % len(colors)]
            regions.append((_fill(free, w, i), rgb))
    else:
        outside = _as_bool(_arg(params, "include_background", False),
                           "include_background")
        i = free.find(1)
        while i >= 0:
            spans = _fill(free, w, i)
            edge = any(a % w == 0 or b % w == 0 or a < w or b > w * h - w
                       for a, b in spans)
            if sum(b - a for a, b in spans) < min_area or (edge and not outside):
                skipped += 1
            else:
                regions.append((spans, colors[len(regions) % len(colors)]))
                if len(regions) > 2000:
                    raise OpError("Over 2000 regions; raise min_area or gap.")
            i = free.find(1, i)
    if not regions:
        raise OpError("No enclosed region found. Raise `gap`, or set "
                      "include_background.")

    out = bytearray(w * h * 4)
    done = bytearray(w * h)
    for spans, (r, g, b) in regions:
        pixel = bytes((b, g, r, 255))
        for a, z in spans:
            out[4 * a:4 * z] = pixel * (z - a)
            done[a:z] = b"\x01" * (z - a)
    frontier = []
    for spans, _ in regions:
        for a, z in spans:
            frontier.append(a)
            frontier.append(z - 1)
            for d in (-w, w):
                s, e = a + d, z + d
                if s < 0 or e > w * h:
                    continue
                j = done.find(0, s, e)
                while j >= 0:
                    frontier.append(j - d)
                    j = done.find(0, j + 1, e)
    if close:  # give back the margin taken by gap closing
        openpx = wall.translate(bytes([1, 0]) + bytes(254))
        _grow(out, done, openpx, frontier, w, close)
        frontier = [i for i in range(w * h) if done[i] and (
            (i >= w and wall[i - w]) or (i + w < w * h and wall[i + w]) or
            (i % w and wall[i - 1]) or (i % w < w - 1 and wall[i + 1]))]
    _grow(out, done, wall, frontier, w, expand)

    name = str(_arg(params, "name", lines.name() + " flats"))
    node = doc.createNode(name, "paintlayer")
    parent = _parent_of(doc, lines)
    siblings = parent.childNodes()
    index = [s.uniqueId() for s in siblings].index(lines.uniqueId())
    # None as `above` puts the node at the bottom
    parent.addChildNode(node, siblings[index - 1] if index else None)
    convert = not imaging.supports_pixel_ops(node)
    if convert:
        node.setColorSpace("RGBA", "U8", "sRGB-elle-V2-srgbtrc.icc")
        doc.waitForDone()
    node.setPixelData(QByteArray(bytes(out)), 0, 0, w, h)
    if convert:
        node.setColorSpace(doc.colorModel(), doc.colorDepth(), doc.colorProfile())
    doc.waitForDone()
    doc.refreshProjection()
    result = _describe(doc, node)
    result.update(regions=len(regions), skipped=skipped,
                  colors=["#%02x%02x%02x" % c for _, c in regions[:100]])
    if repeats:
        result["seeds_in_an_already_filled_region"] = repeats
    if opaque:
        result["note"] = ("The line layer is opaque; set its blending mode to "
                          "multiply to see the flats under it.")
    return result


def _read_picture(path):
    try:
        from PyQt5.QtGui import QImageReader
    except ImportError:
        from PyQt6.QtGui import QImageReader
    reader = QImageReader(path)
    reader.setAutoTransform(True)  # honour camera orientation
    return reader.read()


@op("contact_sheet", timeout=240.0, mutates=True)
def op_contact_sheet(params):
    paths, folder = _arg(params, "paths"), _arg(params, "folder")
    if bool(paths) == bool(folder):
        raise OpError("Give either `paths` or `folder`.")
    if folder:
        folder = _abspath(folder, "folder")
        if not os.path.isdir(folder):
            raise OpError("No such folder: {0}".format(folder), kind="not_found")
        kinds = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif",
                 ".tiff")
        paths = [os.path.join(folder, f) for f in sorted(os.listdir(folder))
                 if f.lower().endswith(kinds)]
    if not paths or len(paths) > 200:
        raise OpError("A sheet needs 1 to 200 images, got {0}.".format(len(paths)))
    paths = [_abspath(p, "paths") for p in paths]
    output = _arg(params, "output")
    if output:
        output = _abspath(output, "output")
        _guard_overwrite(output, params)
    captions = _arg(params, "captions")
    if captions is None:
        captions = [os.path.splitext(os.path.basename(p))[0] for p in paths]
    elif not isinstance(captions, list) or len(captions) != len(paths):
        raise OpError("captions must have one entry per image")
    cell_w = _range(params, "cell_width", 480, 64, 4000)
    cell_h = _range(params, "cell_height", 360, 64, 4000)
    columns = _range(params, "columns", int(math.ceil(math.sqrt(len(paths)))),
                     1, 50)
    loaded, skipped = [], []
    for path, caption in zip(paths, captions):
        picture = _read_picture(path)
        if picture.isNull():
            skipped.append(path)
            continue
        loaded.append((picture.scaled(cell_w, cell_h, Qt.KeepAspectRatio,
                                      Qt.SmoothTransformation), str(caption)))
    if not loaded:
        raise OpError("None of the files could be read as an image.")
    columns = min(columns, len(loaded))
    rows = (len(loaded) + columns - 1) // columns
    pad = max(8, cell_w // 20)
    text = max(14, cell_w // 24)
    title = str(_arg(params, "title", ""))
    top = text * 4 if title else 0
    width = pad + columns * (cell_w + pad)
    height = top + pad + rows * (cell_h + text * 2 + pad)
    if width * height > 60000000 or max(width, height) > 30000:
        raise OpError("The sheet would be {0}x{1}; use smaller cells."
                      .format(width, height))
    back = QColor(parse_color(_arg(params, "background", "#202020")))
    ink = QColor("#f0f0f0" if back.lightness() < 128 else "#101010")
    sheet = QImage(width, height, QImage.Format_ARGB32)
    sheet.fill(back)
    painter = QPainter(sheet)
    try:
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.setPen(ink)
        font = QFont("Segoe UI")
        if title:
            font.setPixelSize(text * 2)
            painter.setFont(font)
            painter.drawText(QRect(pad, 0, width - 2 * pad, top),
                             Qt.AlignCenter, title)
        font.setPixelSize(text)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        for i, (picture, caption) in enumerate(loaded):
            x = pad + (i % columns) * (cell_w + pad)
            y = top + pad + (i // columns) * (cell_h + text * 2 + pad)
            painter.drawImage(x + (cell_w - picture.width()) // 2,
                              y + (cell_h - picture.height()) // 2, picture)
            painter.drawText(
                QRect(x, y + cell_h, cell_w, text * 2), Qt.AlignCenter,
                metrics.elidedText(caption, Qt.ElideMiddle, cell_w))
    finally:
        painter.end()
    result = {"images": len(loaded), "skipped": skipped, "width": width,
              "height": height, "columns": columns, "rows": rows}
    if output:
        _save(sheet, output)
        result["output"] = output
    else:
        made = op_create_document({"name": str(_arg(params, "name", "contact sheet")),
                                   "width": width, "height": height})
        doc = resolve_document(made["index"])
        node = doc.rootNode().childNodes()[0]
        node.setPixelData(QByteArray(_bytes(sheet)), 0, 0, width, height)
        doc.waitForDone()
        doc.refreshProjection()
        result["document"] = doc.name()
    return result


def _targets(params, folder, stem, names):
    targets = [os.path.join(folder, "{0}_{1}.png".format(stem, n)) for n in names]
    if len(set(os.path.normcase(t) for t in targets)) != len(targets):
        raise OpError("Two outputs would have the same file name.")
    for target in targets:  # check all before writing any
        _guard_overwrite(target, params)
    return targets


def _safe(name):
    name = str(name)
    if not name or any(c in '\\/:*?"<>|' for c in name):
        raise OpError("{0!r} is not usable in a file name".format(name))
    return name


def _stem(params, doc):
    return _safe(_arg(params, "basename") or
                 os.path.splitext(os.path.basename(doc.fileName()))[0] or
                 doc.name() or "artwork")


@op("export_variants", timeout=240.0)
def op_export_variants(params):
    doc = resolve_document(params.get("document"))
    folder = _abspath(_req(params, "folder"), "folder")
    sizes = _req(params, "sizes")
    if not isinstance(sizes, list) or not 1 <= len(sizes) <= 30:
        raise OpError("sizes must list 1 to 30 presets or {width, height}")
    wanted = []
    for item in sizes:
        if isinstance(item, str) and item in _PRESETS:
            wanted.append((item,) + _PRESETS[item])
        elif isinstance(item, dict):
            sw = _range(item, "width", None, 1, 12000)
            sh = _range(item, "height", None, 1, 12000)
            wanted.append((_safe(item.get("name") or "%dx%d" % (sw, sh)), sw, sh))
        else:
            raise OpError("Unknown size {0!r}; presets are {1}, or give "
                          "{{width, height, name}}.".format(
                              item, ", ".join(sorted(_PRESETS))))
    fit = _arg(params, "fit", "crop")
    if fit not in ("crop", "pad"):
        raise OpError("fit must be crop or pad")
    w, h = doc.width(), doc.height()
    focus = _arg(params, "focus", [w / 2.0, h / 2.0])
    if (not isinstance(focus, list) or len(focus) != 2
            or not (0 <= focus[0] <= w and 0 <= focus[1] <= h)):
        raise OpError("focus must be [x, y] inside the canvas")
    back = QColor(parse_color(_arg(params, "background", "#ffffff")))
    targets = _targets(params, folder, _stem(params, doc), [n for n, _, _ in wanted])
    source = _merged(doc)
    written = []
    for (name, tw, th), target in zip(wanted, targets):
        pick = max if fit == "crop" else min
        scale = pick(tw / float(w), th / float(h))
        nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        if nw * nh > 100000000:
            raise OpError("{0} needs too large a resize".format(name))
        scaled = source.scaled(nw, nh, Qt.IgnoreAspectRatio,
                               Qt.SmoothTransformation)
        if fit == "crop":
            x = -min(max(int(round(focus[0] * scale - tw / 2.0)), 0), nw - tw)
            y = -min(max(int(round(focus[1] * scale - th / 2.0)), 0), nh - th)
        else:
            x, y = (tw - nw) // 2, (th - nh) // 2
        canvas = QImage(tw, th, QImage.Format_ARGB32)
        canvas.fill(back)
        painter = QPainter(canvas)
        painter.drawImage(x, y, scaled)
        painter.end()
        _save(canvas, target)
        written.append({"name": name, "path": target, "width": tw, "height": th})
    return {"files": written}


def _pixels(img):
    values = array("I")
    values.frombytes(_bytes(img))
    return values


def _near(value, rgb, tolerance):
    return (abs((value >> 16 & 255) - rgb[0]) <= tolerance
            and abs((value >> 8 & 255) - rgb[1]) <= tolerance
            and abs((value & 255) - rgb[2]) <= tolerance)


@op("check_palette", timeout=240.0)
def op_check_palette(params):
    doc = resolve_document(params.get("document"))
    raw = _req(params, "palette")
    if not isinstance(raw, list) or not raw:
        raise OpError("palette must be a non-empty list of colours")
    palette = [_rgb(c) for c in raw]
    tolerance = _range(params, "tolerance", 16, 0, 255)
    if params.get("layer") is not None:
        node = resolve_node(doc, params["layer"])
        imaging.require_pixel_ops(node)
        doc.waitForDone()
        img = _image(node.projectionPixelData(0, 0, doc.width(), doc.height()),
                     doc.width(), doc.height())
    else:
        img = _merged(doc)
    if img.width() * img.height() > 2000000:  # sample without blending colours
        img = img.scaled(1400, 1400, Qt.KeepAspectRatio, Qt.FastTransformation)
    values = _pixels(img)
    counts = Counter(values)
    table, seen, off = {}, 0, Counter()
    for value, count in counts.items():
        if value >> 24 < 8:  # transparent
            table[value] = 0
            continue
        seen += count
        if any(_near(value, c, tolerance) for c in palette):
            grey = ((value >> 16 & 255) + (value >> 8 & 255) + (value & 255)) // 3
            grey = 96 + grey // 2
            table[value] = 0xff000000 | grey * 0x010101
        else:
            table[value] = 0xffff00ff
            off[value & 0xffffff] += count
    if not seen:
        raise OpError("Nothing to check: every pixel is transparent.")
    marked = array("I", map(table.__getitem__, values))
    total = sum(off.values())
    return {"off_palette_percent": round(100.0 * total / seen, 2),
            "pixels_checked": seen,
            "top_off_colors": [
                {"color": "#%06x" % v, "percent": round(100.0 * n / seen, 2)}
                for v, n in off.most_common(8)],
            "png_base64": imaging.qimage_to_png_b64(imaging.scale_to_fit(
                _image(marked.tobytes(), img.width(), img.height()), 1200)[0])}


@op("colorways", timeout=240.0)
def op_colorways(params):
    doc = resolve_document(params.get("document"))
    folder = _abspath(_req(params, "folder"), "folder")
    ways = _req(params, "colorways")
    if not isinstance(ways, list) or not 1 <= len(ways) <= 30:
        raise OpError("colorways must list 1 to 30 {name, map} entries")
    tolerance = _range(params, "tolerance", 16, 0, 255)
    parsed = []
    for way in ways:
        if not isinstance(way, dict) or not way.get("map"):
            raise OpError("Each colorway needs a name and a non-empty map")
        parsed.append((_safe(way.get("name", "")),
                       [(_rgb(m.get("from")), _rgb(m.get("to")))
                        for m in way["map"]]))
    targets = _targets(params, folder, _stem(params, doc), [n for n, _ in parsed])
    img = _merged(doc)
    values = _pixels(img)
    counts = Counter(values)
    written = []
    for (name, mapping), target in zip(parsed, targets):
        table, changed = {}, 0
        for value, count in counts.items():
            table[value] = value
            for old, new in mapping:
                if value >> 24 and _near(value, old, tolerance):
                    # keep the shading offset from the matched colour
                    r, g, b = (min(255, max(0, new[k] + (value >> s & 255) - old[k]))
                               for k, s in enumerate((16, 8, 0)))
                    table[value] = (value & 0xff000000) | r << 16 | g << 8 | b
                    changed += count
                    break
        data = array("I", map(table.__getitem__, values)).tobytes()
        _save(_image(data, img.width(), img.height()), target)
        written.append({"name": name, "path": target, "pixels_changed": changed})
    return {"files": written}
