#!/usr/bin/env python3
"""Live test of the layout tools (build_diagram, redact, annotate,
align_shapes) through mcp_server.py.

    python test_layout.py             # add -v to print each tool result
    python test_layout.py redact      # only the named sections

Krita must be running with the MCP Bridge plugin enabled. Only documents named
layout-test* are created, and they are closed again. Images to look at are left
in <temp>/layout-test-out.
"""

import os
import sys
import tempfile

import test_mcp
from test_art import _find, pixel, run
from test_mcp import Client, check, section

OUT = os.path.join(tempfile.gettempdir(), "layout-test-out")
OPENED = []
WHITE = [255, 255, 255, 255]


def new_doc(client, name, width=900, height=640, **extra):
    client.ok("create_document", dict(
        {"name": name, "width": width, "height": height,
         "background": "#ffffff"}, **extra))
    OPENED.append(name)
    return name


def refused(client, name, tool, args, *needles):
    result = client.call(tool, args)
    message = str(result.get("content"))
    check(name, result.get("isError") is True
          and all(n in message for n in needles), message[:400])


def shot(client, doc, name):
    path = os.path.join(OUT, name)
    client.ok("export_document", {"document": doc, "path": path,
                                  "overwrite": True})


def shapes(client, doc, layer):
    got, _ = client.ok("list_shapes", {"document": doc, "layer": layer})
    return {s["name"]: s["bounds"] for s in got["shapes"]}


def overlap(a, b):
    return (min(a["x"] + a["width"], b["x"] + b["width"]) - max(a["x"], b["x"]) > 1
            and min(a["y"] + a["height"], b["y"] + b["height"])
            - max(a["y"], b["y"]) > 1)


def crossings(client, doc, layer):
    """Connector segments that pass through a node or a node label."""
    return run(client, _find(doc) + (
        "from krita_mcp import ops_diagram as g\n"
        "node = d.nodeByName({0!r})\n"
        "items = g._shapes(node)\n"
        "boxes = [s for s in items if not s.name().startswith('mcp-conn-')]\n"
        "bad = []\n"
        "for c in items:\n"
        "    if not c.name().startswith('mcp-conn-'): continue\n"
        "    for part in c.children():\n"
        "        for seg in g._segments(d, part) or []:\n"
        "            for b in boxes:\n"
        "                r = g._rect_px(d, b).adjusted(6, 6, -6, -6)\n"
        "                if g._segment_hits(seg, r): bad.append([c.name(), b.name()])\n"
        "result = bad").format(layer))


NODES = [
    {"id": "req", "label": "Request"}, {"id": "check", "label": "Validate\ninput"},
    {"id": "fw", "label": "Firewall", "icon": "firewall"},
    {"id": "app", "label": "Application server", "icon": "server"},
    {"id": "db", "label": "Database <primary> & replica"},
    {"id": "log", "label": "Audit log"}, {"id": "done", "label": "Done"},
    {"id": "lonely", "label": "Not connected"}]
EDGES = [["req", "check"], ["check", "fw"], ["check", "log"], ["fw", "app"],
         ["app", "db"], ["db", "done"], ["log", "done"], ["req", "done"],
         ["done", "check"], ["app", "check"], ["req", "req"], ["req", "check"]]


