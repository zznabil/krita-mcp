"""Checkpoints, shape move/style/align, animation frames, menu actions and
dialogs. Coordinates in and out are document pixels.
"""

import json
import math
import os
import re
import tempfile
import time
import xml.etree.ElementTree as ET

from .compat import QRectF, QTransform, QtWidgets
from .ops import (
    _text_elements,
    OPS,
    OpError,
    _abspath,
    _arg,
    _as_bool,
    _as_float,
    _as_int,
    _doc_summary,
    _documents,
    _ensure_parent_dir,
    _find_shape,
    _guard_overwrite,
    _krita,
    _refresh,
    _req,
    _restore_text_transforms,
    _repaint,
    _shape_list,
    _shapes,
    _vector_layer,
    _when_idle,
    _wrap_svg,
    op,
    resolve_document,
)

_LIMIT = 1e6


# --------------------------------------------------------------------------
# checkpoints
# --------------------------------------------------------------------------


def _checkpoint_dir():
    folder = os.path.join(tempfile.gettempdir(), "krita_mcp_checkpoints")
    os.makedirs(folder, exist_ok=True)
    return folder


def _write_checkpoint(doc, label):
    from krita import InfoObject

    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = _checkpoint_dir()
    number = 1
    while os.path.exists(os.path.join(folder, "%s-%d.json" % (stamp, number))):
        number += 1
    ident = "%s-%d" % (stamp, number)
    path = os.path.join(folder, ident + ".kra")
    previous = doc.batchmode()
    doc.setBatchmode(True)
    try:
        doc.waitForDone()
        ok = doc.exportImage(path, InfoObject())
        doc.waitForDone()
    finally:
        doc.setBatchmode(previous)
    if not ok or not os.path.isfile(path):
        raise OpError("Krita could not write the checkpoint {0}.".format(path))
    meta = {
        "id": ident,
        "label": label,
        "document": doc.name(),
        "file": doc.fileName(),
        "path": path,
    }
    with open(os.path.join(folder, ident + ".json"), "w", encoding="utf-8") as handle:
        json.dump(meta, handle)
    return meta


def _checkpoints():
    folder = _checkpoint_dir()
    found = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(folder, name), encoding="utf-8") as handle:
            found.append(json.load(handle))
    found.sort(
        key=lambda m: os.path.getmtime(m["path"]) if os.path.exists(m["path"]) else 0
    )
    return found


@op("checkpoint", timeout=180.0)
def op_checkpoint(params):
    doc = resolve_document(params.get("document"))
    return _write_checkpoint(doc, str(_arg(params, "label", "")))


@op("list_checkpoints", timeout=30.0)
def op_list_checkpoints(params):
    return {"checkpoints": _checkpoints()[-int(_arg(params, "limit", 20)) :]}


def _same_drawing(doc, meta):
    if meta["file"]:
        name = doc.fileName()
        return bool(name) and os.path.normcase(os.path.abspath(name)) == (
            os.path.normcase(os.path.abspath(meta["file"]))
        )
    return doc.name() == meta["document"]


@op("restore_checkpoint", timeout=180.0, mutates=True)
def op_restore_checkpoint(params):
    ident = str(_req(params, "id"))
    meta = next((m for m in _checkpoints() if m["id"] == ident), None)
    if meta is None or not os.path.isfile(meta["path"]):
        raise OpError(
            "No checkpoint {0!r}. See list_checkpoints.".format(ident), kind="not_found"
        )
    # Restoring discards the open document, so only an exact match will do.
    wanted = meta["file"] or meta["document"] or "an unnamed document"
    if params.get("document") is not None:
        doc = resolve_document(params["document"])
        if not _same_drawing(doc, meta):
            raise OpError("That checkpoint was taken of {0}.".format(wanted))
    else:
        matches = [
            d
            for d in _documents()
            if _same_drawing(d, meta) and (meta["file"] or not d.fileName())
        ]
        if len(matches) != 1:
            raise OpError(
                "Open exactly one copy of {0}, or pass document.".format(wanted),
                kind="not_found",
            )
        doc = matches[0]
    undo = _write_checkpoint(doc, "before restoring " + ident)
    original = doc.fileName()

    restored = _krita().openDocument(meta["path"])
    if restored is None:
        raise OpError("Krita could not open the checkpoint; nothing was changed.")
    restored.setBatchmode(True)
    restored.setFileName(original)
    index = next(i for i, d in enumerate(_documents()) if d == doc)
    OPS["close_document"]({"document": index, "discard_changes": True})
    window = _krita().activeWindow()
    if window is not None:
        window.addView(restored)
    _krita().setActiveDocument(restored)
    restored.setModified(True)
    _refresh(restored)
    return {
        "restored": ident,
        "undo_with": undo["id"],
        "document": _doc_summary(restored),
    }


