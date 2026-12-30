"""Extra art operations. Register with @op from .ops; helpers live there too."""

import math
import os
import uuid

from .compat import (
    QColor,
    QImage,
    QPainter,
    QPainterPath,
    QPointF,
    QPolygonF,
    QRect,
    QtCompat as Qt,
    QTransform,
)

from . import imaging
from .imaging import parse_color
from .ops import (  # noqa: F401
    OpError,
    _abspath,
    _check_setting,
    _arg,
    _as_bool,
    _as_float,
    _as_int,
    _children,
    _describe,
    _ensure_parent_dir,
    _guard_overwrite,
    _insert_node,
    _krita,
    _parent_of,
    _refresh,
    _req,
    op,
    resolve_document,
    resolve_node,
)


def _settle(doc):
    """Wait for asynchronous strokes, then rebuild the projection."""
    doc.waitForDone()
    _refresh(doc)


# Guards against requests that would exhaust Krita's memory or freeze its UI.
MAX_COORD = 100000
MAX_PIXELS = 100 * 1000 * 1000
MAX_SEGMENTS = 5000


def _number(value, key):
    number = _as_float(value, key)
    if not -MAX_COORD <= number <= MAX_COORD:  # also rejects NaN and inf
        raise OpError("{0} must be between -{1} and {1}".format(key, MAX_COORD))
    return number


def _check_area(width, height):
    if width > 30000 or height > 30000 or width * height > MAX_PIXELS:
        raise OpError(
            "The result would be {0}x{1} pixels, too large for Krita "
            "to handle safely.".format(int(width), int(height))
        )


def _unlocked(node):
    if node.locked():
        raise OpError(
            "Layer {0!r} is locked; unlock it with set_layer first.".format(node.name())
        )


def _points(params, key, minimum, pressure=False):
    raw = _req(params, key)
    sizes = (2, 3) if pressure else (2,)
    if not isinstance(raw, (list, tuple)) or len(raw) < minimum or len(raw) > 5000:
        raise OpError("{0} needs between {1} and 5000 points".format(key, minimum))
    out = []
    for i, item in enumerate(raw):
        if not isinstance(item, (list, tuple)) or len(item) not in sizes:
            raise OpError(
                "{0}[{1}] must be [x, y{2}]".format(
                    key, i, "] or [x, y, pressure" if pressure else ""
                )
            )
        out.append(tuple(_number(v, key) for v in item))
    return out


def _editable(node, types=("paintlayer",)):
    _unlocked(node)
    if node.type() not in types:
        raise OpError(
            "Layer {0!r} is a {1}; this needs a {2}.".format(
                node.name(), node.type(), " or ".join(types)
            )
        )


def _rect_dict(rect):
    return {
        "x": rect.x(),
        "y": rect.y(),
        "width": rect.width(),
        "height": rect.height(),
    }


# --------------------------------------------------------------------------
# brush strokes
# --------------------------------------------------------------------------


@op("list_brush_presets", timeout=30.0)
def op_list_brush_presets(params):
    needle = str(_arg(params, "contains", "")).lower()
    names = sorted(n for n in _krita().resources("preset") if needle in n.lower())
    return {"count": len(names), "presets": names}


def _find_preset(name):
    presets = _krita().resources("preset")
    if name in presets:
        return name, presets[name]
    low = name.lower()
    hits = [n for n in presets if n.lower() == low] or [
        n for n in presets if low in n.lower()
    ]
    if len(hits) == 1:
        return hits[0], presets[hits[0]]
    if hits:
        raise OpError(
            "Brush preset {0!r} is ambiguous: {1}".format(
                name, ", ".join(sorted(hits)[:20])
            ),
            kind="ambiguous",
        )
    raise OpError(
        "No brush preset matches {0!r}. Call list_brush_presets.".format(name),
        kind="not_found",
    )


def _spline(points, step=6.0):
    """Catmull-Rom segments as (p0, c1, c2, p1); ends are duplicated."""
    last = len(points) - 1
    for i in range(last):
        a, b = points[max(i - 1, 0)], points[i]
        c, d = points[i + 1], points[min(i + 2, last)]
        c1 = (b[0] + (c[0] - a[0]) / 6.0, b[1] + (c[1] - a[1]) / 6.0)
        c2 = (c[0] - (d[0] - b[0]) / 6.0, c[1] - (d[1] - b[1]) / 6.0)
        yield b, c1, c2, c