def diagram(client):
    section("build_diagram")
    for direction, width, height in (("down", 900, 760), ("right", 1300, 560)):
        doc = new_doc(client, "layout-test-" + direction, width, height)
        got, _ = client.ok("build_diagram", {
            "document": doc, "nodes": NODES, "edges": EDGES,
            "direction": direction})
        check(direction + ": layout_check is clean",
              got["layout_check"]["problem_count"] == 0,
              str(got["layout_check"]))
        check(direction + ": self loop and duplicate reported",
              len(got["ignored_edges"]) == 2, str(got.get("ignored_edges")))
        check(direction + ": one connector per real edge",
              len(got["connectors"]) == 10, str(got["connectors"]))
        boxes = got["nodes"]
        check(direction + ": no node overlaps another",
              not any(overlap(a, b) for i, a in enumerate(boxes)
                      for b in boxes[i + 1:]), str(boxes))
        check(direction + ": every node is on the canvas",
              all(b["x"] >= 0 and b["y"] >= 0 and b["x"] + b["width"] <= width
                  and b["y"] + b["height"] <= height for b in boxes), str(boxes))
        bad = crossings(client, doc, "Diagram")
        check(direction + ": no arrow runs through a node or label", not bad,
              str(bad))
        shot(client, doc, "diagram-%s.png" % direction)
    before = shapes(client, doc, "Diagram")
    moved, _ = client.ok("transform_shapes", {
        "document": doc, "layer": "Diagram", "shapes": ["log"], "dy": 30})
    after = shapes(client, doc, "Diagram")
    check("returned names move the node with its label and arrows",
          after["log-label"]["y"] - before["log-label"]["y"] > 25
          and len(moved["connectors_updated"]) == 10, str(moved["connectors_updated"]))

    refused(client, "same ids on the same layer are refused", "build_diagram",
            {"document": doc, "nodes": NODES}, "already has shapes")
    for name, args, needle in (
        ("unknown edge id", {"nodes": NODES, "edges": [["req", "nope"]]}, "nope"),
        ("duplicate id", {"nodes": [{"id": "a"}, {"id": "a"}]}, "Two nodes"),
        ("empty nodes", {"nodes": []}, "nodes"),
        ("blank id", {"nodes": [{"id": "  "}]}, "non-empty id"),
        ("unknown icon", {"nodes": [{"id": "a", "icon": "zzz"}]}, "zzz"),
        ("bad direction", {"nodes": [{"id": "a"}], "direction": "up"}, "direction"),
        ("huge size", {"nodes": [{"id": "a"}], "node_width": 1e12}, "node_width"),
        ("bad colour", {"nodes": [{"id": "a", "fill": "blurple"}]}, "blurple"),
        ("paint layer", {"nodes": [{"id": "a"}], "layer": "Background"}, "vector"),
    ):
        refused(client, name + " is refused", "build_diagram",
                dict(args, document=doc, layer=args.get("layer", "Errors")), needle)
    small = new_doc(client, "layout-test-small", 120, 90)
    refused(client, "a diagram that cannot fit is refused", "build_diagram",
            {"document": small, "nodes": NODES, "edges": EDGES}, "Enlarge")
    layers = run(client, _find(small) + "result = [n.name() for n in d.topLevelNodes()]")
    check("a refused diagram leaves no layer", layers == ["Background"], str(layers))
    run(client, _find(doc) + "d.nodeByName('Diagram').setLocked(True)")
    refused(client, "locked layer is refused", "build_diagram",
            {"document": doc, "nodes": [{"id": "new"}]}, "locked")


def _fill(client, doc, layer, rect, color):
    # `draw` needs 8-bit layers, so write opaque colour bytes at any depth.
    red, green, blue = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    run(client, _find(doc) + (
        "n = d.nodeByName({0!r})\n"
        "wide = d.colorDepth() == 'U16'\n"
        "px = b''.join(bytes((v, v)) if wide else bytes((v,)) "
        "for v in ({1}, {2}, {3}, 255))\n"
        "n.setPixelData(px * {4}, {5}, {6}, {7}, {8})\n"
        "d.refreshProjection()").format(
            layer, blue, green, red, rect[2] * rect[3], *rect))


def _layer(client, doc, name, **extra):
    client.ok("create_layer", dict({"document": doc, "name": name}, **extra))


def _leaks(client, doc, rect):
    """Names of layers that still store anything inside rect."""
    return run(client, _find(doc) + (
        "def walk(n):\n"
        "    for c in n.childNodes():\n"
        "        yield c\n"
        "        yield from walk(c)\n"
        "result = [c.name() for c in walk(d.rootNode()) if c.type() == 'paintlayer'"
        " and c.name() != 'Redaction' and any(bytes(c.pixelData(*{0})))]").format(rect))


