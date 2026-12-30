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
    ]
