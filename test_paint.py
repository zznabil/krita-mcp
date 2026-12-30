#!/usr/bin/env python3
"""Live test of the paint tools, checking pixels and written files.

    python test_paint.py             # add -v to print each tool result
    python test_paint.py gradient    # only the named sections

Krita must be running with the MCP Bridge plugin enabled. Only documents named
paint-test* are created, and they are closed at the end.
"""

import base64
import json
import os
import shutil
import struct
import sys
import tempfile
import zlib

import test_mcp
from test_art import _find, near, pixel, run
from test_mcp import Client, check, section

OPENED = []
WHITE = [255, 255, 255, 255]
RED = [255, 0, 0, 255]


def new_doc(client, name, width, height, **extra):
    client.ok("create_document", dict(name=name, width=width, height=height, **extra))
    OPENED.append(name)


def add_layer(client, doc, name, rect=None, color="#ff0000"):
    client.ok("create_layer", {"document": doc, "name": name})
    if rect:
        client.ok(
            "draw",
            {
                "document": doc,
                "layer": name,
                "commands": [
                    {
                        "type": "fill_rect",
                        "x": rect[0],
                        "y": rect[1],
                        "w": rect[2],
                        "h": rect[3],
                        "color": color,
                    }
                ],
            },
        )


def refused(client, tool, **args):
    return client.call(tool, args).get("isError") is True


def write_png(path, width, height, color, block=None):
    """A solid RGBA PNG, optionally with one (x, y, w, h, color) block."""
    rows = []
    for y in range(height):
        row = bytearray(bytes(color) * width)
        if block and block[1] <= y < block[1] + block[3]:
            x, w = block[0], block[2]
            row[x * 4 : (x + w) * 4] = bytes(block[4]) * w
        rows.append(b"\x00" + bytes(row))

    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    with open(path, "wb") as handle:
        handle.write(
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows)))
            + chunk(b"IEND", b"")
        )
    return path


def image_pixels(client, path, points):
    """[(width, height), [r, g, b, a], ...] of an image file."""
    return run(
        client,
        (
            "i = QImage({0!r})\n"
            "def px(x, y):\n"
            "    c = i.pixel(x, y)\n"
            "    return [(c >> 16) & 255, (c >> 8) & 255, c & 255, c >> 24]\n"
            "result = [[i.width(), i.height()]] + [px(x, y) for x, y in {1!r}]"
        ).format(path, points),
    )


def gradient(client, tmp):
    section("fill_gradient")
    doc = "paint-test-gradient"
    new_doc(client, doc, 200, 100, background="#ffffff")
    add_layer(client, doc, "lin")
    client.ok(
        "fill_gradient",
        {
            "document": doc,
            "layer": "lin",
            "start": [0, 0],
            "end": [200, 0],
            "stops": [[0, "#ff0000"], [1, "#0000ff"]],
        },
    )
    a, m, b = (pixel(client, doc, x, 50, "lin") for x in (0, 100, 199))
    check(
        "linear gradient runs between the stop colours",
        near(a, RED) and near(b, [0, 0, 255, 255]) and near(m, [127, 0, 128, 255]),
        str((a, m, b)),
    )
    add_layer(client, doc, "rad")
    client.ok(
        "fill_gradient",
        {
            "document": doc,
            "layer": "rad",
            "type": "radial",
            "start": [100, 50],
            "radius": 40,
            "stops": [[0, "#000000ff"], [1, "#00000000"]],
        },
    )
    a, m, b = (pixel(client, doc, x, 50, "rad")[3] for x in (100, 120, 150))
    check(
        "radial gradient fades from the centre to the radius",
        a >= 250 and 115 <= m <= 140 and b == 0,
        str((a, m, b)),
    )

    add_layer(client, doc, "sel")
    client.ok(
        "set_selection",
        {"document": doc, "mode": "rect", "x": 10, "y": 10, "width": 50, "height": 30},
    )
    got, _ = client.ok(
        "fill_gradient",
        {"document": doc, "layer": "sel", "stops": [[0, "red"], [1, "red"]]},
    )
    inside = pixel(client, doc, 30, 20, "sel")
    outside = pixel(client, doc, 80, 20, "sel")
    check(
        "gradient stays inside the selection",
        got["selection_applied"] and inside == RED and outside[3] == 0,
        str((inside, outside)),
    )
    run(
        client,
        _find(doc) + "from krita import Selection\n"
        "s = Selection()\ns.select(0, 0, d.width(), d.height(), 255)\n"
        "d.setSelection(s)",
    )

    add_layer(client, doc, "lock", (20, 60, 30, 30))
    run(client, _find(doc) + "d.nodeByName('lock').setAlphaLocked(True)")
    client.ok(
        "fill_gradient",
        {"document": doc, "layer": "lock", "stops": [[0, "#00ff00"], [1, "#00ff00"]]},
    )
    inside = pixel(client, doc, 30, 70, "lock")
    outside = pixel(client, doc, 100, 70, "lock")
    check(
        "alpha lock keeps the layer's shape",
        inside == [0, 255, 0, 255] and outside[3] == 0,
        str((inside, outside)),
    )
    client.ok("set_layer", {"document": doc, "layer": "lin", "locked": True})
    check(
        "bad requests are refused",
        refused(client, "fill_gradient", document=doc, layer="lin")
        and refused(
            client, "fill_gradient", document=doc, layer="rad", start=[5, 5], end=[5, 5]
        )
        and refused(
            client, "fill_gradient", document=doc, layer="rad", stops=[[0, "red"]]
        )
        and refused(
            client,
            "fill_gradient",
            document=doc,
            layer="rad",
            stops=[[0, "red"], [2, "blue"]],
        )
        and refused(client, "fill_gradient", document=doc, layer="rad", type="radial"),
    )


