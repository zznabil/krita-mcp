"""Publish operations: slices, PDF, wrapped text, SVG, guides, contrast."""

import math
import os
import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape, quoteattr

from .compat import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPen,
    QPointF,
    QRect,
    QRectF,
    QtCompat as Qt,
    QtCore,
    QtGui,
)
from .imaging import parse_color
from .ops import (
    _layer_to_write,
    OpError,
    _abspath,
    _arg,
    _as_bool,
    _as_float,
    _children,
    _ensure_parent_dir,
    _guard_overwrite,
    _refresh,
    _req,
    _settle_after_close,
    _shape_list,
    _SVG_NAMESPACES,
    op,
    resolve_document,
    resolve_node,
    _repaint,
)

_LAYER_TYPES = (
    "paintlayer",
    "grouplayer",
    "vectorlayer",
    "clonelayer",
    "filelayer",
    "filllayer",
)
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.I)


def _num(value, key, low, high):
    number = _as_float(value, key)
    if not math.isfinite(number) or not low <= number <= high:
        raise OpError(
            "{0} must be between {1} and {2}, got {3!r}".format(key, low, high, value)
        )
    return number


# --------------------------------------------------------------------------
# slices
# --------------------------------------------------------------------------


def _safe_name(name, taken):
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .")[:80]
    base = base.strip(" .") or "layer"
    if _RESERVED.match(base):
        base = "_" + base
    candidate, number = base, 1
    while candidate.lower() in taken:
        number += 1
        candidate = "{0}-{1}".format(base, number)
    taken.add(candidate.lower())
    return candidate


def _has_vector(node):
    return node.type() == "vectorlayer" or any(
        _has_vector(c) for c in node.childNodes()
    )


def _trimmed(doc, node):
    """The node's visible pixels within the canvas as (QImage, QRect), or None."""
    bounds = node.bounds()
    rect = bounds.adjusted(-4, -4, 4, 4).intersected(
        QRect(0, 0, doc.width(), doc.height())
    )
    if rect.isEmpty():
        return None
    w, h = rect.width(), rect.height()
    data = bytes(node.projectionPixelData(rect.x(), rect.y(), w, h))
    if len(data) != w * h * 4:
        raise OpError("Could not read the pixels of layer {0!r}.".format(node.name()))
    alpha = data[3::4]
    top = bottom = None
    left, right = w, 0
    for y in range(h):
        row = alpha[y * w : (y + 1) * w]
        rest = row.lstrip(b"\0")
        if not rest:
            continue
        if top is None:
            top = y
        bottom = y
        left = min(left, w - len(rest))
        right = max(right, len(row.rstrip(b"\0")))
    if top is None:
        return None
    image = QImage(data, w, h, w * 4, QImage.Format_ARGB32).copy(
        left, top, right - left, bottom - top + 1
    )
    crop = QRect(rect.x() + left, rect.y() + top, image.width(), image.height())
    if node.opacity() < 255:
        faded = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
        faded.fill(0)
        painter = QPainter(faded)
        painter.setOpacity(node.opacity() / 255.0)
        painter.drawImage(0, 0, image)
        painter.end()
        image = faded
    return image, crop


