#!/usr/bin/env python3
"""Live test of the plan tools. Only documents named plan-test* are touched."""

import os
import sys
import tempfile

from test_art import pixel
import test_mcp
from test_mcp import Client, check, section

DOC = "plan-test"
CLOSE = ("for d in list(krita.documents()):\n    if d.name() == 'plan-test':\n"
         "        d.setModified(False)\n        d.close()\n")


def main():
    client = Client()
    section("plan tools")
    client.ok("run_python", {"code": CLOSE})
    client.ok("create_document", {"name": DOC, "width": 3508, "height": 2480, "resolution_dpi": 300})
    try:
        walls = [[[0, 0], [8000, 0], [8000, 5000], [0, 5000], [0, 0]], [[5000, 0], [5000, 5000]]]
        got, _ = client.ok("floor_plan", {
            "document": DOC, "scale": 50, "walls": walls,
            "openings": [{"type": "door", "segment": 2, "at": 4000, "width": 900, "flip": False},
                         {"type": "window", "segment": 0, "at": 1500, "width": 1800},
                         {"type": "door", "wall": 1, "at": 3000, "width": 800}],
            "rooms": [{"name": "Living", "points": [[0, 0], [5000, 0], [5000, 5000], [0, 5000]]},
                      {"name": "Bedroom", "points": [[5000, 0], [8000, 0], [8000, 5000], [5000, 5000]]}]})
        ox, oy = got["origin_px"]
        k = got["px_per_real_mm"]
        check("scale in px", abs(k - 300 / 25.4 / 50) < 1e-9, k)
        check("rooms area", [r["area_m2"] for r in got["rooms"]] == [25.0, 15.0], got["rooms"])
        y = int(oy + 2000 * k)
        row = [pixel(client, DOC, int(ox + mm * k), y)[0] < 128 for mm in (-80, 80, -130, 130)]
        check("wall 200 mm wide", row == [True, True, False, False], row)
        right = pixel(client, DOC, int(ox + 8000 * k), y)
        check("wall at 8000 mm", right[0] < 80, right)
        dim, _ = client.ok("add_dimension", {"document": DOC, "scale": 50, "offset": 10,
                                             "from": [ox, oy], "to": [ox + 8000 * k, oy]})
        check("dimension value", dim["label"] == "8000", dim)
        client.ok("add_dimension", {"document": DOC, "scale": 50, "offset": 10,
                                    "from": [ox, oy + 5000 * k], "to": [ox, oy]})
        for name, args in (("too big", {"scale": 10, "walls": walls}), ("empty", {"scale": 50, "walls": []}),
                           ("bad opening", {"scale": 50, "walls": walls,
                                            "openings": [{"type": "door", "at": 7900}]})):
            r = client.call("floor_plan", dict(args, document=DOC))
            text = test_mcp._text_of(r)
            check("refuses " + name, bool(r.get("isError")), text)
        tb, _ = client.ok("title_block", {"document": DOC, "title": "Ground floor plan", "project": "Sample house",
                                          "drawn_by": "Agent", "date": "2026-12-30", "scale": "1:50", "sheet": "A-01"})
        check("title block 90 mm wide", tb["block_px"][2] == 1063, tb)
        check("border at 7 mm", pixel(client, DOC, int(7 * 300 / 25.4), 1200)[0] < 128)
        sb, _ = client.ok("scale_bar", {"document": DOC, "scale": 50, "x": 200, "y": 2250, "north": 0})
        check("5 m bar is 100 mm", abs(sb["bar_px"] - 1181.1) < 0.2, sb)
        check("bar drawn", pixel(client, DOC, 300, 2262)[0] < 128)
        out = os.path.join(tempfile.gettempdir(), "plan-test.png")
        client.ok("export_document", {"document": DOC, "path": out, "overwrite": True})
        print(out)
    finally:
        client.ok("run_python", {"code": CLOSE})
        client.close()
    return 1 if test_mcp.FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