def hard_edges(client, tmp):
    section("review regressions")
    doc = new_doc(client, "paint-test-edges", 100, 20)
    add_layer(client, doc, "g")
    client.ok(
        "fill_gradient",
        {
            "document": doc,
            "layer": "g",
            "start": [0, 0],
            "end": [100, 0],
            "stops": [[0, "red"], [0.5, "red"], [0.5, "blue"], [1, "blue"]],
        },
    )
    seen = [
        client.ok("get_pixel", {"document": doc, "layer": "g", "x": x, "y": 10})[0][
            "hex"
        ]
        for x in (25, 48, 52, 75)
    ]
    check(
        "two stops at one position make a hard edge",
        seen == ["#ff0000ff"] * 2 + ["#0000ffff"] * 2,
        str(seen),
    )
    add_layer(client, doc, "s")
    got, _ = client.ok(
        "paint_symmetry",
        {
            "document": doc,
            "layer": "s",
            "mode": "vertical",
            "points": [[30, 10], [70, 10]],
        },
    )
    check("a self-mirrored stroke is painted once", got.get("strokes") == 1, str(got))


def sheets(client, tmp):
    section("export_sprite_sheet")
    doc = "paint-test-sheet"
    new_doc(client, doc, 40, 30)
    for name, color in (("a", "#ff0000"), ("b", "#00ff00"), ("c", "#0000ff")):
        add_layer(client, doc, name, (0, 0, 20, 30), color)
    path = os.path.join(tmp, "layers.png")
    got, _ = client.ok(
        "export_sprite_sheet",
        {
            "document": doc,
            "path": path,
            "layers": ["a", "b", "c"],
            "columns": 2,
            "padding": 4,
        },
    )
    seen = image_pixels(client, path, [(5, 5), (49, 5), (5, 39), (49, 39), (42, 5)])
    check(
        "layers are laid out in order on a padded grid",
        seen
        == [
            [84, 64],
            RED,
            [0, 255, 0, 255],
            [0, 0, 255, 255],
            [0, 0, 0, 0],
            [0, 0, 0, 0],
        ],
        str(seen),
    )
    with open(got["json"], encoding="utf-8") as handle:
        data = json.load(handle)
    check(
        "JSON lists every frame rectangle",
        [(f["name"], f["x"], f["y"], f["w"], f["h"]) for f in data["frames"]]
        == [("a", 0, 0, 40, 30), ("b", 44, 0, 40, 30), ("c", 0, 34, 40, 30)]
        and data["size"] == {"w": 84, "h": 64},
        str(data)[:300],
    )
    check(
        "existing sheets, unanimated documents and bad input are refused",
        refused(client, "export_sprite_sheet", document=doc, path=path, layers=["a"])
        and refused(
            client, "export_sprite_sheet", document=doc, path=os.path.join(tmp, "x.png")
        )
        and refused(
            client,
            "export_sprite_sheet",
            document=doc,
            path=os.path.join(tmp, "x.png"),
            layers=["a"],
            columns=0,
        ),
    )

    doc = "paint-test-anim"
    new_doc(client, doc, 40, 30)
    files = [
        write_png(os.path.join(tmp, "f%d.png" % i), 40, 30, color)
        for i, color in enumerate(
            ((255, 0, 0, 255), (0, 255, 0, 255), (0, 0, 255, 255))
        )
    ]
    client.ok("import_animation", {"document": doc, "files": files})
    run(client, _find(doc) + "d.setCurrentTime(1)")
    path = os.path.join(tmp, "anim.png")
    got, _ = client.ok(
        "export_sprite_sheet",
        {
            "document": doc,
            "path": path,
            "first_frame": 0,
            "last_frame": 2,
            "columns": 3,
        },
    )
    seen = image_pixels(client, path, [(5, 5), (45, 5), (85, 5)])
    check(
        "animation frames are exported in time order",
        seen == [[120, 30], RED, [0, 255, 0, 255], [0, 0, 255, 255]],
        str(seen),
    )
    check(
        "the current frame is restored",
        run(client, _find(doc) + "result = d.currentTime()") == 1,
    )