@op("export_slices", timeout=600.0)
def op_export_slices(params):
    doc = resolve_document(params.get("document"))
    folder = _abspath(_req(params, "folder"), "folder")
    if os.path.exists(folder) and not os.path.isdir(folder):
        raise OpError("folder {0} is a file, not a folder".format(folder))

    scales = _arg(params, "scales", [1])
    if not isinstance(scales, list) or not scales:
        raise OpError("scales must be a non-empty list of numbers")
    scales = sorted({_num(s, "scales", 0.1, 8) for s in scales})
    nearest = _as_bool(_arg(params, "nearest", False), "nearest")
    if doc.colorModel() != "RGBA" or doc.colorDepth() != "U8":
        raise OpError(
            "export_slices needs an RGBA/U8 document; this one is {0}/{1}.".format(
                doc.colorModel(), doc.colorDepth()
            )
        )

    refs = params.get("layers")
    skipped = []
    if refs is not None:
        if not isinstance(refs, list) or not refs:
            raise OpError("layers must be a non-empty list of layer references")
        nodes = [resolve_node(doc, r) for r in refs]
    else:
        nodes = []
        for node in _children(doc.rootNode()):
            if node.type() not in _LAYER_TYPES:
                skipped.append({"layer": node.name(), "reason": node.type()})
            elif not node.visible():
                skipped.append({"layer": node.name(), "reason": "hidden"})
            else:
                nodes.append(node)
    for node in nodes:
        if node.type() not in _LAYER_TYPES:
            raise OpError(
                "Layer {0!r} is a {1}; it has no image of its own.".format(
                    node.name(), node.type()
                )
            )
        if node.colorModel() != "RGBA" or node.colorDepth() != "U8":
            raise OpError("Layer {0!r} is not RGBA/U8.".format(node.name()))
    if not nodes:
        raise OpError("There are no layers to export.", kind="not_found")

    taken = set()
    plan = []
    for node in nodes:
        base = _safe_name(node.name(), taken)
        for scale in scales:
            suffix = "" if scale == 1 else "@{0:g}x".format(scale)
            plan.append((node, scale, os.path.join(folder, base + suffix + ".png")))
    if len({p[2].lower() for p in plan}) != len(plan):
        raise OpError("Two slices would get the same file name; rename a layer.")
    # Check every target first so a refusal writes nothing.
    for _node, _scale, path in plan:
        _guard_overwrite(path, params)
    _repaint(doc)

    cuts = {}
    for index, node in enumerate(nodes):
        cuts[index] = _trimmed(doc, node)
    largest = max(
        [max(c[0].width(), c[0].height()) for c in cuts.values() if c], default=0
    )
    if largest * scales[-1] > 16384:
        raise OpError("A slice would be larger than 16384 px; use smaller scales.")

    # Vector art is re-rendered on a scaled copy so it stays sharp; raster
    # content is resampled either way.
    sharp = {}
    for scale in scales:
        wanted = [
            (i, n)
            for i, n in enumerate(nodes)
            if scale != 1 and cuts[i] and _has_vector(n) and not n.animated()
        ]
        if not wanted:
            continue
        if max(doc.width(), doc.height()) * scale > 16384:
            continue
        copy = doc.clone()
        if copy is None:
            continue
        try:
            copy.setBatchmode(True)
            copy.scaleImage(
                int(round(doc.width() * scale)),
                int(round(doc.height() * scale)),
                int(round(doc.xRes())),
                int(round(doc.yRes())),
                "Bicubic",
            )
            copy.waitForDone()
            _refresh(copy)
            for index, node in wanted:
                twin = copy.nodeByUniqueID(node.uniqueId())
                cut = _trimmed(copy, twin) if twin is not None else None
                if cut:
                    sharp[(index, scale)] = cut[0]
        finally:
            copy.setModified(False)
            copy.close()
            _settle_after_close()

    created = False
    files = []
    index_of = {id(n): i for i, n in enumerate(nodes)}
    for node, scale, path in plan:
        index = index_of[id(node)]
        if not cuts[index]:
            if scale == scales[0]:
                skipped.append({"layer": node.name(), "reason": "empty"})
            continue
        image, rect = cuts[index]
        out = sharp.get((index, scale))
        if out is None:
            out = (
                image
                if scale == 1
                else image.scaled(
                    max(1, int(round(image.width() * scale))),
                    max(1, int(round(image.height() * scale))),
                    Qt.IgnoreAspectRatio,
                    Qt.FastTransformation if nearest else Qt.SmoothTransformation,
                )
            )
        created = _ensure_parent_dir(path) or created
        if not out.save(path, "PNG"):
            raise OpError("Could not write {0}.".format(path))
        files.append(
            {
                "layer": node.name(),
                "path": path,
                "scale": scale,
                "width": out.width(),
                "height": out.height(),
                "x": rect.x(),
                "y": rect.y(),
            }
        )
    return {
        "folder": folder,
        "files": files,
        "skipped": skipped,
        "created_directory": created,
    }


