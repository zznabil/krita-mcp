"""MCP tool definitions for the paint operations."""


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    number = {"type": "number"}
    integer = {"type": "integer"}
    string = {"type": "string"}
    boolean = {"type": "boolean"}
    color = {"type": ["string", "array"],
             "description": "#rrggbb, SVG name or [r,g,b,a]."}
    point = {"type": "array", "items": number, "minItems": 2, "maxItems": 2}

    def on_layer(**properties):
        return dict({"document": DOCUMENT_PROP, "layer": LAYER_PROP},
                    **properties)

    return [
        tool("fill_gradient",
             "Paint a linear or radial gradient onto a paint layer, limited to "
             "the selection if there is one. Stops are [position 0-1, colour]; "
             "default black to white. Linear runs from `start` to `end`; radial "
             "is centred on `start` with `radius` (or out to `end`). Not "
             "undoable.",
             on_layer(
                 type={"type": "string", "enum": ["linear", "radial"]},
                 stops={"type": "array", "items": {"type": "array"},
                        "description": "[[position 0-1, colour], ...]"},
                 start=point, end=point, radius=number,
                 opacity=dict(number, description="Percent, default 100."))),
        tool("export_sprite_sheet",
             "Write a PNG grid of animation frames (merged image), or of the "
             "listed `layers`, plus a .json file next to it with each frame's "
             "rectangle. Cells are canvas-sized.",
             {"document": DOCUMENT_PROP, "path": string,
              "layers": {"type": "array", "items": string, "minItems": 1},
              "first_frame": integer, "last_frame": integer,
              "columns": integer,
              "padding": dict(integer, description="Pixels between cells."),
              "overwrite": boolean},
             required=["path"]),
        tool("paint_symmetry",
             "paint_stroke, mirrored: vertical mirrors left/right, horizontal "
             "mirrors top/bottom, both does four copies, radial rotates `count` "
             "copies around `center` (default the canvas centre).",
             on_layer(
                 points={"type": "array",
                         "description": "[[x, y] or [x, y, pressure 0-1], ...]",
                         "items": {
                     "type": "array", "items": number,
                     "minItems": 2, "maxItems": 3}},
                 mode={"type": "string", "enum": [
                     "vertical", "horizontal", "both", "radial"]},
                 count=integer, center=point, preset=string, color=color,
                 size=number, opacity=number, smooth=boolean),
             required=["points"]),
        tool("tile_preview",
             "See the merged image (or one layer) repeated 3x3, to check a "
             "texture for seams.",
             on_layer(max_size=dict(
                 integer, description="Longest edge of the preview, 48-4096.")),
             image=True),
        tool("offset_wrap",
             "Shift a paint layer by dx, dy with wrap-around (default half the "
             "canvas), moving a texture's seams to the middle for fixing. Not "
             "undoable.",
             on_layer(dx=integer, dy=integer)),
        tool("compare_images",
             "Compare two image files: percentage of changed pixels, their "
             "bounding box, and a picture with the changes in red. `output` "
             "saves that picture as PNG.",
             {"path_a": string, "path_b": string, "output": string,
              "tolerance": dict(integer, description=(
                  "Ignore differences up to this per channel, 0-255.")),
              "overwrite": boolean},
             required=["path_a", "path_b"], image=True),
    ]