def symmetry(client, tmp):
    section("paint_symmetry")
    doc = "paint-test-sym"
    new_doc(client, doc, 200, 100)
    brush = {
        "document": doc,
        "preset": "b) Basic-5 Size",
        "size": 8,
        "color": "#ff0000",
    }

    def paint(layer, **args):
        add_layer(client, doc, layer)
        got, _ = client.ok("paint_symmetry", dict(brush, layer=layer, **args))
        return got

    def inked(layer, spots):
        return [pixel(client, doc, x, y, layer)[3] > 200 for x, y in spots]

    corners = [(30, 20), (170, 20), (30, 80), (170, 80)]
    for mode, expected in (
        ("vertical", [True, True, False, False]),
        ("horizontal", [True, False, True, False]),
        ("both", [True] * 4),
    ):
        paint(mode, mode=mode, points=[[20, 20], [40, 20]])
        seen = inked(mode, corners)
        check("{0} mirrors the stroke".format(mode), seen == expected, str(seen))
    paint("radial", mode="radial", count=4, points=[[120, 50], [145, 50]])
    seen = inked("radial", [(132, 50), (100, 82), (68, 50), (100, 18), (130, 80)])
    check(
        "radial rotates copies around the centre",
        seen == [True, True, True, True, False],
        str(seen),
    )
    got = paint("axis", points=[[100, 20], [100, 60]])
    check("a stroke on the axis is painted once", got["strokes"] == 1, str(got))
    check(
        "bad mode or count is refused",
        refused(
            client, "paint_symmetry", document=doc, points=[[1, 1]], mode="diagonal"
        )
        and refused(
            client,
            "paint_symmetry",
            document=doc,
            points=[[1, 1]],
            mode="radial",
            count=1,
        ),
    )


def tiling(client, tmp):
    section("tile_preview and offset_wrap")
    doc = "paint-test-tile"
    new_doc(client, doc, 40, 30)
    add_layer(client, doc, "dot", (0, 0, 6, 6))
    result = client.call("tile_preview", {"document": doc, "layer": "dot"})
    block = test_mcp._image_of(result)
    path = os.path.join(tmp, "tile.png")
    with open(path, "wb") as handle:
        handle.write(base64.b64decode(block["data"]))
    seen = image_pixels(client, path, [(2, 2), (42, 2), (82, 62), (20, 15)])
    check(
        "tile_preview repeats the layer 3x3",
        seen[0] == [120, 90] and seen[1:4] == [RED] * 3 and seen[4][3] == 0,
        str(seen),
    )

    whole = _find(doc) + (
        "d.waitForDone()\nresult = bytes(d.nodeByName('dot')"
        ".pixelData(0, 0, 40, 30)).hex()"
    )
    before = run(client, whole)

    def offset(dx, dy):
        client.ok("offset_wrap", {"document": doc, "layer": "dot", "dx": dx, "dy": dy})

    offset(10, 5)
    check(
        "offset_wrap moves the content",
        pixel(client, doc, 12, 7, "dot") == RED
        and pixel(client, doc, 2, 2, "dot")[3] == 0,
    )
    offset(-13, -8)
    check(
        "content leaving one edge returns on the other",
        all(
            pixel(client, doc, x, y, "dot") == RED
            for x, y in ((38, 28), (1, 1), (38, 1), (1, 28))
        ),
    )
    offset(3, 3)
    check("offsetting back restores the exact pixels", run(client, whole) == before)
    client.ok("set_layer", {"document": doc, "layer": "dot", "locked": True})
    check(
        "locked layer is refused",
        refused(client, "offset_wrap", document=doc, layer="dot"),
    )


