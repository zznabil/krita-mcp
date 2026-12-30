#!/usr/bin/env python3
"""Live test of the publish tools: drives mcp_server.py over stdio and checks
the written files, not just that the calls succeeded.

    python test_publish.py             # add -v to print each tool result
    python test_publish.py slices      # only the named sections

Krita must be running with the MCP Bridge plugin enabled. Only documents named
publish-test* are created, and they are closed again. Set PUBLISH_TEST_KEEP to a
folder to keep the outputs for looking at.
"""

import os
import re
import shutil
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

import test_mcp
from test_mcp import Client, _text_of, check, section
from test_art import _find, pixel, run

OPENED = []


def new_doc(client, name, width=400, height=300, dpi=72, **extra):
    args = {"name": name, "width": width, "height": height,
            "background": "#ffffff", "resolution_dpi": dpi}
    args.update(extra)
    client.ok("create_document", args)
    OPENED.append(name)


def rect_layer(client, doc, name, rect, color="#ff0000", **extra):
    client.ok("create_layer", dict({"document": doc, "name": name}, **extra))
    client.ok("draw", {"document": doc, "layer": name, "commands": [
        {"type": "fill_rect", "x": rect[0], "y": rect[1], "width": rect[2],
         "height": rect[3], "color": color}]})


def refused(client, name, args, needle=""):
    result = client.call(name, args)
    text = _text_of(result)
    check("{0} refuses: {1}".format(name, needle),
          result.get("isError") and needle.lower() in text.lower(), text[:300])


def png_size(path):
    with open(path, "rb") as handle:
        head = handle.read(24)
    return struct.unpack(">II", head[16:24])