def redact(client):
    section("redact")
    rect = (50, 40, 100, 60)
    region = {"x": 50, "y": 40, "width": 100, "height": 60}
    for name, depth in (("layout-test-redact", "U8"), ("layout-test-deep", "U16")):
        doc = new_doc(client, name, 300, 200, color_depth=depth)
        _layer(client, doc, "secret")
        _fill(client, doc, "secret", (60, 50, 200, 20), "#ff0000")
        _layer(client, doc, "hidden")
        _fill(client, doc, "hidden", (60, 75, 40, 10), "#00ff00")
        client.ok("set_layer", {"document": doc, "layer": "hidden", "visible": False})
        _layer(client, doc, "group", type="grouplayer")
        _layer(client, doc, "nested", parent="group")
        _fill(client, doc, "nested", (100, 80, 20, 10), "#0000ff")
        _layer(client, doc, "far vector", type="vectorlayer")
        client.ok("add_svg", {"document": doc, "layer": "far vector", "svg":
                  '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200">'
                  '<rect x="220" y="150" width="30" height="30" fill="#000"/></svg>'})
        got, _ = client.ok("redact", {"document": doc, "regions": [region],
                                      "color": "#202020"})
        check(depth + ": every paint layer with content was erased",
              set(got["erased_layers"]) == {"Background", "secret", "hidden", "nested"},
              str(got["erased_layers"]))
        path = os.path.join(OUT, name + ".kra")
        client.ok("save_document", {"document": doc, "path": path, "overwrite": True})
        client.ok("close_document", {"document": doc, "discard_changes": True})
        OPENED.remove(doc)
        client.ok("open_document", {"path": path})
        OPENED.append(name + ".kra")
        doc = name + ".kra"
        leaks = _leaks(client, doc, rect)
        check(depth + ": the reopened .kra stores nothing under the cover",
              leaks == [], str(leaks))
        kept = pixel(client, doc, 200, 60, "secret") if depth == "U8" else None
        if depth == "U8":
            check("content outside the region is kept", kept == [255, 0, 0, 255], str(kept))
            seen = pixel(client, doc, 100, 60)
            check("the region shows the cover colour", seen == [32, 32, 32, 255], str(seen))
            merged = run(client, (
                "import zipfile\nfrom PyQt5.QtGui import QImage, QColor\n"
                "i = QImage.fromData(zipfile.ZipFile({0!r}).read('mergedimage.png'))\n"
                "result = sorted({{QColor(i.pixel(x, y)).name() for x in range(50, 150)"
                " for y in range(40, 100)}})").format(path))
            check("the .kra preview shows only the cover", merged == ["#202020"], str(merged))
        else:
            seen = run(client, _find(doc) + (
                "d.waitForDone()\nfrom PyQt5.QtGui import QColor\n"
                "result = QColor(d.projection(100, 60, 1, 1).pixel(0, 0)).name()"))
            check("U16: the region shows the cover colour", seen == "#202020", seen)
        shot(client, doc, name + ".png")

    doc = new_doc(client, "layout-test-refuse", 300, 200)
    _layer(client, doc, "secret")
    _fill(client, doc, "secret", (60, 50, 40, 20), "#ff0000")

    def attempt(label, needle, make, undo):
        run(client, _find(doc) + make)
        refused(client, label + " is refused and named", "redact",
                {"document": doc, "regions": [region]}, needle, "Nothing was changed")
        run(client, _find(doc) + undo)

    drop = "d.nodeByName({0!r}).remove()"
    attempt("a locked layer", "locked",
            "d.nodeByName('secret').setLocked(True)",
            "d.nodeByName('secret').setLocked(False)")
    attempt("a clone layer", "my clone",
            "d.rootNode().addChildNode(d.createCloneLayer('my clone', "
            "d.nodeByName('secret')), None)", drop.format("my clone"))
    client.ok("create_layer", {"document": doc, "name": "veil",
                               "type": "transparencymask", "parent": "secret"})
    refused(client, "a transparency mask is refused and named", "redact",
            {"document": doc, "regions": [region]}, "veil", "Nothing was changed")
    run(client, _find(doc) + drop.format("veil"))
    client.ok("add_svg", {"document": doc, "layer": "words", "svg":
              '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200">'
              '<text x="70" y="70" font-size="14">secret</text></svg>'})
    refused(client, "vector text in the region is refused and named", "redact",
            {"document": doc, "regions": [region]}, "words", "Nothing was changed")
    check("a refused redaction changed no pixels",
          pixel(client, doc, 70, 55, "secret") == [255, 0, 0, 255])
    run(client, _find(doc) + drop.format("words"))
    for label, regions, needle in (
        ("no regions", [], "regions"),
        ("zero width", [dict(region, width=0)], "above zero"),
        ("off canvas", [dict(region, x=5000)], "outside"),
    ):
        refused(client, label + " is refused", "redact",
                {"document": doc, "regions": regions}, needle)
    refused(client, "a see-through cover is refused", "redact",
            {"document": doc, "regions": [region], "color": [0, 0, 0, 10]}, "opaque")
    client.ok("redact", {"document": doc, "regions": [
        {"x": -50, "y": -50, "width": 100000, "height": 100000}]})
    check("an oversized region is clipped to the canvas",
          _leaks(client, doc, (0, 0, 300, 200)) == [])


def redact_edge(client):
    section("redact at a canvas edge")
    doc = new_doc(client, "layout-test-edge", 300, 200)
    _layer(client, doc, "secret")
    _fill(client, doc, "secret", (250, 40, 200, 30), "#ff0000")
    client.ok("set_selection", {"document": doc, "mode": "rect",
                                "x": 240, "y": 30, "width": 60, "height": 50})
    client.ok("redact", {"document": doc, "regions": [
        {"x": 250, "y": 40, "width": 200, "height": 30}]})
    left = run(client, (
        "d = [x for x in krita.documents() if x.name() == {0!r}][0]\n"
        "n = d.nodeByName('secret')\n"
        "b = bytes(n.pixelData(300, 40, 150, 30))\n"
        "result = len(b) - b.count(0)").format(doc))
    check("pixels past the canvas edge are erased too", left == 0, str(left))