# --------------------------------------------------------------------------
# shared shape helpers
# --------------------------------------------------------------------------


def _scale_to_px(doc):
    return doc.xRes() / 72.0


def _rect_px(doc, shape):
    box = shape.boundingBox()
    k = _scale_to_px(doc)
    return QRectF(box.x() * k, box.y() * k, box.width() * k, box.height() * k)


def _restack(shapes):
    for z_index, shape in enumerate(shapes):
        shape.setZIndex(z_index)
        shape.update()


def _by_name(shapes, name):
    return next((s for s in shapes if s.name() == name), None)


def _finish(doc, node):
    doc.setModified(True)
    _repaint(doc)
    return {"layer": node.name(), "shapes": _shape_list(doc, node)}


def _refs(params, shapes):
    refs = _req(params, "shapes")
    if not isinstance(refs, list) or not refs:
        raise OpError("shapes must be a non-empty list of names or indexes")
    return [_find_shape(shapes, ref) for ref in refs]


# --------------------------------------------------------------------------
# move / resize / rotate / restyle
# --------------------------------------------------------------------------


@op("transform_shapes", timeout=120.0, mutates=True)
def op_transform_shapes(params):
    doc = resolve_document(params.get("document"))
    node = _vector_layer(doc, params.get("layer"))
    shapes = _shapes(node)
    targets = _refs(params, shapes)
    def number(key, default):
        return _as_float(_arg(params, key, default), key)

    union = targets[0].boundingBox()
    for shape in targets[1:]:
        union = union.united(shape.boundingBox())
    k = 1.0 / _scale_to_px(doc)
    dx, dy = number("dx", 0) * k, number("dy", 0) * k
    scale = number("scale", 1)
    sx, sy = number("scale_x", scale), number("scale_y", scale)
    if sx <= 0 or sy <= 0:
        raise OpError("scale must be above zero")
    angle = number("rotate", 0)
    # x/y name the top-left of the result, so size around the top-left then;
    # otherwise size and turn around the centre.
    anchor = union.center()
    if params.get("x") is not None or params.get("y") is not None:
        anchor = union.topLeft()
    change = QTransform()
    change.translate(anchor.x() + dx, anchor.y() + dy)
    change.rotate(angle)
    change.scale(sx, sy)
    change.translate(-anchor.x(), -anchor.y())
    # x/y say where the result's box starts, whatever the turn or size.
    box = change.mapRect(union)
    change = change * QTransform().translate(
        0 if params.get("x") is None else number("x", 0) * k - box.x(),
        0 if params.get("y") is None else number("y", 0) * k - box.y(),
    )

    # update() before as well as after, or the old place is not repainted.
    for shape in targets:
        shape.update()
        shape.setTransformation(shape.transformation() * change)
        shape.update()
    doc.waitForDone()
    return _finish(doc, node)


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _restyle(element, changes):
    """Apply fill/stroke/font changes to an element and its painted children."""
    for child in element.iter():
        if _local(child.tag) not in (
            "g",
            "path",
            "rect",
            "circle",
            "ellipse",
            "polygon",
            "polyline",
            "text",
            "tspan",
        ):
            continue
        top = child is element

        def painted(key):
            # Inside a group, unpainted parts and white details stay as drawn.
            value = child.get(key)
            return top or (
                value is not None
                and value.lower() not in ("none", "#fff", "#ffffff", "white")
            )

        if "fill" in changes and painted("fill"):
            child.set("fill", changes["fill"])
            child.attrib.pop("fill-opacity", None)
        if "stroke" in changes and painted("stroke"):
            child.set("stroke", changes["stroke"])
            child.set("stroke-opacity", "1")
        if ("stroke" in changes or "stroke_width" in changes) and (
            top or child.get("stroke-width") is not None
        ):
            if "stroke_width" in changes:
                child.set("stroke-width", changes["stroke_width"])
                child.set("stroke-opacity", "1")
            elif float(child.get("stroke-width") or 0) == 0:
                child.set("stroke-width", "1")
        if "font_size" in changes and _local(child.tag) in ("text", "tspan"):
            style = re.sub(r"font-size\s*:[^;]*;?", "", child.get("style", "")).strip()
            child.attrib.pop("font-size", None)
            if top or child.get("style") is not None:
                child.set("style", "font-size: %s; %s" % (changes["font_size"], style))