def slices(client, tmp):
    section("export_slices")
    doc = "publish-test-slices"
    new_doc(client, doc)
    rect_layer(client, doc, "icon: a/b", (20, 30, 50, 40))
    rect_layer(client, doc, "CON", (100, 100, 10, 10))
    client.ok("create_layer", {"document": doc, "name": "empty"})
    rect_layer(client, doc, "ghost", (0, 0, 5, 5))
    client.ok("set_layer", {"document": doc, "layer": "ghost", "visible": False})
    client.ok("add_svg", {"document": doc, "layer": "vec", "svg": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="400pt" height="300pt" '
        'viewBox="0 0 400 300"><rect x="200" y="50" width="60" height="30" '
        'fill="#0000ff"/></svg>')})
    client.ok("create_layer", {"document": doc, "name": "group",
                               "type": "grouplayer"})
    for name, x, colour in (("g1", 300, "#ff0000"), ("g2", 340, "#00ff00")):
        client.ok("create_layer", {"document": doc, "name": name,
                                   "parent": "group"})
        client.ok("draw", {"document": doc, "layer": "group/" + name,
                           "commands": [{"type": "fill_rect", "x": x, "y": 200,
                                         "w": 20, "h": 20, "color": colour}]})
    client.ok("set_layer", {"document": doc, "layer": "group", "opacity": 128})
    client.ok("add_svg", {"document": doc, "layer": "offcanvas", "svg": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="400pt" height="300pt" '
        'viewBox="0 0 400 300"><rect x="500" y="500" width="10" height="10"/>'
        '</svg>')})
    before = run(client, _find(doc) + (
        "d.setModified(False)\nresult = [d.width(), d.height(), "
        "[n.name() for n in d.topLevelNodes()], len(krita.documents())]"))
    out = os.path.join(tmp, "slices")
    got, _ = client.ok("export_slices", {"document": doc, "folder": out,
                                         "scales": [1, 2]})
    files = sorted(os.listdir(out))
    check("safe names with @2x", {"icon_ a_b.png", "icon_ a_b@2x.png",
                                   "_CON.png", "vec@2x.png"} <= set(files), files)
    check("hidden and empty layers skipped",
          {s["reason"] for s in got["skipped"]} == {"hidden", "empty"}
          and "ghost.png" not in files and "empty.png" not in files, got["skipped"])
    check("trimmed to content",
          png_size(os.path.join(out, "icon_ a_b.png")) == (50, 40), got["files"])
    check("2x is twice the size",
          png_size(os.path.join(out, "icon_ a_b@2x.png")) == (100, 80)
          and png_size(os.path.join(out, "vec@2x.png")) == (120, 60),
          got["files"])
    edge = run(client, (
        "from PyQt5.QtGui import QImage\n"
        "i = QImage({0!r})\nresult = [i.pixelColor(x, 30).getRgb() "
        "for x in (0, 60, 119)]").format(os.path.join(out, "vec@2x.png")))
    check("vector 2x is sharp to the edge",
          all(list(p) == [0, 0, 255, 255] for p in edge), edge)
    after = run(client, _find(doc) + (
        "result = [d.width(), d.height(), [n.name() for n in "
        "d.topLevelNodes()], len(krita.documents())]"))
    check("document unchanged", before == after
          and not run(client, _find(doc) + "result = d.modified()"),
          (before, after))
    check("group is one trimmed slice",
          png_size(os.path.join(out, "group.png")) == (60, 20)
          and "g1.png" not in files, files)
    alpha = run(client, (
        "from PyQt5.QtGui import QImage\n"
        "result = QImage({0!r}).pixelColor(5, 5).alpha()").format(
            os.path.join(out, "group.png")))
    check("layer opacity is kept", 126 <= alpha <= 129, alpha)
    check("off-canvas layer writes nothing", "offcanvas.png" not in files, files)
    client.ok("transform_shapes", {"document": doc, "layer": "vec",
                                   "shapes": [0], "dx": 40, "dy": 0})
    got, _ = client.ok("export_slices", {"document": doc, "folder": out,
                                         "overwrite": True, "layers": ["vec"]})
    check("a just-moved shape is sliced where it is now",
          got["files"][0]["x"] == 240 and got["files"][0]["width"] == 60,
          got["files"])
    refused(client, "export_slices", {"document": doc, "folder": out},
            "already exists")
    client.ok("export_slices", {"document": doc, "folder": out,
                                "overwrite": True, "layers": ["CON"]})
    refused(client, "export_slices", {"document": doc, "folder": out,
                                      "scales": [100]}, "scales")
    refused(client, "export_slices", {"document": doc, "folder": out,
                                      "scales": []}, "non-empty")
    refused(client, "export_slices", {"document": doc, "folder": out,
                                      "layers": ["nope"]}, "no layer")
    refused(client, "export_slices",
            {"document": doc, "folder": os.path.join(out, "_CON.png")}, "file")
    deep = "publish-test-deep"
    new_doc(client, deep, 50, 50, color_depth="U16")
    refused(client, "export_slices", {"document": deep, "folder": out}, "RGBA/U8")
    client.ok("export_pdf", {"document": deep, "page": "A5",
                             "path": os.path.join(tmp, "deep.pdf")})
    check("PDF works on a U16 document",
          pdf_page(os.path.join(tmp, "deep.pdf"), os.path.join(tmp, "deep.png"))
          [1].pixel(297, 210) == (255, 255, 255))


def media_box(path):
    with open(path, "rb") as handle:
        data = handle.read()
    return [[float(v) for v in m.split()] for m in
            re.findall(rb"/MediaBox\s*\[([^\]]*)\]", data)]


def pdf_page(path, png):
    """Render page 1 at 72 dpi; returns (page count, pixmap)."""
    import pymupdf
    with pymupdf.open(path) as pdf:
        pix = pdf[0].get_pixmap(dpi=72)
        pix.save(png)
        return len(pdf), pix