# --------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------

_PAGES = {
    "a3": (297.0, 420.0),
    "a4": (210.0, 297.0),
    "a5": (148.0, 210.0),
    "letter": (215.9, 279.4),
}


def _add_page_boxes(path, **boxes):
    """Give each page TrimBox/BleedBox, which Qt cannot write, and move the
    cross-reference offsets by what was inserted."""
    with open(path, "rb") as handle:
        data = handle.read()
    extra = b"".join(
        b"/%s [%s]\n" % (name.encode(), " ".join(map(str, box)).encode())
        for name, box in boxes.items()
    )
    at = [found.end(1) for found in re.finditer(
        rb"(?ms)^\d+ 0 obj\n(<<\n/Type /Page\n.*?)>>\nendobj", data)]
    end = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", data)
    if not at or not end:
        raise OpError("The PDF was written but its trim boxes could not be added")

    def moved(offset):
        return offset + len(extra) * sum(place < offset for place in at)

    xref = int(end[1])
    tail = re.sub(rb"(\d{10}) (\d{5}) n",
                  lambda m: b"%010d %s n" % (moved(int(m[1])), m[2]),
                  data[xref:end.start()])
    body = b"".join(data[a:b] + extra for a, b in zip([0] + at, at))
    with open(path, "wb") as handle:
        handle.write(body + data[at[-1]:xref] + tail
                     + b"startxref\n%d\n%%%%EOF\n" % moved(xref))


