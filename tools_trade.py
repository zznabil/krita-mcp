"""MCP tool definitions for the trade operations."""

_SYMBOL_NAMES = (
    "electrical: socket, switch, light, downlight, fan, db, data, tv, aircon, "
    "smoke_detector; plumbing: wc, basin, sink, shower, bathtub, floor_trap, "
    "valve, water_meter, tap, water_heater; furniture: sofa, armchair, "
    "bed_single, bed_queen, bed_king, table_round, table_rect, chair, desk, "
    "wardrobe, fridge, stove, washer"
)
_SCALE = {"type": "number", "description": "Drawing scale: 50 for 1:50."}
_CALIBRATE = {
    "type": "object",
    "description": "Instead of scale: {points: [[x,y],[x,y]], length_mm} for "
    "a known length on an imported drawing.",
}
_POINTS = {
    "type": "array",
    "items": {"type": "array"},
    "description": "[x, y] canvas pixels.",
}


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    return [
        tool(
            "place_symbols",
            "Place electrical, plumbing and furniture symbols on a plan, with "
            "optional legend. Furniture and sanitary ware are drawn at real "
            "size for the scale. Symbols: " + _SYMBOL_NAMES + ".",
            {
                "document": DOCUMENT_PROP,
                "symbols": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "[{type, x, y, rotation, label}]",
                },
                "scale": _SCALE,
                "calibrate": _CALIBRATE,
                "symbol_size": {
                    "type": "number",
                    "description": "Multiplier for marker symbols.",
                },
                "legend_at": {
                    "type": "array",
                    "items": {"type": "number"},
                    "description": "[x, y] to draw a legend.",
                },
                "layer": {"type": "string", "description": "New layer name."},
            },
            required=["document", "symbols"],
            op="place_symbols",
        ),
        tool(
            "draw_run",
            "Draw a pipe, cable or duct run in the usual colour and line "
            "style, labelled, and report its real length.",
            {
                "document": DOCUMENT_PROP,
                "service": {
                    "type": "string",
                    "enum": [
                        "cold_water",
                        "hot_water",
                        "waste",
                        "vent",
                        "gas",
                        "power",
                        "lighting",
                        "data",
                        "duct",
                    ],
                },
                "points": _POINTS,
                "scale": _SCALE,
                "calibrate": _CALIBRATE,
                "size": {
                    "type": "string",
                    "description": "Label size, e.g. 22mm or 2.5mm2.",
                },
                "greyscale": {"type": "boolean"},
                "layer": {"type": "string", "description": "New layer name."},
            },
            required=["document", "service", "points"],
            op="draw_run",
        ),
        tool(
            "takeoff",
            "Quantity take-off: counts placed symbols, totals run lengths and "
            "measures lengths, areas and counts on a drawing; optional rates "
            "give a priced bill, a table on the page and a CSV.",
            {
                "document": DOCUMENT_PROP,
                "scale": _SCALE,
                "calibrate": _CALIBRATE,
                "measures": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "[{name, kind: length|area|count, points}]",
                },
                "include_drawn": {
                    "type": "boolean",
                    "description": "Include symbols and runs (default true).",
                },
                "rates": {
                    "type": "object",
                    "description": "{item name as the takeoff lists it, such as "
                    "'Socket outlet' or 'Cold water pipe': price per unit}",
                },
                "table_rect": {
                    "type": "array",
                    "items": {"type": "number"},
                    "description": "[x, y, width, height] to draw the table.",
                },
                "csv": {"type": "string", "description": "CSV path to write."},
                "overwrite": {"type": "boolean"},
            },
            required=["document"],
            op="takeoff",
        ),
    ]
