"""Every Krita scripting method as one call: the raw utensils.

`api` reads signatures from the running Krita, so it covers whatever that Krita
exposes. It discloses that level by level: classes, then one class's method
names, then the signatures that match `help`. JSON values are converted to the
parameter types; objects come back as `$N` handles that later calls take as a
target or an argument.
"""

import base64
import contextlib
import itertools
import re

import krita as libkis

from .compat import (
    QByteArray,
    QColor,
    QImage,
    QPainterPath,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QTransform,
    QUuid,
)
from .ops import (
    HANDLES,
    OpError,
    _abspath,
    _guard_overwrite,
    _repaint,
    op,
    resolve_document,
    resolve_node,
)

_CLASSES = (
    "Krita Window View Canvas Document Node GroupLayer CloneLayer FileLayer "
    "FillLayer FilterLayer VectorLayer FilterMask SelectionMask "
    "TransparencyMask TransformMask ColorizeMask Shape GroupShape Selection "
    "Filter InfoObject ManagedColor Palette Swatch Resource Preset Channel "
    "GuidesConfig KisCubicCurve KisCubicCurvePoint"
).split()
CLASSES = {n: getattr(libkis, n) for n in _CLASSES if hasattr(libkis, n)}
_BLOCKED = {
    ("Document", "close"): "closing this way can crash Krita; use tool "
    "`document`, action `close_document`",
    ("Window", "close"): "it can discard unsaved work; close documents with "
    "`close_document`",
}
# Methods whose first argument is a file that gets written, now or by a later
# `save`.
_WRITES = {
    ("Document", "saveAs"),
    ("Document", "exportImage"),
    ("Document", "setFileName"),
    ("Node", "save"),
}
# Calls that read or write a file. Krita asks for their options in a modal
# dialog, which stalls the bridge, unless batch mode is on.
_FILE_IO = {
    ("Document", "save"),
    ("Document", "saveAs"),
    ("Document", "exportImage"),
    ("Document", "importAnimation"),
    ("Node", "save"),
    ("Krita", "openDocument"),
}
# No-argument calls that change the image.
_CHANGES = {
    "flatten",
    "remove",
    "mergeDown",
    "invert",
    "clear",
    "selectAll",
    "cut",
    "update",
    "updateAbsolute",
    "resetCache",
    "updateMask",
}
_MAX_HANDLES = 2000
_MAX_ITEMS = 500
_counter = itertools.count(1)


def _lineage(cls):
    """`cls` and the libkis classes it inherits from."""
    return [k for k in cls.__mro__ if k.__name__ in CLASSES]


def _defined(cls):
    """{name: [signature, ...]} of the methods `cls` itself adds."""
    out = {}
    for name in vars(cls):
        if name.startswith("_"):
            continue
        doc = getattr(getattr(cls, name), "__doc__", None) or ""
        lines = [l for l in doc.splitlines() if l.startswith(name + "(")]
        if lines:  # signals and inherited Qt internals have no call signature
            out[name] = lines
    return out


def _methods(cls):
    """{name: [signature, ...]} of a libkis class, inherited ones included."""
    out = {}
    for klass in reversed(_lineage(cls)):
        out.update(_defined(klass))
    return out


def _split(text):
    """Split on commas that are not inside brackets."""
    parts, depth, last = [], 0, 0
    for i, char in enumerate(text):
        if char in "[(":
            depth += 1
        elif char in "])":
            depth -= 1
        elif char == "," and not depth:
            parts.append(text[last:i])
            last = i + 1
    parts.append(text[last:])
    return [p.strip() for p in parts if p.strip()]


def _parse(signature):
    """([(name, type, has_default)], return type or None)."""
    head, _, returns = signature.partition(" -> ")
    inner = head[head.index("(") + 1 : head.rindex(")")]
    params = []
    for part in _split(inner):
        if part == "self":
            continue
        name, _, rest = part.partition(":")
        kind, _, default = rest.partition("=")
        params.append((name.strip(), kind.strip(), bool(default)))
    return params, returns.strip() or None


def _public(signature):
    return signature.replace("self, ", "").replace("(self)", "()")


def _numbers(value, count, what):
    if (
        not isinstance(value, (list, tuple))
        or len(value) not in count
        or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in value
        )
    ):
        raise OpError(
            "{0} takes a list of {1} numbers, got {2!r}".format(
                what, " or ".join(str(c) for c in count), value
            )
        )
    return value


