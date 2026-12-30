"""MCP tool definitions for the manga operations."""


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    number = {"type": "number"}
    integer = {"type": "integer"}
    string = {"type": "string"}
    boolean = {"type": "boolean"}
    color = {"type": ["string", "array"],
             "description": "#rrggbb, SVG name or [r,g,b,a]."}
    point = {"type": "array", "items": number, "minItems": 2, "maxItems": 2}
    rect = {"type": "object", "properties": {
        "x": number, "y": number, "width": number, "height": number},
        "required": ["x", "y", "width", "height"]}
    layer = {"type": "string", "description": "Vector layer; made if missing."}

    return [
        tool("panel_layout",
             "Draw manga/comic panel borders with gutters on a vector layer. "
             "`rows` go top to bottom; each is {columns, height, slant, "
             "column_slants}: columns is a count or relative widths (listed "
             "left to right), height a relative size, slant the pixel drop "
             "(left to right) of the divider under the row, column_slants the "
             "pixel lean of each column divider. Returns panels numbered in "
             "reading order (right to left by default).",
             {"document": DOCUMENT_PROP, "layer": layer,
              "rows": {"type": "array", "items": {"type": "object", "properties": {
                  "columns": {"type": ["integer", "array"]}, "height": number,
                  "slant": number,
                  "column_slants": {"type": "array", "items": number}}}},
              "area": dict(rect, description="Frame to divide; default is the "
                                             "page less a 6% margin."),
              "gutter_x": dict(number, description="Pixels between columns."),
              "gutter_y": dict(number, description="Pixels between rows."),
              "border": number, "color": color, "right_to_left": boolean},
             required=["rows"]),
        tool("speech_balloon",
             "Add a speech balloon with editable, auto-wrapped, auto-sized "
             "text on a vector layer. x, y, width, height bound the balloon "
             "body (spikes and cloud bumps reach about 30% further). The tail "
             "points at tail_to. vertical=true sets Japanese text top to "
             "bottom, columns right to left.",
             {"document": DOCUMENT_PROP, "layer": layer,
              "shape": {"type": "string",
                        "enum": ["ellipse", "rounded", "thought", "shout"]},
              "x": number, "y": number, "width": number, "height": number,
              "text": string, "tail_to": point, "vertical": boolean,
              "font": string,
              "font_size": dict(number, description="Largest size in pixels; "
                                                    "shrinks to fit."),
              "border": number, "fill": color, "color": color,
              "text_color": color, "seed": integer},
             required=["x", "y", "width", "height"]),
        tool("effect_lines",
             "Manga focus lines (radial, clear centre) or speed lines "
             "(parallel), clipped to a panel rectangle, as one vector shape. "
             "The same seed gives the same lines.",
             {"document": DOCUMENT_PROP, "layer": layer,
              "kind": {"type": "string", "enum": ["focus", "speed"]},
              "panel": dict(rect, description="Default: the whole canvas."),
              "count": integer, "thickness": number,
              "jitter": dict(number, description="0-1, default 0.5."),
              "seed": integer, "color": color,
              "center": dict(point, description="Focus point."),
              "clear": dict(number, description="Focus: empty centre as a "
                                                "fraction of the panel, 0.3."),
              "angle": dict(number, description="Speed: direction of motion in "
                                                "degrees clockwise."),
              "length": dict(number, description="Speed: longest line as a "
                                                 "fraction of the panel.")}),
        tool("screentone",
             "Fill the selection, or a rectangle, with black halftone dots on "
             "a new paint layer (hard edged, black or transparent only). "
             "density_end makes a gradient along gradient_angle.",
             {"document": DOCUMENT_PROP,
              "layer": dict(string, description="Name of the new layer."),
              "x": number, "y": number, "width": number, "height": number,
              "lpi": dict(number, description="Lines per inch at the document "
                                              "dpi, default 60."),
              "density": dict(number, description="0-1 black, default 0.3."),
              "density_end": number,
              "angle": dict(number, description="Screen angle, default 45."),
              "gradient_angle": dict(number, description="Degrees clockwise; "
                                                         "90 is downwards.")}),
        tool("manga_template",
             "New manuscript page with trim, bleed and inner-frame guides: b4 "
             "(B4 paper, B5 trim), a4 (A4 paper, B5 trim) or a4_a5. Returns the "
             "three rectangles in pixels; pass `inner` to panel_layout's area.",
             {"name": string,
              "size": {"type": "string", "enum": ["b4", "a4", "a4_a5"]},
              "dpi": dict(integer, description="Default 600."),
              "bleed_mm": dict(number, description="Default 3.")}),
        tool("export_book",
             "Bind pages (image or .kra files, or open document names), in "
             "order, into a PDF and/or CBZ. Lossless; right-to-left by default "
             "(PDF viewer preference and ComicInfo.xml).",
             {"pages": {"type": "array", "items": string}, "pdf": string,
              "cbz": string, "right_to_left": boolean, "overwrite": boolean},
             required=["pages"]),
    ]
