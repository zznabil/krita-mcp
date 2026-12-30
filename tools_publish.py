"""MCP tool definitions for the publish operations."""


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    number = {"type": "number"}
    string = {"type": "string"}
    boolean = {"type": "boolean"}
    color = {"type": ["string", "array"],
             "description": "#rrggbb, SVG name or [r,g,b,a]."}
    numbers = {"type": "array", "items": number}
    overwrite = dict(boolean, description="Replace existing files.")

    return [
        tool("export_slices",
             "Export each visible top-level layer or group (or the listed "
             "layers) to its own PNG in a folder, trimmed to its content on "
             "the canvas. scales [1,2] also writes name@2x.png (vector layers "
             "are re-rendered, raster ones resampled; nearest=true keeps "
             "pixel art hard-edged). RGBA/U8 only. The "
             "document is not changed.",
             {"document": DOCUMENT_PROP, "folder": string,
              "layers": {"type": "array", "items": string},
              "scales": numbers, "nearest": {"type": "boolean"},
              "overwrite": overwrite},
             required=["folder"]),
        tool("export_pdf",
             "Write the merged image to a one-page PDF at an exact trim size. "
             "With bleed_mm the page grows by the bleed and the art fills it; "
             "crop_marks adds marks outside the bleed. Named sizes turn to "
             "match the image unless orientation says otherwise.",
             {"document": DOCUMENT_PROP, "path": string,
              "page": {"type": ["string", "object"],
                       "description": "A3, A4, A5, letter, document (size "
                                      "from the document's dpi) or "
                                      "{width_mm, height_mm}."},
              "orientation": {"type": "string",
                              "enum": ["auto", "portrait", "landscape"]},
              "fit": {"type": "string",
                      "enum": ["contain", "cover", "stretch", "actual"],
                      "description": "Default contain."},
              "bleed_mm": number, "crop_marks": boolean,
              "overwrite": overwrite},
             required=["path", "page"]),
        tool("add_text",
             "Add editable vector text that wraps inside a box. x, y is the "
             "box's top-left and all sizes are document pixels. Newlines are "
             "kept. With height, reports whether the text overflows it.",
             {"document": DOCUMENT_PROP,
              "layer": dict(string, description=(
                  "Vector layer; created if missing. Default Text.")),
              "text": string, "x": number, "y": number, "width": number,
              "height": number,
              "font": dict(string, description="Installed family, default "
                                               "Arial. See list_fonts."),
              "size": dict(number, description="Pixels, default 32."),
              "color": color,
              "align": {"type": "string", "enum": ["left", "center", "right"]},
              "line_height": dict(number, description="Multiple of size, "
                                                      "default 1.2."),
              "name": string},
             required=["text", "x", "y", "width"]),
        tool("list_fonts",
             "Installed font families.",
             {"contains": dict(string, description="Only names containing this.")}),
        tool("export_svg",
             "Save the visible vector layers (or one layer) as an SVG the size "
             "of the canvas. Raster layers are left out and reported.",
             {"document": DOCUMENT_PROP, "path": string, "layer": LAYER_PROP,
              "overwrite": overwrite},
             required=["path"]),
        tool("set_guides",
             "Replace the document's guides: pixel positions, and/or a grid "
             "from columns, rows, margin and gutter.",
             {"document": DOCUMENT_PROP,
              "vertical": dict(numbers, description="x positions."),
              "horizontal": dict(numbers, description="y positions."),
              "columns": {"type": "integer"}, "rows": {"type": "integer"},
              "margin": number, "gutter": number, "append": boolean,
              "clear": boolean, "visible": boolean}),
        tool("check_contrast",
             "WCAG 2 contrast ratio of two colours with AA/AAA pass or fail.",
             {"foreground": color, "background": color},
             required=["foreground", "background"]),
    ]
