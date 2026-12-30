#!/usr/bin/env python3
"""Live test of the story tools: storyboard sheets, timelines, book covers.

    python test_story.py              # add -v to print each tool result
    python test_story.py cover        # only the named sections
    python test_story.py --keep DIR   # also write one PNG per tool there

Krita must be running with the MCP Bridge plugin enabled. Only documents named
story-test* are created, and they are closed again.
"""

import base64
import json
import os
import shutil
import sys
import tempfile

import test_mcp
from test_mcp import Client, check, section

OPENED = []
KEEP = None


def run(client, code):
    got, _ = client.ok("run_python", {"code": code})
    return got["result"]


def _find(doc):
    return ("import os\nd = [x for x in krita.documents() if {0!r} in "
            "(x.name(), os.path.basename(x.fileName()))][0]\n".format(doc))


def shapes(client, doc, layer):
    got, _ = client.ok("list_shapes", {"document": doc, "layer": layer})
    return got["shapes"]


def texts(found):
    """Text shapes with their pixel bounds."""
    return [s for s in found if s.get("text")]


def overlaps(found, slack=2.0):
    out = []
    for i, a in enumerate(found):
        for b in found[i + 1:]:
            p, q = a["bounds"], b["bounds"]
            x = min(p["x"] + p["width"], q["x"] + q["width"]) - max(p["x"], q["x"])
            y = min(p["y"] + p["height"], q["y"] + q["height"]) - max(p["y"], q["y"])
            if x > slack and y > slack:
                out.append((a["text"][:30], b["text"][:30], round(x), round(y)))
    return out


def outside(found, width, height):
    return [s["text"][:30] for s in found
            if s["bounds"]["x"] < -1 or s["bounds"]["y"] < -1
            or s["bounds"]["x"] + s["bounds"]["width"] > width + 1
            or s["bounds"]["y"] + s["bounds"]["height"] > height + 1]


def pixel(client, doc, x, y):
    return run(client, _find(doc) + (
        "d.refreshProjection()\nd.waitForDone()\n"
        "b = bytes(d.pixelData({0}, {1}, 1, 1))\n"
        "result = [b[2], b[1], b[0], b[3]]").format(x, y))


def make(client, tool, args, keep=None):
    """Call a story tool, remember its documents, return the result."""
    result = client.call(tool, args)
    blocks = result.get("content", [])
    if result.get("isError"):
        check("{0} succeeds".format(tool), False, json.dumps(blocks)[:600])
        raise RuntimeError(tool + " failed")
    data = json.loads(blocks[0]["text"])
    OPENED.extend(data.get("documents") or [data["document"]])
    if keep and KEEP:
        image = [b for b in blocks if b.get("type") == "image"]
        if image:
            with open(os.path.join(KEEP, keep + ".png"), "wb") as handle:
                handle.write(base64.b64decode(image[0]["data"]))
    return data


def refused(client, label, tool, args, wanted):
    result = client.call(tool, args)
    text = json.dumps(result.get("content", []))
    check(label, result.get("isError") is True and wanted in text, text[:300])


def picture(client, tmp):
    path = os.path.join(tmp, "red.png").replace("\\", "/")
    run(client, "from PyQt5.QtGui import QImage, QColor\n"
                "i = QImage(200, 100, QImage.Format_ARGB32)\n"
                "i.fill(QColor(255, 0, 0))\n"
                "result = i.save({0!r})".format(path))
    return path


