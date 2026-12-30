#!/usr/bin/env python3
"""Live test of the look tools (apply_look, add_glow) through mcp_server.py.

    python test_look.py

Krita must be running with the MCP Bridge plugin enabled. Only documents named
look-test* are created, and they are closed again. Images to look at are left
in <temp>/look-test-out.
"""

import os
import sys
import tempfile

import test_mcp
from test_art import pixel, run
from test_mcp import Client, check, section

OUT = os.path.join(tempfile.gettempdir(), "look-test-out")
LOOKS = ("phonk", "aura", "vhs", "cinematic", "noir", "dreamy", "deepfry")


def refused(client, name, tool, args, needle):
    result = client.call(tool, args)
    message = str(result.get("content"))
    check(name, result.get("isError") is True and needle in message, message[:400])


def layers(client, doc):
    got, _ = client.ok("inspect_document", {"document": doc})
    return [entry["name"] for entry in got["layers"]]


def shot(client, doc, name):
    client.ok(
        "export_document",
        {"document": doc, "overwrite": True, "path": os.path.join(OUT, name + ".png")},
    )


def main():
    os.makedirs(OUT, exist_ok=True)
    client = Client()
    doc = "look-test-{0}".format(os.getpid())
    try:
        client.ok(
            "create_document",
            {"name": doc, "width": 600, "height": 400, "background": "transparent"},
        )
        client.ok(
            "create_layer", {"document": doc, "name": "subject", "type": "paintlayer"}
        )
        client.ok(
            "draw",
            {
                "document": doc,
                "layer": "subject",
                "commands": [
                    {
                        "type": "circle",
                        "cx": 300,
                        "cy": 200,
                        "radius": 90,
                        "fill": "#e0a080",
                    },
                    {
                        "type": "rect",
                        "x": 260,
                        "y": 170,
                        "w": 80,
                        "h": 20,
                        "fill": "#202020",
                    },
                ],
            },
        )

        section("add_glow")
        got, _ = client.ok(
            "add_glow",
            {"document": doc, "layer": "subject", "color": "#00ff00", "size": 40},
        )
        names = layers(client, doc)
        check(
            "glow sits just below the subject",
            names.index(got["layer"]) == names.index("subject") + 1,
            names,
        )
        near = pixel(client, doc, 405, 200)
        far = pixel(client, doc, 560, 200)
        check(
            "glow surrounds the subject",
            near[3] > 40 and near[1] > 150 and near[0] < 100,
            near,
        )
        check("glow fades out", far[3] < 10, far)
        check(
            "subject unchanged",
            pixel(client, doc, 300, 240) == [224, 160, 128, 255],
            pixel(client, doc, 300, 240),
        )
        shot(client, doc, "glow")
        refused(
            client,
            "empty layer is refused",
            "add_glow",
            {
                "document": doc,
                "layer": client.ok(
                    "create_layer",
                    {"document": doc, "name": "blank", "type": "paintlayer"},
                )
                and "blank",
            },
            "nothing",
        )
        refused(
            client,
            "huge size is refused",
            "add_glow",
            {"document": doc, "layer": "subject", "size": 9000},
            "size",
        )

        section("apply_look")
        before = pixel(client, doc, 300, 240, layer="subject")
        for look in LOOKS:
            got, _ = client.ok("apply_look", {"document": doc, "look": look})
            graded = pixel(client, doc, 300, 240, layer=got["layer"])
            empty = pixel(client, doc, 5, 5)
            check(look + ": changes colour", graded[:3] != before[:3], graded)
            check(look + ": keeps transparency", empty[3] == 0, empty)
            shot(client, doc, look)
            if look == "noir":
                soft = pixel(client, doc, 405, 200)
                check(
                    "noir: greys the soft glow too",
                    max(soft[:3]) - min(soft[:3]) <= 4,
                    soft,
                )
        visible, _ = client.ok("inspect_document", {"document": doc})
        shown = [
            e["name"]
            for e in visible["layers"]
            if e["name"].startswith("Look: ") and e["visible"]
        ]
        check("only the last look is visible", shown == ["Look: deepfry"], shown)
        check(
            "artwork layer is untouched",
            pixel(client, doc, 300, 240, layer="subject") == before,
            before,
        )
        got, _ = client.ok(
            "apply_look", {"document": doc, "look": "noir", "strength": 0.5}
        )
        check("repeat gets its own name", got["layer"] == "Look: noir 2", got)
        refused(
            client,
            "unknown look is refused",
            "apply_look",
            {"document": doc, "look": "sepia-ish"},
            "",
        )
        refused(
            client,
            "zero strength is refused",
            "apply_look",
            {"document": doc, "look": "noir", "strength": 0},
            "strength",
        )

        section("apply_look: linear profile")
        graded = []
        for profile in ("sRGB-elle-V2-srgbtrc.icc", "sRGB-elle-V2-g10.icc"):
            linear = doc + "-linear"
            client.ok(
                "create_document",
                {"name": linear, "width": 60, "height": 40, "background": "#bc6040"},
            )
            find = "d = [x for x in Krita.instance().documents() if x.name() == {0!r}][0]\n"
            find = "from krita import Krita\n" + find.format(linear)
            run(
                client,
                find + "d.setColorSpace('RGBA', 'U8', {0!r})\n".format(profile),
            )
            client.ok("apply_look", {"document": linear, "look": "dreamy"})
            graded.append(
                run(
                    client,
                    find + "d.refreshProjection()\nd.waitForDone()\n"
                    "c = d.projection(30, 20, 1, 1).pixelColor(0, 0)\n"
                    "result = [c.red(), c.green(), c.blue()]",
                )
            )
            client.ok("close_document", {"document": linear, "discard_changes": True})
        check(
            "same colours on a linear document",
            max(abs(a - b) for a, b in zip(*graded)) <= 4,
            graded,
        )

        section("make_meme")
        meme = doc + "-meme"
        client.ok(
            "create_document",
            {
                "name": meme,
                "width": 600,
                "height": 400,
                "background": "#3060c0",
                "resolution_dpi": 300,
            },
        )
        got, _ = client.ok(
            "make_meme",
            {
                "document": meme,
                "top": "when the <tests> & reviews pass",
                "bottom": "first try",
                "caption": "Nobody: / me at 3am:",
            },
        )
        bar = got["caption_bar"]
        check(
            "caption bar grows the canvas", bar > 20 and got["height"] == 400 + bar, got
        )
        check(
            "bar is white",
            pixel(client, meme, 4, 4) == [255] * 4,
            pixel(client, meme, 4, 4),
        )
        check(
            "picture sits below the bar",
            pixel(client, meme, 4, bar + 4) == [48, 96, 192, 255],
            pixel(client, meme, 4, bar + 4),
        )
        boxes, _ = client.ok("list_shapes", {"document": meme, "layer": got["layer"]})
        check(
            "text stays on the canvas",
            all(
                s["bounds"]["x"] >= -2
                and s["bounds"]["x"] + s["bounds"]["width"] <= 602
                and s["bounds"]["y"] + s["bounds"]["height"] <= got["height"] + 2
                for s in boxes["shapes"]
            ),
            str(boxes["shapes"]),
        )
        shot(client, meme, "meme")
        refused(
            client,
            "empty meme is refused",
            "make_meme",
            {"document": meme},
            "at least one",
        )
        client.ok("close_document", {"document": meme, "discard_changes": True})
    finally:
        client.call("close_document", {"document": doc, "discard_changes": True})
        client.close()
    print(
        "\n{0} passed, {1} failed; images in {2}".format(
            len(test_mcp.PASS), len(test_mcp.FAIL), OUT
        )
    )
    return 1 if test_mcp.FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
