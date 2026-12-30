"""MCP tool definitions for the look operations."""


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    return [
        tool(
            "apply_look",
            "Grade the whole picture with a preset (phonk, aura, vhs, cinematic, "
            "noir, dreamy, deepfry) as a new layer on top. The artwork is not changed: "
            "delete the layer to undo, or lower strength. A new look hides the "
            "previous one. It is a baked copy: apply it again after later edits.",
            {
                "document": DOCUMENT_PROP,
                "look": {
                    "type": "string",
                    "enum": [
                        "aura",
                        "cinematic",
                        "deepfry",
                        "dreamy",
                        "noir",
                        "phonk",
                        "vhs",
                    ],
                },
                "strength": {"type": "number", "description": "0-1, default 1."},
                "seed": {"type": "integer", "description": "Film grain pattern."},
            },
            required=["look"],
            op="apply_look",
        ),
        tool(
            "make_meme",
            "Meme text on the open picture: Impact top and bottom lines (upper "
            "case, outlined) and/or a white caption bar added above it. Text is "
            "auto-sized and stays editable on a vector layer. Calling again "
            "replaces the earlier meme text, so give all lines in one call.",
            {
                "document": DOCUMENT_PROP,
                "top": {"type": "string"},
                "bottom": {"type": "string"},
                "caption": {"type": "string", "description": "White bar above."},
                "font": {"type": "string", "description": "Default Impact."},
            },
            op="make_meme",
        ),
        tool(
            "add_glow",
            "Aura glow around a layer's opaque pixels, as a new layer just below "
            "it. Use on a cut-out subject or lettering on a transparent layer.",
            {
                "document": DOCUMENT_PROP,
                "layer": LAYER_PROP,
                "color": {
                    "type": ["string", "array"],
                    "description": "#rrggbb, SVG name or [r,g,b]. Default #a855f7.",
                },
                "size": {"type": "number", "description": "Reach in px, default 40."},
                "intensity": {"type": "integer", "description": "1-5, default 2."},
            },
            required=["layer"],
            op="add_glow",
        ),
    ]