@op("export_pdf", timeout=600.0)
def op_export_pdf(params):
    doc = resolve_document(params.get("document"))
    target = _abspath(_req(params, "path"))
    if not target.lower().endswith(".pdf"):
        raise OpError("path must end in .pdf")
    _guard_overwrite(target, params)

    page = _req(params, "page")
    orientation = str(_arg(params, "orientation", "auto")).lower()
    if orientation not in ("auto", "portrait", "landscape"):
        raise OpError("orientation must be auto, portrait or landscape")
    fit = str(_arg(params, "fit", "contain")).lower()
    if fit not in ("contain", "cover", "stretch", "actual"):
        raise OpError("fit must be contain, cover, stretch or actual")
    bleed = _num(_arg(params, "bleed_mm", 0), "bleed_mm", 0, 50)
    marks = _as_bool(_arg(params, "crop_marks", False), "crop_marks")

    dpi = doc.xRes() or 72
    own = (doc.width() * 25.4 / dpi, doc.height() * 25.4 / (doc.yRes() or 72))
    if isinstance(page, dict):
        trim_w = _num(_req(page, "width_mm"), "page.width_mm", 10, 5000)
        trim_h = _num(_req(page, "height_mm"), "page.height_mm", 10, 5000)
    else:
        name = str(page).strip().lower()
        if name == "document":
            trim_w, trim_h = own
            if not (1 <= min(own) and max(own) <= 5000):
                raise OpError(
                    "The document's physical size is {0:.1f} x {1:.1f} mm; "
                    "give a page size instead.".format(*own)
                )
        elif name in _PAGES:
            trim_w, trim_h = _PAGES[name]
            if orientation == "landscape" or (
                orientation == "auto" and doc.width() > doc.height()
            ):
                trim_w, trim_h = trim_h, trim_w
        else:
            raise OpError(
                "page must be A3, A4, A5, letter, document or {width_mm, height_mm}"
            )

    # Crop marks sit outside the bleed, 5 mm long.
    offset = max(bleed, 2.0) if marks else 0.0
    edge = offset + 5.0 if marks else bleed
    page_w, page_h = trim_w + 2 * edge, trim_h + 2 * edge

    _repaint(doc)
    image = doc.projection(0, 0, doc.width(), doc.height())
    if image is None or image.isNull():
        raise OpError("Krita returned an empty image.")

    created = _ensure_parent_dir(target)
    writer = QtGui.QPdfWriter(target)
    resolution = 1200
    writer.setResolution(resolution)
    writer.setCreator("Krita MCP")
    writer.setTitle(os.path.splitext(os.path.basename(target))[0])
    size = QtGui.QPageSize(
        QtCore.QSizeF(page_w, page_h),
        QtGui.QPageSize.Millimeter,
        "",
        QtGui.QPageSize.ExactMatch,
    )
    layout = QtGui.QPageLayout(
        size, QtGui.QPageLayout.Portrait, QtCore.QMarginsF(0, 0, 0, 0)
    )
    layout.setMode(QtGui.QPageLayout.FullPageMode)
    if not writer.setPageLayout(layout):
        raise OpError(
            "Qt rejected the page size {0:.1f} x {1:.1f} mm".format(page_w, page_h)
        )
    painter = QPainter()
    if not painter.begin(writer):
        raise OpError(
            "Could not write {0}. Is it open in another program?".format(target)
        )
    try:
        unit = resolution / 25.4
        box = QRectF(
            (edge - bleed) * unit,
            (edge - bleed) * unit,
            (trim_w + 2 * bleed) * unit,
            (trim_h + 2 * bleed) * unit,
        )
        if fit == "stretch":
            placed = QRectF(box)
        else:
            if fit == "actual":
                w, h = own[0] * unit, own[1] * unit
            else:
                pick = min if fit == "contain" else max
                k = pick(box.width() / image.width(), box.height() / image.height())
                w, h = image.width() * k, image.height() * k
            placed = QRectF(box.center().x() - w / 2, box.center().y() - h / 2, w, h)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        lossless = getattr(QPainter, "LosslessImageRendering", None)
        if lossless is not None:
            painter.setRenderHint(lossless)
        painter.save()
        painter.setClipRect(box)
        painter.drawImage(placed, image)
        painter.restore()
        if marks:
            pen = QPen(QColor.fromCmykF(1, 1, 1, 1))  # registration black
            pen.setWidthF(0.25 / 72 * resolution)
            painter.setPen(pen)
            left, top = edge * unit, edge * unit
            right, bottom = (edge + trim_w) * unit, (edge + trim_h) * unit
            gap, length = offset * unit, 5.0 * unit
            for x, sx in ((left, -1), (right, 1)):
                for y, sy in ((top, -1), (bottom, 1)):
                    painter.drawLine(
                        QPointF(x + sx * gap, y), QPointF(x + sx * (gap + length), y)
                    )
                    painter.drawLine(
                        QPointF(x, y + sy * gap), QPointF(x, y + sy * (gap + length))
                    )
    finally:
        painter.end()

    points = lambda mm: round(mm * 72 / 25.4, 3)
    _add_page_boxes(
        target,
        TrimBox=[points(edge), points(edge),
                 points(edge + trim_w), points(edge + trim_h)],
        BleedBox=[points(edge - bleed), points(edge - bleed),
                  points(edge + trim_w + bleed), points(edge + trim_h + bleed)],
    )
    return {
        "path": target,
        "bytes": os.path.getsize(target),
        "page_mm": [round(page_w, 2), round(page_h, 2)],
        "page_pt": [points(page_w), points(page_h)],
        "trim_mm": [round(trim_w, 2), round(trim_h, 2)],
        "bleed_mm": bleed,
        "crop_marks": marks,
        "image_dpi": round(image.width() * resolution / placed.width(), 1),
        "created_directory": created,
    }


# --------------------------------------------------------------------------
# fonts and wrapped text
# --------------------------------------------------------------------------


def _families():
    database = QtGui.QFontDatabase
    try:
        return list(database().families())
    except TypeError:
        return list(database.families())


@op("list_fonts", timeout=30.0)
def op_list_fonts(params):
    needle = str(_arg(params, "contains", "")).lower()
    names = sorted((n for n in _families() if needle in n.lower()), key=str.lower)
    return {"count": len(names), "fonts": names}


