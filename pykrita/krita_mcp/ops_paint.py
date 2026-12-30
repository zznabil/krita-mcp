"""Paint operations: gradients, sprite sheets, symmetry, tiling, comparison."""

import json
import math
import os

from .compat import (
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPointF,
    QRadialGradient,
    QRect,
    QtCompat as Qt,
)
from . import imaging
from .imaging import parse_color
from .ops import (
    OPS,
    OpError,
    _abspath,
    _arg,
    _as_bool,
    _as_int,
    _ensure_parent_dir,
    _guard_overwrite,
    _req,
    op,
    resolve_document,
    resolve_node,
)
from .ops_art import _check_area, _editable, _number, _points, _settle

MAX_COMPARE_PIXELS = 40 * 1000 * 1000


def _canvas(doc):
    return QRect(0, 0, doc.width(), doc.height())


def _raw(image):
    """The bytes of a 32-bit QImage, whose rows carry no padding."""
    bits = image.constBits()
    bits.setsize(image.width() * image.height() * 4)
    return bytes(bits)


def _image(data, width, height, form=QImage.Format_ARGB32):
    return QImage(data, width, height, width * 4, form).copy()


# --------------------------------------------------------------------------
# gradient
# --------------------------------------------------------------------------


@op("fill_gradient", timeout=180.0, mutates=True)
def op_fill_gradient(params):
    doc = resolve_document(params.get("document"))
    node = resolve_node(doc, params.get("layer"))
    _editable(node)
    imaging.require_pixel_ops(node)
    kind = str(_arg(params, "type", "linear")).lower()
    if kind not in ("linear", "radial"):
        raise OpError("type must be linear or radial")
    stops = _arg(params, "stops", [[0, "#000000"], [1, "#ffffff"]])
    if not isinstance(stops, (list, tuple)) or not 2 <= len(stops) <= 64:
        raise OpError("stops needs 2-64 entries of [position 0-1, colour]")
    parsed = []
    for stop in stops:
        if not isinstance(stop, (list, tuple)) or len(stop) != 2:
            raise OpError("Each stop is [position 0-1, colour]")
        position = _number(stop[0], "stops")
        if not 0 <= position <= 1:
            raise OpError("Stop positions must be between 0 and 1")
        parsed.append((position, parse_color(stop[1])))
    opacity = _number(_arg(params, "opacity", 100), "opacity")
    if not 0 < opacity <= 100:
        raise OpError("opacity must be above 0 and at most 100 (percent)")

    canvas = _canvas(doc)
    start = [
        _number(v, "start")
        for v in _points({"p": [_arg(params, "start", [0, 0])]}, "p", 1)[0]
    ]
    if kind == "linear":
        end = _points({"p": [_arg(params, "end", [doc.width(), 0])]}, "p", 1)[0]
        if math.hypot(end[0] - start[0], end[1] - start[1]) < 1:
            raise OpError("start and end must differ")
        gradient = QLinearGradient(start[0], start[1], end[0], end[1])
    else:
        if params.get("radius") is not None:
            radius = _number(params["radius"], "radius")
        elif params.get("end") is not None:
            end = _points({"p": [params["end"]]}, "p", 1)[0]
            radius = math.hypot(end[0] - start[0], end[1] - start[1])
        else:
            raise OpError("A radial gradient needs radius or end.")
        if radius <= 0:
            raise OpError("radius must be above 0")
        gradient = QRadialGradient(QPointF(start[0], start[1]), radius)
    # Qt keeps one colour per position, so nudge equal positions apart: two
    # stops at one place are how a hard colour edge is written.
    previous = -1.0
    for position, color in sorted(parsed, key=lambda stop: stop[0]):
        position = max(position, previous + 1e-6)
        if position > 1.0:
            position = 1.0
            gradient.setColorAt(1.0 - 1e-6, gradient.stops()[-1][1])
        gradient.setColorAt(position, color)
        previous = position

    selection = doc.selection()
    rect = canvas
    if selection is not None and selection.width() > 0 and selection.height() > 0:
        rect = canvas.intersected(
            QRect(selection.x(), selection.y(), selection.width(), selection.height())
        )
        if rect.isEmpty():
            raise OpError("The selection lies outside the canvas.")
    else:
        selection = None
    _check_area(rect.width(), rect.height())

    fill = QImage(rect.width(), rect.height(), QImage.Format_ARGB32_Premultiplied)
    fill.fill(QColor(0, 0, 0, 0))
    painter = QPainter(fill)
    painter.translate(-rect.x(), -rect.y())
    painter.fillRect(rect, gradient)
    painter.resetTransform()
    if selection is not None:
        mask = bytearray(rect.width() * rect.height() * 4)
        mask[3::4] = bytes(
            selection.pixelData(rect.x(), rect.y(), rect.width(), rect.height())
        )
        painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        painter.drawImage(0, 0, _image(bytes(mask), rect.width(), rect.height()))
    painter.end()

    base = imaging.read_node_image(node, rect).convertToFormat(
        QImage.Format_ARGB32_Premultiplied
    )
    painter = QPainter(base)
    painter.setOpacity(opacity / 100.0)
    if node.alphaLocked():
        painter.setCompositionMode(QPainter.CompositionMode_SourceAtop)
    painter.drawImage(0, 0, fill)
    painter.end()
    imaging.write_node_image(node, rect, base)
    _settle(doc)
    return {
        "layer": node.name(),
        "type": kind,
        "region": {
            "x": rect.x(),
            "y": rect.y(),
            "width": rect.width(),
            "height": rect.height(),
        },
        "selection_applied": selection is not None,
        "note": "Pixels were written directly; this is not undoable.",
    }