def storyboard(client, tmp):
    section("storyboard")
    red = picture(client, tmp)
    long_note = "She runs across the rooftop while the drone follows. " * 30
    frames = [
        {"image": red, "type": "WIDE", "action": "Rooftop at dawn. Mira steps out.",
         "dialogue": "MIRA: They said it would rain.", "duration": 4},
        {"type": "CU", "action": long_note, "dialogue": long_note, "duration": 2.5},
        {"type": "Extremely long shot type name " * 3, "duration": 0},
        {"shot": "3A", "type": "OTS",
         "action": "Supercalifragilisticexpialidocious" * 4},
        {"dialogue": "\u96e8\u304c\u964d\u308b" * 20, "duration": 61},
        {}, {"action": "Seventh frame goes to page two.", "duration": 3},
    ]
    got = make(client, "storyboard_sheet", {
        "name": "story-test-board", "title": "Rooftop chase - Scene 12",
        "frames": frames}, keep="storyboard")
    check("seven frames make two pages",
          got["documents"] == ["story-test-board-p1", "story-test-board-p2"], got)
    check("running total counts zero and missing durations",
          got["total_seconds"] == 70.5 and got["running_time"] == "1:10.5", got)
    check("cut notes are reported", "2" in got["truncated_shots"], got)
    size = got["page_size"]
    found = texts(shapes(client, "story-test-board-p1", "Storyboard"))
    check("storyboard text does not overlap", not overlaps(found), overlaps(found)[:5])
    check("storyboard text stays on the page",
          not outside(found, size["width"], size["height"]),
          outside(found, size["width"], size["height"]))
    check("timecode reads running total",
          any("4s | 0:04" in s["text"] for s in found), [s["text"] for s in found])
    box = [s for s in shapes(client, "story-test-board-p1", "Storyboard")
           if s["name"] == "shot-1-frame"]
    check("frame shape is named", len(box) == 1)
    wide = box[0]["bounds"]["width"]
    for page in got["documents"]:
        notes = texts(shapes(client, page, "Storyboard"))
        spill = [s["name"] for s in notes if s["name"].endswith(("-action", "-dialogue"))
                 and s["bounds"]["width"] > wide + 2]
        check("notes stay within the frame width: " + page[-2:], not spill, spill)
    b = box[0]["bounds"]
    check("frame is 16:9", abs(b["width"] / b["height"] - 16 / 9.0) < 0.03, b)
    inside = pixel(client, "story-test-board-p1", int(b["x"] + b["width"] / 2),
                   int(b["y"] + b["height"] / 2))
    check("picture is drawn inside frame 1", inside[:3] == [255, 0, 0], inside)

    refused(client, "open name is refused", "storyboard_sheet",
            {"name": "story-test-board", "frames": frames}, "already open")
    refused(client, "empty frames refused", "storyboard_sheet",
            {"frames": []}, "non-empty")
    refused(client, "negative duration refused", "storyboard_sheet",
            {"name": "story-test-neg", "frames": [{"duration": -1}]}, "between 0")
    refused(client, "missing image refused", "storyboard_sheet",
            {"name": "story-test-noimg",
             "frames": [{"image": tmp + "/nope.png"}]}, "no file")
    refused(client, "crowded grid refused", "storyboard_sheet",
            {"name": "story-test-dense", "frames": [{}], "rows": 6, "columns": 1,
             "orientation": "landscape"}, "no room")