def pdfs(client, tmp):
    section("export_pdf")
    doc = "publish-test-pdf"
    new_doc(client, doc, 600, 300, dpi=300)
    rect_layer(client, doc, "art", (0, 0, 600, 300), "#0080ff")

    def export(name, **args):
        path = os.path.join(tmp, name + ".pdf")
        got, _ = client.ok("export_pdf", dict({"document": doc, "path": path},
                                              **args))
        boxes = media_box(path)
        want = got["page_pt"]
        check(name + " MediaBox matches",
              len(boxes) == 1 and abs(boxes[0][2] - want[0]) <= 0.5
              and abs(boxes[0][3] - want[1]) <= 0.5, (boxes, want))
        pages, pix = pdf_page(path, os.path.join(tmp, name + ".png"))
        check(name + " is one page", pages == 1, pages)
        return got, pix, path

    got, pix, path = export("a4", page="A4")
    check("A4 landscape chosen for a wide image", got["page_mm"] == [297, 210], got)
    check("contain leaves white above, art in the middle",
          pix.pixel(421, 20) == (255, 255, 255)
          and pix.pixel(421, 297) == (0, 128, 255), (pix.pixel(421, 20),
                                                     pix.pixel(421, 297)))
    got, _, _ = export("a3p", page="a3", orientation="portrait")
    check("A3 portrait", got["page_mm"] == [297, 420], got)
    got, _, _ = export("letter", page="letter")
    check("letter only when asked", got["page_mm"] == [279.4, 215.9], got)
    got, pix, _ = export("own", page="document")
    check("document size from dpi", got["page_mm"] == [50.8, 25.4]
          and got["image_dpi"] == 300, got)
    got, pix, _ = export("marks", page={"width_mm": 90, "height_mm": 50},
                         fit="cover", bleed_mm=3, crop_marks=True)
    check("bleed and marks grow the page", got["page_mm"] == [106, 66], got)
    pt = 72 / 25.4
    check("art fills the bleed", pix.pixel(int(6 * pt), int(33 * pt))
          == (0, 128, 255), pix.pixel(int(6 * pt), int(33 * pt)))
    # left mark: horizontal line at the trim's top edge, x from 0 to 5 mm
    dark = min(sum(pix.pixel(int(2 * pt), y)) for y in
               range(int(8 * pt) - 2, int(8 * pt) + 3))
    check("crop mark drawn at the trim line", dark < 700, dark)

    refused(client, "export_pdf", {"document": doc, "path": path, "page": "A4"},
            "already exists")
    client.ok("export_pdf", {"document": doc, "path": path, "page": "A4",
                             "overwrite": True})
    bad = os.path.join(tmp, "bad.pdf")
    for args, needle in (({"page": "B9"}, "page must be"),
                         ({"page": {"width_mm": 1e9, "height_mm": 5}}, "width_mm"),
                         ({"page": {}}, "width_mm"),
                         ({"page": "A4", "bleed_mm": -1}, "bleed_mm")):
        refused(client, "export_pdf",
                dict({"document": doc, "path": bad}, **args), needle)
    refused(client, "export_pdf",
            {"document": doc, "path": bad[:-4] + ".png", "page": "A4"}, ".pdf")
    check("refusals wrote nothing", not os.path.exists(bad))


def text(client, tmp):
    section("add_text / list_fonts")
    doc = "publish-test-text"
    new_doc(client, doc, 1200, 800, dpi=300)
    got, _ = client.ok("list_fonts", {"contains": "arial"})
    check("list_fonts filters", "Arial" in got["fonts"]
          and all("arial" in f.lower() for f in got["fonts"]), got)
    got, _ = client.ok("list_fonts", {"contains": "zzzz-none"})
    check("list_fonts empty result", got["count"] == 0, got)

    words = "The quick brown fox jumps over the lazy dog & <friends>. " * 3
    got, _ = client.ok("add_text", {"document": doc, "text": "H", "x": 50,
                                    "y": 20, "width": 400, "size": 100,
                                    "name": "cap"})
    cap = got["bounds"]
    check("100 px font is 100 px on a 300 dpi document",
          69 <= cap["height"] <= 74 and 52 <= cap["width"] <= 62, cap)  # ink box of an Arial H
    got, _ = client.ok("add_text", {
        "document": doc, "layer": "body", "text": words, "x": 100, "y": 200,
        "width": 500, "size": 40, "color": "#cc0000", "height": 100})
    box = got["bounds"]
    check("wraps inside the box", 97 <= box["x"] and box["width"] <= 505
          and box["height"] > 150 and abs(box["y"] - 200) < 20, box)
    check("overflow reported", got["overflow"] is True, got)
    got, _ = client.ok("list_shapes", {"document": doc, "layer": "body"})
    check("text stays editable text",
          "<friends>" in got["shapes"][0].get("text", ""), got)
    for align, check_x in (("right", lambda b: abs(b["x"] + b["width"] - 1100) < 8),
                           ("center", lambda b: abs(b["x"] + b["width"] / 2 - 850) < 8)):
        got, _ = client.ok("add_text", {
            "document": doc, "layer": align, "text": "one\ntwo", "x": 600,
            "y": 500 if align == "right" else 650, "width": 500, "size": 40,
            "align": align})
        b = got["bounds"]
        check(align + " aligned, newline kept", check_x(b) and b["height"] > 60, b)
    client.ok("edit_text", {"document": doc, "layer": "right", "find": "two",
                            "replace": "second"})
    client.ok("get_image", {"document": doc})
    client.ok("export_document", {"document": doc,
                                  "path": os.path.join(tmp, "text.png"),
                                  "overwrite": True})
    for args, needle in (({"text": "  "}, "empty"),
                         ({"font": "No Such Font"}, "installed"),
                         ({"width": 0}, "width"),
                         ({"size": 1e9}, "size"),
                         ({"align": "middle"}, "align"),
                         ({"text": "x" * 20001}, "longer")):
        refused(client, "add_text", dict(
            {"document": doc, "text": "a", "x": 0, "y": 0, "width": 100},
            **args), needle)
    client.ok("create_layer", {"document": doc, "name": "raster"})
    refused(client, "add_text", {"document": doc, "layer": "raster", "text": "a",
                                 "x": 0, "y": 0, "width": 100}, "not a vector")
    client.ok("set_layer", {"document": doc, "layer": "body", "locked": True})
    refused(client, "add_text", {"document": doc, "layer": "body", "text": "a",
                                 "x": 0, "y": 0, "width": 100}, "locked")


