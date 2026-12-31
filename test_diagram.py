"""Live tests for shape edits, checkpoints, frames and dialogs. Needs Krita
running with the plugin."""

import atexit
import json
import os
import shutil
import sys
import tempfile
import time

import mcp_server as m
from test_mcp import public

WORK = tempfile.mkdtemp(prefix="krita-diagram-test-")
FAILED = []


def call(tool_name, **args):
    out = m.call_tool(*public(tool_name, args))[0]["text"]
    try:
        return json.loads(out)
    except ValueError:
        return out


def check(label, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + label + ("" if ok else "  " + str(detail)))
    if not ok:
        FAILED.append(label)


def shapes():
    found = call("list_shapes", document=DOC, layer="net")["shapes"]
    return {s["name"]: s for s in found}


def pixel(x, y):
    code = (
        "d=[d for d in Krita.instance().documents() if d.name()=={0!r}][0]\n"
        "d.refreshProjection(); d.waitForDone()\n"
        "result=bytes(d.pixelData({1},{2},1,1)).hex()"
    ).format(DOC, x, y)
    return call("run_python", code=code)["result"]  # BGRA


def refused(tool_name, **args):
    try:
        m.call_tool(*public(tool_name, args))
    except m.BridgeError:
        return True
    return False


def clean_up():
    """Close what an interrupted run left behind: its dialog and documents."""
    if call("inspect_dialog")["open"]:
        call("answer_dialog", button="reject")
        time.sleep(1.0)
    while True:
        left = [d for d in call("status")["documents"] if d["name"].startswith("diag-")]
        if not left:
            return
        call("close_document", document=left[-1]["index"], discard_changes=True)


clean_up()
atexit.register(clean_up)
DOC = "diag-test"
call("create_document", width=800, height=600, name=DOC, resolution_dpi=96)

# move, scale, align
call(
    "add_svg",
    document=DOC,
    layer="net",
    svg=(
        '<svg xmlns="http://www.w3.org/2000/svg" width="800pt" height="600pt" '
        'viewBox="0 0 800 600"><rect id="r1" x="50" y="100" width="100" height="100" '
        'fill="#ff0000"/><rect id="sw1" x="500" y="350" width="100" height="60" '
        'fill="#ff0000"/></svg>'
    ),
)
start = shapes()["r1"]["bounds"]
call("transform_shapes", document=DOC, layer="net", shapes=["r1"], x=50, y=300)
moved = shapes()["r1"]["bounds"]
check(
    "shape moved to x,y",
    abs(moved["x"] - 50) < 2 and abs(moved["y"] - 300) < 2,
    moved,
)
call("transform_shapes", document=DOC, layer="net", shapes=["r1"], scale=0.5)
check(
    "scale halves the shape",
    abs(shapes()["r1"]["bounds"]["width"] - start["width"] / 2) < 2,
    shapes()["r1"],
)
call("align_shapes", document=DOC, layer="net", shapes=["r1", "sw1"], align="top")
now = shapes()
check(
    "align top levels the shapes",
    abs(now["r1"]["bounds"]["y"] - now["sw1"]["bounds"]["y"]) < 1,
    now,
)
got = call(
    "align_shapes",
    document=DOC,
    layer="net",
    shapes=["r1", "sw1"],
    distribute="horizontal",
    gap=20,
)
now = shapes()
check(
    "distribute with a gap stacks from the first",
    got["gap"] == 20
    and abs(
        now["sw1"]["bounds"]["x"]
        - now["r1"]["bounds"]["x"]
        - now["r1"]["bounds"]["width"]
        - 20
    )
    < 1,
    now,
)
check(
    "conflicting align and distribute refused",
    refused("align_shapes", document=DOC, layer="net", shapes=["r1", "sw1"],
            align="left", distribute="horizontal"),
)

