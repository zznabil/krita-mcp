"""The public MCP tools: each groups related actions behind `action` + `args`.

An action keeps its own schema (see mcp_server.TOOLS and tools_*.py); a client
sees only the short signature below and can ask `help` for the full schema.
"""

import json

GROUPS = {
    "app": (
        "Krita itself: state, start-up, menu commands, dialogs and installed "
        "resources.",
        "status start_krita self_test list_actions trigger_action inspect_dialog "
        "answer_dialog list_capabilities list_brush_presets list_fonts",
    ),
    "document": (
        "Create, open, save, close, resize, guides and restore points.",
        "create_document open_document save_document close_document "
        "transform_image set_guides checkpoint list_checkpoints "
        "restore_checkpoint",
    ),
    "inspect": (
        "Look at the work: layer tree, rendered image, pixels, differences.",
        "inspect_document get_image get_pixel compare_images",
    ),
    "layer": (
        "Layer stack, layer styles, filters and editable adjustments.",
        "create_layer set_layer delete_layer duplicate_layer move_layer "
        "merge_layer_down set_layer_style apply_filter add_adjustment "
        "set_adjustment",
    ),
    "paint": (
        "Put pixels on paint layers: shapes, text, brushes, gradients, fills, "
        "images.",
        "draw paint_stroke paint_symmetry fill_gradient flat_fill place_image "
        "offset_wrap",
    ),
    "select_transform": (
        "Selections, moving and warping paint layers.",
        "set_selection select_shape transform_layer perspective_layer "
        "warp_layer",
    ),
    "vector": (
        "Editable vector shapes and text: add, find, restyle, align, remove.",
        "add_svg add_text list_shapes edit_text transform_shapes style_shapes "
        "align_shapes remove_shapes",
    ),
    "animation": (
        "Animation frames and video clips.",
        "import_animation set_frame",
    ),
    "export": (
        "Write files: images, PDF, SVG, CMYK, slices, frames; or convert "
        ".svg/.kra files.",
        "export_document export_pdf export_svg export_cmyk export_slices "
        "export_frames render",
    ),
}
# Flat tools: their arguments are the tool's own, with no `action`.
SOLO = ("api", "run_python")

GROUPS = {
    name: (summary, actions.split()) for name, (summary, actions) in GROUPS.items()
}
OWNER = {action: group for group, (_, actions) in GROUPS.items() for action in actions}


def _hint(name, schema, depth=0):
    """`name`, plus the choices or nested keys a caller would otherwise guess."""
    if "enum" in schema:
        return "{0}={1}".format(name, "|".join(str(v) for v in schema["enum"]))
    shape = schema.get("description", "")
    if shape.startswith(("[", "{")):
        shape = shape.split("; ")[0].rstrip(".")
        if schema.get("type") == "array" and shape.startswith("{"):
            shape = "[{0}]".format(shape)  # the items are described
        return "{0}={1}".format(name, shape)
    items = schema.get("items")
    if isinstance(items, dict):
        if depth < 1 and "properties" in items:
            return "{0}[{{{1}}}]".format(name, _params(items, depth + 1))
        return name + ("[[]]" if items.get("type") == "array" else "[]")
    if depth < 1 and "properties" in schema:
        return "{0}{{{1}}}".format(name, _params(schema, depth + 1))
    return name


def _params(schema, depth=0):
    required = schema.get("required", ())
    return ", ".join(
        _hint(key + ("*" if key in required else ""), value, depth)
        for key, value in schema.get("properties", {}).items()
    )


def _purpose(description):
    end = description.find(". ")
    return description if end < 0 else description[: end + 1]


def signature(spec):
    return "{0}({1}): {2}".format(
        spec["name"], _params(spec["inputSchema"]), _purpose(spec["description"])
    )


def describe(spec):
    """Everything a caller needs to use one action."""
    return "{0}: {1}\nargs schema: {2}".format(
        spec["name"],
        spec["description"],
        json.dumps(spec["inputSchema"], separators=(",", ":"), ensure_ascii=False),
    )


def public_tools(specs):
    tools = []
    for group, (summary, actions) in GROUPS.items():
        lines = [
            summary,
            "Call with {action, args}. * marks a required arg; document and "
            "layer default to the active one. action=help with "
            "args={action} gives the full schema.",
        ]
        lines += ["- " + signature(specs[a]) for a in actions]
        tools.append(
            {
                "name": group,
                "description": "\n".join(lines),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": actions + ["help"]},
                        "args": {
                            "type": "object",
                            "description": "The chosen action's parameters.",
                        },
                    },
                    "required": ["action"],
                },
            }
        )
    for name in SOLO:
        tools.append({key: specs[name][key]
                      for key in ("name", "description", "inputSchema")})
    return tools


def route(tool, arguments, specs):
    """(action, args, None) for a call, or (None, None, text) answering `help`.

    Raises ValueError when the call does not name a tool and one of its actions.
    """
    if tool in SOLO:
        return tool, arguments, None
    if tool not in GROUPS:
        owner = OWNER.get(tool)
        raise ValueError(
            "No tool named {0!r}. {1}".format(
                tool,
                'It is an action: call tool {0!r} with {{"action": {1!r}, '
                '"args": {{...}}}}.'.format(owner, tool)
                if owner
                else "Available: " + ", ".join([*GROUPS, *SOLO]),
            )
        )
    actions = GROUPS[tool][1]

    # Models often stringify `args` or put its keys beside `action`; both are
    # unambiguous, so take them.
    rest = dict(arguments)
    action = rest.pop("action", None)
    args = rest.pop("args", None)
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except ValueError as exc:
            raise ValueError("`args` is not valid JSON: {0}".format(exc))
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ValueError("`args` must be an object of the action's parameters.")
    both = sorted(set(rest) & set(args))
    if both:
        raise ValueError("Given both inside and outside `args`: " + ", ".join(both))
    args = {**rest, **args}

    if action == "help":
        wanted = args.get("action")
        if wanted in actions:
            return None, None, describe(specs[wanted])
        return (
            None,
            None,
            "\n\n".join("{0}: {1}".format(a, specs[a]["description"]) for a in actions),
        )
    if action not in actions:
        owner = OWNER.get(action)
        raise ValueError(
            "{0} has no action {1!r}. {2}".format(
                tool,
                action,
                "It is in tool {0!r}.".format(owner)
                if owner
                else "Actions: " + ", ".join(actions),
            )
        )
    return action, args, None