def _subdivide(points, smooth, step=8.0):
    """Short straight segments with pressure interpolated along the way."""
    if smooth and len(points) > 2:
        curves = list(_spline(points))
    else:
        curves = [(a, a, b, b) for a, b in zip(points, points[1:])]
    out = [(points[0][0], points[0][1], points[0][2])]
    for p0, c1, c2, p1 in curves:
        n = max(1, int(math.hypot(p1[0] - p0[0], p1[1] - p0[1]) / step))
        for k in range(1, n + 1):
            t = k / float(n)
            u = 1.0 - t
            if smooth and len(points) > 2:
                w = (u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t)
                x = w[0] * p0[0] + w[1] * c1[0] + w[2] * c2[0] + w[3] * p1[0]
                y = w[0] * p0[1] + w[1] * c1[1] + w[2] * c2[1] + w[3] * p1[1]
            else:
                x, y = p0[0] * u + p1[0] * t, p0[1] * u + p1[1] * t
            out.append((x, y, p0[2] * u + p1[2] * t))
    return out


@op("paint_stroke", timeout=180.0, mutates=True)
def op_paint_stroke(params):
    from krita import ManagedColor

    krita = _krita()
    doc = resolve_document(params.get("document"))
    node = resolve_node(doc, params.get("layer"))
    _editable(node)
    points = _points(params, "points", 1, pressure=True)
    smooth = _as_bool(_arg(params, "smooth", False), "smooth")
    opacity = _as_float(_arg(params, "opacity", 100), "opacity")
    if not 0 < opacity <= 100:
        raise OpError("opacity must be above 0 and at most 100 (percent)")
    size = params.get("size")
    if size is not None:
        size = _as_float(size, "size")
        if not 0 < size <= 1000:
            raise OpError("size must be above 0 and at most 1000 pixels")
    color = None
    if params.get("color") is not None:
        color = parse_color(params["color"])
    preset_name = preset = None
    if params.get("preset") is not None:
        preset_name, preset = _find_preset(str(params["preset"]))

    window = krita.activeWindow()
    if window is None:
        raise OpError("Painting with a brush needs an open Krita window.")
    if not window.views():
        window.addView(doc)
    view = window.activeView()

    pressured = any(len(p) == 3 for p in points)
    if pressured:
        points = [p if len(p) == 3 else (p[0], p[1], 1.0) for p in points]
        if any(not 0 <= p[2] <= 1 for p in points):
            raise OpError("pressure must be between 0 and 1")
    if pressured and len(points) > 1:
        step = 8.0 if smooth else 24.0
        length = sum(
            math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:])
        )
        if length / step > MAX_SEGMENTS:
            raise OpError(
                "A pressure stroke this long needs too many segments; "
                "split it, or drop the pressures."
            )

    old = (
        view.currentBrushPreset(),
        view.brushSize(),
        view.paintingOpacity(),
        view.foregroundColor(),
        view.eraserMode(),
        view.disablePressure(),
        view.currentBlendingMode(),
    )
    if opacity < 100:
        imaging.require_pixel_ops(node)
    temp = None
    try:
        if preset is not None:
            view.setCurrentBrushPreset(preset)
        else:
            preset_name = old[0].name()
        if size is not None:
            view.setBrushSize(size)
        used_size = view.brushSize()
        view.setPaintingOpacity(1.0)
        # Eraser presets carry the "erase" mode; forcing normal painted black.
        erasing = view.currentBlendingMode() == "erase"
        view.setEraserMode(False)
        view.setDisablePressure(False)
        view.setCurrentBlendingMode(
            "erase" if erasing and opacity == 100 else "normal")
        if color is not None:
            managed = ManagedColor("RGBA", "U8", "")
            managed.setComponents(
                [color.blueF(), color.greenF(), color.redF(), color.alphaF()]
            )
            view.setForeGroundColor(managed)

        target = node
        if opacity < 100:
            # Paint at full strength on a scratch layer and composite once, so
            # overlapping segments do not build up past the requested opacity.
            temp = doc.createNode("mcp stroke", "paintlayer")
            _parent_of(doc, node).addChildNode(temp, node)
            _settle(doc)
            target = temp

        if len(points) == 1:
            x, y = int(round(points[0][0])), int(round(points[0][1]))
            pressure = points[0][2] if pressured else 1.0
            # Krita draws nothing for a zero-length line, so span one pixel.
            target.paintLine(
                QPointF(x, y).toPoint(),
                QPointF(x + 1, y).toPoint(),
                pressure,
                pressure,
                "ForegroundColor",
            )
            segments = 1
        elif pressured:
            chain = _subdivide(points, smooth, step)
            for a, b in zip(chain, chain[1:]):
                target.paintLine(
                    QPointF(a[0], a[1]).toPoint(),
                    QPointF(b[0], b[1]).toPoint(),
                    a[2],
                    b[2],
                    "ForegroundColor",
                )
            segments = len(chain) - 1
        else:
            path = QPainterPath()
            path.moveTo(points[0][0], points[0][1])
            if smooth and len(points) > 2:
                for _p0, c1, c2, p1 in _spline(points):
                    path.cubicTo(c1[0], c1[1], c2[0], c2[1], p1[0], p1[1])
            else:
                for p in points[1:]:
                    path.lineTo(p[0], p[1])
            target.paintPath(path, "ForegroundColor", "None")
            segments = 1
        _settle(doc)

        if temp is not None:
            rect = temp.bounds().intersected(QRect(0, 0, doc.width(), doc.height()))
            if not rect.isEmpty():
                base = imaging.read_node_image(node, rect).convertToFormat(
                    QImage.Format_ARGB32_Premultiplied
                )
                painter = QPainter(base)
                painter.setOpacity(opacity / 100.0)
                if erasing:
                    painter.setCompositionMode(
                        QPainter.CompositionMode_DestinationOut)
                elif node.alphaLocked():
                    painter.setCompositionMode(QPainter.CompositionMode_SourceAtop)
                painter.drawImage(0, 0, imaging.read_node_image(temp, rect))
                painter.end()
                imaging.write_node_image(node, rect, base)
    finally:
        if temp is not None:
            temp.remove()
        view.setCurrentBrushPreset(old[0])
        view.setBrushSize(old[1])
        view.setPaintingOpacity(old[2])
        view.setForeGroundColor(old[3])
        view.setEraserMode(old[4])
        view.setDisablePressure(old[5])
        view.setCurrentBlendingMode(old[6])
    _settle(doc)

    result = {
        "painted": True,
        "layer": node.name(),
        "preset": preset_name,
        "size": used_size,
        "opacity": opacity,
        "segments": segments,
        "undoable": opacity >= 100,
    }
    if pressured and len(points) > 1:
        result["note"] = (
            "Pressure is simulated by chaining short line "
            "strokes; whether it changes width or opacity "
            "depends on the preset."
        )
    return result


