"""MCP tool definitions for the plan operations."""


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    number = {"type": "number"}
    string = {"type": "string"}
    point = {"type": "array", "items": number, "minItems": 2, "maxItems": 2}
    line = {"type": "array", "items": point}
    return [
        tool("floor_plan",
             "Draw a floor plan to scale on a new vector layer, centred on the page. "
             "Walls, openings and rooms are in real millimetres; scale 50 means 1:50.",
             {"document": DOCUMENT_PROP, "scale": number,
              "walls": {"type": "array", "items": line,
                        "description": "[[[x, y], ...], ...] polylines; repeat the first point to close."},
              "thickness": dict(number, description="Wall thickness, default 200."),
              "openings": {"type": "array", "items": {"type": "object"},
                           "description": "{type: door|window, wall, segment, at (mm along "
                                          "the segment), width, flip}"},
              "rooms": {"type": "array", "items": {"type": "object"},
                        "description": "{name, points}; area is computed from the points."},
              "margin": dict(number, description="Paper mm, default 15."),
              "name": string},
             required=["scale", "walls"]),
        tool("add_dimension",
             "Dimension line between two pixel points, labelled with the real length "
             "in mm at the given scale, on a new vector layer.",
             {"document": DOCUMENT_PROP, "from": point, "to": point, "scale": number,
              "offset": dict(number, description="Paper mm from the points, default 8; "
                                                 "positive is left of from->to as seen on screen, "
                                                 "negative the other side."),
              "name": string},
             required=["from", "to", "scale"]),
        tool("title_block",
             "Drawing border and title block, bottom right, sized in paper mm, on a new vector layer.",
             {"document": DOCUMENT_PROP, "title": string, "project": string, "drawn_by": string,
              "date": string, "scale": string, "sheet": string},
             required=["title"]),
        tool("scale_bar",
             "Metre scale bar with its left top at pixel x, y, optionally with a north arrow.",
             {"document": DOCUMENT_PROP, "scale": number, "x": number, "y": number,
              "length": dict(number, description="Real mm, default 5000."),
              "north": dict(number, description="Degrees clockwise from page up; omit for no arrow.")},
             required=["scale", "x", "y"]),
    ]