def annotate(client):
    section("annotate")
    doc = new_doc(client, "layout-test-notes", 640, 400)
    _fill(client, doc, "Background", (40, 60, 240, 120), "#d0d8e8")
    got, _ = client.ok("annotate", {"document": doc, "items": [
        {"type": "box", "x": 60, "y": 90, "width": 160, "height": 50,
         "text": "Wrong total"},
        {"type": "arrow", "from": [420, 250], "to": [230, 140], "text": "Click here"},
        {"type": "callout", "x": 320, "y": 80, "text": "First <step> & more"},
        {"type": "callout", "x": 320, "y": 320},
        {"type": "note", "x": 9000, "y": 9000, "text": "Kept on the canvas",
         "color": "#0055cc"}]})
    check("one entry per item", [i["type"] for i in got["items"]]
          == ["box", "arrow", "callout", "callout", "note"], str(got))
    seen = shapes(client, doc, "Annotations")
    check("callouts are numbered in order", "ann-callout-2-label" in seen, str(seen))
    check("everything stays on the canvas",
          all(b["x"] >= -3 and b["y"] >= -3 and b["x"] + b["width"] <= 643
              and b["y"] + b["height"] <= 403 for b in seen.values()), str(seen))
    edge = pixel(client, doc, 60, 115)
    check("the highlight box is drawn", edge[0] > 180 and edge[1] < 90, str(edge))
    words = shapes(client, doc, "Annotations")["ann-box-1-note-label"]
    inked = run(client, _find(doc) + (
        "from PyQt5.QtGui import QColor\n"
        "i = d.projection({0}, {1}, {2}, {3})\n"
        "result = sum(1 for x in range(i.width()) for y in range(i.height())"
        " if QColor(i.pixel(x, y)).lightness() < 100)").format(
            *[int(words[key]) for key in ("x", "y", "width", "height")]))
    check("the box note's text is painted", inked > 20, str(inked))
    order = run(client, _find(doc) + (
        "result = [s.zIndex() for s in d.nodeByName('Annotations').shapes()]"))
    check("no two shapes share a stacking position",
          len(order) == len(set(order)), str(sorted(order)))
    again, _ = client.ok("annotate", {"document": doc, "items": [
        {"type": "note", "x": 400, "y": 40, "text": "second call"}]})
    check("a second call gets new names",
          again["items"][0]["shapes"][0] == "ann-note-2", str(again))
    shot(client, doc, "annotate.png")
    count = len(shapes(client, doc, "Annotations"))
    for label, item, needle in (
        ("unknown type", {"type": "star"}, "star"),
        ("missing field", {"type": "box", "x": 1, "y": 1}, "width"),
        ("empty note", {"type": "note", "x": 1, "y": 1, "text": "  "}, "text"),
        ("zero arrow", {"type": "arrow", "from": [5, 5], "to": [5, 5]}, "same point"),
        ("huge value", {"type": "note", "x": 1e12, "y": 1, "text": "a"}, "between"),
    ):
        good = {"type": "note", "x": 5, "y": 5, "text": "must not appear"}
        refused(client, label + " is refused", "annotate",
                {"document": doc, "items": [good, item]}, needle)
    check("a bad item draws nothing at all",
          len(shapes(client, doc, "Annotations")) == count)
    refused(client, "no items is refused", "annotate",
            {"document": doc, "items": []}, "items")
    refused(client, "a paint layer is refused", "annotate",
            {"document": doc, "layer": "Background",
             "items": [{"type": "callout", "x": 1, "y": 1}]}, "vector")
    run(client, _find(doc) + "d.nodeByName('Annotations').setLocked(True)")
    refused(client, "locked layer is refused", "annotate",
            {"document": doc, "items": [{"type": "callout", "x": 1, "y": 1}]},
            "locked")


