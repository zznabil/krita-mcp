#!/usr/bin/env python3
"""Live test of the trade tools. Only documents named trade-test* are used."""

import csv
import os
import tempfile

import test_mcp
from test_mcp import Client, check, section

OUT = os.path.join(tempfile.gettempdir(), "trade-test-out")
DOC = "trade-test"
# A4 landscape at 254 dpi: 10 pixels to the paper millimetre, 500 mm at 1:50.
MM = 10


def refused(client, label, tool, args, needle):
    result = client.call(tool, args)
    message = str(result.get("content"))
    check(label, result.get("isError") is True and needle in message,
          message[:400])


def bottom_insert(client):
    section("moving a layer to the bottom")
    for name in ("lower", "upper"):
        client.ok("create_layer", {"document": DOC, "name": name})
    count = len(client.ok("inspect_document", {"document": DOC})[0]["layers"])
    client.ok("move_layer", {"document": DOC, "layer": "upper",
                             "index": count - 1})
    names = [n["name"] for n in
             client.ok("inspect_document", {"document": DOC})[0]["layers"]]
    check("bottom index lands at the bottom", names[-1] == "upper", names)


def main():
    os.makedirs(OUT, exist_ok=True)
    table = os.path.join(OUT, "boq.csv")
    client = Client()
    try:
        client.ok("create_document", {"name": DOC, "width": 297 * MM,
                                      "height": 210 * MM,
                                      "resolution_dpi": 254})
        bottom_insert(client)

        section("place_symbols")
        got, _ = client.ok("place_symbols", {
            "document": DOC, "scale": 50, "legend_at": [2100, 100],
            "symbols": [
                {"type": "socket", "x": 300, "y": 300, "label": "S1"},
                {"type": "socket", "x": 600, "y": 300},
                {"type": "switch", "x": 900, "y": 300},
                {"type": "light", "x": 1200, "y": 300},
                {"type": "fan", "x": 1500, "y": 300},
                {"type": "db", "x": 1800, "y": 300},
                {"type": "wc", "x": 300, "y": 800},
                {"type": "basin", "x": 600, "y": 800},
                {"type": "shower", "x": 1000, "y": 800},
                {"type": "floor_trap", "x": 1350, "y": 800},
                {"type": "valve", "x": 1600, "y": 800},
                {"type": "sofa", "x": 500, "y": 1300},
                {"type": "bed_queen", "x": 1200, "y": 1400, "rotation": 90},
                {"type": "table_rect", "x": 1800, "y": 1300}]})
        check("symbols are counted", got["counts"]["socket"] == 2
              and len(got["counts"]) == 13 and got.get("legend_layer"), got)
        boxes = client.ok("list_shapes", {"document": DOC,
                                          "layer": got["layer"]})[0]["shapes"]
        sofa = [s for s in boxes if s["name"].startswith("sym:sofa:")]
        # 2100 mm at 1:50 is 42 paper mm.
        check("furniture is drawn to scale",
              sofa and abs(sofa[0]["bounds"]["width"] - 42 * MM) < 15, sofa)
        refused(client, "unknown symbol is refused", "place_symbols",
                {"document": DOC, "symbols": [{"type": "x", "x": 1, "y": 1}]},
                "Unknown symbol")
        refused(client, "furniture without scale is refused", "place_symbols",
                {"document": DOC,
                 "symbols": [{"type": "sofa", "x": 9, "y": 9}]}, "scale")

        section("draw_run")
        got, _ = client.ok("draw_run", {
            "document": DOC, "service": "cold_water", "scale": 50,
            "size": "22mm", "points": [[200, 1700], [1200, 1700],
                                       [1200, 1900]]})
        # 1200 px = 120 paper mm = 6 m at 1:50.
        check("run length is real", got["length_m"] == 6.0, got)
        client.ok("draw_run", {"document": DOC, "service": "power",
                               "points": [[300, 500], [1800, 500]]})
        refused(client, "one point is refused", "draw_run",
                {"document": DOC, "service": "gas", "points": [[1, 1]]},
                "at least 2")

        section("takeoff")
        args = {
            "document": DOC,
            "calibrate": {"points": [[0, 0], [1000, 0]], "length_mm": 5000},
            "measures": [
                {"name": "Floor tiles", "kind": "area",
                 "points": [[0, 0], [800, 0], [800, 600], [0, 600]]},
                {"name": "=Skirting", "kind": "length",
                 "points": [[0, 0], [800, 0]]}],
            "rates": {"Socket outlet": 25, "Floor tiles": 80},
            "table_rect": [2100, 1420, 800, 660], "csv": table}
        got, _ = client.ok("takeoff", args)
        items = {i["item"]: i for i in got["items"]}
        check("calibration gives 1:50", got["scale"] == 50, got["scale"])
        check("drawn symbols and runs are included",
              items["Socket outlet"]["quantity"] == 2
              and items["Cold water pipe 22mm"]["quantity"] == 6.0
              and items["Power wiring"]["quantity"] == 7.5, got["items"])
        check("area and amounts are right",
              items["Floor tiles"]["quantity"] == 12.0
              and got["total"] == 1010.0, got)
        with open(table, encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
        check("CSV written, formulas neutralised",
              rows[0][:3] == ["Item", "Quantity", "Unit"]
              and any(r[0] == "'=Skirting" for r in rows), rows)
        refused(client, "existing CSV is not replaced", "takeoff", args,
                "already exists")
        refused(client, "unknown rate name is refused", "takeoff",
                {"document": DOC, "scale": 50, "rates": {"Nope": 1}},
                "No item called")
        client.ok("export_document", {
            "document": DOC, "overwrite": True,
            "path": os.path.join(OUT, "plan.png")})
    finally:
        client.call("close_document", {"document": DOC,
                                       "discard_changes": True})
        client.close()
        if os.path.exists(table):
            os.remove(table)
    print("\n{0} passed, {1} failed; images in {2}".format(
        len(test_mcp.PASS), len(test_mcp.FAIL), OUT))
    return 1 if test_mcp.FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
