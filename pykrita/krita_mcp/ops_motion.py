"""Slide deck export, for presenters, lecturers and students.

The clip renderer of the same lane runs in the MCP server (tools_motion.py).
"""

import os

from .compat import QImage, QPainter, QRectF, QtCore, QtGui
from .ops import OpError, _abspath, _as_bool, _arg, _repaint, _req, op, resolve_document
from .ops_look import PREFIX

_WIDTH_INCHES = 40 / 3.0  # a 16:9 slide is 13.333 x 7.5 in
_DPI = 144
_MAX_SLIDES = 200


def _page(image):
    """Page layout matching the picture's shape."""
    height = _WIDTH_INCHES * image.height() / image.width()
    size = QtGui.QPageSize(
        QtCore.QSizeF(_WIDTH_INCHES * 72, height * 72),
        QtGui.QPageSize.Point,
        "",
        QtGui.QPageSize.ExactMatch,
    )
    layout = QtGui.QPageLayout(
        size, QtGui.QPageLayout.Portrait, QtCore.QMarginsF(0, 0, 0, 0)
    )
    layout.setMode(QtGui.QPageLayout.FullPageMode)
    return layout


def _write_pdf(target, images):
    partial = target + ".part"
    writer = QtGui.QPdfWriter(partial)
    writer.setResolution(_DPI)
    writer.setCreator("Krita MCP")
    writer.setPageLayout(_page(images[0]))
    painter = QPainter()
    if not painter.begin(writer):
        raise OpError("Could not write {0}.".format(target))
    try:
        for number, image in enumerate(images):
            if number:
                writer.setPageLayout(_page(image))
                writer.newPage()
            page = QRectF(0, 0, writer.width(), writer.height())
            painter.fillRect(page, QtGui.QColor(255, 255, 255))
            painter.drawImage(page, image)
    finally:
        painter.end()
    try:
        os.replace(partial, target)
    except OSError as exc:
        os.remove(partial)
        raise OpError(
            "Could not write {0}. Is it open in another program? ({1})".format(
                target, exc
            )
        )


def _slides(doc, names, background):
    """One picture per slide, showing that layer over the shared ones."""
    # Bottom first. An active selection is a node too, but never a slide.
    top = [n for n in doc.topLevelNodes() if n.type() != "selectionmask"]
    by_name = {node.name(): node for node in top}
    missing = [n for n in names or [] if n not in by_name]
    if background and background not in by_name:
        missing.append(background)
    if missing:
        raise OpError(
            "No top-level layer {0}. Layers: {1}.".format(
                ", ".join(repr(n) for n in missing),
                ", ".join(repr(n) for n in by_name),
            ),
            kind="not_found",
        )
    shared = [
        node
        for node in top
        if node.name() == background
        or (node.name().startswith(PREFIX) and node.visible())
    ]
    if not names and not background and len(top) - len(shared) > 1:
        # The new-document backdrop is behind every slide, not a blank slide.
        base = top[0]
        if base.name() == "Background" and base.type() == "paintlayer" and base.visible():
            data = bytes(base.pixelData(0, 0, doc.width(), doc.height()))
            step = max(1, len(data) // (doc.width() * doc.height()))
            if data == data[:step] * (len(data) // step):
                shared.append(base)
    keep = {id(node) for node in shared}  # Krita lets layers share a name
    if names:
        pages = [by_name[name] for name in names]
    else:
        pages = [n for n in top if n.visible() and id(n) not in keep]
    if not 1 <= len(pages) <= _MAX_SLIDES:
        raise OpError("A deck needs 1 to {0} slides.".format(_MAX_SLIDES))
    before = [(node, node.visible()) for node in top]
    images = []
    try:
        for page in pages:
            wanted = keep | {id(page)}
            for node in top:
                node.setVisible(id(node) in wanted)
            _repaint(doc)
            images.append(doc.projection(0, 0, doc.width(), doc.height()))
    finally:
        for node, visible in before:
            node.setVisible(visible)
        _repaint(doc)
    return images


@op("export_slides", timeout=600.0)
def op_export_slides(params):
    target = _abspath(_req(params, "path"))
    if not target.lower().endswith(".pdf"):
        raise OpError("path must end in .pdf")
    if os.path.exists(target) and not _as_bool(
        _arg(params, "overwrite", False), "overwrite"
    ):
        raise OpError(
            "{0} already exists. Pass overwrite=true to replace it.".format(target),
            kind="exists",
        )
    files = params.get("files")
    if files and (params.get("document") is not None or params.get("layers")):
        raise OpError("Give either files or a document, not both.")
    if files:
        if len(files) > _MAX_SLIDES:
            raise OpError("A deck needs 1 to {0} slides.".format(_MAX_SLIDES))
        images = []
        for name in files:
            image = QImage(_abspath(name))
            if image.isNull():
                raise OpError("Cannot read the image {0}".format(name))
            images.append(image)
    else:
        images = _slides(
            resolve_document(params.get("document")),
            params.get("layers"),
            params.get("background"),
        )
    os.makedirs(os.path.dirname(target), exist_ok=True)
    _write_pdf(target, images)
    return {"path": target, "slides": len(images), "bytes": os.path.getsize(target)}
