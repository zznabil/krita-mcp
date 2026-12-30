#!/usr/bin/env python3
"""Live test of the art tools: drives mcp_server.py over stdio and checks
pixels and reloaded files, not just that the calls succeeded.

    python test_art.py             # add -v to print each tool result
    python test_art.py styles      # only the named sections

Krita must be running with the MCP Bridge plugin enabled. Only documents named
art-test* are created, and they are closed again.
"""

import base64
import os
import shutil
import struct
import sys
import tempfile

import test_mcp
from test_mcp import Client, check, section

MAIN = "art-test"
MAGENTA = [255, 0, 255, 255]


def run(client, code):
    got, _ = client.ok("run_python", {"code": code})
    return got["result"]


def _find(doc):
    return ("import os\nd = [x for x in krita.documents() if {0!r} in "
            "(x.name(), os.path.basename(x.fileName()))][0]\n".format(doc))


def pixel(client, doc, x, y, layer=None):
    """[r, g, b, a] of a layer, or of the merged image when layer is None."""
    source = "d" if layer is None else "d.nodeByName({0!r})".format(layer)
    return run(client, _find(doc) + (
        "d.waitForDone()\nd.refreshProjection()\nd.waitForDone()\n"
        "b = bytes({0}.pixelData({1}, {2}, 1, 1))\n"
        "result = [b[2], b[1], b[0], b[3]]").format(source, x, y))


def selected(client, doc, x, y):
    return run(client, _find(doc) + (
        "s = d.selection()\n"
        "result = bytes(s.pixelData({0}, {1}, 1, 1))[0]").format(x, y))


def column(client, doc, layer, x):
    """Number of rows the layer covers in column x."""
    return run(client, _find(doc) + (
        "b = bytes(d.nodeByName({0!r}).pixelData({1}, 0, 1, d.height()))\n"
        "result = sum(1 for a in b[3::4] if a > 128)").format(layer, x))


def near(a, b, slack=3):
    return all(abs(i - j) <= slack for i, j in zip(a, b))


def new_doc(client, name, width=300, height=200):
    client.ok("create_document", {"name": name, "width": width,
                                  "height": height, "background": "#ffffff"})


def new_layer(client, doc, name, rect=None, color="#ff0000"):
    client.ok("create_layer", {"document": doc, "name": name})
    if rect:
        client.ok("draw", {"document": doc, "layer": name, "commands": [
            {"type": "fill_rect", "x": rect[0], "y": rect[1], "w": rect[2],
             "h": rect[3], "color": color}]})


# Krita 5.3 sometimes crashes while closing a document, so documents stay open
# until every check has run.
OPENED = []


def close(client, doc):
    client.ok("close_document", {"document": doc, "discard_changes": True})


def brushes(client):
    section("brush strokes")
    got, _ = client.ok("list_brush_presets", {"contains": "basic-5"})
    check("preset list is filtered",
          "b) Basic-5 Size" in got["presets"]
          and all("asic-5" in n for n in got["presets"]), str(got)[:200])

    state = ("v = krita.activeWindow().activeView()\n"
             "result = [v.currentBrushPreset().name(), v.brushSize(), "
             "v.paintingOpacity(), v.foregroundColor().components()]")
    before = run(client, state)

    stroke = {"document": MAIN, "preset": "b) Basic-5 Size", "size": 20,
              "color": "#ff0000"}
    new_layer(client, MAIN, "plain")
    client.ok("paint_stroke", dict(stroke, layer="plain",
                                   points=[[20, 30], [200, 30]]))
    on, off = (pixel(client, MAIN, 100, y, "plain") for y in (30, 60))
    check("stroke paints the requested colour along the path",
          on == [255, 0, 0, 255] and off[3] == 0, str((on, off)))
    check("stroke width follows size",
          15 <= column(client, MAIN, "plain", 100) <= 22,
          str(column(client, MAIN, "plain", 100)))

    new_layer(client, MAIN, "pressure")
    client.ok("paint_stroke", dict(stroke, layer="pressure",
                                   points=[[20, 80, 0.3], [200, 80, 1.0]]))
    thin = column(client, MAIN, "pressure", 50)
    thick = column(client, MAIN, "pressure", 190)
    check("pressure varies the width along a stroke", 0 < thin < thick - 5,
          str((thin, thick)))

    new_layer(client, MAIN, "faint")
    client.ok("paint_stroke", dict(
        stroke, layer="faint", opacity=50, smooth=True,
        points=[[20, 130, 1], [100, 150, 1], [180, 130, 1]]))
    joint = pixel(client, MAIN, 100, 150, "faint")
    check("opacity is applied once, even where segments overlap",
          joint[:3] == [255, 0, 0] and 120 <= joint[3] <= 135, str(joint))
    names = run(client, _find(MAIN) +
                "result = [n.name() for n in d.rootNode().childNodes()]")
    check("no scratch layer is left behind", "mcp stroke" not in names,
          str(names))

    new_layer(client, MAIN, "dot")
    client.ok("paint_stroke", dict(stroke, layer="dot", points=[[250, 150]]))
    check("a single point paints a dab",
          pixel(client, MAIN, 250, 150, "dot") == [255, 0, 0, 255])
    check("the user's brush settings are restored",
          run(client, state) == before, str((before, run(client, state))))