@op("style_shapes", timeout=120.0, mutates=True)
def op_style_shapes(params):
    doc = resolve_document(params.get("document"))
    node = _vector_layer(doc, params.get("layer"))
    shapes = _shapes(node)
    targets = _refs(params, shapes)
    k = 1.0 / _scale_to_px(doc)
    changes = {}
    for key in ("fill", "stroke"):
        if params.get(key) is not None:
            changes[key] = str(params[key])
    sizes = {}
    for key in ("stroke_width", "font_size"):
        if params.get(key) is not None:
            sizes[key] = _as_float(params[key], key) * k
    if not changes and not sizes:
        raise OpError("Give at least one of fill, stroke, stroke_width, font_size.")

    plans = []
    for shape in targets:
        svg = shape.toSvg()
        if "url(#" in svg:
            raise OpError(
                "Shape {0!r} is painted with a gradient or pattern, which "
                "restyling would lose. Remove it and add it again.".format(shape.name())
            )
        root = ET.fromstring(_wrap_svg(doc, svg))
        element = next(e for e in root if not e.tag.endswith("defs"))
        _restore_text_transforms(shape, element, QTransform())
        # Sizes are written in the shape's own units, so undo its scaling.
        m = shape.absoluteTransformation()
        own = math.sqrt(abs(m.m11() * m.m22() - m.m12() * m.m21())) or 1.0
        _restyle(
            element, dict(changes, **{n: "%.3f" % (v / own) for n, v in sizes.items()})
        )
        if "stroke" in changes or "stroke_width" in sizes:
            # Outline behind the letters; over them a wide stroke hides the text.
            for text in _text_elements(element):
                text.set("paint-order", "stroke")
                text.set("stroke-linejoin", "round")
        plans.append((shapes.index(shape), ET.tostring(root, encoding="unicode")))

    for position, svg in plans:
        old = shapes[position]
        name = old.name()
        added = node.addShapesFromSvg(svg)
        if not added:
            raise OpError("Krita could not rebuild shape {0!r}.".format(name))
        old.remove()
        added[0].setName(name)
        shapes[position] = added[0]
    _restack(shapes)

    doc.waitForDone()
    return _finish(doc, node)


# --------------------------------------------------------------------------
# align
# --------------------------------------------------------------------------


def _num(value, key, low=-_LIMIT, high=_LIMIT):
    number = _as_float(value, key)
    if not math.isfinite(number) or not low <= number <= high:
        raise OpError(
            "{0} must be between {1:g} and {2:g}, got {3!r}".format(
                key, low, high, value
            )
        )
    return number


def _show(doc):
    """Make the image current: vector layers repaint from a short timer, which
    needs event-loop time (the same pump the bridge uses after closing)."""
    doc.setModified(True)
    _repaint(doc)


def _require_editable(doc, node):
    current = node
    while current is not None and current.parentNode() is not None:
        if current.locked():
            raise OpError("Layer {0!r} is locked.".format(current.name()))
        current = current.parentNode()