# restyle
call(
    "add_svg",
    document=DOC,
    layer="net",
    svg=(
        '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600">'
        '<rect id="boxA" x="600" y="420" width="120" height="80" fill="#00ff00"/>'
        '<text id="t1" x="100" y="80" font-size="20">Heading</text></svg>'
    ),
)
call("style_shapes", document=DOC, layer="net", shapes=["boxA"], fill="#0000ff")
check("fill changed", pixel(660, 460) == "ff0000ff", pixel(660, 460))
small = shapes()["t1"]["bounds"]
call(
    "style_shapes",
    document=DOC,
    layer="net",
    shapes=["t1"],
    font_size=40,
    fill="#ff0000",
)
big = shapes()["t1"]["bounds"]
check(
    "font size grows text in place",
    abs(big["height"] - small["height"] * 2) < 3 and abs(big["x"] - small["x"]) < 3,
    (small, big),
)
# checkpoint / restore
point = call("checkpoint", document=DOC, label="before delete")["id"]
count = len(shapes())
call("remove_shapes", document=DOC, layer="net", shapes=["boxA", "r1"])
restored = call("restore_checkpoint", id=point, document=DOC)
check("restore brings shapes back", len(shapes()) == count, (count, len(shapes())))
check("restored pixels", pixel(660, 460) == "ff0000ff", pixel(660, 460))
call("restore_checkpoint", id=restored["undo_with"], document=DOC)
check("restore is itself undoable", len(shapes()) == count - 2, len(shapes()))

# animation
frames = []
for i, colour in enumerate(("#ff0000", "#00ff00", "#0000ff")):
    path = os.path.join(WORK, "c%d.png" % i).replace("\\", "/")
    call(
        "run_python",
        code=(
            "from PyQt5.QtGui import QImage, QColor\n"
            "i=QImage(800,600,QImage.Format_ARGB32); i.fill(QColor({0!r})); i.save({1!r})"
        ).format(colour, path),
    )
    frames.append(path)
anim = call("import_animation", document=DOC, files=frames, step=2, fps=12, name="anim")
check("keyframes created", anim["keyframes"] == [0, 2, 4] and anim["fps"] == 12, anim)
out = os.path.join(WORK, "out")
call("export_frames", document=DOC, folder=out, first_frame=0, last_frame=4)
colours = call(
    "run_python",
    code=(
        "from PyQt5.QtGui import QImage\n"
        "result=[QImage(r'%s' + '/frame%%04d.png' %% t).pixelColor(400,300).name() for t in (0,2,4)]"
    )
    % out,
)["result"]
check(
    "frames export each keyframe",
    "#ff0000" in str(colours) and "#0000ff" in str(colours),
    colours,
)

# review fixes
call("create_layer", document=DOC, name="rev", type="vectorlayer")
call("add_svg", document=DOC, layer="rev", svg='<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600"><rect id="turn" x="10" y="10" width="200" height="50" fill="#ff0000"/><g id="mix"><rect x="10" y="200" width="40" height="40" fill="#ff0000"/><path d="M60 200 l20 40 20 -40" fill="none" stroke="#000000"/><rect x="20" y="210" width="10" height="10" fill="#ffffff"/></g></svg>')


def box(name):
    return next(s for s in call("list_shapes", document=DOC, layer="rev")["shapes"]
                if s["name"] == name)["bounds"]


call("transform_shapes", document=DOC, layer="rev", shapes=["turn"], x=300, y=300, rotate=90)
placed = box("turn")
check("rotated shape starts at x, y",
      abs(placed["x"] - 300) < 3 and abs(placed["y"] - 300) < 3, placed)
call("style_shapes", document=DOC, layer="rev", shapes=["mix"], fill="#00ff00")
kept = call(
    "run_python",
    code="d=Krita.instance().activeDocument()\n"
    "n=d.nodeByName('rev'); result=[s.toSvg() for s in n.shapes() if s.name()=='mix'][0]",
)["result"].lower()
check("recolour keeps white and unfilled parts",
      "#00ff00" in kept and "#ffffff" in kept and 'fill="none"' in kept, kept)
other = "diag-rev-other"
mark = call("checkpoint", document=DOC)["id"]
call("create_document", name=other, width=50, height=50)
check("restore refuses another document",
      refused("restore_checkpoint", id=mark, document=other))
call("close_document", document=other, discard_changes=True)


# menus and dialogs
found = call("list_actions", query="imagesize")
check(
    "actions searchable", any(a["id"] == "imagesize" for a in found["actions"]), found
)
call("trigger_action", name="imagesize", close_after=20)
for _ in range(40):  # the action waits until Krita is idle
    time.sleep(0.5)
    dialog = call("inspect_dialog")
    if dialog["open"]:
        break