def align(client):
    section("align_shapes")
    doc = new_doc(client, "layout-test-align", 700, 400)
    client.ok("add_svg", {"document": doc, "layer": "v", "svg":
              '<svg xmlns="http://www.w3.org/2000/svg" width="700" height="400">'
              '<rect id="x" x="30" y="40" width="60" height="40" fill="#f66"/></svg>'})
    for name, x, y in (("a", 250, 120), ("b", 420, 200)):
        client.ok("place_icon", {"document": doc, "layer": "v", "icon": "server",
                                 "x": x, "y": y, "width": 64, "name": name,
                                 "label": name + " host"})
    client.ok("connect_shapes", {"document": doc, "layer": "v", "from": "a", "to": "b"})
    before = shapes(client, doc, "v")
    first = [n for n in before if n not in ("a", "a-label", "b", "b-label")
             and not n.startswith("mcp-")][0]
    got, _ = client.ok("align_shapes", {
        "document": doc, "layer": "v", "shapes": [first, "a", "b", "a-label"],
        "align": "top", "distribute": "horizontal", "gap": 80})
    now = shapes(client, doc, "v")
    tops = [now[n]["y"] for n in (first, "a", "b")]
    check("tops line up", max(tops) - min(tops) < 1.5, str(tops))
    check("labels travel with their icons",
          abs((now["a-label"]["y"] - before["a-label"]["y"])
              - (now["a"]["y"] - before["a"]["y"])) < 1.5
          and abs((now["a-label"]["x"] - before["a-label"]["x"])
                  - (now["a"]["x"] - before["a"]["x"])) < 1.5, str(now))
    space = now["b"]["x"] - (now["a"]["x"] + now["a"]["width"])
    check("the gap is as asked", abs(now["a"]["x"] - (now[first]["x"] + 60) - 80) < 3
          and space > 70, str(now))
    check("the connector rerouted", len(got["connectors_updated"]) == 1
          and abs(now["mcp-conn-1"]["y"] - before["mcp-conn-1"]["y"]) > 20, str(now))
    client.ok("align_shapes", {"document": doc, "layer": "v",
                               "shapes": [first, "a", "b"], "align": "left"})
    now = shapes(client, doc, "v")
    lefts = [now[n]["x"] for n in (first, "a", "b")]
    check("lefts line up", max(lefts) - min(lefts) < 1.5, str(lefts))
    client.ok("align_shapes", {"document": doc, "layer": "v",
                               "shapes": [first, "a", "b"], "distribute": "vertical",
                               "gap": 30})
    now = shapes(client, doc, "v")
    check("vertical spacing counts the label",
          abs(now["b"]["y"] - (now["a-label"]["y"] + now["a-label"]["height"]) - 30) < 4,
          str(now))
    shot(client, doc, "align.png")
    check("no ghost is left where shapes used to be",
          pixel(client, doc, 450, 250) == WHITE
          and pixel(client, doc, 188, 90) == WHITE, "see align.png")
    for label, args, needle in (
        ("one shape", {"shapes": ["a"], "align": "left"}, "two shapes"),
        ("nothing to do", {"shapes": ["a", "b"]}, "align, distribute"),
        ("unknown shape", {"shapes": ["a", "zz"], "align": "left"}, "zz"),
        ("a connector", {"shapes": ["a", "mcp-conn-1"], "align": "left"}, "Connectors"),
        ("gap without distribute",
         {"shapes": ["a", "b"], "align": "left", "gap": 4}, "gap goes"),
        ("negative gap",
         {"shapes": ["a", "b"], "distribute": "vertical", "gap": -5}, "between"),
        ("conflicting axes",
         {"shapes": ["a", "b"], "align": "left", "distribute": "horizontal"}, "axis"),
    ):
        refused(client, label + " is refused", "align_shapes",
                dict(args, document=doc, layer="v"), needle)
    run(client, _find(doc) + "d.nodeByName('v').setLocked(True)")
    refused(client, "locked layer is refused", "align_shapes",
            {"document": doc, "layer": "v", "shapes": ["a", "b"], "align": "left"},
            "locked")


def main():
    os.makedirs(OUT, exist_ok=True)
    client = Client()
    try:
        client.request("initialize", {
            "protocolVersion": test_mcp.PROTOCOL, "capabilities": {},
            "clientInfo": {"name": "test_layout", "version": "1.0"}}, timeout=30)
        client.notify("notifications/initialized")
        sections = {"diagram": diagram, "redact": redact, "annotate": annotate,
                    "align": align, "edge": redact_edge}
        for name in [a for a in sys.argv[1:] if not a.startswith("-")] or sections:
            try:
                sections[name](client)
            except Exception as exc:
                check(name + " ran to the end", False, "{0}: {1}".format(
                    type(exc).__name__, exc))
    finally:
        for doc in OPENED:
            client.call("close_document",
                        {"document": doc, "discard_changes": True})
        client.close()
    print("\n{0} passed, {1} failed; images in {2}".format(
        len(test_mcp.PASS), len(test_mcp.FAIL), OUT))
    return 1 if test_mcp.FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