@op("align_shapes", timeout=120.0, mutates=True)
def op_align_shapes(params):
    doc = resolve_document(params.get("document"))
    node = _vector_layer(doc, params.get("layer"))
    _require_editable(doc, node)
    align = params.get("align")
    distribute = params.get("distribute")
    if not align and not distribute:
        raise OpError("Give align, distribute or both.")
    if align and align not in (
        "left",
        "right",
        "top",
        "bottom",
        "center_x",
        "center_y",
    ):
        raise OpError("align is left, right, top, bottom, center_x or center_y")
    if distribute and distribute not in ("horizontal", "vertical"):
        raise OpError("distribute is horizontal or vertical")
    gap = None if params.get("gap") is None else _num(params["gap"], "gap", 0, 1e5)
    if gap is not None and not distribute:
        raise OpError("gap goes with distribute.")
    horizontal = distribute == "horizontal"
    if align and distribute and horizontal == (align in ("left", "right", "center_x")):
        raise OpError(
            "align {0} and distribute {1} move along the same axis and would "
            "undo each other.".format(align, distribute)
        )

    shapes = _shapes(node)
    refs = _req(params, "shapes")
    if not isinstance(refs, list) or not refs:
        raise OpError("shapes must be a non-empty list of names or indexes")
    targets = []
    for ref in refs:
        shape = _find_shape(shapes, ref)
        if shape not in targets:
            targets.append(shape)
    if len(targets) < 2:
        raise OpError("Need at least two shapes.")

    units = []
    for shape in targets:
        units.append(
            {"shape": shape, "box": _rect_px(doc, shape), "dx": 0.0, "dy": 0.0}
        )

    if align:
        union = units[0]["box"]
        for unit in units[1:]:
            union = union.united(unit["box"])
        for unit in units:
            box = unit["box"]
            if align == "left":
                unit["dx"] = union.left() - box.left()
            elif align == "right":
                unit["dx"] = union.right() - box.right()
            elif align == "center_x":
                unit["dx"] = union.center().x() - box.center().x()
            elif align == "top":
                unit["dy"] = union.top() - box.top()
            elif align == "bottom":
                unit["dy"] = union.bottom() - box.bottom()
            else:
                unit["dy"] = union.center().y() - box.center().y()

    if distribute:

        def low(u):
            return u["box"].left() if horizontal else u["box"].top()

        def extent(u):
            return u["box"].width() if horizontal else u["box"].height()

        order = sorted(units, key=lambda u: low(u) + extent(u) / 2.0)
        space = gap
        if space is None:
            end = max(low(u) + extent(u) for u in order)
            space = (end - low(order[0]) - sum(extent(u) for u in order)) / (
                len(order) - 1
            )
        at = low(order[0])
        for unit in order:
            unit["dx" if horizontal else "dy"] = at - low(unit)
            at += extent(unit) + space

    k = 1.0 / _scale_to_px(doc)
    for unit in units:
        move = QTransform().translate(unit["dx"] * k, unit["dy"] * k)
        shape = unit["shape"]
        shape.update()  # repaint where it was, too
        shape.setTransformation(shape.transformation() * move)
        shape.update()
    doc.waitForDone()
    _show(doc)
    result = {
        "layer": node.name(),
        "shapes": _shape_list(doc, node),
    }
    if distribute:
        result["gap"] = round(space, 2)
    return result


def _walk_layers(node):
    for child in node.childNodes():
        if not child.visible():
            continue
        if child.type() == "vectorlayer":
            yield child
        elif child.type() == "grouplayer":
            for inner in _walk_layers(child):
                yield inner


# --------------------------------------------------------------------------
# icons
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# animation
# --------------------------------------------------------------------------


