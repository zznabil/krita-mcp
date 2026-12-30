#!/usr/bin/env python3
"""Live test of the manga tools: checks pixels and files.

    python test_manga.py            # everything
    python test_manga.py tone book  # only the named sections

Only documents named manga-test* are created, and they are closed again.
Set MANGA_OUT to keep the images and files it produces.
"""

import base64
import os
import shutil
import sys
import tempfile
import zipfile

import test_mcp
from test_mcp import Client, check, section
from test_art import near, pixel, run, _find

DOC = "manga-test"
OPENED = []
BLACK, WHITE = [0, 0, 0, 255], [255, 255, 255, 255]


def fails(client, name, args, word):
    result = client.call(name, args)
    text = str(result.get("content"))
    check("{0} rejects: {1}".format(name, word),
          result.get("isError") is True and word in text, text[:200])


def new_doc(client, name, width, height, **extra):
    client.ok("create_document", dict(name=name, width=width, height=height,
                                      background="#ffffff", **extra))
    OPENED.append(name)


def snapshot(client, doc, path):
    client.ok("export_document", {"document": doc, "path": path, "overwrite": True})


def panels(client, tmp):
    section("panel_layout")
    name = DOC + "-panels"
    new_doc(client, name, 600, 900)
    area = {"x": 50, "y": 50, "width": 500, "height": 800}
    got, _ = client.ok("panel_layout", {
        "document": name, "area": area, "gutter_x": 10, "gutter_y": 20,
        "border": 6, "rows": [{"columns": [1, 2]}, {"columns": 1, "height": 2}]})
    p = got["panels"]
    check("three panels, numbered", [q["number"] for q in p] == [1, 2, 3])
    check("right-to-left: panel 1 is the right one", p[0]["x"] > p[1]["x"], p)
    check("panel 1 ends at the area's right edge",
          p[0]["x"] + p[0]["width"] == 550, p[0])
    check("border drawn", near(pixel(client, name, 300, p[2]["y"]), BLACK), "")
    check("gutter and interior stay white",
          near(pixel(client, name, 300, p[2]["y"] - 10), WHITE)
          and near(pixel(client, name, 300, 600), WHITE))
    got, _ = client.ok("panel_layout", {
        "document": name, "layer": "slant", "area": area,
        "right_to_left": False, "rows": [
            {"columns": 2, "slant": 40, "column_slants": [30]}, {"columns": 1}]})
    q = got["panels"]
    check("slanted divider tilts the edges",
          q[1]["points"][2][1] > q[0]["points"][3][1]
          and q[0]["points"][1][0] != q[0]["points"][2][0]
          and q[0]["x"] < q[1]["x"], q)
    fails(client, "panel_layout", {"document": name, "rows": []}, "rows")
    fails(client, "panel_layout", {"document": name, "rows": [{"columns": 1}], "gutter_y": 5,
                                   "area": {"x": 0, "y": 0, "width": 0,
                                            "height": 9}}, "width")
    fails(client, "panel_layout", {"document": name, "rows": [{"columns": [1, -1]}]},
          "positive")
    fails(client, "panel_layout", {"document": name, "rows": [{"columns": 3}],
                                   "gutter_x": 500}, "no room")
    client.ok("set_layer", {"document": name, "layer": "Panels", "locked": True})
    fails(client, "panel_layout", {"document": name, "rows": [{"columns": 1}]}, "locked")
    fails(client, "panel_layout", {"document": name, "rows": [{"columns": 1}],
                                   "layer": "Background"}, "vector")