# --------------------------------------------------------------------------
# sprite sheet
# --------------------------------------------------------------------------


def _is_animated(node):
    return any(c.animated() or _is_animated(c) for c in node.childNodes())


@op("export_sprite_sheet", timeout=600.0)
def op_export_sprite_sheet(params):
    doc = resolve_document(params.get("document"))
    target = _abspath(_req(params, "path"))
    if not target.lower().endswith(".png"):
        raise OpError("path must end in .png")
    data_path = os.path.splitext(target)[0] + ".json"
    width, height = doc.width(), doc.height()

    layers = params.get("layers")
    if layers is not None:
        if not isinstance(layers, (list, tuple)) or not layers:
            raise OpError("layers must be a non-empty array of layer references")
        nodes = [resolve_node(doc, ref) for ref in layers]
        names = [n.name() for n in nodes]
        count = len(nodes)
    else:
        if (
            params.get("first_frame") is None
            and params.get("last_frame") is None
            and not _is_animated(doc.rootNode())
        ):
            raise OpError(
                "The document has no animation. Pass `layers` to "
                "make a sheet from layers."
            )
        first = _as_int(
            _arg(params, "first_frame", doc.fullClipRangeStartTime()), "first_frame"
        )
        last = _as_int(
            _arg(params, "last_frame", doc.fullClipRangeEndTime()), "last_frame"
        )
        if first < 0 or last < first:
            raise OpError("first_frame must be 0 or more and not after last_frame")
        count = last - first + 1
        names = None
    if count > 1000:
        raise OpError("A sheet holds at most 1000 frames.")
    columns = _as_int(_arg(params, "columns", math.ceil(math.sqrt(count))), "columns")
    padding = _as_int(_arg(params, "padding", 0), "padding")
    if columns < 1 or not 0 <= padding <= 1000:
        raise OpError("columns must be at least 1 and padding 0-1000")
    columns = min(columns, count)
    rows = (count + columns - 1) // columns
    sheet_width = columns * width + (columns - 1) * padding
    sheet_height = rows * height + (rows - 1) * padding
    _check_area(sheet_width, sheet_height)
    _guard_overwrite(target, params)
    _guard_overwrite(data_path, params)
    _ensure_parent_dir(target)

    sheet = QImage(sheet_width, sheet_height, QImage.Format_ARGB32)
    if sheet.isNull():
        raise OpError("Not enough memory for the sheet.")
    sheet.fill(QColor(0, 0, 0, 0))
    painter = QPainter(sheet)
    painter.setCompositionMode(QPainter.CompositionMode_Source)
    frames = []
    current = doc.currentTime()
    try:
        for index in range(count):
            if names is not None:
                node = nodes[index]
                imaging.require_pixel_ops(node)
                image = _image(
                    bytes(node.projectionPixelData(0, 0, width, height)), width, height
                )
                name = names[index]
            else:
                doc.setCurrentTime(first + index)
                _settle(doc)
                image = doc.projection(0, 0, width, height)
                name = "frame%04d" % (first + index)
            x = (index % columns) * (width + padding)
            y = (index // columns) * (height + padding)
            painter.drawImage(x, y, image)
            frames.append({"name": name, "x": x, "y": y, "w": width, "h": height})
    finally:
        painter.end()
        if names is None:
            doc.setCurrentTime(current)
            _settle(doc)

    if not sheet.save(target, "PNG"):
        raise OpError("Could not write {0}".format(target))
    info = {
        "image": os.path.basename(target),
        "size": {"w": sheet_width, "h": sheet_height},
        "columns": columns,
        "rows": rows,
        "padding": padding,
        "frames": frames,
    }
    with open(data_path, "w", encoding="utf-8") as handle:
        json.dump(info, handle, indent=2)
    return {
        "path": target,
        "json": data_path,
        "frames": count,
        "columns": columns,
        "rows": rows,
        "width": sheet_width,
        "height": sheet_height,
    }


# --------------------------------------------------------------------------
# symmetry
# --------------------------------------------------------------------------


@op("paint_symmetry", timeout=600.0, mutates=True)
def op_paint_symmetry(params):
    doc = resolve_document(params.get("document"))
    mode = str(_arg(params, "mode", "vertical")).lower()
    if mode not in ("vertical", "horizontal", "both", "radial"):
        raise OpError("mode must be vertical, horizontal, both or radial")
    points = _points(params, "points", 1, pressure=True)
    centre = params.get("center")
    if centre is None:
        cx, cy = doc.width() / 2.0, doc.height() / 2.0
    else:
        cx, cy = _points({"center": [centre]}, "center", 1)[0]

    if mode == "radial":
        count = _as_int(_arg(params, "count", 6), "count")
        if not 2 <= count <= 32:
            raise OpError("count must be 2-32")
        transforms = []
        for i in range(count):
            angle = 2 * math.pi * i / count
            c, s = math.cos(angle), math.sin(angle)
            transforms.append(
                lambda x, y, c=c, s=s: (
                    cx + (x - cx) * c - (y - cy) * s,
                    cy + (x - cx) * s + (y - cy) * c,
                )
            )
    else:
        signs = {
            "vertical": [(1, 1), (-1, 1)],
            "horizontal": [(1, 1), (1, -1)],
            "both": [(1, 1), (-1, 1), (1, -1), (-1, -1)],
        }[mode]
        transforms = [
            lambda x, y, sx=sx, sy=sy: (cx + (x - cx) * sx, cy + (y - cy) * sy)
            for sx, sy in signs
        ]

    strokes = []
    for transform in transforms:
        stroke = [list(transform(p[0], p[1])) + list(p[2:]) for p in points]
        # A stroke that maps onto itself (drawn along the axis) is painted once.
        key = [tuple(round(v, 3) for v in p) for p in stroke]
        if all(key != other and key[::-1] != other for other, _ in strokes):
            strokes.append((key, stroke))
    for _key, stroke in strokes:  # refuse before painting anything
        for p in stroke:
            _number(p[0], "mirrored points")
            _number(p[1], "mirrored points")

    shared = {
        k: v
        for k, v in params.items()
        if k not in ("mode", "count", "center", "points")
    }
    result = None
    for _key, stroke in strokes:
        result = OPS["paint_stroke"](dict(shared, points=stroke))
    result.update({"mode": mode, "strokes": len(strokes), "center": [cx, cy]})
    return result


# --------------------------------------------------------------------------
# seamless textures
# --------------------------------------------------------------------------


@op("tile_preview", timeout=180.0)
def op_tile_preview(params):
    doc = resolve_document(params.get("document"))
    width, height = doc.width(), doc.height()
    _check_area(width, height)
    max_size = _as_int(_arg(params, "max_size", 1024), "max_size")
    if not 48 <= max_size <= 4096:
        raise OpError("max_size must be 48-4096")
    _settle(doc)
    ref = params.get("layer")
    if ref in (None, "", "merged"):
        source = "merged"
        tile = doc.projection(0, 0, width, height)
    else:
        node = resolve_node(doc, ref)
        imaging.require_pixel_ops(node)
        source = node.name()
        tile = _image(
            bytes(node.projectionPixelData(0, 0, width, height)), width, height
        )
    # Shrink the tile before repeating it, so nine copies never exceed max_size.
    factor = min(1.0, max_size / (3.0 * max(width, height)))
    w, h = max(1, int(width * factor)), max(1, int(height * factor))
    if factor < 1:
        tile = tile.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    out = QImage(w * 3, h * 3, QImage.Format_ARGB32)
    out.fill(QColor(0, 0, 0, 0))
    painter = QPainter(out)
    for row in range(3):
        for column in range(3):
            painter.drawImage(column * w, row * h, tile)
    painter.end()
    return {
        "source": source,
        "tile": {"width": w, "height": h},
        "width": w * 3,
        "height": h * 3,
        "png_base64": imaging.qimage_to_png_b64(out),
    }


@op("offset_wrap", timeout=180.0, mutates=True)
def op_offset_wrap(params):
    doc = resolve_document(params.get("document"))
    node = resolve_node(doc, params.get("layer"))
    _editable(node)
    if node.alphaLocked():
        raise OpError(
            "Layer {0!r} is alpha locked; unlock its alpha first.".format(node.name())
        )
    width, height = doc.width(), doc.height()
    _check_area(width, height)
    dx = int(round(_number(_arg(params, "dx", width // 2), "dx"))) % width
    dy = int(round(_number(_arg(params, "dy", height // 2), "dy"))) % height
    _settle(doc)
    raw = bytes(node.pixelData(0, 0, width, height))
    if not raw or len(raw) % (width * height):
        raise OpError("Krita returned no pixels for that layer.")
    # Rotating raw rows is exact in every colour space and bit depth.
    stride = len(raw) // height
    cut = stride - dx * (stride // width)
    rows = [raw[y * stride : (y + 1) * stride] for y in range(height)]
    rows = [row[cut:] + row[:cut] for row in rows]
    node.setPixelData(
        b"".join(rows[height - dy :] + rows[: height - dy]), 0, 0, width, height
    )
    _settle(doc)
    return {
        "layer": node.name(),
        "dx": dx,
        "dy": dy,
        "note": "Wraps the canvas area only; this is not undoable.",
    }


# --------------------------------------------------------------------------
# image comparison
# --------------------------------------------------------------------------


def _load(params, key):
    path = _abspath(_req(params, key), key)
    if not os.path.isfile(path):
        raise OpError("No such file: {0}".format(path), kind="not_found")
    image = QImage(path)
    if image.isNull():
        raise OpError("Qt cannot decode {0} as an image.".format(path))
    if image.width() * image.height() > MAX_COMPARE_PIXELS:
        raise OpError("{0} is too large to compare.".format(path))
    return path, image


def _difference(a, b, width, height):
    """Per-byte |a - b| of two tightly packed buffers, via Qt's blend mode."""
    opaque = b"\xff" * (width * height)
    images = []
    for data in (a, b):
        buffer = bytearray(data)
        buffer[3::4] = opaque
        images.append(_image(bytes(buffer), width, height, QImage.Format_RGB32))
    painter = QPainter(images[0])
    painter.setCompositionMode(QPainter.CompositionMode_Difference)
    painter.drawImage(0, 0, images[1])
    painter.end()
    return _raw(images[0])


@op("compare_images", timeout=300.0)
def op_compare_images(params):
    path_a, a = _load(params, "path_a")
    path_b, b = _load(params, "path_b")
    tolerance = _as_int(_arg(params, "tolerance", 0), "tolerance")
    if not 0 <= tolerance <= 255:
        raise OpError("tolerance must be 0-255")
    output = None
    if params.get("output") is not None:
        output = _abspath(params["output"], "output")
        if not output.lower().endswith(".png"):
            raise OpError("output must end in .png")
        for source in (path_a, path_b):
            if os.path.normcase(output) == os.path.normcase(source):
                raise OpError("output must not be one of the compared images")
        _guard_overwrite(output, params)

    width = max(a.width(), b.width())
    height = max(a.height(), b.height())
    if width * height > MAX_COMPARE_PIXELS:
        raise OpError("Together the images are too large to compare.")
    buffers, padded = [], []
    for image in (a, b):
        # Premultiplied, so fully transparent pixels compare equal.
        full = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
        full.fill(QColor(0, 0, 0, 0))
        painter = QPainter(full)
        painter.drawImage(
            0, 0, image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        )
        painter.end()
        padded.append(full)
        buffers.append(_raw(full))

    size = width * height
    colour = _difference(buffers[0], buffers[1], width, height)
    alphas = []
    for data in buffers:
        spread = bytearray(size * 4)
        spread[0::4] = data[3::4]
        alphas.append(bytes(spread))
    alpha = _difference(alphas[0], alphas[1], width, height)
    over = bytes(1 if v > tolerance else 0 for v in range(256))
    bits = 0
    for plane in (colour[0::4], colour[1::4], colour[2::4], alpha[0::4]):
        bits |= int.from_bytes(plane.translate(over), "little")
    mask = bytearray(bits.to_bytes(size, "little"))
    # Area covered by only one image counts as changed even if transparent.
    for image in (a, b):
        if image.width() < width:
            for y in range(height):
                start = y * width + image.width()
                mask[start : (y + 1) * width] = b"\x01" * (width - image.width())
        if image.height() < height:
            start = image.height() * width
            mask[start:] = b"\x01" * (size - start)
    mask = bytes(mask)
    changed = mask.count(1)

    box = None
    if changed:
        first, last = mask.find(1) // width, mask.rfind(1) // width
        left, right = width, 0
        for y in range(first, last + 1):
            row = mask[y * width : (y + 1) * width]
            at = row.find(1)
            if at >= 0:
                left, right = min(left, at), max(right, row.rfind(1))
        box = {
            "x": left,
            "y": first,
            "width": right - left + 1,
            "height": last - first + 1,
        }

    # First image, faded, with every changed pixel in solid red.
    view = QImage(width, height, QImage.Format_ARGB32)
    view.fill(QColor(255, 255, 255))
    painter = QPainter(view)
    painter.setOpacity(0.3)
    painter.drawImage(0, 0, padded[0])
    painter.setOpacity(1.0)
    red = bytearray(size * 4)
    red[2::4] = red[3::4] = mask.translate(bytes([0, 255]) + bytes(254))
    painter.drawImage(0, 0, _image(bytes(red), width, height))
    painter.end()
    if output:
        _ensure_parent_dir(output)
        if not view.save(output, "PNG"):
            raise OpError("Could not write {0}".format(output))
    preview = imaging.scale_to_fit(view, 1024)[0]
    result = {
        "changed_pixels": changed,
        "changed_percent": round(100.0 * changed / size, 4),
        "identical": changed == 0,
        "changed_box": box,
        "size_a": [a.width(), a.height()],
        "size_b": [b.width(), b.height()],
        "output": output,
    }
    if _as_bool(_arg(params, "include_data", True), "include_data"):
        result["png_base64"] = imaging.qimage_to_png_b64(preview)
    return result