@op("import_animation", timeout=180.0, mutates=True)
def op_import_animation(params):
    doc = resolve_document(params.get("document"))
    files = [_abspath(f, "files") for f in _req(params, "files")]
    missing = [f for f in files if not os.path.isfile(f)]
    if not files or missing:
        raise OpError(
            "Missing frame file(s): {0}".format(", ".join(missing) or "none given"),
            kind="not_found",
        )
    first = _as_int(_arg(params, "first_frame", 0), "first_frame")
    step = _as_int(_arg(params, "step", 1), "step")
    if step < 1:
        raise OpError("step must be 1 or more")
    before = {str(n.uniqueId().toString()) for n in doc.rootNode().childNodes()}
    animated = any(n.animated() for n in doc.rootNode().findChildNodes("", True, True))
    previous = doc.batchmode()
    doc.setBatchmode(True)
    try:
        ok = doc.importAnimation(files, first, step)
        doc.waitForDone()
    finally:
        doc.setBatchmode(previous)
    new = [
        n
        for n in doc.rootNode().childNodes()
        if str(n.uniqueId().toString()) not in before
    ]
    if not ok or not new:
        raise OpError("Krita could not import those frames.")
    last = first + step * (len(files) - 1)
    if params.get("name"):
        new[0].setName(str(params["name"]))
    if last > doc.fullClipRangeEndTime() or _as_bool(
        _arg(params, "set_range", True), "set_range"
    ):
        doc.setFullClipRangeStartTime(min(first, doc.fullClipRangeStartTime()))
        end = last + step - 1
        # Never cut short an animation that was already there.
        if animated:
            end = max(end, doc.fullClipRangeEndTime())
        doc.setFullClipRangeEndTime(end)
    _refresh(doc)
    if params.get("fps") is not None:
        doc.setFramesPerSecond(_as_int(params["fps"], "fps"))
        doc.waitForDone()
    return {
        "layer": new[0].name(),
        "keyframes": [t for t in range(first, last + 1) if new[0].hasKeyframeAtTime(t)],
        "last_frame": doc.fullClipRangeEndTime(),
        "fps": doc.framesPerSecond(),
    }


@op("set_frame", timeout=30.0)
def op_set_frame(params):
    doc = resolve_document(params.get("document"))
    frame = _as_int(_req(params, "frame"), "frame")
    if not 0 <= frame <= 100000:
        raise OpError("frame must be 0 to 100000")
    doc.setCurrentTime(frame)
    _refresh(doc)
    return {
        "frame": doc.currentTime(),
        "first": doc.fullClipRangeStartTime(),
        "last": doc.fullClipRangeEndTime(),
    }


@op("export_frames", timeout=600.0)
def op_export_frames(params):
    from krita import InfoObject

    doc = resolve_document(params.get("document"))
    folder = _abspath(_req(params, "folder"), "folder")
    first = _as_int(
        _arg(params, "first_frame", doc.fullClipRangeStartTime()), "first_frame"
    )
    last = _as_int(_arg(params, "last_frame", doc.fullClipRangeEndTime()), "last_frame")
    if last < first or last - first > 999:
        raise OpError("Ask for 1 to 1000 frames.")
    targets = [
        os.path.join(folder, "frame%04d.png" % t) for t in range(first, last + 1)
    ]
    for target in targets:
        _guard_overwrite(target, params)
    _ensure_parent_dir(targets[0])
    current = doc.currentTime()
    previous = doc.batchmode()
    doc.setBatchmode(True)
    try:
        for time_, target in zip(range(first, last + 1), targets):
            doc.setCurrentTime(time_)
            _refresh(doc)
            if not doc.exportImage(target, InfoObject()):
                raise OpError("Krita could not write {0}.".format(target))
            doc.waitForDone()
    finally:
        doc.setCurrentTime(current)
        doc.setBatchmode(previous)
        _refresh(doc)
    return {"frames": len(targets), "folder": folder}


# --------------------------------------------------------------------------
# Krita menus and dialogs
# --------------------------------------------------------------------------


@op("list_actions", timeout=30.0)
def op_list_actions(params):
    query = str(_arg(params, "query", "")).lower()
    found = []
    for action in _krita().actions():
        ident = action.objectName()
        text = action.text().replace("&", "")
        if ident and (query in ident.lower() or query in text.lower()):
            found.append({"id": ident, "text": text, "enabled": action.isEnabled()})
    found.sort(key=lambda a: a["id"])
    return {"matches": len(found), "actions": found[:100]}


def _dialog():
    app = QtWidgets.QApplication
    return app.activeModalWidget() or app.activePopupWidget()


