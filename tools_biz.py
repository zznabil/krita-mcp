"""MCP tool definitions for the planning and marketing operations."""

_RECT = {
    "type": "array",
    "items": {"type": "number"},
    "description": "[x, y, width, height] in pixels; default the whole canvas.",
}
_FONT = {"type": "number", "description": "Body text size in pixels."}


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    return [
        tool(
            "calendar_page",
            "Add an editable month calendar with events (multi-day with end) "
            "as bars inside their day cells. Returns events that did not fit, "
            "were truncated or fall outside the month.",
            {
                "document": DOCUMENT_PROP,
                "year": {"type": "integer"},
                "month": {"type": "integer"},
                "first_day": {"type": "string", "enum": ["monday", "sunday"]},
                "events": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "[{date: 'YYYY-MM-DD', text, end?, colour?}]",
                },
                "title": {"type": "string"},
                "font_size": _FONT,
                "rect": _RECT,
            },
            required=["document", "year", "month"],
            op="calendar_page",
        ),
        tool(
            "kanban_board",
            "Add an editable kanban board: equal columns, wrapped card titles, "
            "card counts and a warning on columns over their WIP limit. "
            "Returns cards that did not fit.",
            {
                "document": DOCUMENT_PROP,
                "columns": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "[{name, limit?, cards: [{title, owner?, "
                    "due?, colour?}]}]",
                },
                "title": {"type": "string"},
                "font_size": _FONT,
                "rect": _RECT,
            },
            required=["document", "columns"],
            op="kanban_board",
        ),
        tool(
            "ad_set",
            "Write one campaign as PNG ads in several sizes. Text is fitted so "
            "nothing overflows or overlaps (refused if it cannot be legible), "
            "story sizes keep the top 250 and bottom 340 pixels clear, and "
            "WCAG contrast is returned for every text. Needs no open document.",
            {
                "folder": {"type": "string", "description": "Output folder."},
                "name": {"type": "string", "description": "File name prefix."},
                "headline": {"type": "string"},
                "subtext": {"type": "string"},
                "cta": {"type": "string", "description": "Button text."},
                "variants": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "A/B: [{headline?, subtext?, cta?}], files "
                    "end _A, _B.",
                },
                "background": {
                    "type": "string",
                    "description": "Colour or image path; default the primary "
                    "colour.",
                },
                "logo": {"type": "string", "description": "Logo image path."},
                "colours": {
                    "type": "object",
                    "description": "{primary (background and photo panel), "
                    "accent (button), text (default black or white)}",
                },
                "sizes": {
                    "type": "array",
                    "description": "square, story, landscape, portrait, "
                    "leaderboard, rectangle, skyscraper or {width, height, "
                    "name?}; default all presets.",
                },
                "overwrite": {"type": "boolean"},
            },
            required=["folder"],
            op="ad_set",
        ),
    ]
