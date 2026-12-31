#!/usr/bin/env python3
"""Record the README GIFs: real MCP tool calls, one canvas export per step.

    python docs/make_demos.py [paint|patch|vector|filters ...]

Needs Krita running with the plugin, and ffmpeg on PATH.
"""

import math
import os
import random
import subprocess
import sys
import tempfile
import time

DOCS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(DOCS))
from example_poster import Client, bird, ridge  # noqa: E402

W, H = 960, 540
SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="960" height="540" '
       'viewBox="0 0 960 540">{0}</svg>')


class Recorder:
    def __init__(self, client, name, background="#ffffff"):
        self.client = client
        self.name = name
        self.doc = "demo %s %d" % (name, int(time.time()) % 100000)
        self.folder = tempfile.mkdtemp(prefix="krita-demo-")
        self.frames = []
        self.call("create_document", width=W, height=H, name=self.doc,
                  resolution_dpi=72, background=background)

    def call(self, action, **args):
        if action not in ("create_document",):
            args.setdefault("document", self.doc)
        return self.client.call(action, args)[0]

    def frame(self, seconds=0.35):
        path = os.path.join(self.folder, "f%03d.png" % len(self.frames))
        self.call("export_document", path=path)
        self.frames.append((path, seconds))

    def gif(self):
        listing = os.path.join(self.folder, "frames.txt")
        with open(listing, "w", encoding="utf-8") as handle:
            for path, seconds in self.frames:
                handle.write("file '%s'\nduration %s\n" % (path.replace("\\", "/"), seconds))
            handle.write("file '%s'\n" % self.frames[-1][0].replace("\\", "/"))
        out = os.path.join(DOCS, "demo-%s.gif" % self.name)
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
             "-i", listing, "-vf",
             "split[a][b];[a]palettegen=stats_mode=full[p];[b][p]paletteuse=dither=bayer:bayer_scale=3",
             "-fps_mode", "vfr", "-loop", "0", out], check=True)
        print("%s: %d frames, %d KB" % (out, len(self.frames), os.path.getsize(out) // 1024))


def paint(client):
    r = Recorder(client, "paint", "#141033")
    for name in ("Sky", "Land", "Water", "Brush", "Title"):
        r.call("create_layer", name=name)

    def draw(layer, *commands, pause=0.35):
        r.call("draw", layer=layer, commands=list(commands))
        r.frame(pause)

    draw("Sky", {"type": "linear_gradient", "x": 0, "y": 0, "w": W, "h": 360,
                 "direction": "vertical",
                 "stops": [[0, "#141033"], [0.45, "#5b2f7d"], [0.75, "#d0603a"], [1, "#f6c177"]]},
         pause=0.6)
    for radius, color in ((130, "#ffc98222"), (100, "#ffc98244"), (64, "#ffe6a8")):
        draw("Sky", {"type": "circle", "cx": 690, "cy": 250, "radius": radius, "fill": color})
    draw("Land", ridge([[0, 360], [120, 230], [240, 300], [390, 180], [530, 290],
                        [700, 215], [820, 285], [960, 240], [960, 360]], "#5b4483"))
    draw("Land", ridge([[0, 360], [180, 270], [320, 320], [470, 250], [640, 320],
                        [800, 260], [960, 300], [960, 360]], "#2b2048"))
    draw("Water", {"type": "linear_gradient", "x": 0, "y": 360, "w": W, "h": 180,
                   "direction": "vertical",
                   "stops": [[0, "#c9593a"], [0.4, "#5a2f66"], [1, "#120f28"]]})
    rng = random.Random(7)
    ripples = []
    for i in range(48):
        depth = i / 48.0
        half = (90 * (1 - depth * 0.55)) * rng.uniform(0.3, 1.3)
        ripples.append({"type": "fill_rect", "x": 690 - half + rng.uniform(-30, 30),
                        "y": 364 + i * 3.6, "w": half * 2, "h": 3,
                        "color": "#ffd489%02x" % int(210 * (1 - depth) + 20)})
    for start in range(0, 48, 8):
        draw("Water", *ripples[start:start + 8], pause=0.15)
    for i in range(14):
        x = 20 + i * 26 + rng.uniform(-8, 8)
        height = rng.uniform(50, 130)
        r.call("paint_stroke", layer="Brush", color="#0b0916", size=9,
               points=[[x, 545, 1.0], [x + rng.uniform(-8, 8), 545 - height * 0.6, 0.6],
                       [x + rng.uniform(-22, 22), 545 - height, 0.1]])
        r.frame(0.12)
    for x, y, size in ((300, 120, 16), (356, 94, 12), (412, 132, 10), (250, 160, 8)):
        draw("Brush", bird(x, y, size, "#1d1636", 2.4), pause=0.2)
    draw("Title", {"type": "text", "x": 40, "y": 34, "text": "painted by an agent",
                   "size": 40, "italic": True, "color": "#f7e7ce"}, pause=2.5)
    r.gif()


def node(ident, x, y, label, fill):
    return ('<g id="%s"><rect x="%d" y="%d" width="190" height="84" rx="16" fill="%s"/>'
            '<text x="%d" y="%d" font-family="Segoe UI" font-size="26" fill="#ffffff" '
            'text-anchor="middle">%s</text></g>' % (ident, x, y, fill, x + 95, y + 52, label))


def wire(ident, x1, y1, x2, y2, color="#486581"):
    return ('<path id="%s" d="M %d %d L %d %d" fill="none" stroke="%s" stroke-width="7" '
            'stroke-linecap="round"/>' % (ident, x1, y1, x2, y2, color))


def caption(ident, text, color="#102a43"):
    return ('<text id="%s" x="480" y="500" font-family="Segoe UI" font-size="26" fill="%s" '
            'text-anchor="middle">%s</text>' % (ident, color, text))


def patch(client):
    r = Recorder(client, "patch", "#f7f9fc")

    def add(body, layer="d", pause=0.4, **more):
        r.call("add_svg", layer=layer, svg=SVG.format(body), **more)
        r.frame(pause)

    add(node("web", 60, 90, "web", "#0a6ebd"), pause=0.3)
    add(node("api", 385, 90, "api", "#0a6ebd"), pause=0.3)
    add(node("db", 710, 90, "database", "#0a6ebd"), pause=0.3)
    add(node("cache", 385, 300, "cahce", "#0a6ebd"), pause=0.3)
    add(wire("w1", 250, 132, 385, 132), pause=0.3)
    add(wire("w2", 575, 132, 710, 132), pause=0.3)
    add(wire("w3", 480, 174, 520, 270), pause=0.3)
    add(caption("note", "two faults: a typo, and a wire that misses", "#c92a2a"), pause=1.8)

    def patched(element, box, text):
        add(element, replace=True, pause=0.1)
        r.call("add_svg", layer="mark", svg=SVG.format(
            '<rect x="%d" y="%d" width="%d" height="%d" rx="18" fill="none" '
            'stroke="#e64980" stroke-width="7"/>' % box))
        r.call("add_svg", layer="d", replace=True,
               svg=SVG.format(caption("note", text, "#a61e4d")))
        r.frame(1.4)
        r.call("delete_layer", layer="mark")
        r.frame(0.3)

    patched(node("cache", 385, 300, "cache", "#0a6ebd"), (374, 289, 212, 106),
            "add_svg replace=true: one shape swapped")
    patched(wire("w3", 480, 174, 480, 300), (456, 168, 66, 138),
            "add_svg replace=true: one wire re-routed")
    r.call("add_svg", layer="d", replace=True,
           svg=SVG.format(caption("note", "fixed in place: nothing else was redrawn", "#2b8a3e")))
    r.frame(3.0)
    r.gif()


def vector(client):
    r = Recorder(client, "vector", "#fffaf0")
    colors = ("#e8590c", "#2b8a3e", "#1864ab", "#862e9c", "#c92a2a")
    for i, color in enumerate(colors):
        cx, cy = 130 + i * 175, 150 + (i % 2) * 190
        r.call("add_svg", layer="v", svg=SVG.format(
            '<rect id="s%d" x="%d" y="%d" width="110" height="110" rx="24" fill="%s"/>'
            % (i, cx - 55, cy - 55, color)))
        r.frame(0.25)
    names = ["s%d" % i for i in range(len(colors))]
    r.frame(0.8)
    r.call("align_shapes", layer="v", shapes=names, align="center_y")
    r.frame(0.9)
    r.call("align_shapes", layer="v", shapes=names, distribute="horizontal", gap=30)
    r.frame(0.9)
    for step in range(1, 7):
        for i, name in enumerate(names):
            r.call("transform_shapes", layer="v", shapes=[name],
                   dy=round(70 * math.sin(step / 6 * math.pi * 2 + i) -
                            70 * math.sin((step - 1) / 6 * math.pi * 2 + i), 2))
        r.frame(0.18)
    r.call("style_shapes", layer="v", shapes=names, fill="#102a43")
    r.frame(0.6)
    r.call("add_text", layer="t", text="editable vectors", x=180, y=420, width=600,
           size=54, color="#102a43", align="center", name="title")
    r.frame(0.8)
    r.call("edit_text", layer="t", find="editable", replace="still editable")
    r.frame(2.5)
    r.gif()


def filters(client):
    r = Recorder(client, "filters", "#102a43")
    r.call("create_layer", name="art")
    r.call("draw", layer="art", commands=[
        {"type": "radial_gradient", "x": 280, "y": 70, "w": 400, "h": 400,
         "stops": [[0, "#ffe066"], [0.55, "#f76707"], [1, "#f7670700"]]},
        {"type": "circle", "cx": 390, "cy": 230, "radius": 70, "fill": "#1c7ed6"},
        {"type": "circle", "cx": 560, "cy": 320, "radius": 90, "fill": "#37b24d"},
        {"type": "text", "x": 480, "y": 440, "text": "layers + filters", "size": 64,
         "bold": True, "color": "#ffffff", "anchor": "center"}])
    r.frame(1.2)

    def show(filter_name):
        r.call("duplicate_layer", layer="art", name="fx")
        r.call("set_layer", layer="art", visible=False)
        r.call("apply_filter", layer="fx", filter=filter_name)
        r.call("add_text", layer="label", text=filter_name, x=30, y=30, width=400,
               size=34, color="#ffffff", name="label")
        r.frame(1.1)
        r.call("delete_layer", layer="label")
        r.call("delete_layer", layer="fx")
        r.call("set_layer", layer="art", visible=True)

    for name in ("invert", "desaturate", "pixelize", "oilpaint", "emboss", "gaussian blur"):
        show(name)
    r.call("set_layer_style", layer="art",
           drop_shadow={"color": "#000000", "opacity": 80, "angle": 120, "distance": 18, "size": 22},
           outline={"color": "#ffd43b", "size": 3})
    r.frame(2.5)
    r.gif()


def main():
    demos = {"paint": paint, "patch": patch, "vector": vector, "filters": filters}
    client = Client()
    try:
        client.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "make_demos", "version": "1.0"}})
        client.notify("notifications/initialized")
        for name in sys.argv[1:] or demos:
            demos[name](client)
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
