"""MCP tool definitions for the layout operations."""

import svgprep
import tools_diagram


def _build_diagram(args):
    """Load the icon files here; the plugin only gets SVG text."""
    folder = args.pop("folder", None)
    if any(node.get("icon") for node in args["nodes"]):
        icons = tools_diagram._icons(folder)
        nodes = []
        for node in args["nodes"]:
            name = node.get("icon")
            if name:
                if name not in icons:
                    raise ValueError("No icon {0!r}. See list_icons.".format(name))
                with open(icons[name], encoding="utf-8-sig") as handle:
                    node = dict(node, svg=svgprep.prepare(handle.read())[0])
            nodes.append(node)
        args["nodes"] = nodes
    return "build_diagram", args


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    text = {"type": "string"}
    number = {"type": "number"}
    flag = {"type": "boolean"}
    color = {"type": ["string", "array"],
             "description": "#rrggbb, SVG name or [r,g,b]."}
    point = {"type": "array", "items": number, "minItems": 2, "maxItems": 2}
    layer = {"document": DOCUMENT_PROP, "layer": LAYER_PROP}

    def object_of(required, **properties):
        return {"type": "object", "properties": properties,
                "required": required, "additionalProperties": False}

    def many(items):
        return {"type": "array", "items": items, "minItems": 1}

    return [
        tool("build_diagram",
             "Draw a whole flow or network diagram in one call: automatic layered "
             "layout without overlaps, boxes or library icons, arrows that follow "
             "when shapes are moved. Draws on vector layer `layer` (default "
             "Diagram), shrinks to fit the canvas, returns shape names and "
             "layout_check.",
             dict(layer,
                  nodes=many(object_of(["id"], id=text, label=text, icon=text,
                                       fill=color)),
                  edges={"type": "array", "items": {
                      "type": "array", "items": text, "minItems": 2, "maxItems": 2},
                      "description": "[from id, to id] pairs."},
                  direction={"type": "string", "enum": ["down", "right"]},
                  x=number, y=number, fit=flag, font_size=number, icon_size=number,
                  node_width=number, node_height=number, node_gap=number,
                  layer_gap=number, stroke=color, stroke_width=number, folder=text),
             required=["nodes"], transform=_build_diagram),
        tool("redact",
             "Irreversibly cover rectangles (pixels): erases the region on every "
             "paint layer, hidden ones too, then adds a solid cover layer. Changes "
             "nothing and names the layer if vector, clone, file, fill, locked, "
             "animated layers or masks could keep the content. Save afterwards; "
             "old files and backups still hold the original.",
             {"document": DOCUMENT_PROP,
              "regions": many(object_of(["x", "y", "width", "height"], x=number,
                                        y=number, width=number, height=number)),
              "color": color},
             required=["regions"]),
        tool("annotate",
             "Mark up a screenshot on a vector layer (default Annotations) in one "
             "call. Items: box {x,y,width,height,text?}; arrow {from,to,text?}; "
             "callout (numbered circle) {x,y,number?,text?}; note {x,y,text}.",
             dict(layer,
                  items=many(object_of(
                      ["type"],
                      type={"type": "string",
                            "enum": ["box", "arrow", "callout", "note"]},
                      x=number, y=number, width=number, height=number,
                      number=number, text=text, color=color,
                      **{"from": point, "to": point})),
                  color=color, font_size=number),
             required=["items"]),
        tool("align_shapes",
             "Align and/or evenly space vector shapes. Icon and box labels travel "
             "and connectors reroute. distribute without gap keeps the outer ends; "
             "with gap (pixels) stacks from the first.",
             dict(layer,
                  shapes=many({"type": ["string", "integer"],
                               "description": "Shape name or index from list_shapes."}),
                  align={"type": "string", "enum": [
                      "left", "right", "top", "bottom", "center_x", "center_y"]},
                  distribute={"type": "string", "enum": ["horizontal", "vertical"]},
                  gap=number),
             required=["shapes"]),
    ]