# --------------------------------------------------------------------------
# place an image file
# --------------------------------------------------------------------------


@op("place_image", timeout=180.0, mutates=True)
def op_place_image(params):
    doc = resolve_document(params.get("document"))
    path = _abspath(_req(params, "path"))
    if not os.path.isfile(path):
        raise OpError("No such file: {0}".format(path), kind="not_found")
    image = QImage(path)
    if image.isNull():
        raise OpError(
            "Qt cannot decode {0} as an image (PNG, JPEG, BMP, GIF, "
            "TIFF, WEBP...).".format(path)
        )
    x = int(round(_number(_arg(params, "x", 0), "x")))
    y = int(round(_number(_arg(params, "y", 0), "y")))
    scale = _number(_arg(params, "scale", 1), "scale")
    width, height = params.get("width"), params.get("height")
    if width is not None or height is not None:
        # One side given keeps the aspect ratio.
        w = int(round(_number(width, "width"))) if width is not None else None
        h = int(round(_number(height, "height"))) if height is not None else None
        if w is None:
            w = int(round(image.width() * h / float(image.height())))
        if h is None:
            h = int(round(image.height() * w / float(image.width())))
    else:
        w, h = (int(round(image.width() * scale)), int(round(image.height() * scale)))
    if w <= 0 or h <= 0:
        raise OpError("The placed size {0}x{1} must be positive".format(w, h))
    _check_area(w, h)
    if (w, h) != (image.width(), image.height()):
        image = image.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

    name = str(_arg(params, "name", os.path.splitext(os.path.basename(path))[0]))
    node = doc.createNode(name, "paintlayer")
    _insert_node(doc.rootNode(), node, 0)
    try:
        convert = not imaging.supports_pixel_ops(node)
        if convert:
            node.setColorSpace("RGBA", "U8", "sRGB-elle-V2-srgbtrc.icc")
            doc.waitForDone()
        imaging.write_node_image(
            node, QRect(x, y, w, h), image.convertToFormat(QImage.Format_ARGB32)
        )
        if convert:
            node.setColorSpace(doc.colorModel(), doc.colorDepth(), doc.colorProfile())
    except Exception:
        node.remove()  # never leave a half-made layer behind
        raise
    doc.setActiveNode(node)
    _settle(doc)
    result = _describe(doc, node)
    result["placed"] = {"x": x, "y": y, "width": w, "height": h}
    return result


# --------------------------------------------------------------------------
# layer transforms
# --------------------------------------------------------------------------


def _descendants(node):
    for child in node.childNodes():
        yield child
        yield from _descendants(child)