def timelines(client, tmp):
    section("timeline")

    def verify(label, got):
        found = texts(shapes(client, got["document"], "Timeline"))
        check(label + ": text does not overlap", not overlaps(found), overlaps(found)[:5])
        check(label + ": text stays on the canvas",
              not outside(found, got["width"], got["height"]),
              outside(found, got["width"], got["height"])[:5])
        return found

    history = [
        {"date": "1969-07-20", "label": "First crewed Moon landing", "note": "Apollo 11"},
        {"date": "1957-10-04", "label": "Sputnik 1"},
        {"date": "1961-04-12", "label": "Gagarin orbits the Earth"},
        {"date": "1961-05-05", "label": "Shepard suborbital flight"},
        {"date": "1961-05-25", "label": "Kennedy commits the United States to landing "
         "a man on the Moon before the decade is out"},
        {"date": "1981-04-12", "label": "First Space Shuttle flight"},
        {"date": "1998", "label": "ISS assembly begins"},
    ]
    got = make(client, "timeline", {"name": "story-test-line", "events": history,
                                    "title": "Space race"}, keep="timeline")
    check("dated events are sorted", got["order"][0] == "Sputnik 1"
          and got["orientation"] == "horizontal", got)
    verify("dated", got)

    crowd = [{"date": "2020-01-01", "label": "Same day event %d" % i} for i in range(8)]
    got = make(client, "timeline", {"name": "story-test-same", "events": crowd,
                                    "orientation": "horizontal"})
    verify("identical dates", got)

    many = [{"label": "Plot beat %d: %s" % (i, "a twist happens " * (i % 5))}
            for i in range(120)]
    got = make(client, "timeline", {"name": "story-test-many", "events": many})
    check("120 events fall back to vertical", got["orientation"] == "vertical", got)
    verify("many events", got)

    years = [{"date": -500, "label": "Founding"}, {"date": 0, "label": "x" * 500},
             {"date": 1200, "label": "Fall"}]
    got = make(client, "timeline", {"name": "story-test-years", "events": years})
    verify("numbers and a huge word", got)
    check("huge label is reported truncated", len(got["truncated"]) == 1, got)

    got = make(client, "timeline", {"name": "story-test-one",
                                    "events": [{"label": "Only one"}]})
    verify("single event", got)

    tasks = [
        {"group": "Pre-production", "label": "Script lock", "start": "2027-01-04",
         "end": "2027-01-18"},
        {"group": "Pre-production", "label": "Casting and location scouting across "
         "three states", "start": "2027-01-11", "duration": 21},
        {"group": "Pre-production", "label": "Greenlight", "start": "2027-02-01",
         "duration": 0},
        {"group": "Shoot", "label": "Principal photography", "start": "2027-02-08",
         "end": "2027-03-19"},
        {"group": "Post", "label": "Edit, sound and colour", "start": "2027-03-22",
         "end": "2027-06-30"},
        {"group": "Post", "label": "Delivery", "start": "2027-06-30",
         "end": "2027-06-30"},
    ]
    got = make(client, "timeline", {"name": "story-test-gantt", "tasks": tasks,
                                    "title": "Feature schedule"}, keep="gantt")
    check("gantt counts milestones", got["milestones"] == 2 and got["span"] == 177, got)
    verify("gantt", got)
    found = shapes(client, "story-test-gantt", "Timeline")
    bars = {s["name"]: s["bounds"] for s in found if s["name"].endswith("-bar")}
    ratio = bars["task-4-bar"]["width"] / bars["task-1-bar"]["width"]
    check("bar widths are to scale", abs(ratio - 39 / 14.0) < 0.05, ratio)

    got = make(client, "timeline", {"name": "story-test-units", "tasks": [
        {"label": "A", "start": 0, "duration": 0}]})
    verify("single zero-length task", got)

    refused(client, "negative duration refused", "timeline",
            {"name": "story-test-n", "tasks": [{"label": "a", "start": 1,
                                                "duration": -2}]}, "between 0")
    refused(client, "end before start refused", "timeline",
            {"name": "story-test-n", "tasks": [
                {"label": "a", "start": "2027-02-01", "end": "2027-01-01"}]},
            "before start")
    refused(client, "bad date refused", "timeline",
            {"name": "story-test-n", "events": [
                {"label": "a", "date": "2027-02-30"}]}, "YYYY")
    refused(client, "mixed dated and undated refused", "timeline",
            {"name": "story-test-n", "events": [
                {"label": "a", "date": "2027"}, {"label": "b"}]}, "every event")
    refused(client, "empty input refused", "timeline", {"events": []}, "events")


