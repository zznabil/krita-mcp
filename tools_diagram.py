"""MCP tool definitions for the diagram operations."""

import os

import svgprep

BUILTIN_ICONS = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "pykrita", "krita_mcp", "icons")


def _icon_folders(folder=None):
    """Lowest priority first: built-in, the user's library, then `folder`."""
    user = os.environ.get("KRITA_MCP_ICONS") or os.path.join(
        os.path.expanduser("~"), "Pictures", "krita-icons")
    return [BUILTIN_ICONS, user] + ([os.path.expanduser(folder)] if folder else [])


def _icons(folder=None):
    found = {}
    for root in _icon_folders(folder):
        for base, _dirs, files in os.walk(root):
            for name in files:
                if name.lower().endswith(".svg"):
                    found[os.path.splitext(name)[0]] = os.path.join(base, name)
    return found


def _list_icons(args):
    query = (args.get("query") or "").lower()
    names = sorted(n for n in _icons(args.get("folder")) if query in n.lower())
    return {"matches": len(names), "icons": names[:200],
            "folders": _icon_folders(args.get("folder"))}


def _place_icon(args):
    icons = _icons(args.pop("folder", None))
    name = args["icon"]
    if name not in icons:
        raise ValueError("No icon {0!r}. See list_icons.".format(name))
    with open(icons[name], encoding="utf-8-sig") as handle:
        args["svg"] = svgprep.prepare(handle.read())[0]
    return "place_icon", args


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    text = {"type": "string"}
    number = {"type": "number"}
    integer = {"type": "integer"}
    flag = {"type": "boolean"}
    doc = {"document": DOCUMENT_PROP}
    layer = dict(doc, layer=LAYER_PROP)
    shape = {"type": ["string", "integer"],
             "description": "Shape name or index from list_shapes."}
    shapes = {"type": "array", "items": shape, "minItems": 1}

    def props(base, **extra):
        return dict(base, **extra)

    return [
        tool("checkpoint",
             "Save a restore point of a document. Do this before risky edits. "
             "Does not change the document or its file.",
             props(doc, label=text)),
        tool("list_checkpoints", "List saved restore points, newest last.",
             {"limit": integer}),
        tool("restore_checkpoint",
             "Put a document back to a checkpoint. The current state is "
             "checkpointed first (`undo_with`). The file on disk is not touched "
             "until you save.",
             props(doc, id=text), required=["id"]),
        tool("layout_check",
             "Find layout faults on vector layers: text on text, text crossing a "
             "box edge, lines through text, boxes partly overlapping, shapes off "
             "the canvas. Run after drawing a diagram.",
             props(layer, tolerance=number)),
        tool("transform_shapes",
             "Move, resize or rotate vector shapes (pixels). dx/dy move by; x/y "
             "set the top-left. Connectors and icon labels follow.",
             props(layer, shapes=shapes, dx=number, dy=number, x=number, y=number,
                   scale=number, scale_x=number, scale_y=number, rotate=number),
             required=["shapes"]),
        tool("style_shapes",
             "Change fill, stroke, stroke width or font size of vector shapes.",
             props(layer, shapes=shapes, fill=text, stroke=text,
                   stroke_width=number, font_size=number),
             required=["shapes"]),
        tool("connect_shapes",
             "Draw a connector between two shapes on one vector layer. It "
             "follows them when moved with transform_shapes.",
             props(layer, **{"from": shape, "to": shape},
                   route={"type": "string", "enum": ["straight", "elbow"]},
                   arrow={"type": "string", "enum": ["none", "end", "both"]},
                   stroke=text, stroke_width=number, name=text),
             required=["from", "to"]),
        tool("update_connectors",
             "Redraw connectors after shapes were moved by hand in Krita.",
             layer),
        tool("list_icons",
             "List icons for place_icon: built-ins plus SVG files in "
             "~/Pictures/krita-icons (or `folder`).",
             {"query": text, "folder": text}, local=_list_icons),
        tool("place_icon",
             "Place a library icon on a vector layer. x, y is its top-left in "
             "pixels; optional label below it.",
             props(layer, icon=text, x=number, y=number, width=number, label=text,
                   font_size=number, name=text, folder=text),
             required=["icon", "x", "y"], transform=_place_icon),
        tool("import_animation",
             "Make a new animated layer from image files, one keyframe each.",
             props(doc, files={"type": "array", "items": text, "minItems": 1},
                   first_frame=integer, step=integer, fps=integer, name=text,
                   set_range=flag),
             required=["files"]),
        tool("set_frame",
             "Show an animation frame, so drawing and transforms edit it.",
             props(doc, frame=integer),
             required=["frame"]),
        tool("export_frames", "Export animation frames as numbered PNG files.",
             props(doc, folder=text, first_frame=integer, last_frame=integer,
                   overwrite=flag),
             required=["folder"]),
        tool("list_actions", "Search Krita's menu actions by id or name.",
             {"query": text}),
        tool("inspect_dialog",
             "Describe the open Krita dialog: title and numbered controls. "
             "Native Windows file pickers are not visible here.", {}),
        tool("answer_dialog",
             "Set controls in the open Krita dialog, then optionally press a "
             "button (text, index, accept or reject).",
             {"set": {"type": "array", "items": {
                 "type": "object",
                 "properties": {"index": integer,
                                "value": {"type": ["string", "number", "boolean"]}},
                 "required": ["index", "value"], "additionalProperties": False}},
              "button": {"type": ["string", "integer"]}}),
    ]
