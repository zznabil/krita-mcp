"""Studio operations."""


from . import imaging
from .compat import (QByteArray, QColor, QImage)
from .imaging import parse_color
from .ops import (OpError, op, _arg, _as_bool, _as_int, _describe,
                  _parent_of,
                  _req, resolve_document, resolve_node)

_PALETTE = [(230, 25, 75), (60, 180, 75), (255, 225, 25), (0, 130, 200),
            (245, 130, 48), (145, 30, 180), (70, 240, 240), (240, 50, 230),
            (210, 245, 60), (250, 190, 212), (0, 128, 128), (170, 110, 40)]


def _range(params, key, default, low, high):
    value = _as_int(_arg(params, key, default), key)
    if not low <= value <= high:
        raise OpError("{0} must be between {1} and {2}".format(key, low, high))
    return value


def _rgb(value):
    c = QColor(parse_color(value))
    return c.red(), c.green(), c.blue()


def _image(raw, w, h):
    return QImage(bytes(raw), w, h, w * 4, QImage.Format_ARGB32).copy()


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