check("dialog visible while open", dialog["open"] and dialog["controls"], dialog)
if dialog["open"]:
    numbers = [c for c in dialog["controls"] if c["type"] == "number"]
    check("dialog has number fields", numbers, dialog["controls"])
    field = numbers[0]["index"]
    after = call("answer_dialog", set=[{"index": field, "value": 1234}])
    check("dialog field can be set",
          after["controls"][field]["value"].startswith("1234"), after["controls"][field])
    check("other work is refused while a dialog is open",
          refused("list_shapes", document=DOC, layer="net"))
    call("answer_dialog", button="reject")
    time.sleep(1.0)
    check("dialog closed", not call("inspect_dialog")["open"])

# edges: unnamed shapes, rotation, bad input, saved file untouched
call("create_document", width=400, height=300, name="diag-edge", resolution_dpi=72)
DOC = "diag-edge"
call("add_svg", document=DOC, layer="net", svg=(
    '<svg xmlns="http://www.w3.org/2000/svg" width="400pt" height="300pt" viewBox="0 0 400 300">'
    '<rect x="20" y="20" width="60" height="40" fill="#f00"/>'
    '<rect x="250" y="200" width="60" height="40" fill="#f00"/></svg>'))
call("transform_shapes", document=DOC, layer="net", shapes=[0], rotate=90)
turned = call("list_shapes", document=DOC, layer="net")["shapes"][0]["bounds"]
check("rotate 90 swaps width and height",
      abs(turned["width"] - 40) < 1 and abs(turned["height"] - 60) < 1, turned)


check("quit action refused", refused("trigger_action", name="file_quit"))
saved = os.path.join(WORK, "edge.kra")
call("save_document", document=DOC, path=saved)
stamp = os.path.getmtime(saved), os.path.getsize(saved)
point = call("checkpoint", document=DOC)["id"]
back = call("restore_checkpoint", id=point, document=DOC)["document"]
check("restore keeps the original file path, disk untouched",
      os.path.normcase(os.path.normpath(back.get("file_name") or back.get("path") or ""))
      == os.path.normcase(saved) and (os.path.getmtime(saved), os.path.getsize(saved)) == stamp,
      back)
call("close_document", document=DOC, discard_changes=True)

# add_svg replace: patch shapes by id without rebuilding the layer
SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="400pt" height="300pt" '
       'viewBox="0 0 400 300">{0}</svg>')


def patch(body, **more):
    return call("add_svg", document=DOC, layer="p", svg=SVG.format(body), **more)


def layer_shapes():
    return call("list_shapes", document=DOC, layer="p")["shapes"]


def layout():
    return [(s["name"], s["bounds"]) for s in layer_shapes()]


def box(ident, x, fill="#ff0000"):
    return '<rect id="%s" x="%d" y="20" width="60" height="40" fill="%s"/>' % (ident, x, fill)


call("create_document", width=400, height=300, name="diag-patch", resolution_dpi=72,
     background="#ffffff")
DOC = "diag-patch"
patch(box("a", 20) + box("b", 120) + box("c", 220))
call("transform_shapes", document=DOC, layer="p", shapes=["c"], dy=100)  # a hand edit
before = dict(layout())
done = patch(box("b", 120, "#0000ff"), replace=True)
after = dict(layout())
check("replace reports what it replaced",
      done.get("replaced") == ["b"] and done.get("added") == 0, done)
check("replace keeps the stacking order", [n for n, _ in layout()] == ["a", "b", "c"], layout())
check("replace leaves other shapes and hand edits alone",
      after["a"] == before["a"] and after["c"] == before["c"], (before, after))
check("replace repaints with the new colour", pixel(150, 40) == "ff0000ff", pixel(150, 40))
moved = patch(box("b", 320) + box("d", 20), replace=True)
check("a moved shape leaves no ghost", pixel(150, 40) == "ffffffff", pixel(150, 40))
check("an unknown id is added on top",
      moved.get("added") == 1 and [n for n, _ in layout()] == ["a", "b", "c", "d"], layout())