def painting(client, tmp):
    """Brush strokes, then CMYK export of the painted document."""
    new_doc(client, MAIN)
    brushes(client)
    cmyk(client, tmp)
    OPENED.append(MAIN)


def placing_and_transforms(client, tmp):
    section("place image and transform")
    png = os.path.join(tmp, "magenta.png")
    with open(png, "wb") as handle:
        handle.write(test_mcp._tiny_png())
    doc = "art-test-xf"
    new_doc(client, doc)
    got, _ = client.ok("place_image", {
        "document": doc, "path": png, "x": 50, "y": 60, "width": 40,
        "height": 20, "name": "img"})
    check("placed image lands at x,y with the requested size",
          got["layer"]["bounds"] == {"x": 50, "y": 60, "width": 40,
                                     "height": 20}, str(got["layer"]))
    check("placed image keeps its colour",
          pixel(client, doc, 70, 70, "img") == MAGENTA
          and pixel(client, doc, 95, 70, "img")[3] == 0)
    client.ok("place_image", {"document": doc, "path": png, "scale": 15,
                              "x": 200, "y": 10, "name": "scaled"})
    check("scale multiplies the source size",
          pixel(client, doc, 229, 39, "scaled") == MAGENTA
          and pixel(client, doc, 231, 39, "scaled")[3] == 0)

    def transform(**args):
        got, _ = client.ok("transform_layer",
                           dict(args, document=doc, layer="img"))
        a = got["after"]
        return [a["x"], a["y"], a["width"], a["height"]]

    got = transform(dx=10, dy=-5)
    check("dx/dy move relatively", got == [60, 55, 40, 20], str(got))
    got = transform(x=100, y=80)
    check("x/y place the content", got == [100, 80, 40, 20], str(got))
    got = transform(scale=2)
    check("scale is about the centre", near(got, [80, 70, 80, 40], 2),
          str(got))
    got = transform(rotate=90)
    check("rotate turns about the centre", near(got, [100, 50, 40, 80], 2),
          str(got))
    got = transform(shear_x=30)
    check("shear widens the content", got[2] > 70 and near(got[3:], [80], 2),
          str(got))

    client.ok("place_image", {"document": doc, "path": png, "x": 10, "y": 100,
                              "width": 40, "height": 40, "name": "tilt"})
    client.ok("perspective_layer", {
        "document": doc, "layer": "tilt",
        "corners": [[130, 100], [170, 100], [200, 160], [100, 160]]})
    wide = pixel(client, doc, 108, 157, "tilt")
    narrow = pixel(client, doc, 108, 103, "tilt")
    old = pixel(client, doc, 20, 120, "tilt")
    check("perspective maps content onto the four corners",
          wide == MAGENTA and narrow[3] == 0 and old[3] == 0,
          str((wide, narrow, old)))
    result = client.call("perspective_layer", {
        "document": doc, "layer": "tilt",
        "corners": [[0, 0], [50, 50], [50, 0], [0, 50]]})
    check("self-crossing corners are refused", result.get("isError") is True)
    OPENED.append(doc)


def selections(client):
    section("selections")
    doc = "art-test-sel"
    new_doc(client, doc)
    new_layer(client, doc, "a", (20, 20, 60, 60), "#ff0000")
    new_layer(client, doc, "b", (120, 20, 60, 60), "#f00a0a")

    def select(**args):
        return client.ok("select_shape", dict(args, document=doc))[0]

    select(shape="ellipse", x=0, y=0, width=100, height=60)
    check("ellipse selects inside, not the bbox corner",
          selected(client, doc, 50, 30) == 255
          and selected(client, doc, 3, 3) == 0)
    select(shape="polygon", points=[[0, 0], [100, 0], [0, 100]])
    check("polygon selects its interior only",
          selected(client, doc, 20, 20) == 255
          and selected(client, doc, 80, 80) == 0)
    select(shape="color", color="#ff0000", tolerance=0)
    check("by-colour with tolerance 0 takes the exact colour",
          selected(client, doc, 40, 40) == 255
          and selected(client, doc, 140, 40) == 0)
    select(shape="color", at=[40, 40], tolerance=16)
    check("tolerance widens the match",
          selected(client, doc, 140, 40) == 255
          and selected(client, doc, 100, 40) == 0)
    select(shape="color", color="#ff0000", tolerance=0, layer="a", invert=True)
    check("invert selects everything else",
          selected(client, doc, 40, 40) == 0
          and selected(client, doc, 100, 100) == 255)
    select(shape="ellipse", x=20, y=20, width=100, height=100, feather=8)
    edge = selected(client, doc, 20, 70)
    check("feather softens the edge", 0 < edge < 255, str(edge))
    select(shape="polygon", points=[[0, 0], [100, 0], [100, 100], [0, 100]])
    select(shape="polygon", points=[[0, 0], [50, 0], [50, 100], [0, 100]],
           combine="subtract")
    check("combine=subtract removes from the selection",
          selected(client, doc, 25, 50) == 0
          and selected(client, doc, 75, 50) == 255)
    OPENED.append(doc)


