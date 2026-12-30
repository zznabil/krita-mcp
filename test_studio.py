#!/usr/bin/env python3
"""Live test of the studio tools (documents named studio-test* only).

    python test_studio.py        # add -v to print each tool result
"""

import os
import shutil
import sys
import tempfile

import test_mcp
from test_mcp import Client, check, section
from test_art import close, new_doc, new_layer, pixel

DOC = "studio-test"


def refused(client, tool, args):
    return client.call(tool, args).get("isError") is True


def flats(client, tmp):
    section("flat_fill")
    new_doc(client, DOC)
    new_layer(client, DOC, "lines")
    # two boxes, the second with a 6px gap in its top edge
    client.ok("draw", {"document": DOC, "layer": "lines", "commands": [
        {"type": "fill_rect", "x": x, "y": y, "w": w, "h": h, "color": "#000000"}
        for x, y, w, h in ((20, 20, 100, 4), (20, 116, 100, 4), (20, 20, 4, 100),
                           (116, 20, 4, 100), (160, 20, 47, 4),
                           (213, 20, 47, 4), (160, 116, 100, 4),
                           (160, 20, 4, 100), (256, 20, 4, 100))]})
    before = pixel(client, DOC, 21, 60, "lines")
    got, _ = client.ok("flat_fill", {"document": DOC, "layer": "lines",
                                     "gap": 10, "name": "all"})
    check("all enclosed regions are found, gap closed", got["regions"] == 2,
          str(got))
    a = pixel(client, DOC, 70, 70, "all")
    b = pixel(client, DOC, 210, 70, "all")
    check("regions get distinct colours", a[3] == b[3] == 255 and a != b,
          str((a, b)))
    check("fill goes under lines, not past them",
          pixel(client, DOC, 25, 25, "all") == a
          and pixel(client, DOC, 22, 60, "all") == a
          and pixel(client, DOC, 16, 60, "all")[3] == 0
          and pixel(client, DOC, 210, 10, "all")[3] == 0)
    check("line art is unchanged and stays on top",
          pixel(client, DOC, 21, 60, "lines") == before
          and pixel(client, DOC, 21, 60)[:3] == [0, 0, 0])
    got, _ = client.ok("flat_fill", {
        "document": DOC, "layer": "lines", "name": "one",
        "seeds": [{"at": [70, 70], "color": "#00ff00"}, [80, 80]]})
    check("seeded fill uses the colour and fills once",
          got["regions"] == 1 and got["skipped"] == 1
          and pixel(client, DOC, 70, 70, "one") == [0, 255, 0, 255], str(got))
    for label, extra in (("seed on a line", {"seeds": [[21, 60]]}),
                         ("seed off canvas", {"seeds": [[999, 5]]}),
                         ("empty seeds", {"seeds": []}),
                         ("huge gap", {"gap": 100000}),
                         ("missing layer", {"layer": "nope"})):
        check(label + " is refused", refused(client, "flat_fill", dict(
            {"document": DOC, "layer": "lines"}, **extra)))
    client.ok("export_document", {"document": DOC,
                                  "path": os.path.join(KEEP, "flat.png"),
                                  "overwrite": True})
    deep = "studio-test-u16"
    client.ok("create_document", {"name": deep, "width": 40, "height": 40,
                                  "color_depth": "U16"})
    client.ok("create_layer", {"document": deep, "name": "lines"})
    check("16-bit line layer is refused", refused(client, "flat_fill", {
        "document": deep, "layer": "lines"}))
    close(client, deep)


    section("flat_fill on opaque scanned art")
    scan = "studio-test-scan"
    new_doc(client, scan)
    new_layer(client, scan, "ink", (0, 0, 300, 200), "#ffffff")
    client.ok("draw", {"document": scan, "layer": "ink", "commands": [
        {"type": "fill_rect", "x": x, "y": y, "w": w, "h": h, "color": "#000000"}
        for x, y, w, h in ((20, 20, 100, 4), (20, 116, 100, 4),
                           (20, 20, 4, 100), (116, 20, 4, 100))]})
    got, _ = client.ok("flat_fill", {"document": scan, "layer": "ink"})
    check("dark pixels count as lines and the multiply hint is given",
          got["regions"] == 1 and "multiply" in got.get("note", "")
          and pixel(client, scan, 70, 70, "ink flats")[3] == 255
          and pixel(client, scan, 200, 100, "ink flats")[3] == 0, str(got))
    close(client, scan)