def balloons(client, tmp):
    section("speech_balloon")
    name = DOC + "-balloon"
    new_doc(client, name, 900, 700)
    for i, shape in enumerate(["ellipse", "rounded", "thought", "shout"]):
        x, y = 60 + 450 * (i % 2), 50 + 340 * (i // 2)
        got, _ = client.ok("speech_balloon", {
            "document": name, "layer": shape, "shape": shape, "x": x, "y": y,
            "width": 300, "height": 200, "text": "Where were you last night?",
            "tail_to": [x + 40, y + 290]})
        check(shape + " text fitted", 16 <= got["font_size"] <= 60
              and " ".join(got["lines"]) == "Where were you last night?", got)
    check("balloon outline is black",
          near(pixel(client, name, 60, 150), BLACK, 90), pixel(client, name, 60, 150))
    shapes, _ = client.ok("list_shapes", {"document": name, "layer": "ellipse"})
    check("text stays editable",
          any("last night" in s.get("text", "").replace(" | ", " ")
              for s in shapes["shapes"]), shapes)
    got, _ = client.ok("speech_balloon", {
        "document": name, "layer": "tategaki", "x": 340, "y": 180, "width": 220,
        "height": 330, "vertical": True, "font_size": 36,
        "text": "昨日の夜は\nどこにいたの？"})
    shapes, _ = client.ok("list_shapes", {"document": name, "layer": "tategaki"})
    box = [s for s in shapes["shapes"] if "text" in s][0]["bounds"]
    check("vertical text is taller than wide, inside its balloon",
          box["height"] > box["width"] * 1.2 and box["x"] >= 340
          and box["x"] + box["width"] <= 560 and box["y"] >= 180
          and box["y"] + box["height"] <= 510, box)
    snapshot(client, name, os.path.join(tmp, "balloons.png"))
    fails(client, "speech_balloon", {"document": name, "x": 0, "y": 0,
                                     "width": 40, "height": 30,
                                     "text": "word " * 150}, "fit")
    fails(client, "speech_balloon", {"document": name, "x": 0, "y": 0,
                                     "width": 200, "height": 100,
                                     "tail_to": [100, 50]}, "inside")
    fails(client, "speech_balloon", {"document": name, "x": 0, "y": 0,
                                     "width": 5, "height": 100}, "20")
    clear = DOC + "-clear"
    new_doc(client, clear, 300, 200)
    got, _ = client.ok("speech_balloon", {
        "document": clear, "x": 50, "y": 40, "width": 200, "height": 120,
        "fill": "transparent", "text": "a\r\nb"})
    check("transparent fill stays transparent",
          near(pixel(client, clear, 80, 100), [255, 255, 255, 255], 5),
          pixel(client, clear, 80, 100))
    check("CRLF makes clean lines", got["lines"] == ["a", "b"], got)
    got, _ = client.ok("speech_balloon", {
        "document": clear, "layer": "huge", "x": 0, "y": 0, "width": 20000,
        "height": 20000, "text": "hi"})
    check("huge balloon gets a default size in range",
          got["font_size"] == 2000, got)


def lines(client, tmp):
    section("effect_lines")
    name = DOC + "-lines"
    new_doc(client, name, 600, 400)
    panel = {"x": 100, "y": 50, "width": 400, "height": 300}
    args = {"document": name, "panel": panel, "seed": 7}
    client.ok("effect_lines", dict(args, layer="a"))
    client.ok("effect_lines", dict(args, layer="b"))
    code = _find(name) + (
        "d.waitForDone()\n"
        "def px(n): return bytes(d.nodeByName(n).projectionPixelData(0,0,600,400))\n"
        "a, b = px('a'), px('b')\n"
        "inside = [i for i in range(240000) if a[i*4+3] > 128]\n"
        "out = sum(1 for i in inside if not (99 <= i % 600 <= 501 and "
        "49 <= i // 600 <= 351))\n"
        "result = [a == b, len(inside), out, a[(200*600+300)*4+3]]")
    same, ink, outside, middle = run(client, code)
    check("same seed, same lines", same)
    check("lines drawn and clipped to the panel", ink > 1000 and outside == 0,
          [ink, outside])
    check("centre left clear", middle == 0)
    got, _ = client.ok("effect_lines", {"document": name, "kind": "speed",
                                        "panel": panel, "angle": 20})
    check("speed lines", got["lines"] > 40, got)
    fails(client, "effect_lines", {"document": name, "count": 100000}, "count")
    fails(client, "effect_lines", {"document": name, "center": [900, 900]}, "inside")


def tone(client, tmp):
    section("screentone")
    name = DOC + "-tone"
    new_doc(client, name, 600, 400, resolution_dpi=600)
    stats = _find(name) + (
        "d.waitForDone()\n"
        "b = bytes(d.nodeByName({0!r}).pixelData({1}, {2}, {3}, {4}))\n"
        "a = b[3::4]\n"
        "ink = [i for i in range(len(a)) if a[i]]\n"
        "result = [sorted(set(a)), len(ink) / len(a), "
        "max(b[i*4] + b[i*4+1] + b[i*4+2] for i in ink)]")
    for label, density in (("light", 0.3), ("dark", 0.75)):
        client.ok("screentone", {"document": name, "layer": label, "x": 0, "y": 0,
                                 "width": 300, "height": 200, "density": density})
        alphas, cover, colour = run(client, stats.format(label, 0, 0, 300, 200))
        check(label + " tone is crisp black/transparent",
              alphas == [0, 255] and colour == 0, [alphas, colour])
        check(label + " coverage matches density", abs(cover - density) < 0.06, cover)
    client.ok("screentone", {"document": name, "layer": "grad", "x": 0, "y": 200,
                             "width": 600, "height": 200, "density": 0.05,
                             "density_end": 0.9})
    top = run(client, stats.format("grad", 0, 200, 600, 40))[1]
    low = run(client, stats.format("grad", 0, 360, 600, 40))[1]
    check("gradient gets denser downwards", top < 0.25 and low > 0.6, [top, low])
    client.ok("select_shape", {"document": name, "shape": "ellipse", "x": 300,
                               "y": 0, "width": 200, "height": 200})
    got, _ = client.ok("screentone", {"document": name, "layer": "sel"})
    alpha = run(client, _find(name) + (
        "b = bytes(d.nodeByName('sel').pixelData(300, 0, 25, 25))\n"
        "result = max(b[3::4])"))
    check("fills only the selection", got["width"] == 200 and alpha == 0, alpha)
    snapshot(client, name, os.path.join(tmp, "tone.png"))
    fails(client, "screentone", {"document": name, "layer": "sel"}, "already exists")
    fails(client, "screentone", {"document": name, "layer": "z", "lpi": 200,
                                 "x": 900, "y": 0, "width": 9, "height": 9},
          "outside")
    fails(client, "screentone", {"document": name, "layer": "z", "density": 2},
          "density")
    deep = DOC + "-deep"
    new_doc(client, deep, 50, 50, color_depth="U16")
    fails(client, "screentone", {"document": deep, "x": 0, "y": 0, "width": 9,
                                 "height": 9}, "RGBA/U8")


def template(client, tmp):
    section("manga_template")
    name = DOC + "-template"
    got, _ = client.ok("manga_template", {"name": name})
    OPENED.append(name)
    check("B4 at 600 dpi", (got["width"], got["height"], got["dpi"])
          == (6071, 8598, 600), got)
    check("B5 trim", (got["trim"]["width"], got["trim"]["height"]) == (4299, 6071),
          got["trim"])
    guides = run(client, _find(name) +
                 "result = [d.verticalGuides(), d.horizontalGuides()]")
    check("guides land on the reported pixels",
          all(abs(a - b) < 1.5 for a, b in zip(guides[0], got["vertical_guides"]))
          and len(guides[0]) == 6 and len(guides[1]) == 6,
          [guides, got["vertical_guides"]])
    fails(client, "manga_template", {"name": name}, "already open")
    fails(client, "manga_template", {"name": DOC + "-x", "dpi": 100000}, "dpi")


def book(client, tmp):
    section("export_book")
    one, two = DOC + "-book1", DOC + "-book2"
    new_doc(client, one, 300, 420)
    new_doc(client, two, 300, 420)
    client.ok("draw", {"document": two, "commands": [
        {"type": "fill_rect", "x": 0, "y": 0, "w": 150, "h": 420,
         "color": "#ff0000"}]})
    kra = os.path.join(tmp, "page2.kra")
    client.ok("save_document", {"document": two, "path": kra})
    png = os.path.join(tmp, "page3.png")
    snapshot(client, one, png)
    pdf, cbz = os.path.join(tmp, "book.pdf"), os.path.join(tmp, "book.cbz")
    got, _ = client.ok("export_book", {"pages": [one, kra, png], "pdf": pdf,
                                       "cbz": cbz})
    check("three pages", got["pages"] == 3, got)
    with zipfile.ZipFile(cbz) as archive:
        names = archive.namelist()
        info = archive.read("ComicInfo.xml").decode()
    check("CBZ pages in order, marked right to left",
          names == ["0001.png", "0002.png", "0003.png", "ComicInfo.xml"]
          and "YesAndRightToLeft" in info, names)
    with open(pdf, "rb") as handle:
        data = handle.read()
    check("PDF has 3 pages and R2L",
          data.startswith(b"%PDF") and b"/Count 3" in data and b"/R2L" in data)
    fails(client, "export_book", {"pages": [one], "pdf": pdf}, "already exists")
    fails(client, "export_book", {"pages": [], "pdf": pdf}, "1-500")
    fails(client, "export_book", {"pages": [one]}, "Give a")
    bad = os.path.join(tmp, "never.pdf")
    fails(client, "export_book", {"pages": [one, os.path.join(tmp, "no.png")],
                                  "pdf": bad}, "No file")
    check("a bad page writes nothing", not os.path.exists(bad))


def main():
    keep = os.environ.get("MANGA_OUT")
    tmp = keep or tempfile.mkdtemp(prefix="manga-test-")
    os.makedirs(tmp, exist_ok=True)
    if keep:
        for stale in ("book.pdf", "book.cbz", "page2.kra", "page3.png"):
            if os.path.exists(os.path.join(tmp, stale)):
                os.remove(os.path.join(tmp, stale))
    client = Client()
    try:
        client.request("initialize", {
            "protocolVersion": test_mcp.PROTOCOL, "capabilities": {},
            "clientInfo": {"name": "test_manga", "version": "1.0"}}, timeout=30)
        client.notify("notifications/initialized")
        sections = {"panels": panels, "balloons": balloons, "lines": lines,
                    "tone": tone, "template": template, "book": book}
        for name in sys.argv[1:] or sections:
            try:
                sections[name](client, tmp)
            except Exception as exc:
                check(name + " completed", False, "{0}: {1}".format(
                    type(exc).__name__, exc))
    finally:
        for doc in OPENED:
            client.call("close_document",
                        {"document": doc, "discard_changes": True})
        client.close()
        if not keep:
            shutil.rmtree(tmp, ignore_errors=True)
    print("\n{0} passed, {1} failed".format(len(test_mcp.PASS),
                                            len(test_mcp.FAIL)))
    return 1 if test_mcp.FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