def adjustments(client, tmp):
    section("editable filter layers and masks")
    doc = "art-test-adj"
    new_doc(client, doc, 120, 80)
    new_layer(client, doc, "red", (0, 0, 60, 80))
    got, _ = client.ok("add_adjustment", {
        "document": doc, "filter": "invert", "name": "inv"})
    check("filter layer changes the image",
          got["layer"]["type"] == "filterlayer"
          and pixel(client, doc, 10, 10) == [0, 255, 255, 255],
          str(pixel(client, doc, 10, 10)))
    client.ok("add_adjustment", {
        "document": doc, "filter": "hsvadjustment", "kind": "mask",
        "layer": "red", "name": "hsv", "settings": {"v": 0}})
    client.ok("set_adjustment", {"document": doc, "layer": "red/hsv",
                                 "settings": {"v": -50}})
    edited = pixel(client, doc, 10, 10)
    check("set_adjustment re-renders a filter mask",
          not near(edited, [0, 255, 255, 255], 20), str(edited))
    check("the masked layer's own pixels are untouched",
          pixel(client, doc, 10, 10, "red") == [255, 0, 0, 255])
    others = {
        "levels": {"lightness": "0;1;1;0.2;1"},
        "colorbalance": {"cyan_red_midtones": 20},
        "desaturate": {"type": 1},
        "gaussian blur": {"horizRadius": 3, "vertRadius": 3},
        "posterize": {"steps": 4},
        "threshold": {"threshold": 100},
    }
    for name, settings in others.items():
        client.ok("add_adjustment", {"document": doc, "filter": name,
                                     "name": name, "settings": settings})
    client.ok("set_adjustment", {"document": doc, "layer": "threshold",
                                 "settings": {"threshold": 200}})

    probes = [(10, 10), (59, 40), (90, 40)]
    before = [pixel(client, doc, x, y) for x, y in probes]
    path = os.path.join(tmp, "art-test-adj.kra")
    client.ok("save_document", {"document": doc, "path": path})
    close(client, doc)
    client.ok("open_document", {"path": path})
    doc = "art-test-adj.kra"
    after = [pixel(client, doc, x, y) for x, y in probes]
    check("saved file reopens with identical pixels", after == before,
          str((before, after)))
    reloaded = run(client, _find(doc) + (
        "def walk(n):\n"
        "    for c in n.childNodes():\n"
        "        yield c\n"
        "        yield from walk(c)\n"
        "result = {}\n"
        "for n in walk(d.rootNode()):\n"
        "    if n.type() in ('filterlayer', 'filtermask'):\n"
        "        f = n.filter()\n"
        "        result[n.name()] = [n.type(), f.name(), "
        "{k: str(v) for k, v in f.configuration().properties().items()}]\n"))
    check("all eight filters survive the reload",
          sorted(v[1] for v in reloaded.values())
          == sorted(list(others) + ["invert", "hsvadjustment"]),
          str(reloaded)[:400])
    check("edited settings survive the reload",
          reloaded["threshold"][2]["threshold"] == "200"
          and reloaded["hsv"][2]["v"] == "-50"
          and reloaded["posterize"][2]["steps"] == "4", str(reloaded)[:400])
    client.ok("set_adjustment", {"document": doc, "layer": "threshold",
                                 "settings": {"threshold": 10}})
    client.ok("set_layer", {"document": doc, "layer": "gaussian blur",
                            "visible": False})
    changed = [pixel(client, doc, x, y) for x, y in probes]
    check("a reloaded adjustment can still be edited", changed != after,
          str((after, changed)))
    client.ok("save_document", {"document": doc, "path": path,
                                "overwrite": True})
    status, _ = client.ok("status")
    check("Krita is still alive after saving again", "krita_version" in status)
    OPENED.append(doc)