def _move(node, dx, dy, inside=None):
    """Offset a node and its masks. Krita ignores move() on a group itself,
    so groups move by moving everything inside them."""
    if inside is None:
        inside = {n.uniqueId().toString() for n in _descendants(node)}
    # A clone follows its source, so moving both would move it twice.
    follows = (
        node.type() == "clonelayer"
        and node.sourceNode().uniqueId().toString() in inside
    )
    if node.type() != "grouplayer" and not follows:
        position = node.position()
        node.move(position.x() + dx, position.y() + dy)
    for child in node.childNodes():
        if child.type() != "transformmask":  # holds canvas coordinates
            _move(child, dx, dy, inside)


@op("transform_layer", timeout=180.0, mutates=True)
def op_transform_layer(params):
    doc = resolve_document(params.get("document"))
    node = resolve_node(doc, params.get("layer"))
    _editable(node, ("paintlayer", "grouplayer"))
    locked = next((n for n in _descendants(node) if n.locked()), None)
    if locked is not None:
        raise OpError("Layer {0!r} inside it is locked.".format(locked.name()))
    scale = _number(_arg(params, "scale", 1), "scale")
    sx = _number(_arg(params, "scale_x", scale), "scale_x")
    sy = _number(_arg(params, "scale_y", scale), "scale_y")
    if not (0 < sx <= 100 and 0 < sy <= 100):
        raise OpError("scale factors must be above 0 and at most 100")
    angle = _number(_arg(params, "rotate", 0), "rotate")
    shx = _number(_arg(params, "shear_x", 0), "shear_x")
    shy = _number(_arg(params, "shear_y", 0), "shear_y")
    if abs(shx) >= 80 or abs(shy) >= 80:
        raise OpError("shear angles must be within +/-80 degrees")
    move = [
        None if params.get(k) is None else int(round(_number(params[k], k)))
        for k in ("x", "y", "dx", "dy")
    ]
    if (sx, sy, angle, shx, shy) == (1, 1, 0, 0, 0) and move == [None] * 4:
        raise OpError("Nothing to do: pass x/y, dx/dy, scale, rotate or shear.")
    before = node.bounds()
    if before.isEmpty():
        raise OpError("Layer {0!r} is empty.".format(node.name()))
    if (sx, sy) != (1, 1):  # moving or turning needs no bigger picture
        _check_area(before.width() * sx, before.height() * sy)

    if (sx, sy) != (1, 1):
        rect = node.bounds()
        centre = QPointF(rect.x() + rect.width() / 2.0, rect.y() + rect.height() / 2.0)
        node.scaleNode(
            centre,
            max(1, int(round(rect.width() * sx))),
            max(1, int(round(rect.height() * sy))),
            "Bicubic",
        )
        _settle(doc)
    if (shx, shy) != (0, 0):
        node.shearNode(shx, shy)
        _settle(doc)
    if angle:
        node.rotateNode(math.radians(angle))
        _settle(doc)
    if move != [None] * 4:
        x, y, dx, dy = move
        rect = node.bounds()
        dx = (dx or 0) + (0 if x is None else x - rect.x())
        dy = (dy or 0) + (0 if y is None else y - rect.y())
        _move(node, dx, dy)
        _settle(doc)
    return {
        "layer": node.name(),
        "before": _rect_dict(before),
        "after": _rect_dict(node.bounds()),
    }


@op("perspective_layer", timeout=180.0, mutates=True)
def op_perspective_layer(params):
    doc = resolve_document(params.get("document"))
    node = resolve_node(doc, params.get("layer"))
    _editable(node)
    imaging.require_pixel_ops(node)
    corners = _points(params, "corners", 4)
    if len(corners) != 4:
        raise OpError(
            "corners must be exactly four points: top-left, "
            "top-right, bottom-right, bottom-left"
        )
    turns = []
    for i in range(4):
        a, b, c = corners[i], corners[(i + 1) % 4], corners[(i + 2) % 4]
        turns.append((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]))
    if not (all(t > 0 for t in turns) or all(t < 0 for t in turns)):
        raise OpError("corners must form a convex quadrilateral")
    rect = node.bounds()
    if rect.isEmpty():
        raise OpError("Layer {0!r} is empty.".format(node.name()))
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    out_rect = QRect(int(math.floor(min(xs))), int(math.floor(min(ys))), 1, 1)
    out_rect.setRight(int(math.ceil(max(xs))) - 1)
    out_rect.setBottom(int(math.ceil(max(ys))) - 1)
    _check_area(out_rect.width(), out_rect.height())

    source = imaging.read_node_image(node, rect)
    w, h = rect.width(), rect.height()
    matrix = QTransform()
    ok = QTransform.quadToQuad(
        QPolygonF([QPointF(0, 0), QPointF(w, 0), QPointF(w, h), QPointF(0, h)]),
        QPolygonF([QPointF(x - out_rect.x(), y - out_rect.y()) for x, y in corners]),
        matrix,
    )
    if not ok:
        raise OpError("Those corners do not define a perspective transform.")
    out = QImage(
        out_rect.width(), out_rect.height(), QImage.Format_ARGB32_Premultiplied
    )
    if out.isNull():
        raise OpError("Not enough memory for the warped image.")
    out.fill(QColor(0, 0, 0, 0))
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    painter.setTransform(matrix)
    painter.drawImage(0, 0, source)
    painter.end()

    blank = QImage(w, h, QImage.Format_ARGB32)
    blank.fill(QColor(0, 0, 0, 0))
    imaging.write_node_image(node, rect, blank)
    imaging.write_node_image(node, out_rect, out)
    _settle(doc)
    return {
        "layer": node.name(),
        "before": _rect_dict(rect),
        "after": _rect_dict(node.bounds()),
        "note": "Pixels were resampled directly; this is not undoable.",
    }


