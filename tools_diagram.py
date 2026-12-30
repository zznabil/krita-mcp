"""MCP tool definitions for shape, checkpoint, frame and dialog operations."""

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
        tool("transform_shapes",
             "Move, resize or rotate vector shapes (pixels). dx/dy move by; x/y "
             "set the top-left.",
             props(layer, shapes=shapes, dx=number, dy=number, x=number, y=number,
                   scale=number, scale_x=number, scale_y=number, rotate=number),
             required=["shapes"]),
        tool("style_shapes",
             "Change fill, stroke, stroke width or font size of vector shapes.",
             props(layer, shapes=shapes, fill=text, stroke=text,
                   stroke_width=number, font_size=number),
             required=["shapes"]),
        tool("align_shapes",
             "Align and/or evenly space vector shapes. distribute without gap "
             "keeps the outer ends; with gap (pixels) stacks from the first.",
             props(layer, shapes=shapes,
                   align={"type": "string", "enum": [
                       "left", "right", "top", "bottom", "center_x", "center_y"]},
                   distribute={"type": "string", "enum": ["horizontal", "vertical"]},
                   gap=number),
             required=["shapes"]),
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