@op("add_text", timeout=120.0, mutates=True)
def op_add_text(params):
    doc = resolve_document(params.get("document"))
    text = str(_req(params, "text")).replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\x00-\x08\x0b-\x1f\ufffe\uffff]", "", text)
    if not text.strip():
        raise OpError("text must not be empty")
    if len(text) > 20000:
        raise OpError("text is longer than 20000 characters")
    x = _num(_req(params, "x"), "x", -100000, 100000)
    y = _num(_req(params, "y"), "y", -100000, 100000)
    width = _num(_req(params, "width"), "width", 1, 100000)
    size = _num(_arg(params, "size", 32), "size", 1, 4000)
    line_height = _num(_arg(params, "line_height", 1.2), "line_height", 0.5, 5)
    height = params.get("height")
    if height is not None:
        height = _num(height, "height", 1, 100000)
    align = str(_arg(params, "align", "left")).lower()
    if align not in ("left", "center", "right"):
        raise OpError("align must be left, center or right")
    color = parse_color(_arg(params, "color", "#000000"))

    wanted = str(_arg(params, "font", "Arial")).strip()
    families = _families()
    family = next((n for n in families if n.lower() == wanted.lower()), None)
    if family is None:
        close = [n for n in families if wanted.lower()[:4] in n.lower()][:8]
        raise OpError(
            "No font {0!r} is installed. {1}".format(
                wanted, "Similar: " + ", ".join(close) if close else "See list_fonts."
            ),
            kind="not_found",
        )

    ref = params.get("layer") or "Text"
    node, parent, new_name = _layer_to_write(doc, ref)
    if node is not None:
        if node.type() != "vectorlayer":
            raise OpError(
                "Layer {0!r} is a {1}, not a vector layer.".format(
                    node.name(), node.type()
                )
            )
        if node.locked():
            raise OpError("Layer {0!r} is locked.".format(node.name()))

    font = QFont(family)
    font.setPixelSize(max(1, int(round(size))))
    ascent = QFontMetricsF(font).ascent()
    descent = QFontMetricsF(font).descent()
    baseline = y + (size * line_height - (ascent + descent)) / 2 + ascent
    anchor, ax = {
        "left": ("start", x),
        "center": ("middle", x + width / 2),
        "right": ("end", x + width),
    }[align]

    # One user unit is one document pixel.
    body = (
        '<text x="{x:.3f}" y="{y:.3f}" font-family={family} font-size="{size:g}" '
        'fill="{fill}" fill-opacity="{alpha:.3f}" text-anchor="{anchor}" '
        'xml:space="preserve" style="inline-size:{width:g};white-space:pre-wrap;'
        'line-height:{lh:g}">{text}</text>'
    ).format(
        x=ax,
        y=baseline,
        family=quoteattr(family),
        size=size,
        fill=color.name(),
        alpha=color.alphaF(),
        anchor=anchor,
        width=width,
        lh=line_height,
        text=escape(text),
    )
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="{0:.6f}pt" '
        'height="{1:.6f}pt" viewBox="0 0 {2} {3}">{4}</svg>'
    ).format(
        doc.width() * 72.0 / doc.xRes(),
        doc.height() * 72.0 / doc.yRes(),
        doc.width(),
        doc.height(),
        body,
    )

    made = node is None
    if made:
        node = doc.createVectorLayer(new_name)
        parent.addChildNode(node, None)
    top = max([s.zIndex() for s in node.shapes()], default=-1)
    added = node.addShapesFromSvg(svg)
    if not added:
        if made:
            node.remove()
        raise OpError("Krita could not create the text shape.")
    shape = added[0]
    shape.setZIndex(top + 1)
    name = params.get("name")
    if name:
        shape.setName(str(name))
    shape.update()
    doc.setActiveNode(node)
    doc.setModified(True)
    _refresh(doc)

    box = shape.boundingBox()
    kx, ky = doc.xRes() / 72.0, doc.yRes() / 72.0
    bounds = {
        "x": round(box.x() * kx, 1),
        "y": round(box.y() * ky, 1),
        "width": round(box.width() * kx, 1),
        "height": round(box.height() * ky, 1),
    }
    result = {
        "layer": node.name(),
        "shape": shape.name(),
        "bounds": bounds,
        "shapes": _shape_list(doc, node),
    }
    if height is not None:
        result["overflow"] = bounds["y"] + bounds["height"] > y + height + 1
    return result