def _xml_points(tag, points):
    items = "".join(
        '<item_{0} type="pointf" x="{1}" y="{2}"/>'.format(i, x, y)
        for i, (x, y) in enumerate(points)
    )
    return '<{0} type="array">{1}</{0}>'.format(tag, items)


@op("warp_layer", timeout=180.0, mutates=True)
def op_warp_layer(params):
    doc = resolve_document(params.get("document"))
    node = resolve_node(doc, params.get("layer"))
    _editable(node, ("paintlayer", "grouplayer"))
    kind = str(_arg(params, "mode", "rigid")).lower()
    modes = ("affine", "similitude", "rigid")  # Krita's warp type numbers
    if kind not in modes:
        raise OpError("mode must be one of: " + ", ".join(modes))
    moves = _req(params, "moves")
    if (
        not isinstance(moves, (list, tuple))
        or not 1 <= len(moves) <= 200
        or any(not isinstance(m, (list, tuple)) or len(m) != 4 for m in moves)
    ):
        raise OpError("moves must be 1-200 entries of [from_x, from_y, to_x, to_y]")
    moves = [[_number(v, "moves") for v in m] for m in moves]
    source = [(m[0], m[1]) for m in moves]
    target = [(m[2], m[3]) for m in moves]
    rect = node.bounds()
    if rect.isEmpty():
        raise OpError("Layer {0!r} is empty.".format(node.name()))
    if _as_bool(_arg(params, "pin_corners", True), "pin_corners"):
        left, top = rect.x(), rect.y()
        right, bottom = left + rect.width(), top + rect.height()
        for corner in ((left, top), (right, top), (right, bottom), (left, bottom)):
            if all(math.hypot(corner[0] - x, corner[1] - y) > 1 for x, y in source):
                source.append(corner)
                target.append(corner)
    if len(source) < 3:
        raise OpError(
            "A warp needs at least three points; add moves or set pin_corners=true."
        )

    xml = (
        "<!DOCTYPE transform_params><transform_params>"
        '<main id="tooltransformparams"/><data mode="1"><warp_transform>'
        '<defaultPoints type="value" value="0"/>{0}{1}'
        '<warpType type="value" value="{2}"/><alpha type="value" value="1"/>'
        "</warp_transform></data></transform_params>"
    ).format(
        _xml_points("originalPoints", source),
        _xml_points("transformedPoints", target),
        modes.index(kind),
    )
    mask = doc.createTransformMask(str(_arg(params, "name", "warp")))
    node.addChildNode(mask, None)
    if not mask.fromXML(xml):
        mask.remove()
        raise OpError("Krita rejected the warp.")
    _settle(doc)
    result = _describe(doc, mask)
    result["note"] = (
        "Non-destructive transform mask; delete it with delete_layer to undo the warp."
    )
    return result


# --------------------------------------------------------------------------
# selections
# --------------------------------------------------------------------------


def _colour_mask(params, doc):
    """(rect, mask bytes) of the pixels within `tolerance` of a colour."""
    canvas = QRect(0, 0, doc.width(), doc.height())
    if doc.colorModel() != "RGBA" or doc.colorDepth() != "U8":
        raise OpError("Selecting by colour needs an RGBA/U8 document.")
    if params.get("layer") is not None:
        node = resolve_node(doc, params["layer"])
        imaging.require_pixel_ops(node)
        read = (
            node.pixelData if node.type() == "paintlayer" else node.projectionPixelData
        )
        raw = bytes(read(0, 0, doc.width(), doc.height()))
    else:
        _settle(doc)
        raw = bytes(doc.pixelData(0, 0, doc.width(), doc.height()))
    if params.get("color") is not None:
        color = parse_color(params["color"])
        target = (color.blue(), color.green(), color.red())
    elif params.get("at") is not None:
        at = _points({"at": [params["at"]]}, "at", 1)[0]
        x, y = int(at[0]), int(at[1])
        if not canvas.contains(x, y):
            raise OpError("`at` lies outside the canvas")
        offset = (y * doc.width() + x) * 4
        target = tuple(raw[offset : offset + 3])
    else:
        raise OpError("shape=color needs `color` or `at` [x, y]")
    tolerance = _as_int(_arg(params, "tolerance", 16), "tolerance")
    if not 0 <= tolerance <= 255:
        raise OpError("tolerance must be 0-255")

    # Byte-plane translate plus big-integer AND keeps the whole scan in C.
    size = doc.width() * doc.height()
    bits = None
    for channel, value in enumerate(target):
        table = bytes(1 if abs(v - value) <= tolerance else 0 for v in range(256))
        plane = int.from_bytes(raw[channel::4].translate(table), "little")
        bits = plane if bits is None else bits & plane
    opaque = bytes([0]) + bytes([1]) * 255
    bits &= int.from_bytes(raw[3::4].translate(opaque), "little")
    mask = bits.to_bytes(size, "little").translate(bytes([0, 255]) + bytes(254))
    return canvas, mask