def cover(client, tmp):
    section("cover")
    red = picture(client, tmp)
    got = make(client, "book_cover", {
        "name": "story-test-cover", "title": "The Lighthouse Keeper's Daughter",
        "subtitle": "A novel", "author": "Nadia Rahman", "pages": 320,
        "back_text": "When the light goes out on Teluk Island, Sara must choose "
        "between the mainland she dreams of and the father who cannot leave.\n\n"
        "A story about tides, debts and the things families keep in the dark.",
        "barcode": True, "show_guides": False, "dpi": 200}, keep="cover")
    spine = 160 * 0.1144
    check("spine follows page count", abs(got["spine_mm"] - spine) < 1e-6, got)
    wide = round((2 * 3.175 + 2 * 152.4 + spine) * 200 / 25.4)
    check("wrap size is bleed + back + spine + front",
          got["width"] == wide and got["height"] == round(234.95 * 200 / 25.4), got)
    check("no warnings", not got["warnings"], got["warnings"])
    found = shapes(client, "story-test-cover", "Cover text")
    words = texts(found)
    check("cover text does not overlap", not overlaps(words), overlaps(words))
    by = {s["name"]: s["bounds"] for s in found}
    s, f, b = by["spine-text"], got["front"], got["back"]
    check("spine text is inside the spine and vertical",
          s["x"] >= got["spine"]["x"] - 1
          and s["x"] + s["width"] <= got["spine"]["x"] + got["spine"]["width"] + 1
          and s["height"] > 4 * s["width"], (s, got["spine"]))
    t = by["front-title"]
    check("title is inside the front",
          t["x"] > f["x"] and t["x"] + t["width"] < f["x"] + f["width"], (t, f))
    k = by["back-text"]
    check("back text is inside the back",
          k["x"] > b["x"] and k["x"] + k["width"] < b["x"] + b["width"], (k, b))
    guides = run(client, _find("story-test-cover") + "result = d.verticalGuides()")
    check("fold guides are set",
          any(abs(g - got["spine"]["x"]) < 2 for g in guides), guides)

    got = make(client, "book_cover", {
        "name": "story-test-thin", "title": "W" * 300, "pages": 1,
        "author": "A" * 200, "front_image": red, "dpi": 72,
        "back_text": "WWWW " * 800, "trim": "a5"})
    check("thin spine is left blank and said so", got["spine_text"] is False
          and any("too thin" in w for w in got["warnings"]), got)
    check("long text is reported cut",
          any("back_text" in w for w in got["warnings"])
          and any("title" in w for w in got["warnings"]), got["warnings"])
    front = got["front"]
    dot = pixel(client, "story-test-thin", front["x"] + front["width"] // 2,
                front["y"] + int(front["height"] * 0.8))
    check("front art covers the front", dot[:3] == [255, 0, 0], dot)

    refused(client, "zero pages refused", "book_cover",
            {"name": "story-test-n", "title": "x", "pages": 0}, "between 1")
    refused(client, "no spine source refused", "book_cover",
            {"name": "story-test-n", "title": "x"}, "pages")
    refused(client, "empty title refused", "book_cover",
            {"title": "  ", "pages": 10}, "title")
    refused(client, "huge trim refused", "book_cover",
            {"title": "x", "pages": 10, "trim_width_mm": 1e9}, "between 50")
    refused(client, "open name refused", "book_cover",
            {"name": "story-test-cover", "title": "x", "pages": 100}, "already open")


def main():
    global KEEP
    args = sys.argv[1:]
    if "--keep" in args:
        at = args.index("--keep")
        KEEP = args[at + 1]
        del args[at:at + 2]
        os.makedirs(KEEP, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="story-test-")
    client = Client()
    try:
        client.request("initialize", {
            "protocolVersion": test_mcp.PROTOCOL, "capabilities": {},
            "clientInfo": {"name": "test_story", "version": "1.0"}}, timeout=30)
        client.notify("notifications/initialized")
        only = [a for a in args if not a.startswith("-")]
        sections = {
            "storyboard": lambda: storyboard(client, tmp),
            "timeline": lambda: timelines(client, tmp),
            "cover": lambda: cover(client, tmp),
        }
        for name in only or sections:
            try:
                sections[name]()
            except Exception as exc:
                check("section {0} completed".format(name), False,
                      "{0}: {1}".format(type(exc).__name__, exc))
    finally:
        for doc in OPENED:
            client.call("close_document",
                        {"document": doc, "discard_changes": True})
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n{0} passed, {1} failed".format(len(test_mcp.PASS),
                                            len(test_mcp.FAIL)))
    return 1 if test_mcp.FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