kept = layout()
for label, body in (
        ("a shape without an id", '<rect x="1" y="1" width="5" height="5"/>'),
        ("a repeated id", box("a", 1) + box("a", 9)),
        ("an empty group", box("a", 1) + '<g id="empty"/>'),
        ("an id that draws nothing",
         box("a", 1) + '<rect id="flat" x="1" y="1" width="0" height="0"/>')):
    check("replace refuses " + label,
          refused("add_svg", document=DOC, layer="p", svg=SVG.format(body), replace=True)
          and layout() == kept, layout())
check("replace needs a layer",
      refused("add_svg", document=DOC, svg=SVG.format(box("a", 1)), replace=True))
patch(box("a", 20))  # a plain add may still repeat a name
check("replace refuses an ambiguous name",
      refused("add_svg", document=DOC, layer="p", svg=SVG.format(box("a", 1)), replace=True)
      and len(layer_shapes()) == 5, layout())
def layer_names():
    code = ("d=[d for d in Krita.instance().documents() if d.name()=={0!r}][0]\n"
            "result=[n.name() for n in d.rootNode().childNodes()]").format(DOC)
    return call("run_python", code=code)["result"]


layers_before = layer_names()
for body, more in (('<rect id="z" x="1" y="1" width="0" height="0"/>', {"replace": True}),
                   ("<desc>nothing to draw</desc>", {})):
    check("a refused add leaves no new layer %s" % sorted(more),
          refused("add_svg", document=DOC, layer="ghost", svg=SVG.format(body), **more)
          and layer_names() == layers_before, layer_names())

call("add_svg", document=DOC, layer="fonts", svg=SVG.format(
    '<text id="named" x="10" y="100" font-family="Courier New">A</text>'
    '<text id="plain" x="60" y="100">B</text>'
    '<g id="inherit" font-family="Courier New"><text x="90" y="100">C</text></g>'))
code = ("d=[d for d in Krita.instance().documents() if d.name()=={0!r}][0]\n"
        "n=[n for n in d.rootNode().childNodes() if n.name()=='fonts'][0]\n"
        "result={{s.name(): s.toSvg() for s in n.shapes()}}").format(DOC)
fonts = call("run_python", code=code)["result"]
check("a text without a font gets Arial beside one that has a font",
      "Arial" in fonts["plain"] and "Arial" not in fonts["named"], fonts)
check("an inherited font is not overridden", "Arial" not in fonts["inherit"], fonts["inherit"])

patch('<defs><rect id="tpl" width="30" height="30" fill="#00ff00"/></defs>'
      '<use id="used" href="#tpl" x="150" y="200"/>')
patch('<defs><rect id="tpl" width="30" height="30" fill="#0000ff"/></defs>'
      '<use id="used" href="#tpl" x="150" y="200"/>', replace=True)
check("a <use> element can be patched by its id",
      [s["name"] for s in layer_shapes()].count("used") == 1 and pixel(165, 215) == "ff0000ff",
      (layout(), pixel(165, 215)))

call("set_layer", document=DOC, layer="p", locked=True)
kept = layout()
check("add_svg refuses a locked layer",
      refused("add_svg", document=DOC, layer="p", svg=SVG.format(box("e", 1)))
      and refused("add_svg", document=DOC, layer="p", svg=SVG.format(box("b", 1)), replace=True)
      and layout() == kept, layout())
check("remove_shapes refuses a locked layer",
      refused("remove_shapes", document=DOC, layer="p", shapes=["b"]) and layout() == kept, layout())
call("set_layer", document=DOC, layer="p", locked=False)
call("add_svg", document=DOC, layer="fonts", svg=SVG.format(
    '<text id="data" x="120" y="100" data-font="x">D</text>'))
fonts = call("run_python", code=code)["result"]
check("a data-font attribute is not taken for a font", "Arial" in fonts["data"], fonts["data"])
call("close_document", document=DOC, discard_changes=True)

call("close_document", document="diag-test", discard_changes=True)
shutil.rmtree(WORK, ignore_errors=True)
print("\n%s" % ("ALL PASSED" if not FAILED else "%d FAILED" % len(FAILED)))
sys.exit(1 if FAILED else 0)
