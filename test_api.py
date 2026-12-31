#!/usr/bin/env python3
"""Live test of `api`: any Krita scripting method, driven over MCP.

    python test_api.py       # add -v to print each tool result

Krita must be running with the MCP Bridge plugin enabled. Only documents
named api-test and api-test-b are created, and they are closed at the end.
"""

import base64
import os
import shutil
import sys
import tempfile
import time

import test_mcp
from test_mcp import Client, check, section

NAME = "api-test"
OTHER = "api-test-b"


def main():
    client = Client()
    folder = tempfile.mkdtemp(prefix="krita-mcp-api-")

    def api(target=None, method=None, *params, **extra):
        args = dict(extra)
        if target:
            args["target"] = target
        if method:
            args["method"] = method
        if params:
            args["params"] = list(params)
        return client.ok("api", args)[0]

    def value(target, method, *params, **extra):
        return api(target, method, *params, **extra)["result"]

    def handle(target, method, *params):
        return value(target, method, *params)["handle"]

    def refused(needle, target, method, *params, **extra):
        args = dict(extra, target=target, method=method, params=list(params))
        result = client.call("api", args)
        text = str(result)
        check(
            "{0}.{1} refused: {2}".format(target, method, needle),
            result.get("isError") is True and needle in text,
            text[:300],
        )

    def rgba(x, y):
        got = client.ok(
            "get_pixel", {"document": NAME, "layer": "ink", "x": x, "y": y}
        )[0]
        return got["rgba"]

    try:
        section("discovery")
        overview = api()
        check(
            "first level lists classes, not methods",
            "GroupLayer < Node" in overview["classes"]
            and "paintPath" not in str(overview),
            str(overview)[:300],
        )
        got = api("krita")
        check(
            "a target alone lists method names only",
            "createDocument" in got["methods"]
            and not any("(" in name for name in got["methods"]),
            str(got)[:200],
        )
        got = api("GroupLayer")
        check(
            "inherited methods are left to their own class",
            got["inherits"] == ["Node"] and "setOpacity" not in got["methods"],
            str(got)[:200],
        )
        got = api("GroupLayer", help="opacity")["matches"]
        check(
            "help under a target includes inherited signatures",
            any(s.startswith("setOpacity(") for s in got["Node"]),
            str(got),
        )
        got = api(help="gradient")["matches"]
        check(
            "help without a target searches every class", "View" in got, str(got)[:300]
        )
        got = api("document", "flatten", help="flatten")["matches"]
        check("help never calls", "Document" in got, str(got))

        section("document and layers")
        made = api("krita", "createDocument", 200, 100, NAME, "RGBA", "U8", "", 96.0)
        check("a new document gets a view", made.get("view_added") is True, str(made))
        ink = handle("document", "createNode", "ink", "paintlayer")
        root = handle("document", "rootNode")
        check("handle as an argument", value(root, "addChildNode", ink, None) is True)
        check("handle as a target", value(ink, "name") == "ink")
        api("node:ink", "setOpacity", 128)
        check("node by name", value("node:ink", "opacity") == 128)
        api("node:ink", "setOpacity", 255)

        section("pixels and paint")
        red = bytes([0, 0, 255, 255]) * 100  # BGRA
        api(
            "node:ink",
            "setPixelData",
            {"base64": base64.b64encode(red).decode("ascii")},
            0,
            0,
            10,
            10,
        )
        api("document", "refreshProjection")
        check("setPixelData wrote red", rgba(5, 5) == [255, 0, 0, 255], str(rgba(5, 5)))
        check(
            "pixelData comes back as base64",
            value("node:ink", "pixelData", 0, 0, 10, 10)["bytes"] == 400,
        )
        api("view", "setForeGroundColor", "#00ff00")
        api("node:ink", "paintRectangle", [50, 10, 40, 40], "None", "ForegroundColor")
        api("document", "waitForDone")
        check(
            "paintRectangle filled with the foreground colour",
            rgba(70, 30) == [0, 255, 0, 255],
            str(rgba(70, 30)),
        )
        api(
            "node:ink",
            "paintPath",
            [[100, 10], [150, 10], [150, 60], "Z"],
            "None",
            "ForegroundColor",
        )
        api("document", "waitForDone")
        check(
            "paintPath takes a point list", rgba(140, 20)[3] == 255, str(rgba(140, 20))
        )
        api("view", "setCurrentBrushPreset", "b) Basic-5 Size")
        check(
            "a resource is found by name",
            value(handle("view", "currentBrushPreset"), "name") == "b) Basic-5 Size",
        )

        section("selection and filter")
        selection = handle("Selection", "new")
        api(selection, "select", 0, 0, 5, 5, 255)
        api("document", "setSelection", selection)
        check("selection set", value("selection", "width") == 5)
        api("document", "setSelection", None)
        invert = handle("krita", "filter", "invert")
        api(invert, "apply", "ink", 0, 0, 10, 10)
        check(
            "filter applied to a named layer",
            rgba(5, 5) == [0, 255, 255, 255],
            str(rgba(5, 5)),
        )

        section("vector shapes, guides, curves")
        vector = handle("document", "createVectorLayer", "shapes")
        api(root, "addChildNode", vector, None)
        shapes = value(
            vector,
            "addShapesFromSvg",
            '<svg xmlns="http://www.w3.org/2000/svg" width="200pt" '
            'height="100pt"><rect width="10" height="10"/></svg>',
        )
        shape = shapes[0]["handle"]
        api(shape, "setPosition", [30, 20])
        check(
            "shape moved",
            value(shape, "position") == [30.0, 20.0],
            str(value(shape, "position")),
        )
        api("document", "setHorizontalGuides", [10, 20.5])
        guides = handle("document", "guidesConfig")
        check(
            "guides config is inspectable", len(value(guides, "horizontalGuides")) == 2
        )
        curve = handle("KisCubicCurve", "new")
        api(curve, "setPoints", [[0, 0], [0.5, 0.8], [1, 1]])
        check("tone curve serialises", "0.5,0.8" in value(curve, "toString"))

        section("other documents and file dialogs")
        api("krita", "createDocument", 50, 50, OTHER, "RGBA", "U8", "", 96.0)
        api(
            ink,
            "setPixelData",
            {"base64": base64.b64encode(red).decode()},
            20,
            20,
            10,
            10,
        )
        got = client.ok("get_pixel", {"document": NAME, "x": 25, "y": 25})[0]["rgba"]
        check(
            "a layer handle refreshes its own document, not the active one",
            got == [255, 0, 0, 255],
            str(got),
        )
        check(
            "a new document asks for export options",
            value("document:" + NAME, "batchmode") is False,
        )
        png = os.path.join(folder, "api.png")
        check(
            "exportImage opens no dialog",
            value("document:" + NAME, "exportImage", png, {}) is True,
        )
        check("batch mode is restored", value("document:" + NAME, "batchmode") is False)
        ink_png = os.path.join(folder, "ink.png")
        api(ink, "save", ink_png, 96.0, 96.0, {})  # returns nothing
        check("Node.save opens no dialog", os.path.exists(ink_png))
        check("a layer export keeps handles", value(ink, "name") == "ink")
        info = handle("InfoObject", "new")
        api(info, "setProperty", "alpha", False)
        check(
            "InfoObject.property is exposed", value(info, "property", "alpha") is False
        )
        check(
            "GroupShape.children is exposed", "children" in api("GroupShape")["methods"]
        )

        other = handle("document:" + OTHER, "rootNode")
        active = value(handle("view", "document"), "name")
        check("the second document is active", active == OTHER, str(active))
        if active == OTHER:  # file_close closes whatever is active
            api("document:" + OTHER, "setModified", False)
            client.ok("trigger_action", {"name": "file_close"})
            for _ in range(50):  # the action runs after the reply
                documents = client.ok("status")[0]["documents"]
                if OTHER not in [doc["name"] for doc in documents]:
                    break
                time.sleep(0.1)
            refused("is gone", other, "name")

        section("safety")
        refused("blocked", "document", "close")
        refused("Similar: opacity, setOpacity", "node:ink", "opaci")
        refused("Expected int", "node:ink", "setOpacity", "full")
        refused("takes 1", "node:ink", "setOpacity")
        refused("Not a colour", "view", "setForeGroundColor", "nocolour")
        path = os.path.join(folder, "api.kra")
        document = "document:" + NAME
        check(
            "saveAs writes",
            value(document, "saveAs", path) is True and os.path.getsize(path) > 0,
        )
        refused("exists", document, "saveAs", path)
        check(
            "overwrite=true replaces",
            value(document, "saveAs", path, overwrite=True) is True,
        )
        refused("exists", document, "setFileName", png)

        ink = handle("document", "rootNode")
        client.ok("close_document", {"document": NAME, "discard_changes": True})
        refused("is gone", ink, "name")
    finally:
        for doc in client.ok("status")[0]["documents"]:
            name = doc["file_name"] or ""
            if doc["name"] in (NAME, OTHER) or name.endswith("api.kra"):
                client.ok(
                    "close_document", {"document": doc["name"], "discard_changes": True}
                )
        client.close()
        shutil.rmtree(folder, ignore_errors=True)

    print("\n{0} passed, {1} failed".format(len(test_mcp.PASS), len(test_mcp.FAIL)))
    return 1 if test_mcp.FAIL else 0


if __name__ == "__main__":
    test_mcp.VERBOSE = "-v" in sys.argv
    sys.exit(main())
