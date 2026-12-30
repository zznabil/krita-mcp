#!/usr/bin/env python3
"""Live test of the planning and marketing tools. Only documents named biz-test*."""

import os
import shutil
import struct
import tempfile
import zlib

import test_mcp
from test_mcp import Client, check, section

OUT = os.path.join(tempfile.gettempdir(), "biz-test-out")


def png(path, width, height, pixel):
    """Write an RGBA PNG; `pixel(x, y)` returns four bytes."""

    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(
        b"\0" + b"".join(bytes(pixel(x, y)) for x in range(width))
        for y in range(height)
    )
    with open(path, "wb") as handle:
        handle.write(
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b"")
        )


def shot(client, doc, name):
    client.ok(
        "export_document",
        {"document": doc, "overwrite": True, "path": os.path.join(OUT, name + ".png")},
    )


def refused(client, label, tool, args, needle):
    result = client.call(tool, args)
    message = str(result.get("content"))
    check(label, result.get("isError") is True and needle in message, message[:400])


def apart(a, b):
    return (
        a[0] + a[2] <= b[0] + 0.5
        or b[0] + b[2] <= a[0] + 0.5
        or a[1] + a[3] <= b[1] + 0.5
        or b[1] + b[3] <= a[1] + 0.5
    )


def clean_layout(entry):
    """Every element inside the canvas and clear of the others."""
    boxes = list(entry["boxes"].values())
    inside = all(
        x >= 0 and y >= 0 and x + w <= entry["width"] and y + h <= entry["height"]
        for x, y, w, h in boxes
    )
    return inside and all(
        apart(a, b) for i, a in enumerate(boxes) for b in boxes[i + 1 :]
    )


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)
    photo, logo = os.path.join(OUT, "photo.png"), os.path.join(OUT, "logo.png")
    # A busy picture: light and dark squares over a gradient.
    png(
        photo,
        400,
        400,
        lambda x, y: (255, 255, 255, 255)
        if (x // 40 + y // 40) % 3 == 0
        else (x * 255 // 400, y * 255 // 400, 90, 255),
    )
    png(
        logo,
        240,
        80,
        lambda x, y: (252, 163, 17, 255)
        if (x - 40) ** 2 + (y - 40) ** 2 < 1500 or (90 < x < 230 and 28 < y < 52)
        else (0, 0, 0, 0),
    )
    client = Client()
    opened = []
    try:

        def doc(name, width, height):
            client.ok(
                "create_document",
                {
                    "name": name,
                    "width": width,
                    "height": height,
                    "resolution_dpi": 150,
                },
            )
            opened.append(name)
            return name

        section("calendar_page")
        month = doc("biz-test-calendar", 1600, 1200)
        events = [
            {"date": "2027-03-01", "text": "Sprint 12 planning"},
            {"date": "2027-03-03", "end": "2027-03-10", "text": "Spring campaign live"},
            {
                "date": "2027-03-05",
                "text": "Quarterly stakeholder review with finance",
                "colour": "#f0e442",
            },
            {"date": "2027-02-26", "end": "2027-03-02", "text": "Print deadline"},
            {"date": "2027-04-09", "text": "Next month"},
        ] + [{"date": "2027-03-18", "text": "Task %d" % n} for n in range(1, 13)]
        got, _ = client.ok(
            "calendar_page",
            {"document": month, "year": 2027, "month": 3, "events": events},
        )
        check("March 2027 has five weeks from Monday", got["weeks"] == 5, got)
        check(
            "full day reports what did not fit",
            got["not_fit"] and got["not_fit"][0]["hidden_on"] == ["2027-03-18"],
            got["not_fit"],
        )
        check(
            "event of another month is reported",
            [e["text"] for e in got["outside_month"]] == ["Next month"],
            got["outside_month"],
        )
        shot(client, month, "calendar")
        small = doc("biz-test-calendar-small", 700, 560)
        got, _ = client.ok(
            "calendar_page",
            {
                "document": small,
                "year": 2026,
                "month": 8,
                "first_day": "sunday",
                "events": events[:3]
                + [{"date": "2026-08-12", "text": "Supercalifragilistic " * 8}],
            },
        )
        check(
            "six-week month, long text truncated",
            got["weeks"] == 6 and len(got["truncated"]) == 1,
            got,
        )
        shot(client, small, "calendar-small")
        base = {"document": month, "year": 2027, "month": 3}
        for label, args, needle in (
            ("month 13 is refused", {"month": 13}, "month 1 to 12"),
            (
                "bad date is refused",
                {"events": [{"date": "2027-02-30", "text": "x"}]},
                "YYYY-MM-DD",
            ),
            (
                "end before date is refused",
                {
                    "events": [
                        {"date": "2027-03-02", "end": "2027-03-01", "text": "x"}
                    ]
                },
                "before",
            ),
            ("tiny rect is refused", {"rect": [0, 0, 120, 90]}, "does not fit"),
        ):
            refused(client, label, "calendar_page", dict(base, **args), needle)

        section("kanban_board")
        board = doc("biz-test-kanban", 1600, 900)
        cards = [
            {"title": "Write launch plan", "owner": "Aisha", "due": "12 Mar"},
            {
                "title": "Agree the media budget with finance and the regional "
                "sales leads before the freeze",
                "owner": "Ben",
                "colour": "#d55e00",
            },
            {"title": "Book photographer"},
        ]
        got, _ = client.ok(
            "kanban_board",
            {
                "document": board,
                "title": "Spring campaign",
                "columns": [
                    {"name": "Backlog", "cards": cards},
                    {"name": "Doing", "limit": 2, "cards": cards},
                    {"name": "Review", "limit": 3, "cards": cards[:1]},
                    {
                        "name": "Done",
                        "cards": [{"title": "Item %d" % n} for n in range(1, 31)],
                    },
                ],
            },
        )
        check(
            "over-limit column is reported",
            got["over_limit"] == [{"column": "Doing", "cards": 3, "limit": 2}],
            got["over_limit"],
        )
        check(
            "overflowing cards are reported",
            got["not_fit"]
            and all(c["column"] == "Done" for c in got["not_fit"])
            and got["cards_drawn"] + len(got["not_fit"]) == 37,
            got,
        )
        shot(client, board, "kanban")
        for label, args, needle in (
            ("no columns is refused", {"columns": []}, "non-empty"),
            (
                "card without title is refused",
                {"columns": [{"name": "A", "cards": [{}]}]},
                "title",
            ),
            (
                "zero limit is refused",
                {"columns": [{"name": "A", "limit": 0}]},
                "limit",
            ),
            (
                "too many columns for the width are refused",
                {"columns": [{"name": "A"}] * 12, "font_size": 40},
                "do not fit",
            ),
        ):
            refused(
                client, label, "kanban_board", dict({"document": board}, **args), needle
            )

        section("ad_set")
        ads = os.path.join(OUT, "ads")
        campaign = {
            "folder": ads,
            "name": "spring",
            "headline": "Spring sale: 40% off every office chair",
            "subtext": "Free delivery this week only.",
            "cta": "Shop now",
            "logo": logo,
        }
        got, _ = client.ok("ad_set", campaign)
        files = {e["size"]: e for e in got["files"]}
        check(
            "seven presets written",
            len(files) == 7 and all(os.path.isfile(e["path"]) for e in files.values()),
            got,
        )
        check(
            "no overlap or overflow",
            all(clean_layout(e) for e in files.values()),
            [e["boxes"] for e in files.values() if not clean_layout(e)],
        )
        check(
            "story text avoids top 250 and bottom 340",
            all(
                y >= 250 and y + h <= 1920 - 340
                for _x, y, _w, h in files["story"]["boxes"].values()
            ),
            files["story"]["boxes"],
        )
        check(
            "brand defaults pass contrast",
            got["low_contrast"] == [] and files["square"]["contrast"]["headline"] > 7,
            got["low_contrast"],
        )
        got, _ = client.ok(
            "ad_set",
            {
                "folder": os.path.join(OUT, "photo-ads"),
                "background": photo,
                "logo": logo,
                "subtext": "Free delivery this week only.",
                "variants": [
                    {"headline": "Sit better all day", "cta": "Shop chairs"},
                    {"headline": "40% off office chairs", "cta": "Get the deal"},
                ],
            },
        )
        check(
            "A/B variants give one file each",
            len(got["files"]) == 14
            and {e["variant"] for e in got["files"]} == {"A", "B"},
            len(got["files"]),
        )
        check(
            "photo ads stay clean and readable",
            all(clean_layout(e) for e in got["files"]) and got["low_contrast"] == [],
            got["low_contrast"],
        )
        got, _ = client.ok(
            "ad_set",
            {
                "folder": os.path.join(OUT, "faint"),
                "headline": "Faint",
                "background": "#ffffff",
                "colours": {"text": "#cccccc"},
                "sizes": ["square", {"width": 640, "height": 360, "name": "video"}],
            },
        )
        check(
            "poor contrast is reported",
            {e["element"] for e in got["low_contrast"]} == {"headline"}
            and got["files"][1]["width"] == 640,
            got,
        )
        before = os.path.getmtime(files["square"]["path"])
        refused(client, "existing files are not replaced", "ad_set", campaign, "exists")
        check(
            "the existing file is untouched",
            os.path.getmtime(files["square"]["path"]) == before,
        )
        got, _ = client.ok("ad_set", dict(campaign, overwrite=True, sizes=["square"]))
        check("overwrite=true replaces", len(got["files"]) == 1, got)
        bad = os.path.join(OUT, "bad")
        for label, args, needle in (
            (
                "text that cannot fit is refused",
                {"headline": "Extraordinarily long headline words " * 6},
                "does not fit",
            ),
            ("missing headline is refused", {"headline": None}, "headline"),
            ("unknown size is refused", {"sizes": ["banner"]}, "Unknown size"),
            ("bad colour is refused", {"colours": {"accent": "nope"}}, "accent"),
            ("missing logo is refused", {"logo": logo + ".no"}, "no file"),
        ):
            args = dict(campaign, folder=bad) | args
            args = {k: v for k, v in args.items() if v is not None}
            refused(client, label, "ad_set", args, needle)
        check("refusals write nothing", not os.path.exists(bad))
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