# --------------------------------------------------------------------------
# SVG
# --------------------------------------------------------------------------


def _layer_svg(node, number):
    """One vector layer as a <g>, or "" if it holds nothing.

    VectorLayer.toSvg() keeps gradients and text placement, which
    Shape.toSvg() drops. Its ids restart in every layer, so prefix them.
    """
    if not node.shapes():
        return ""
    root = ET.fromstring(node.toSvg())
    prefix = "l{0}-".format(number)
    for element in root.iter():
        for key, value in element.attrib.items():
            if key == "id":
                element.set(key, prefix + value)
            elif key.endswith("href") and value.startswith("#"):
                element.set(key, "#" + prefix + value[1:])
            elif "url(#" in value:
                element.set(key, value.replace("url(#", "url(#" + prefix))
    return '<g id="layer{0}" opacity="{1:.4g}">{2}</g>'.format(
        number,
        node.opacity() / 255.0,
        "".join(ET.tostring(e, encoding="unicode") for e in root),
    )


def _svg_layers(node, out, skipped, counter):
    """SVG markup for the visible vector content under node, bottom first."""
    for child in node.childNodes():
        if not child.visible():
            continue
        if child.type() == "vectorlayer":
            counter[0] += 1
            markup = _layer_svg(child, counter[0])
            if markup:
                out.append(markup)
        elif child.type() == "grouplayer":
            parts = []
            _svg_layers(child, parts, skipped, counter)
            if parts:
                out.append(
                    '<g opacity="{0:.4g}">{1}</g>'.format(
                        child.opacity() / 255.0, "".join(parts)
                    )
                )
        elif child.type() in _LAYER_TYPES:
            skipped.append(child.name())


@op("export_svg", timeout=180.0)
def op_export_svg(params):
    doc = resolve_document(params.get("document"))
    target = _abspath(_req(params, "path"))
    if not target.lower().endswith(".svg"):
        raise OpError("path must end in .svg")
    _guard_overwrite(target, params)
    parts, skipped = [], []
    _refresh(doc)
    if params.get("layer"):
        node = resolve_node(doc, params["layer"])
        if node.type() != "vectorlayer":
            raise OpError(
                "Layer {0!r} is a {1}, not a vector layer.".format(
                    node.name(), node.type()
                )
            )
        markup = _layer_svg(node, 1)
        parts = [markup] if markup else []
    else:
        _svg_layers(doc.rootNode(), parts, skipped, [0])
    if not parts:
        raise OpError("There is no visible vector content to export.", kind="not_found")

    namespaces = " ".join(
        'xmlns{0}="{1}"'.format(":" + p if p else "", u)
        for p, u in _SVG_NAMESPACES.items()
    )
    width_pt = doc.width() * 72.0 / doc.xRes()
    height_pt = doc.height() * 72.0 / doc.yRes()
    # width/height in px give the canvas's pixel size in browsers and Krita;
    # the content stays in points, which the viewBox maps onto it.
    text = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg {0} width="{1}px" height="{2}px" '
        'viewBox="0 0 {3:.6f} {4:.6f}">{5}</svg>\n'
    ).format(namespaces, doc.width(), doc.height(), width_pt, height_pt, "".join(parts))
    try:
        ET.fromstring(text.encode("utf-8"))
    except ET.ParseError as exc:
        raise OpError("Krita produced SVG that does not parse: {0}".format(exc))
    created = _ensure_parent_dir(target)
    with open(target, "w", encoding="utf-8") as handle:
        handle.write(text)
    return {
        "path": target,
        "bytes": os.path.getsize(target),
        "size_px": [doc.width(), doc.height()],
        "view_box_pt": [round(width_pt, 3), round(height_pt, 3)],
        "skipped_raster_layers": skipped,
        "created_directory": created,
    }