def svg(client, tmp):
    section("export_svg")
    doc = "publish-test-svg"
    new_doc(client, doc, 600, 400, dpi=300)
    path = os.path.join(tmp, "out.svg")
    refused(client, "export_svg", {"document": doc, "path": path}, "no visible vector")
    client.ok("add_svg", {"document": doc, "layer": "shapes", "svg": (
        '<svg xmlns="http://www.w3.org/2000/svg" width="144pt" height="96pt" '
        'viewBox="0 0 600 400"><rect x="40" y="40" width="200" height="100" '
        'fill="#008000"/><circle cx="450" cy="250" r="80" fill="#ff0000"/></svg>')})
    for x, colour in ((300, "#0000ff"), (450, "#ff00ff")):
        client.ok("add_svg", {"document": doc, "layer": "gradients", "svg": (
            '<svg xmlns="http://www.w3.org/2000/svg" width="144pt" '
            'height="96pt" viewBox="0 0 600 400"><defs><linearGradient id="g">'
            '<stop offset="0" stop-color="{0}"/><stop offset="1" '
            'stop-color="{0}"/></linearGradient></defs><rect x="{1}" y="20" '
            'width="100" height="80" fill="url(#g)"/></svg>').format(colour, x)})
    client.ok("add_text", {"document": doc, "layer": "label", "text":
                           "Wrapped label text for export", "x": 40, "y": 200,
                           "width": 250, "size": 40})
    client.ok("transform_shapes", {"document": doc, "layer": "label",
                                   "shapes": [0], "dx": 30, "dy": 100})
    got, _ = client.ok("export_svg", {"document": doc, "path": path})
    root = ET.parse(path).getroot()
    check("size and viewBox", root.get("width") == "600px"
          and root.get("height") == "400px"
          and root.get("viewBox") == "0 0 144.000000 96.000000", root.attrib)
    check("raster background reported", got["skipped_raster_layers"], got)
    back = os.path.join(tmp, "back.png")
    client.ok("render", {"input": path, "outputs": [back]})
    # transform_shapes leaves the old pixels behind; any of these tools'
    # pixel reads repaints them.
    client.ok("export_pdf", {"document": doc, "page": "A4",
                             "path": os.path.join(tmp, "repaint.pdf")})
    original = os.path.join(tmp, "orig.png")
    client.ok("export_document", {"document": doc, "path": original})
    diff = run(client, (
        "from PyQt5.QtGui import QImage, QPainter\n"
        "def load(p):\n"
        "    s = QImage(p)\n"
        "    i = QImage(s.size(), QImage.Format_RGB32)\n"
        "    i.fill(0xffffffff)\n"
        "    q = QPainter(i); q.drawImage(0, 0, s); q.end()\n"
        "    return i\n"
        "a, b = load({0!r}), load({1!r})\n"
        "n = sum(1 for y in range(0, a.height(), 2) for x in range(0, a.width(), 2)"
        " if abs((a.pixel(x, y) >> 8 & 255) - (b.pixel(x, y) >> 8 & 255)) > 60)\n"
        "result = [a.width(), a.height(), b.width(), b.height(), n]"
    ).format(original, back))
    check("renders back the same size", diff[:2] == diff[2:4], diff)
    check("renders back the same picture", diff[4] < 150, diff)
    colours = run(client, (
        "from PyQt5.QtGui import QImage\n"
        "i = QImage({0!r})\n"
        "result = [list(i.pixelColor(x, 60).getRgb()[:3]) for x in (350, 500)]"
    ).format(back))
    check("each gradient keeps its own colours",
          colours == [[0, 0, 255], [255, 0, 255]], colours)
    refused(client, "export_svg", {"document": doc, "path": path}, "already exists")
    client.ok("export_svg", {"document": doc, "path": path, "layer": "label",
                             "overwrite": True})
    refused(client, "export_svg", {"document": doc, "path": path + ".png"}, ".svg")


