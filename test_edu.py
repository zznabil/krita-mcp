#!/usr/bin/env python3
"""Live test of the teaching and data tools. Only documents named edu-test*."""

import os
import tempfile

import test_mcp
from test_mcp import Client, check, section

OUT = os.path.join(tempfile.gettempdir(), "edu-test-out")


def new(client, name, width=900, height=700):
    client.ok(
        "create_document",
        {"name": name, "width": width, "height": height, "resolution_dpi": 150},
    )
    return name


def shot(client, doc, name):
    client.ok(
        "export_document",
        {
            "document": doc,
            "overwrite": True,
            "path": os.path.join(OUT, name + ".png"),
        },
    )


def refused(client, label, tool, args, needle):
    result = client.call(tool, args)
    message = str(result.get("content"))
    check(label, result.get("isError") is True and needle in message, message[:400])


def main():
    os.makedirs(OUT, exist_ok=True)
    table = os.path.join(OUT, "sales.csv")
    with open(table, "w", encoding="utf-8", newline="") as handle:
        handle.write(
            'Month,North,South\nJan,"1,200",900\nFeb,1500,950\nMar,1100,1300\n'
        )
    client = Client()
    opened = []
    try:

        def doc(name, *size):
            opened.append(new(client, name, *size))
            return name

        section("plot_chart")
        board = doc("edu-test-dash", 1600, 1100)
        got, _ = client.ok(
            "plot_chart",
            {
                "document": board,
                "csv": table,
                "title": "Sales by month",
                "y_title": "Units",
                "rect": [0, 0, 800, 550],
            },
        )
        check("CSV gives two bar series", got["shapes"] > 10, got)
        got, _ = client.ok(
            "plot_chart",
            {
                "document": board,
                "kind": "scatter",
                "trend": True,
                "points": [[1, 2], [2, 4], [3, 6], [4, 8]],
                "title": "Exact line",
                "x_title": "Hours",
                "rect": [800, 0, 800, 550],
            },
        )
        fit = got["trend"][0]
        check(
            "trend line is fitted",
            abs(fit["slope"] - 2) < 1e-9 and abs(fit["r_squared"] - 1) < 1e-9,
            fit,
        )
        got, _ = client.ok(
            "plot_chart",
            {
                "document": board,
                "kind": "box",
                "rect": [0, 550, 540, 550],
                "title": "Scores",
                "series": [
                    {"name": "A", "values": [1, 2, 3, 4, 100]},
                    {"name": "B", "values": [5, 6, 7, 8, 9]},
                ],
            },
        )
        first = got["statistics"][0]
        check(
            "box plot finds median and outlier",
            first["median"] == 3 and first["outliers"] == [100.0],
            first,
        )
        got, _ = client.ok(
            "plot_chart",
            {
                "document": board,
                "kind": "histogram",
                "bins": 4,
                "values": [1, 1, 2, 3, 3, 3, 4, 5],
                "title": "Histogram",
                "rect": [540, 550, 530, 550],
            },
        )
        check("histogram counts every value", sum(got["counts"]) == 8, got)
        client.ok(
            "plot_chart",
            {
                "document": board,
                "kind": "pie",
                "values": [50, 30, 20],
                "labels": ["Rent", "Pay", "Other"],
                "title": "Costs",
                "rect": [1070, 550, 530, 550],
            },
        )
        shot(client, board, "dashboard")
        line = doc("edu-test-line")
        got, _ = client.ok(
            "plot_chart",
            {
                "document": line,
                "kind": "line",
                "greyscale": True,
                "series": [
                    {"name": "Up", "values": [-5, 0, 5]},
                    {"name": "Down", "values": [5, 0, -5]},
                ],
            },
        )
        check("negative line chart draws", got["shapes"] > 5, got)
        for label, args, needle in (
            ("text value is refused", {"values": ["a"]}, "expected number"),
            (
                "ragged series are refused",
                {"series": [{"values": [1]}, {"values": [1, 2]}]},
                "same number",
            ),
            ("negative pie is refused", {"kind": "pie", "values": [-1, 2]}, "pie"),
            ("missing CSV is refused", {"csv": table + ".no"}, "Cannot read"),
        ):
            refused(client, label, "plot_chart", dict(document=line, **args), needle)

        section("plot_function")
        graph = doc("edu-test-fn", 1000, 800)
        got, _ = client.ok(
            "plot_function",
            {
                "document": graph,
                "expressions": ["x^2 - 4", "1/x", "3*sin(x)"],
                "x_min": -5,
                "x_max": 5,
                "y_min": -6,
                "y_max": 8,
                "title": "Functions",
            },
        )
        check("three functions plot", got["shapes"] > 20, got)
        shot(client, graph, "functions")
        for bad in (
            "__import__('os').system('x')",
            "x.real",
            "open('a')",
            "[1 for _ in x]",
        ):
            refused(
                client,
                "unsafe expression refused: " + bad,
                "plot_function",
                {"document": graph, "expressions": [bad]},
                "use x",
            )
        refused(
            client,
            "huge power does not hang",
            "plot_function",
            {"document": graph, "expressions": ["9^9^9^9"]},
            "No expression",
        )

        section("add_table")
        sheet = doc("edu-test-table")
        got, _ = client.ok(
            "add_table",
            {
                "document": sheet,
                "totals": True,
                "rows": [
                    ["Item", "Qty", "Amount"],
                    ["Cable <2.5mm>", 40, 180.5],
                    ["Socket & box", 12, 96],
                ],
            },
        )
        check("totals row is added", got["rows"] == 4 and got["columns"] == 3, got)
        shot(client, sheet, "table")
        refused(
            client,
            "a table too tall is refused",
            "add_table",
            {"document": sheet, "rows": [["a"]] * 100, "font_size": 40},
            "do not fit",
        )

        section("label_diagram")
        cell = doc("edu-test-labels")
        client.ok("create_layer", {"document": cell, "name": "art"})
        client.ok(
            "draw",
            {
                "document": cell,
                "layer": "art",
                "commands": [
                    {
                        "type": "ellipse",
                        "x": 250, "y": 200, "w": 400, "h": 300,
                        "fill": "#bfe3c0",
                    }
                ],
            },
        )
        got, _ = client.ok(
            "label_diagram",
            {
                "document": cell,
                "blank": True,
                "labels": [
                    {"x": 300, "y": 350, "text": "Membrane"},
                    {"x": 450, "y": 350, "text": "Nucleus"},
                    {"x": 560, "y": 340, "text": "Cytoplasm"},
                    {"x": 460, "y": 345, "text": "Nucleolus"},
                ],
            },
        )
        check(
            "answer key follows the numbers",
            [k["number"] for k in got["key"]] == [1, 2, 3, 4],
            got,
        )
        shot(client, cell, "worksheet")
        refused(
            client,
            "off-canvas point is refused",
            "label_diagram",
            {"document": cell, "labels": [{"x": -5, "y": 1, "text": "a"}]},
            "outside",
        )

        section("math_figure")
        fig = doc("edu-test-math", 900, 900)
        got, _ = client.ok("math_figure", {
            "document": fig, "x_range": [-6, 6], "y_range": [-6, 6], "items": [
                {"type": "polygon", "points": [[0, 0], [4, 0], [4, 3]],
                 "label": "T"},
                {"type": "angle", "at": [4, 0], "from": [0, 0], "to": [4, 3]},
                {"type": "circle", "centre": [-3, 3], "radius": 2,
                 "label": "C"},
                {"type": "vector", "from": [0, 0], "to": [-4, -2],
                 "label": "v"},
                {"type": "area", "expression": "x^2/4", "from": 0, "to": 3,
                 "colour": "#d55e00"},
                {"type": "curve", "x": "3+2*cos(t)", "y": "-3+sin(t)"},
                {"type": "line", "from": [-6, -5], "to": [-5, -4],
                 "dashed": True},
                {"type": "point", "at": [4, 3], "label": "P"}]})
        found = {m["type"]: m for m in got["measures"]}
        check("area, angle and integral are right",
              found["polygon"]["area"] == 6
              and abs(found["angle"]["degrees"] - 90) < 1e-9
              and abs(found["area"]["integral"] - 2.25) < 1e-6, found)
        shot(client, fig, "figure")
        refused(client, "a point outside the range is refused", "math_figure",
                {"document": fig, "items": [{"type": "point", "at": [99, 0]}]},
                "outside")

        section("add_qr_code")
        code = doc("edu-test-qr", 600, 600)
        got, _ = client.ok("add_qr_code", {
            "document": code, "text": "https://github.com/zznabil/krita-mcp",
            "size": 500, "x": 50, "y": 50})
        cell = got["size"] // (got["modules"] + 8)
        def colour(col, row):
            return client.ok("get_pixel", {
                "document": code, "x": 50 + (col + 4) * cell + cell // 2,
                "y": 50 + (row + 4) * cell + cell // 2})[0]["hex"]
        check("finder pattern is in place",
              [colour(0, 0), colour(1, 1), colour(3, 3)]
              == ["#000000ff", "#ffffffff", "#000000ff"], got)
        shot(client, code, "qr")
        refused(client, "text too long for a code is refused", "add_qr_code",
                {"document": code, "text": "a" * 2000}, "Too long")
    finally:
        for name in opened:
            client.call("close_document", {"document": name, "discard_changes": True})
        client.close()
    print(
        "\n{0} passed, {1} failed; images in {2}".format(
            len(test_mcp.PASS), len(test_mcp.FAIL), OUT
        )
    )
    return 1 if test_mcp.FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