# --------------------------------------------------------------------------
# guides and contrast
# --------------------------------------------------------------------------


def _positions(params, key, limit):
    values = _arg(params, key, [])
    if not isinstance(values, list):
        raise OpError("{0} must be a list of numbers".format(key))
    if len(values) > 500:
        raise OpError("{0} has too many guides".format(key))
    return [_num(v, key, 0, limit) for v in values]


def _tracks(count, start, size, gutter, key):
    cell = (size - gutter * (count - 1)) / count
    if cell < 1:
        raise OpError("{0} do not fit: margins and gutters leave no room".format(key))
    lines = []
    for i in range(count):
        lines.append(start + i * (cell + gutter))
        lines.append(start + i * (cell + gutter) + cell)
    return lines, cell


@op("set_guides", timeout=60.0, mutates=True)
def op_set_guides(params):
    doc = resolve_document(params.get("document"))
    w, h = doc.width(), doc.height()
    if _as_bool(_arg(params, "clear", False), "clear"):
        xs, ys = [], []
    else:
        xs = _positions(params, "vertical", w)
        ys = _positions(params, "horizontal", h)
    columns, rows = params.get("columns"), params.get("rows")
    margin = params.get("margin")
    gutter = _num(_arg(params, "gutter", 0), "gutter", 0, max(w, h))
    out = {}
    if columns is not None or rows is not None or margin is not None:
        margin = _num(margin or 0, "margin", 0, max(w, h))
        if margin * 2 >= min(w, h):
            raise OpError("margin leaves no room on a {0}x{1} canvas".format(w, h))
        for key, count, size, lines, label in (
            ("columns", columns, w, xs, "column_width"),
            ("rows", rows, h, ys, "row_height"),
        ):
            if count is None:
                lines.extend([margin, size - margin] if margin else [])
                continue
            count = int(_num(count, key, 1, 100))
            more, cell = _tracks(count, margin, size - 2 * margin, gutter, key)
            lines.extend(more)
            out[label] = round(cell, 3)
    elif not (xs or ys) and not params.get("clear"):
        raise OpError("Give horizontal, vertical, columns, rows, margin or clear=true")
    if _as_bool(_arg(params, "append", False), "append"):
        xs += list(doc.verticalGuides())
        ys += list(doc.horizontalGuides())
    xs = sorted({round(v, 3) for v in xs})
    ys = sorted({round(v, 3) for v in ys})
    doc.setVerticalGuides(xs)
    doc.setHorizontalGuides(ys)
    doc.setGuidesVisible(_as_bool(_arg(params, "visible", True), "visible"))
    doc.setModified(True)
    out.update(
        {
            "vertical": [round(v, 3) for v in doc.verticalGuides()],
            "horizontal": [round(v, 3) for v in doc.horizontalGuides()],
        }
    )
    return out


def _luminance(r, g, b):
    def linear(c):
        c /= 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)


@op("check_contrast", timeout=10.0)
def op_check_contrast(params):
    fg = parse_color(_req(params, "foreground"))
    bg = parse_color(_req(params, "background"))
    if bg.alpha() != 255:
        raise OpError("background must be opaque")
    a = fg.alphaF()
    mixed = [
        f * a + b * (1 - a)
        for f, b in zip(
            (fg.red(), fg.green(), fg.blue()), (bg.red(), bg.green(), bg.blue())
        )
    ]
    first = _luminance(*mixed)
    second = _luminance(bg.red(), bg.green(), bg.blue())
    ratio = (max(first, second) + 0.05) / (min(first, second) + 0.05)
    return {
        "ratio": math.floor(ratio * 100) / 100,
        "normal_text": {"AA": ratio >= 4.5, "AAA": ratio >= 7},
        "large_text": {"AA": ratio >= 3, "AAA": ratio >= 4.5},
        "graphics": {"AA": ratio >= 3},
    }
