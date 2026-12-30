"""MCP tool definitions for the teaching and data operations."""

_NUMBERS = {"type": "array", "items": {"type": "number"}}
_STRINGS = {"type": "array", "items": {"type": "string"}}
_RECT = {
    "type": "array",
    "items": {"type": "number"},
    "description": "[x, y, width, height] in pixels; default the whole canvas.",
}
_CSV = {"type": "string", "description": "Path of a UTF-8 CSV with a header row."}
_GREY = {"type": "boolean", "description": "Print-safe greys."}


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    return [
        tool(
            "plot_chart",
            "Add an editable vector chart: bar, line, pie, scatter (optional "
            "trend line with R squared), histogram or box plot, from numbers "
            "or a CSV file. Returns statistics for histogram and box. Use "
            "rect to lay several charts out as a dashboard.",
            {
                "document": DOCUMENT_PROP,
                "kind": {
                    "type": "string",
                    "enum": ["bar", "line", "pie", "scatter", "histogram", "box"],
                },
                "values": _NUMBERS,
                "labels": _STRINGS,
                "series": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "[{name, values}] for several series; "
                    "values are [x, y] pairs for scatter.",
                },
                "points": {
                    "type": "array",
                    "items": _NUMBERS,
                    "description": "[x, y] pairs for one scatter series.",
                },
                "csv": _CSV,
                "font_size": {"type": "number", "description": "Pixels."},
                "text_color": {"type": "string",
                               "description": "#ffffff on a dark page."},
                "columns": {
                    "type": "array",
                    "description": "CSV columns to plot, by name or number.",
                },
                "label_column": {
                    "type": "string",
                    "description": "CSV label column (the x values for scatter); default first.",
                },
                "bins": {"type": "integer", "description": "Histogram bins."},
                "trend": {"type": "boolean"},
                "title": {"type": "string"},
                "x_title": {"type": "string"},
                "y_title": {"type": "string"},
                "greyscale": _GREY,
                "rect": _RECT,
            },
            required=["document"],
            op="plot_chart",
        ),
        tool(
            "plot_function",
            "Plot up to six functions of x with grid, axes and legend, for "
            "example 'sin(x)', 'x^2 - 3*x' or '1/x'.",
            {
                "document": DOCUMENT_PROP,
                "expressions": _STRINGS,
                "x_min": {"type": "number"},
                "x_max": {"type": "number"},
                "y_min": {"type": "number"},
                "y_max": {"type": "number"},
                "title": {"type": "string"},
                "greyscale": _GREY,
                "rect": _RECT,
            },
            required=["document", "expressions"],
            op="plot_function",
        ),
        tool(
            "add_table",
            "Add an editable table from rows or a CSV file, with a header, "
            "right-aligned numbers and optional column totals.",
            {
                "document": DOCUMENT_PROP,
                "rows": {"type": "array", "items": {"type": "array"},
                         "description": "[[cell, ...], ...]"},
                "csv": _CSV,
                "header": {"type": "boolean"},
                "totals": {"type": "boolean"},
                "font_size": {"type": "number", "description": "Pixels."},
                "rect": _RECT,
            },
            required=["document"],
            op="add_table",
        ),
        tool(
            "label_diagram",
            "Label points of a picture with leader lines and non-overlapping "
            "labels in the side margins. blank=true makes a worksheet with "
            "numbered blanks and returns the answer key.",
            {
                "document": DOCUMENT_PROP,
                "labels": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "[{x, y, text}] in canvas pixels.",
                },
                "blank": {"type": "boolean"},
                "font_size": {"type": "number", "description": "Pixels."},
            },
            required=["document", "labels"],
            op="label_diagram",
        ),
        tool(
            "math_figure",
            "Draw a maths figure with true proportions (ranges default to "
            "-10..10; with axes=false they fit the items): axes, grid, points, "
            "segments, lines, vectors, polygons, circles, angles, shaded area "
            "under a curve (returns the integral), parametric curves and "
            "text, in maths coordinates (y up). Returns lengths, areas and "
            "angles.",
            {"document": DOCUMENT_PROP,
             "items": {"type": "array", "items": {"type": "object"},
                       "description": "{type: point(at) | segment/line/vector"
                                      "(from,to) | polygon(points,fill) | "
                                      "circle(centre,radius) | angle(at,from,"
                                      "to) | area(expression,from,to) | "
                                      "curve(x,y,t:[a,b], expressions in t) | "
                                      "text(at,text)}, plus label, colour, "
                                      "dashed."},
             "x_range": _NUMBERS, "y_range": _NUMBERS,
             "grid": {"type": "boolean"}, "axes": {"type": "boolean"},
             "rect": _RECT},
            required=["document", "items"], op="math_figure"),
        tool(
            "add_qr_code",
            "Add a scannable vector QR code for a link or message.",
            {"document": DOCUMENT_PROP, "text": {"type": "string"},
             "x": {"type": "number"}, "y": {"type": "number"},
             "size": {"type": "number",
                      "description": "Side in pixels, quiet zone included; "
                      "rounded down to whole pixels per module."},
             "error_correction": {"type": "string",
                                  "enum": ["L", "M", "Q", "H"]},
             "colour": {"type": "string", "description": "Dark colour."}},
            required=["document", "text"], op="add_qr_code"),
    ]