def _path(value):
    """[[x, y], [cx1, cy1, cx2, cy2, x, y], "Z"] as a QPainterPath."""
    if not isinstance(value, list) or not value:
        raise OpError('A path is a list such as [[0,0],[10,0],"Z"]')
    path = QPainterPath()
    for i, step in enumerate(value):
        if step in ("Z", "z"):
            path.closeSubpath()
            continue
        step = _numbers(step, (2, 6), "A path step")
        if not i:
            path.moveTo(*step[-2:])
        elif len(step) == 2:
            path.lineTo(*step)
        else:
            path.cubicTo(*step)
    return path


def _color(value):
    color = QColor(value) if isinstance(value, str) else QColor()
    if not color.isValid():
        raise OpError("Not a colour: {0!r}. Use a name or #rrggbb".format(value))
    return color


def _resource(value, method):
    kinds = [
        k
        for k in ("preset", "pattern", "gradient")
        if k in method.lower() or (k == "preset" and "Brush" in method)
    ]
    kind, sep, name = value.partition(":")
    if sep and kind in ("preset", "pattern", "gradient", "palette"):
        kinds = [kind]
    else:
        name = value
    for kind in kinds or ["preset", "pattern", "gradient", "palette"]:
        found = libkis.Krita.instance().resources(kind).get(name)
        if found is not None:
            return found
    raise OpError("No resource named {0!r}".format(value), kind="not_found")


def _handle(token):
    if token not in HANDLES:
        raise OpError(
            "Handle {0} is gone (a document was closed, or it is too "
            "old); fetch the object again".format(token),
            kind="not_found",
        )
    return HANDLES[token]


def _convert(value, kind, ctx, method):
    """One JSON value as the Krita/Qt type named `kind`."""
    if isinstance(value, str) and re.fullmatch(r"\$\d+", value):
        return _handle(value)
    optional = re.fullmatch(r"Optional\[(.*)\]", kind)
    if optional:
        if value is None:
            return None
        kind = optional.group(1)
    listed = re.fullmatch(r"(?:Iterable|Sequence|List)\[(.*)\]", kind)
    if listed:
        if not isinstance(value, list):
            raise OpError("Expected a list, got {0!r}".format(value))
        return [_convert(v, listed.group(1), ctx, method) for v in value]
    union = re.fullmatch(r"Union\[(.*)\]", kind)
    if union:
        kind = _split(union.group(1))[0]

    if kind in ("int", "float", "bool", "str"):
        ok = {
            "int": lambda: isinstance(value, int) and not isinstance(value, bool),
            "float": lambda: (
                isinstance(value, (int, float)) and not isinstance(value, bool)
            ),
            "bool": lambda: isinstance(value, bool),
            "str": lambda: isinstance(value, str),
        }[kind]()
        if not ok:
            raise OpError("Expected {0}, got {1!r}".format(kind, value))
        return value
    if kind in ("QPoint", "QPointF"):
        x, y = _numbers(value, (2,), kind)
        return QPointF(x, y) if kind == "QPointF" else QPoint(int(x), int(y))
    if kind in ("QRect", "QRectF"):
        box = _numbers(value, (4,), kind)
        return QRectF(*box) if kind == "QRectF" else QRect(*[int(v) for v in box])
    if kind == "QTransform":
        return QTransform(*_numbers(value, (6, 9), kind))
    if kind == "QColor":
        return _color(value)
    if kind == "ManagedColor":
        return libkis.ManagedColor.fromQColor(_color(value), None)
    if kind == "QPainterPath":
        return _path(value)
    if kind == "QByteArray":
        if isinstance(value, dict) and "base64" in value:
            return QByteArray(base64.b64decode(value["base64"]))
        if isinstance(value, str):
            return QByteArray(value.encode("utf-8"))
    if kind == "QUuid" and isinstance(value, str):
        return QUuid(value)
    if kind == "QImage" and isinstance(value, str):
        image = QImage(_abspath(value))
        if image.isNull():
            raise OpError("Cannot read an image from {0}".format(value))
        return image
    if kind == "Node":
        return resolve_node(ctx(), value, allow_root=True)
    if kind == "Document":
        return resolve_document(value)
    if kind == "Selection":
        box = _numbers(value, (4,), "A selection rect")
        selection = libkis.Selection()
        selection.select(*[int(v) for v in box], 255)
        return selection
    if kind == "InfoObject" and isinstance(value, dict):
        info = libkis.InfoObject()
        for key, item in value.items():
            info.setProperty(key, item)
        return info
    if kind == "Filter" and isinstance(value, str):
        found = libkis.Krita.instance().filter(value)
        if found is None:
            raise OpError("No filter named {0!r}".format(value), kind="not_found")
        return found
    if kind == "Resource" and isinstance(value, str):
        return _resource(value, method)
    if kind == "Any" or kind.startswith("dict"):
        return value
    raise OpError(
        "A {0} argument must be a $handle returned by an earlier "
        "call, got {1!r}".format(kind, value)
    )