def _controls(dialog):
    qt = QtWidgets
    kinds = (
        qt.QAbstractButton,
        qt.QAbstractSpinBox,
        qt.QLineEdit,
        qt.QComboBox,
        qt.QAbstractSlider,
        qt.QLabel,
    )
    found = []
    for widget in dialog.findChildren(qt.QWidget):
        if not widget.isVisible() or not isinstance(widget, kinds):
            continue
        # The line edit inside a spin box or combo is not a control of its own.
        if isinstance(widget, qt.QLineEdit) and isinstance(
            widget.parent(), (qt.QAbstractSpinBox, qt.QComboBox)
        ):
            continue
        found.append(widget)
    return found


def _describe_control(index, widget):
    qt = QtWidgets
    entry = {"index": index, "name": widget.objectName()}
    if isinstance(widget, qt.QAbstractButton):
        entry.update(type="button", text=widget.text().replace("&", ""))
        if widget.isCheckable():
            entry.update(type="toggle", value=widget.isChecked())
    elif isinstance(widget, qt.QLabel):
        entry.update(type="label", text=widget.text())
    elif isinstance(widget, qt.QComboBox):
        entry.update(
            type="choice",
            value=widget.currentText(),
            choices=[widget.itemText(i) for i in range(min(widget.count(), 50))],
        )
    elif isinstance(widget, qt.QLineEdit):
        entry.update(type="text", value=widget.text())
    elif isinstance(widget, qt.QAbstractSlider):
        entry.update(type="slider", value=widget.value())
    else:
        entry.update(type="number", value=widget.text())
    if not widget.isEnabled():
        entry["enabled"] = False
    return entry


@op("inspect_dialog", timeout=30.0)
def op_inspect_dialog(params):
    dialog = _dialog()
    if dialog is None:
        return {"open": False}
    return {
        "open": True,
        "title": dialog.windowTitle(),
        "controls": [_describe_control(i, w) for i, w in enumerate(_controls(dialog))],
    }


def _set_control(widget, value):
    qt = QtWidgets
    if not widget.isEnabled():
        raise OpError("That control is disabled.")
    if isinstance(widget, qt.QAbstractButton):
        # A push button may open a modal window; only `button` defers safely.
        if not widget.isCheckable():
            raise OpError("Press that button with `button`, not `set`.")
        if widget.isChecked() != _as_bool(value, "value"):
            widget.click()
    elif isinstance(widget, qt.QComboBox):
        index = widget.findText(str(value))
        if index < 0:
            raise OpError("No choice {0!r}.".format(value))
        widget.setCurrentIndex(index)
    elif isinstance(widget, qt.QLineEdit):
        widget.setText(str(value))
    elif isinstance(widget, qt.QDoubleSpinBox):
        widget.setValue(_as_float(value, "value"))
    elif isinstance(widget, (qt.QSpinBox, qt.QAbstractSlider)):
        widget.setValue(_as_int(value, "value"))
    else:
        raise OpError("That control cannot be set.")


@op("answer_dialog", timeout=30.0, mutates=True)
def op_answer_dialog(params):
    dialog = _dialog()
    if dialog is None:
        raise OpError("No dialog is open.", kind="not_found")
    controls = _controls(dialog)
    for change in _arg(params, "set", []):
        index = _as_int(change.get("index"), "index")
        if not 0 <= index < len(controls):
            raise OpError("No control {0}. See inspect_dialog.".format(index))
        _set_control(controls[index], change.get("value"))
    button = params.get("button")
    if button is None:
        return op_inspect_dialog({})
    wanted = str(button).strip().lower()
    qt = QtWidgets
    matches = [
        w
        for i, w in enumerate(controls)
        if isinstance(w, qt.QAbstractButton)
        and (w.text().replace("&", "").lower() == wanted or str(i) == wanted)
    ]
    if matches:
        if not matches[0].isEnabled():
            raise OpError("Button {0!r} is disabled.".format(button))
        _when_idle(matches[0].click)
    elif wanted in ("accept", "reject") and hasattr(dialog, wanted):
        _when_idle(getattr(dialog, wanted))
    else:
        raise OpError(
            "No button {0!r}; use its text, index, accept or reject.".format(button),
            kind="not_found",
        )
    return {"pressed": str(button)}
