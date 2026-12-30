"""MCP tool definitions for the art operations."""


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    number = {"type": "number"}
    integer = {"type": "integer"}
    string = {"type": "string"}
    boolean = {"type": "boolean"}
    color = {"type": ["string", "array"],
             "description": "#rrggbb, SVG name or [r,g,b,a]."}

    def points(extra=0):
        return {"type": "array", "items": {
            "type": "array", "items": number,
            "minItems": 2, "maxItems": 2 + extra}}

    def on_layer(**properties):
        return dict({"document": DOCUMENT_PROP, "layer": LAYER_PROP},
                    **properties)

    return [
        tool("list_brush_presets",
             "Names of the installed Krita brush presets, for paint_stroke.",
             {"contains": {"type": "string",
                           "description": "Only names containing this text."}}),
        tool("paint_stroke",
             "Paint a stroke on a paint layer with a real Krita brush preset. "
             "Points are [x, y] or [x, y, pressure 0-1]. With pressures the "
             "stroke is built from short chained segments; whether pressure "
             "changes width or opacity depends on the preset. Opacity below "
             "100 writes pixels directly (not undoable).",
             on_layer(
                 points=dict(points(1), description=(
                     "[[x, y] or [x, y, pressure 0-1], ...]")),
                 preset=dict(string, description=(
                     "Preset name or unique part of it; default is the brush "
                     "currently selected in Krita.")),
                 color=color,
                 size=dict(number, description="Brush diameter in pixels; "
                                               "default is the preset's."),
                 opacity=dict(number, description="Percent, default 100."),
                 smooth=dict(boolean, description=(
                     "Curve through the points instead of straight lines."))),
             required=["points"]),
        tool("place_image",
             "Put an image file on a new paint layer with its top-left at x, y. "
             "Give `scale`, or `width`/`height` (one keeps the aspect ratio).",
             {"document": DOCUMENT_PROP, "path": string, "x": integer,
              "y": integer, "scale": number, "width": integer,
              "height": integer, "name": string},
             required=["path"]),
        tool("transform_layer",
             "Scale, shear, rotate (in that order, about the content's centre) "
             "and then move one paint or group layer. `x`/`y` place the content's "
             "top-left; `dx`/`dy` move it relatively.",
             on_layer(
                 scale=number, scale_x=number, scale_y=number,
                 rotate=dict(number, description="Degrees clockwise."),
                 shear_x=dict(number, description="Degrees."),
                 shear_y=dict(number, description="Degrees."),
                 x=integer, y=integer, dx=integer, dy=integer)),
        tool("perspective_layer",
             "Perspective-warp a paint layer so its content's corners land on "
             "four canvas points: top-left, top-right, bottom-right, "
             "bottom-left. Resamples pixels (not undoable).",
             on_layer(corners=dict(points(), description=(
                 "[[x, y] x4: top-left, top-right, bottom-right, bottom-left]"))),
             required=["corners"]),
        tool("warp_layer",
             "Non-destructively warp a paint or group layer: each move is "
             "[from_x, from_y, to_x, to_y] in canvas pixels. Adds a transform "
             "mask; delete it to undo.",
             on_layer(
                 moves={"type": "array",
                        "description": "[[from_x, from_y, to_x, to_y], ...]",
                        "items": {
                     "type": "array", "items": number,
                     "minItems": 4, "maxItems": 4}},
                 mode={"type": "string",
                       "enum": ["rigid", "similitude", "affine"]},
                 pin_corners=dict(boolean, description=(
                     "Hold the content's corners still; default true.")),
                 name=string),
             required=["moves"]),
        tool("select_shape",
             "Select an ellipse (x, y, width, height), a polygon (points) or "
             "pixels by colour (`color` or `at`, with `tolerance`; all matching "
             "pixels, of `layer` or else the merged image). Rectangles, grow and "
             "shrink are in set_selection.",
             on_layer(
                 shape={"type": "string",
                        "enum": ["ellipse", "polygon", "color"]},
                 x=number, y=number, width=number, height=number,
                 points=dict(points(), description="[[x, y], ...]"),
                 color=color,
                 at=dict(points()["items"], description="[x, y] to sample."),
                 tolerance=dict(integer, description=(
                     "Largest difference per channel, 0-255; default 16.")),
                 feather=dict(integer, description="Feather radius in pixels."),
                 invert=boolean,
                 combine={"type": "string", "enum": [
                     "replace", "add", "subtract", "intersect"]}),
             required=["shape"]),
        tool("add_adjustment",
             "Add a non-destructive filter layer, or a filter mask on `layer`, "
             "editable later with set_adjustment. Limited to the current "
             "selection if there is one. Filters: invert, hsvadjustment (h, s, "
             "v), levels (lightness \"black;white;gamma;outBlack;outWhite\" "
             "as 0-1), colorbalance, desaturate (type), gaussian blur "
             "(horizRadius, vertRadius), posterize (steps), threshold "
             "(threshold). For a layer, `layer` is the one to sit above.",
             on_layer(
                 filter=string,
                 kind={"type": "string", "enum": ["layer", "mask"]},
                 settings={"type": "object"},
                 name=string),
             required=["filter"]),
        tool("set_adjustment",
             "Change the settings of an existing filter layer or filter mask.",
             on_layer(settings={"type": "object"}),
             required=["settings"]),
        tool("set_layer_style",
             "Set a layer's drop shadow and/or outline (editable Krita layer "
             "style). Replaces the layer's current style; clear=true removes it.",
             on_layer(
                 drop_shadow={
                     "type": "object",
                     "description": "Defaults: black, 75%, 120 deg, 8 px.",
                     "properties": {
                         "color": color, "opacity": number, "angle": number,
                         "distance": number, "size": number, "spread": number}},
                 outline={
                     "type": "object",
                     "description": "Defaults: black, 100%, 3 px, outside.",
                     "properties": {
                         "color": color, "opacity": number, "size": number,
                         "position": {"type": "string", "enum": [
                             "outside", "inside", "center"]}}},
                 clear=boolean)),
        tool("export_cmyk",
             "Export a flattened CMYK copy for print as .tif, .jpg or .psd. The "
             "open document is not converted.",
             {"document": DOCUMENT_PROP, "path": string,
              "profile": dict(string, description=(
                  "Installed CMYK profile; default \"Chemical proof\".")),
              "overwrite": boolean},
             required=["path"]),
    ]