def _shape_mask(params, doc, shape):
    """(rect, mask bytes) of an antialiased ellipse or polygon."""
    path = QPainterPath()
    if shape == "ellipse":
        x, y, w, h = [
            _number(_req(params, k), k) for k in ("x", "y", "width", "height")
        ]
        if w <= 0 or h <= 0:
            raise OpError("width and height must be positive")
        path.addEllipse(x, y, w, h)
    else:
        path.addPolygon(
            QPolygonF([QPointF(x, y) for x, y in _points(params, "points", 3)])
        )
        path.closeSubpath()
    rect = (
        path.boundingRect()
        .toAlignedRect()
        .intersected(QRect(0, 0, doc.width(), doc.height()))
    )
    if rect.isEmpty():
        raise OpError("That shape lies outside the canvas.")
    image = QImage(rect.width(), rect.height(), QImage.Format_ARGB32_Premultiplied)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.translate(-rect.x(), -rect.y())
    painter.fillPath(path, QColor(0, 0, 0, 255))
    painter.end()
    bits = image.constBits()
    bits.setsize(image.width() * image.height() * 4)
    return rect, bytes(bits)[3::4]


@op("select_shape", timeout=180.0, mutates=True)
def op_select_shape(params):
    from krita import Selection

    doc = resolve_document(params.get("document"))
    shape = str(_req(params, "shape")).lower()
    combine = str(_arg(params, "combine", "replace")).lower()
    if combine not in ("replace", "add", "subtract", "intersect"):
        raise OpError("combine must be replace, add, subtract or intersect")
    if shape == "color":
        rect, mask = _colour_mask(params, doc)
    elif shape in ("ellipse", "polygon"):
        rect, mask = _shape_mask(params, doc, shape)
    else:
        raise OpError("shape must be ellipse, polygon or color")
    if not any(mask):
        raise OpError(
            "Nothing matched, so the selection was left unchanged.", kind="not_found"
        )

    new = Selection()
    new.setPixelData(mask, rect.x(), rect.y(), rect.width(), rect.height())
    feather = _as_int(_arg(params, "feather", 0), "feather")
    if not 0 <= feather <= 500:
        raise OpError("feather must be 0-500 pixels")
    if feather:
        new.feather(feather)
    if _as_bool(_arg(params, "invert", False), "invert"):
        full = Selection()
        full.select(0, 0, doc.width(), doc.height(), 255)
        full.subtract(new)
        new = full
    current = doc.selection()
    if combine != "replace" and current is not None:
        result = current.duplicate()
        getattr(result, combine)(new)
    elif combine in ("subtract", "intersect"):
        raise OpError("There is no selection to {0} with.".format(combine))
    else:
        result = new
    doc.setSelection(result)
    _settle(doc)
    current = doc.selection()
    return {
        "selection": None
        if current is None
        else {
            "x": current.x(),
            "y": current.y(),
            "width": current.width(),
            "height": current.height(),
        }
    }


# --------------------------------------------------------------------------
# editable adjustments (filter layers and filter masks)
# --------------------------------------------------------------------------

# Only filters proven to survive save + reopen on Krita 5.3 (test_art.py).
ADJUSTMENTS = (
    "invert",
    "hsvadjustment",
    "levels",
    "colorbalance",
    "desaturate",
    "gaussian blur",
    "posterize",
    "threshold",
)


def _configured(flt, name, settings):
    """Apply `settings` to a Filter; its configuration must be set before use."""
    if not isinstance(settings, dict):
        raise OpError("settings must be an object of filter parameters")
    config = flt.configuration()
    known = dict(config.properties())
    for key, value in settings.items():
        if key not in known:
            raise OpError(
                "Filter {0!r} has no parameter {1!r}. Its parameters are: {2}".format(
                    name, key, ", ".join(sorted(known)) or "(none)"
                )
            )
        _check_setting(name, key, known[key], value)
        config.setProperty(key, value)
    flt.setConfiguration(config)
    return dict(flt.configuration().properties())