def styles(client, tmp):
    section("layer styles")
    doc = "art-test-style"
    new_doc(client, doc, 160, 120)
    new_layer(client, doc, "box", (40, 30, 50, 30))
    client.ok("set_layer_style", {"document": doc, "layer": "box", "outline": {
        "color": "#00ff00", "size": 5}})
    ring = pixel(client, doc, 37, 45)
    check("outline is drawn outside the content",
          ring == [0, 255, 0, 255], str(ring))
    client.ok("set_layer_style", {"document": doc, "layer": "box",
                                  "drop_shadow": {"distance": 12, "size": 0,
                                                  "opacity": 100}})
    shadow = pixel(client, doc, 93, 65)
    ring = pixel(client, doc, 37, 45)
    check("drop shadow darkens down and right, replacing the outline",
          shadow[0] < 100 and ring == [255, 255, 255, 255],
          str((shadow, ring)))
    client.ok("set_layer_style", {
        "document": doc, "layer": "box",
        "drop_shadow": {"distance": 12, "size": 0, "opacity": 100},
        "outline": {"color": "#0000ff", "size": 4}})
    before = [pixel(client, doc, x, y) for x, y in ((37, 45), (93, 65))]
    path = os.path.join(tmp, "art-test-style.kra")
    client.ok("save_document", {"document": doc, "path": path})
    close(client, doc)
    client.ok("open_document", {"path": path})
    doc = "art-test-style.kra"
    after = [pixel(client, doc, x, y) for x, y in ((37, 45), (93, 65))]
    check("layer styles survive save and reopen",
          after == before and before[0] == [0, 0, 255, 255]
          and before[1][0] < 100, str((before, after)))
    client.ok("set_layer_style", {"document": doc, "layer": "box",
                                  "clear": True})
    cleared = [pixel(client, doc, x, y) for x, y in ((37, 45), (93, 65))]
    check("clear removes the style", cleared == [[255, 255, 255, 255]] * 2,
          str(cleared))
    OPENED.append(doc)


def _tiff_tags(path):
    with open(path, "rb") as handle:
        data = handle.read()
    order = "<" if data[:2] == b"II" else ">"
    start = struct.unpack(order + "I", data[4:8])[0]
    tags = {}
    for i in range(struct.unpack(order + "H", data[start:start + 2])[0]):
        entry = data[start + 2 + 12 * i:start + 14 + 12 * i]
        tag, kind = struct.unpack(order + "HH", entry[:4])
        size = 2 if kind == 3 else 4
        tags[tag] = struct.unpack(order + ("H" if kind == 3 else "I"),
                                  entry[8:8 + size])[0]
    return tags


def cmyk(client, tmp):
    section("CMYK export")
    path = os.path.join(tmp, "print.tif")
    before, _ = client.ok("status")
    client.ok("export_cmyk", {"document": MAIN, "path": path})
    tags = _tiff_tags(path)
    check("TIFF is separated CMYK at the canvas size",
          tags.get(262) == 5 and tags.get(277) == 4 and tags.get(256) == 300
          and tags.get(257) == 200, str(tags))
    check("TIFF embeds an ICC profile", 34675 in tags)
    after, _ = client.ok("status")
    model = run(client, _find(MAIN) + "result = d.colorModel()")
    check("the open document stays RGB and no copy is left open",
          model == "RGBA"
          and len(after["documents"]) == len(before["documents"]),
          str((model, len(after["documents"]))))
    result = client.call("export_cmyk", {"document": MAIN, "path": path})
    check("export refuses to overwrite silently",
          result.get("isError") is True)


def main():
    tmp = tempfile.mkdtemp(prefix="art-test-")
    client = Client()
    try:
        client.request("initialize", {
            "protocolVersion": test_mcp.PROTOCOL, "capabilities": {},
            "clientInfo": {"name": "test_art", "version": "1.0"}}, timeout=30)
        client.notify("notifications/initialized")
        only = [a for a in sys.argv[1:] if not a.startswith("-")]
        sections = {
            "brushes": lambda: painting(client, tmp),
            "transforms": lambda: placing_and_transforms(client, tmp),
            "selections": lambda: selections(client),
            "adjustments": lambda: adjustments(client, tmp),
            "styles": lambda: styles(client, tmp),
        }
        for name in only or sections:
            sections[name]()
    except Exception as exc:
        check("test run completed", False, "{0}: {1}".format(
            type(exc).__name__, exc))
    finally:
        for doc in OPENED:
            client.call("close_document",
                        {"document": doc, "discard_changes": True})
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n{0} passed, {1} failed".format(len(test_mcp.PASS),
                                            len(test_mcp.FAIL)))
    return 1 if test_mcp.FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