def sheet(client, tmp):
    section("contact_sheet")
    folder = os.path.join(tmp, "board")
    os.mkdir(folder)
    for name, color in (("red", "#cc3333"), ("blue", "#3355cc")):
        client.ok("export_variants", {
            "document": DOC, "folder": folder, "basename": name,
            "sizes": [{"width": 300, "height": 120 if name == "red" else 400,
                       "name": "a"}], "fit": "pad", "background": color})
    with open(os.path.join(folder, "broken.png"), "w") as handle:
        handle.write("no")
    out = os.path.join(KEEP, "sheet.png")
    args = {"folder": folder, "output": out, "title": "Mood board",
            "overwrite": True}
    got, _ = client.ok("contact_sheet", args)
    check("grid skips the unreadable file",
          got["images"] == 2 and len(got["skipped"]) == 1
          and os.path.getsize(out) > 1000, str(got))
    check("existing output is refused", refused(
        client, "contact_sheet", {"folder": folder, "output": out}))
    check("no input is refused", refused(client, "contact_sheet", {}))
    check("huge cells are refused", refused(client, "contact_sheet", dict(
        args, cell_width=99999)))
    got, _ = client.ok("contact_sheet", {"folder": folder,
                                         "name": "studio-test-sheet"})
    check("a sheet can be a new document",
          got["document"] == "studio-test-sheet", str(got))
    close(client, "studio-test-sheet")


def variants(client, tmp):
    section("variants, palette, colorways")
    doc = "studio-test-art"
    new_doc(client, doc)
    new_layer(client, doc, "box", (0, 0, 150, 200))
    got, _ = client.ok("export_variants", {
        "document": doc, "folder": tmp, "sizes": ["square", "story"],
        "focus": [20, 100]})
    check("presets are written at size", [
        (f["width"], f["height"]) for f in got["files"]]
        == [(1080, 1080), (1080, 1920)]
        and all(os.path.isfile(f["path"]) for f in got["files"]), str(got))
    check("existing variants are refused", refused(client, "export_variants", {
        "document": doc, "folder": tmp, "sizes": ["square"]}))
    check("unknown preset is refused", refused(client, "export_variants", {
        "document": doc, "folder": tmp, "sizes": ["poster"]}))
    got, _ = client.ok("check_palette", {"document": doc,
                                         "palette": ["#ffffff"]})
    check("half the pixels are off palette",
          got["off_palette_percent"] == 50.0
          and got["top_off_colors"][0]["color"] == "#ff0000", str(got)[:300])
    check("empty palette is refused", refused(client, "check_palette", {
        "document": doc, "palette": []}))
    got, _ = client.ok("colorways", {
        "document": doc, "folder": tmp, "basename": "cw", "colorways": [
            {"name": "green", "map": [{"from": "#ff0000", "to": "#00ff00"}]}]})
    check("colorway remaps only the matched colour",
          got["files"][0]["pixels_changed"] == 30000, str(got))
    client.ok("open_document", {"path": got["files"][0]["path"]})
    check("written file has the new colour, source does not change",
          pixel(client, "cw_green.png", 10, 10) == [0, 255, 0, 255]
          and pixel(client, doc, 10, 10) == [255, 0, 0, 255])
    close(client, "cw_green.png")
    check("bad file name is refused", refused(client, "colorways", {
        "document": doc, "folder": tmp, "colorways": [
            {"name": "a/b", "map": [{"from": "red", "to": "blue"}]}]}))
    close(client, doc)


KEEP = os.path.join(tempfile.gettempdir(), "studio-test-out")

if __name__ == "__main__":
    os.makedirs(KEEP, exist_ok=True)
    scratch = tempfile.mkdtemp()
    client = Client()
    try:
        client.request("initialize", {
            "protocolVersion": test_mcp.PROTOCOL, "capabilities": {},
            "clientInfo": {"name": "test_studio", "version": "1.0"}}, timeout=30)
        client.notify("notifications/initialized")
        for step in (flats, sheet, variants):
            step(client, scratch)
        close(client, DOC)
    except Exception as exc:
        check("test run completed", False, "{0}: {1}".format(
            type(exc).__name__, exc))
    finally:
        client.close()
        shutil.rmtree(scratch, ignore_errors=True)
    print("\n{0} passed, {1} failed".format(len(test_mcp.PASS),
                                            len(test_mcp.FAIL)))
    sys.exit(1 if test_mcp.FAIL else 0)