@op("add_adjustment", timeout=180.0, mutates=True)
def op_add_adjustment(params):
    from krita import Selection

    doc = resolve_document(params.get("document"))
    name = str(_req(params, "filter")).lower()
    if name not in ADJUSTMENTS:
        raise OpError("filter must be one of: " + ", ".join(ADJUSTMENTS))
    kind = str(_arg(params, "kind", "layer")).lower()
    if kind not in ("layer", "mask"):
        raise OpError("kind must be layer or mask")
    flt = _krita().filter(name)
    settings = _configured(flt, name, _arg(params, "settings", {}))

    current = doc.selection()
    if current is not None:
        selection = current.duplicate()
    else:
        selection = Selection()
        selection.select(0, 0, doc.width(), doc.height(), 255)

    label = str(_arg(params, "name", name))
    if kind == "mask":
        parent = resolve_node(doc, params.get("layer"))
        if parent.type().endswith("mask"):
            raise OpError("A filter mask goes on a layer, not on another mask.")
        _unlocked(parent)
        node = doc.createFilterMask(label, flt, selection)
        above = None
    else:
        node = doc.createFilterLayer(label, flt, selection)
        if params.get("layer") is not None:
            above = resolve_node(doc, params["layer"])
            if above.type().endswith("mask"):
                raise OpError("A filter layer sits above a layer, not a mask.")
            parent = _parent_of(doc, above)
        else:
            parent, above = doc.rootNode(), None
    if node is None:
        raise OpError("Krita could not create the filter {0}.".format(kind))
    parent.addChildNode(node, above)
    doc.setActiveNode(node)
    _settle(doc)
    result = _describe(doc, node)
    result.update({"filter": name, "settings": settings})
    return result


@op("set_adjustment", timeout=180.0, mutates=True)
def op_set_adjustment(params):
    doc = resolve_document(params.get("document"))
    node = resolve_node(doc, params.get("layer"))
    if node.type() not in ("filterlayer", "filtermask"):
        raise OpError(
            "Layer {0!r} is a {1}, not a filter layer or filter mask.".format(
                node.name(), node.type()
            )
        )
    _unlocked(node)
    flt = node.filter()
    name = flt.name()
    settings = _configured(flt, name, _req(params, "settings"))
    node.setFilter(flt)
    _settle(doc)
    return {"layer": node.name(), "filter": name, "settings": settings}


# --------------------------------------------------------------------------
# layer styles
# --------------------------------------------------------------------------


def _xml_bool(key, value):
    return '<node type="Boolean" key="{0}" value="{1}"/>'.format(key, int(value))


def _xml_unit(key, unit, value):
    return '<node type="UnitFloat" key="{0}" unit="{1}" value="{2}"/>'.format(
        key, unit, value
    )


def _xml_enum(key, type_id, value):
    return '<node type="Enum" key="{0}" typeId="{1}" value="{2}"/>'.format(
        key, type_id, value
    )


def _xml_effect(key, body, color):
    channels = "".join(
        '<node type="Double" key="{0}" value="{1}"/>'.format(k, v)
        for k, v in (
            ("Rd  ", color.red()),
            ("Grn ", color.green()),
            ("Bl  ", color.blue()),
        )
    )
    return (
        '<node type="Descriptor" key="{0}" classId="{0}" name="">{1}{2}'
        '<node type="Descriptor" key="Clr " classId="RGBC" name="">{3}</node>'
        "</node>"
    ).format(
        key,
        _xml_bool("enab", True)
        + _xml_bool("present", True)
        + _xml_bool("showInDialog", True),
        body,
        channels,
    )


def _style_options(params, key, defaults):
    options = params.get(key)
    if options is None:
        return None
    if not isinstance(options, dict):
        raise OpError("{0} must be an object".format(key))
    unknown = set(options) - set(defaults)
    if unknown:
        raise OpError(
            "{0} has no option {1}; options: {2}".format(
                key, ", ".join(sorted(unknown)), ", ".join(defaults)
            )
        )
    merged = dict(defaults)
    merged.update((k, v) for k, v in options.items() if v is not None)
    for name, value in merged.items():
        if name == "color":
            merged[name] = parse_color(value)
        elif name != "position":
            merged[name] = _number(value, "{0}.{1}".format(key, name))
    return merged