def comparing(client, tmp):
    section("compare_images")
    base = (100, 100, 100, 255)
    a = write_png(os.path.join(tmp, "a.png"), 40, 30, base)
    same = write_png(os.path.join(tmp, "same.png"), 40, 30, base)
    b = write_png(
        os.path.join(tmp, "b.png"), 40, 30, base, (5, 6, 10, 10, (200, 100, 100, 255))
    )
    faint = write_png(os.path.join(tmp, "faint.png"), 40, 30, (105, 100, 100, 255))
    alpha = write_png(os.path.join(tmp, "alpha.png"), 40, 30, (100, 100, 100, 200))
    wide = write_png(os.path.join(tmp, "wide.png"), 50, 30, base)

    def compare(other, **args):
        got, _ = client.ok("compare_images", dict(args, path_a=a, path_b=other))
        return got

    got = compare(same)
    check(
        "identical images report no change",
        got["identical"] and got["changed_percent"] == 0 and got["changed_box"] is None,
        str(got)[:200],
    )
    out = os.path.join(tmp, "diff.png")
    got = compare(b, output=out)
    check(
        "changed pixels are counted and boxed",
        got["changed_pixels"] == 100
        and got["changed_percent"] == 8.3333
        and got["changed_box"] == {"x": 5, "y": 6, "width": 10, "height": 10},
        str(got)[:300],
    )
    seen = image_pixels(client, out, [(8, 8), (30, 20)])
    check(
        "the difference image marks changes in red",
        seen[1] == RED and seen[2] != RED,
        str(seen),
    )
    check(
        "tolerance ignores small differences",
        compare(faint)["changed_percent"] == 100
        and compare(faint, tolerance=5)["identical"]
        and not compare(faint, tolerance=4)["identical"],
    )
    check("alpha-only changes are detected", compare(alpha)["changed_percent"] == 100)
    got = compare(wide)
    check(
        "extra area of a larger image counts as changed",
        got["changed_pixels"] == 300 and got["changed_box"]["x"] == 40,
        str(got)[:300],
    )
    check(
        "missing files and overwriting are refused",
        refused(client, "compare_images", path_a=a, path_b=a + ".nope")
        and refused(client, "compare_images", path_a=a, path_b=b, output=a)
        and refused(client, "compare_images", path_a=a, path_b=b, output=out),
    )


SECTIONS = {
    "gradient": gradient,
    "sheets": sheets,
    "symmetry": symmetry,
    "tiling": tiling,
    "compare": comparing,
    "edges": hard_edges,
}


def main():
    tmp = tempfile.mkdtemp(prefix="paint-test-")
    client = Client()
    try:
        client.request(
            "initialize",
            {
                "protocolVersion": test_mcp.PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "test_paint", "version": "1.0"},
            },
            timeout=30,
        )
        client.notify("notifications/initialized")
        for name in [a for a in sys.argv[1:] if not a.startswith("-")] or SECTIONS:
            try:
                SECTIONS[name](client, tmp)
            except Exception as exc:
                check(
                    name + " completed",
                    False,
                    "{0}: {1}".format(type(exc).__name__, exc),
                )
    finally:
        for doc in OPENED:
            client.call("close_document", {"document": doc, "discard_changes": True})
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n{0} passed, {1} failed".format(len(test_mcp.PASS), len(test_mcp.FAIL)))
    return 1 if test_mcp.FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