def guides(client, tmp):
    section("set_guides / check_contrast")
    doc = "publish-test-guides"
    new_doc(client, doc, 1000, 600, dpi=300)
    got, _ = client.ok("set_guides", {"document": doc, "columns": 3,
                                      "margin": 50, "gutter": 20})
    check("column grid", len(got["vertical"]) == 6
          and got["column_width"] == 286.667
          and abs(got["vertical"][0] - 50) < 0.1
          and abs(got["vertical"][-1] - 950) < 0.1
          and [round(v) for v in got["horizontal"]] == [50, 550], got)
    kra = os.path.join(tmp, "guides.kra")
    client.ok("save_document", {"document": doc, "path": kra,
                                "overwrite": True})
    doc = os.path.basename(kra)
    OPENED[-1] = doc
    with zipfile.ZipFile(kra) as archive:
        saved = archive.read("maindoc.xml").decode("utf-8", "replace")
    # 50 px at 300 dpi is 12 pt, the unit Krita stores guides in
    check("guides saved at the right pixel",
          re.search(r'<verticalGuides[^>]*>\s*<item_0[^>]*\svalue="12"', saved),
          saved[saved.find("<guides"):saved.find("</guides>")])
    got, _ = client.ok("set_guides", {"document": doc, "vertical": [500],
                                      "append": True})
    check("append keeps the others", len(got["vertical"]) == 7, got)
    got, _ = client.ok("set_guides", {"document": doc, "clear": True})
    check("clear", got["vertical"] == [] and got["horizontal"] == [], got)
    for args, needle in (({}, "give"), ({"vertical": [5000]}, "vertical"),
                         ({"columns": 0}, "columns"), ({"margin": 400}, "margin"),
                         ({"columns": 100, "gutter": 50}, "do not fit")):
        refused(client, "set_guides", dict({"document": doc}, **args), needle)
    got, _ = client.ok("check_contrast", {"foreground": "#000000",
                                          "background": "#ffffff"})
    check("black on white is 21:1", got["ratio"] == 21
          and got["normal_text"]["AAA"], got)
    got, _ = client.ok("check_contrast", {"foreground": "#777777",
                                          "background": "#ffffff"})
    check("#777 fails AA normal, passes large", got["ratio"] == 4.47
          and not got["normal_text"]["AA"] and got["large_text"]["AA"], got)
    got, _ = client.ok("check_contrast", {"foreground": [0, 0, 0, 0],
                                          "background": "#336699"})
    check("transparent text is 1:1", got["ratio"] == 1, got)
    refused(client, "check_contrast", {"foreground": "nope", "background": "#fff"},
            "nope")


def main():
    keep = os.environ.get("PUBLISH_TEST_KEEP")
    tmp = keep or tempfile.mkdtemp(prefix="publish-test-")
    os.makedirs(tmp, exist_ok=True)
    client = Client()
    try:
        client.request("initialize", {
            "protocolVersion": test_mcp.PROTOCOL, "capabilities": {},
            "clientInfo": {"name": "test_publish", "version": "1.0"}},
            timeout=30)
        client.notify("notifications/initialized")
        only = [a for a in sys.argv[1:] if not a.startswith("-")]
        sections = {"slices": slices, "pdf": pdfs, "text": text, "svg": svg,
                    "guides": guides}
        for name in only or sections:
            try:
                sections[name](client, tmp)
            except Exception as exc:
                check(name + " run completed", False, "{0}: {1}".format(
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