@op("set_layer_style", timeout=120.0, mutates=True)
def op_set_layer_style(params):
    doc = resolve_document(params.get("document"))
    node = resolve_node(doc, params.get("layer"))
    if not node.type().endswith("layer"):
        raise OpError("Layer styles apply to layers, not masks.")
    _unlocked(node)
    shadow = _style_options(
        params,
        "drop_shadow",
        {
            "color": "#000000",
            "opacity": 75,
            "angle": 120,
            "distance": 8,
            "size": 8,
            "spread": 0,
        },
    )
    outline = _style_options(
        params,
        "outline",
        {"color": "#000000", "opacity": 100, "size": 3, "position": "outside"},
    )
    clear = _as_bool(_arg(params, "clear", False), "clear")
    if not clear and shadow is None and outline is None:
        raise OpError("Pass drop_shadow and/or outline, or clear=true.")

    effects = ""
    if shadow is not None:
        effects += _xml_effect(
            "DrSh",
            "".join(
                (
                    _xml_enum("Md  ", "BlnM", "Mltp"),
                    _xml_unit("Opct", "#Prc", shadow["opacity"]),
                    _xml_bool("uglg", False),
                    _xml_unit("lagl", "#Ang", shadow["angle"]),
                    _xml_unit("Dstn", "#Pxl", shadow["distance"]),
                    _xml_unit("Ckmt", "#Pxl", shadow["spread"]),
                    _xml_unit("blur", "#Pxl", shadow["size"]),
                    _xml_unit("Nose", "#Prc", 0),
                    _xml_bool("AntA", False),
                    _xml_bool("layerConceals", True),
                )
            ),
            shadow["color"],
        )
    if outline is not None:
        position = {"outside": "OutF", "inside": "InsF", "center": "CtrF"}.get(
            str(outline["position"]).lower()
        )
        if position is None:
            raise OpError("outline.position must be outside, inside or center")
        effects += _xml_effect(
            "FrFX",
            "".join(
                (
                    _xml_enum("Styl", "FStl", position),
                    _xml_enum("PntT", "FrFl", "SClr"),
                    _xml_enum("Md  ", "BlnM", "Nrml"),
                    _xml_unit("Opct", "#Prc", outline["opacity"]),
                    _xml_unit("Sz  ", "#Pxl", outline["size"]),
                )
            ),
            outline["color"],
        )
    asl = (
        '<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE asl><asl>'
        '<node type="Descriptor" classId="null" name="">{0}{1}{2}</node>'
        "</asl>"
    ).format(_xml_unit("Scl ", "#Prc", 100), _xml_bool("masterFXSwitch", True), effects)
    if not node.setLayerStyleFromAsl(asl):
        raise OpError("Krita rejected the layer style.")
    _settle(doc)
    applied = node.layerStyleToAsl() or ""
    return {
        "layer": node.name(),
        "drop_shadow": "DrSh" in applied,
        "outline": "FrFX" in applied,
    }


# --------------------------------------------------------------------------
# CMYK export
# --------------------------------------------------------------------------


@op("export_cmyk", timeout=300.0, mutates=False)
def op_export_cmyk(params):
    from krita import InfoObject

    krita = _krita()
    doc = resolve_document(params.get("document"))
    target = _abspath(_req(params, "path"))
    if os.path.splitext(target)[1].lower() not in (
        ".tif",
        ".tiff",
        ".jpg",
        ".jpeg",
        ".psd",
    ):
        raise OpError("CMYK export writes .tif, .jpg or .psd files.")
    profiles = list(krita.profiles("CMYKA", "U8"))
    profile = str(_arg(params, "profile", "Chemical proof"))
    if profile not in profiles:
        raise OpError(
            "Unknown CMYK profile {0!r}. Installed: {1}".format(
                profile, ", ".join(profiles)
            )
        )
    own = doc.fileName()
    if own and os.path.normcase(os.path.abspath(own)) == os.path.normcase(target):
        raise OpError(
            "That is the open document's own file; export the CMYK "
            "copy to a different path."
        )
    _guard_overwrite(target, params)
    _ensure_parent_dir(target)

    _settle(doc)
    copy = doc.clone()
    if copy is None:
        raise OpError("Krita could not copy the document.")
    try:
        copy.setBatchmode(True)
        copy.flatten()
        copy.waitForDone()
        if not copy.setColorSpace("CMYKA", "U8", profile):
            raise OpError("Krita could not convert the copy to CMYK.")
        copy.waitForDone()
        _refresh(copy)
        ok = copy.exportImage(target, InfoObject())
        copy.waitForDone()
    finally:
        copy.setModified(False)
        copy.waitForDone()
        copy.close()
    if not ok or not os.path.isfile(target):
        raise OpError("Export to {0} failed.".format(target))
    return {
        "exported": True,
        "path": target,
        "profile": profile,
        "bytes": os.path.getsize(target),
    }
