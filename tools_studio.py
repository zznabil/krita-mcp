"""MCP tool definitions for the studio operations."""


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    integer = {"type": "integer"}
    string = {"type": "string"}
    boolean = {"type": "boolean"}
    array = {"type": "array"}

    def say(kind, text):
        return dict(kind, description=text)

    return [
        tool("flat_fill",
             "Flat colours under line art: fills enclosed regions of a line "
             "layer on a new layer below it; the line art is not changed.",
             {"document": DOCUMENT_PROP, "layer": LAYER_PROP,
              "seeds": say(array, "[[x, y] or {at: [x, y], color}]; omit to "
                                  "fill every enclosed region."),
              "colors": say(array, "Colours to cycle through."),
              "gap": say(integer, "Close line gaps up to this many pixels."),
              "expand": say(integer, "Pixels to tuck under lines, default 2."),
              "min_area": integer, "threshold": integer,
              "include_background": boolean, "name": string},
             required=["layer"]),
        tool("contact_sheet",
             "Mood board / review sheet from image files or a folder, as a new "
             "document, or a PNG if `output` is given.",
             {"paths": array, "folder": string, "output": string,
              "overwrite": boolean, "title": string,
              "captions": say(array, "One per image; default file names."),
              "columns": integer, "cell_width": integer,
              "cell_height": integer, "background": string, "name": string}),
        tool("export_variants",
             "Export the artwork to several sizes without changing it.",
             {"document": DOCUMENT_PROP, "folder": string,
              "sizes": say(array, "square, story, landscape, portrait or "
                                  "{width, height, name}."),
              "fit": {"type": "string", "enum": ["crop", "pad"]},
              "focus": say(array, "[x, y] canvas point kept in view when cropping."),
              "background": string, "basename": string, "overwrite": boolean},
             required=["folder", "sizes"]),
        tool("check_palette",
             "Percentage of pixels off a brand palette, with an image marking "
             "them in magenta.",
             {"document": DOCUMENT_PROP, "layer": LAYER_PROP,
              "palette": say(array, "Allowed colours."),
              "tolerance": say(integer, "Per channel 0-255, default 16.")},
             required=["palette"], image=True),
        tool("colorways",
             "One PNG per colorway, remapping given colours; the document is "
             "not changed.",
             {"document": DOCUMENT_PROP, "folder": string,
              "colorways": say(array, "[{name, map: [{from, to}]}]"),
              "tolerance": integer, "basename": string, "overwrite": boolean},
             required=["folder", "colorways"]),
    ]