def _store(obj):
    token = "${0}".format(next(_counter))
    HANDLES[token] = obj
    while len(HANDLES) > _MAX_HANDLES:
        del HANDLES[next(iter(HANDLES))]
    return token


def _result(value, depth=0):
    """`value` as JSON; Krita objects become described handles."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, QByteArray):
        data = bytes(value)
        out = {"bytes": len(data)}
        if len(data) <= 16384:
            out["base64"] = base64.b64encode(data).decode("ascii")
        else:
            out["handle"] = _store(value)
        return out
    if isinstance(value, (QRect, QRectF)):
        return [value.x(), value.y(), value.width(), value.height()]
    if isinstance(value, (QPoint, QPointF)):
        return [value.x(), value.y()]
    if isinstance(value, QColor):
        return value.name(QColor.HexArgb if value.alpha() < 255 else QColor.HexRgb)
    if isinstance(value, QTransform):
        return [
            value.m11(),
            value.m12(),
            value.m21(),
            value.m22(),
            value.dx(),
            value.dy(),
        ]
    if isinstance(value, QUuid):
        return value.toString()
    if isinstance(value, dict):
        return {
            str(k): _result(v, depth + 1)
            for k, v in itertools.islice(value.items(), _MAX_ITEMS)
        }
    if isinstance(value, (list, tuple)):
        items = [_result(v, depth + 1) for v in value[:_MAX_ITEMS]]
        if len(value) > _MAX_ITEMS:
            items.append("... {0} more".format(len(value) - _MAX_ITEMS))
        return items
    out = {"handle": _store(value), "class": type(value).__name__}
    for key in ("name", "type"):
        getter = getattr(value, key, None)
        if callable(getter):
            got = getter()
            if isinstance(got, str):
                out[key] = got
    return out


def _target(spec, document):
    """The object a `target` string names, or a class for its static side."""
    name, _, ref = spec.partition(":")
    app = libkis.Krita.instance()
    if spec.startswith("$"):
        return _handle(spec)
    if name == "krita":
        return app
    if name == "document":
        return resolve_document(ref or document)
    if name == "node":
        return resolve_node(resolve_document(document), ref or None, allow_root=True)
    if name == "selection":
        selection = resolve_document(document).selection()
        if selection is None:
            raise OpError(
                'Nothing is selected. Make one with target "Selection", method "new".',
                kind="not_found",
            )
        return selection
    if name in ("window", "view", "canvas"):
        window = app.activeWindow()
        view = window.activeView() if window else None
        found = window if name == "window" else view
        if found is None:
            raise OpError("Krita has no active {0}".format(name), kind="not_found")
        return found.canvas() if name == "canvas" else found
    if spec in CLASSES:
        return CLASSES[spec]
    raise OpError(
        "Unknown target {0!r}. Use krita, window, view, canvas, "
        "document, node, node:<layer>, selection, $handle or a class "
        "name".format(spec)
    )


def _overview():
    return {
        "targets": [
            "krita",
            "window",
            "view",
            "canvas",
            "document",
            "node",
            "node:<layer name or path>",
            "selection",
            "$handle",
            '<ClassName> (with method "new" for Selection, InfoObject, '
            "ManagedColor, Filter)",
        ],
        "classes": [
            " < ".join(k.__name__ for k in _lineage(c)) for c in CLASSES.values()
        ],
        "next": "give `target` for its method names, or `help` to search them",
    }


def _search(text, classes):
    """{class: [signature, ...]} of the methods whose name contains `text`."""
    needle = text.lower()
    found = {}
    for cls in classes:
        matches = [
            _public(s)
            for name, lines in sorted(_defined(cls).items())
            if needle in name.lower()
            for s in lines
        ]
        if matches:
            found[cls.__name__] = matches
    return found


@contextlib.contextmanager
def _batch_mode(targets):
    """Batch mode on for `targets`, restored afterwards."""
    saved = [(t, t.batchmode()) for t in targets]
    try:
        for target, _ in saved:
            target.setBatchmode(True)
        yield
    finally:
        for target, before in saved:
            target.setBatchmode(before)


def _changed_document(target, args, named):
    """The document a call changed: the target, the one holding a layer the
    call used, the one `document` names, else the active one."""
    app = libkis.Krita.instance()
    if isinstance(target, libkis.Document):
        return target
    for node in [target] + args:
        if isinstance(node, libkis.Node):
            uid = node.uniqueId()
            for doc in app.documents():
                if doc.nodeByUniqueID(uid) is not None:
                    return doc
    return named or app.activeDocument()


@op("api", timeout=180.0, mutates=True)
def op_api(params):
    spec = params.get("target")
    wanted = params.get("help")
    if not spec:
        return (
            {"matches": _search(str(wanted), CLASSES.values())}
            if wanted
            else _overview()
        )
    method = params.get("method")
    target = _target(str(spec), params.get("document"))
    cls = target if isinstance(target, type) else type(target)
    if wanted:
        return {"matches": _search(str(wanted), _lineage(cls))}
    if not method:
        return {
            "class": cls.__name__,
            "methods": sorted(_defined(cls)),
            "inherits": [k.__name__ for k in _lineage(cls) if k is not cls],
        }
    methods = _methods(cls)

    given = params.get("params") or []
    if not isinstance(given, list):
        raise OpError("params must be a list of positional arguments")
    if isinstance(target, type) and method == "new":
        args = [_convert(v, "str", None, method) for v in given]
        return {"result": _result(cls(*args))}
    if method not in methods:
        close = [n for n in sorted(methods) if str(method).lower() in n.lower()]
        raise OpError(
            "{0} has no method {1!r}.{2}".format(
                cls.__name__,
                method,
                " Similar: " + ", ".join(close[:8])
                if close
                else " Omit `method` to list them.",
            ),
            kind="not_found",
        )
    for owner in (k.__name__ for k in cls.__mro__):
        if (owner, method) in _BLOCKED:
            raise OpError(
                "{0}.{1} is blocked: {2}".format(
                    owner, method, _BLOCKED[owner, method]
                ),
                kind="unsupported",
            )

    def document():
        """The document the arguments refer to."""
        if isinstance(target, libkis.Document):
            return target
        return resolve_document(params.get("document"))

    errors = []
    for signature in methods[method]:  # overloads, first that fits
        wanted, returns = _parse(signature)
        required = sum(1 for p in wanted if not p[2])
        if not required <= len(given) <= len(wanted):
            errors.append(
                "takes {0}: {1}".format(
                    required
                    if required == len(wanted)
                    else "{0} to {1}".format(required, len(wanted)),
                    _public(signature),
                )
            )
            continue
        try:
            args = [_convert(v, p[1], document, method) for v, p in zip(given, wanted)]
        except OpError as exc:
            errors.append("{0} ({1})".format(exc, _public(signature)))
            continue
        break
    else:
        raise OpError(
            "{0}.{1}: {2}".format(cls.__name__, method, "; ".join(errors)),
            kind="invalid_arguments",
        )

    owners = {k.__name__ for k in cls.__mro__}
    if any((o, method) in _WRITES for o in owners) and args:
        args[0] = _abspath(args[0], "path")
        own = target.fileName() if method == "setFileName" else None
        _guard_overwrite(args[0], params, own=own)
    if method == "openDocument":
        args[0] = _abspath(args[0], "path")

    app = libkis.Krita.instance()
    name = params.get("document")
    named = resolve_document(name) if name else None
    quiet = []
    if any((o, method) in _FILE_IO for o in owners):
        quiet = [app, target] if isinstance(target, libkis.Document) else [app]
    with _batch_mode(quiet):
        value = getattr(target, method)(*args)

    out = {}
    if method == "openDocument" and value is not None:
        value.setBatchmode(app.batchmode())  # it inherited the forced mode
    if (
        isinstance(target, libkis.Krita)
        and value is not None
        and method in ("createDocument", "openDocument")
    ):
        window = app.activeWindow()
        if window is not None:  # an unviewed document is invisible and unlisted
            window.addView(value)
            app.setActiveDocument(value)
            out["view_added"] = True
    if method in _CHANGES or (args and returns in (None, "bool")):
        doc = _changed_document(target, args, named)
        if doc is not None and cls.__name__ not in (
            "Krita",
            "Window",
            "View",
            "Canvas",
            "InfoObject",
        ):
            if isinstance(target, (libkis.Shape, libkis.VectorLayer)):
                _repaint(doc)
            else:
                doc.refreshProjection()
                doc.waitForDone()
    out["result"] = _result(value)
    return out
