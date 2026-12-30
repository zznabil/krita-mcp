#!/usr/bin/env python3
"""Live test of the motion tools (render_clip, export_slides) through
mcp_server.py.

    python test_motion.py

Krita must be running with the MCP Bridge plugin enabled, and ffmpeg and
ffprobe must be on PATH. Only documents named motion-test* are created, and
they are closed again. Output is left in <temp>/motion-test-out.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import test_mcp
from test_mcp import Client, check, section

OUT = os.path.join(tempfile.gettempdir(), "motion-test-out")


def ffmpeg(*args):
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *args],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    ).stdout


def probe(path):
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,width,height,nb_frames",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            path,
        ],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    ).stdout
    got = json.loads(out)
    video = next(s for s in got["streams"] if s["codec_type"] == "video")
    audio = any(s["codec_type"] == "audio" for s in got["streams"])
    return video, audio, float(got["format"]["duration"])


def mid_pixel(path, at):
    """RGB of the centre of the frame at `at` seconds."""
    return list(
        ffmpeg(
            "-ss",
            str(at),
            "-i",
            path,
            "-frames:v",
            "1",
            "-vf",
            "crop=2:2:iw/2:ih/2,scale=1:1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        )
    )


def refused(client, name, tool, args, needle):
    result = client.call(tool, args)
    message = str(result.get("content"))
    check(name, result.get("isError") is True and needle in message, message[:400])


def pdf_pages(path):
    with open(path, "rb") as handle:
        data = handle.read()
    return [
        tuple(float(v) for v in box.split()[2:])
        for box in re.findall(rb"/MediaBox\s*\[([^\]]+)\]", data)
    ]


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)
    red, blue, movie, music = (
        os.path.join(OUT, n) for n in ("red.png", "blue.png", "in.mp4", "music.wav")
    )
    ffmpeg("-f", "lavfi", "-i", "color=red:s=640x360", "-frames:v", "1", red)
    ffmpeg("-f", "lavfi", "-i", "color=blue:s=360x640", "-frames:v", "1", blue)
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=green:s=640x360:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=d=2",
        "-shortest",
        "-pix_fmt",
        "yuv420p",
        movie,
    )
    ffmpeg("-f", "lavfi", "-i", "sine=f=220:d=1", music)
    client = Client()
    doc = "motion-test-{0}".format(os.getpid())
    try:
        section("render_clip")
        clip = os.path.join(OUT, "edit.mp4")
        got, _ = client.ok(
            "render_clip",
            {
                "path": clip,
                "size": "reel",
                "bpm": 120,
                "scenes": [
                    {
                        "file": red,
                        "beats": 2,
                        "motion": "punch",
                        "caption": "100% aura: it's 'over' \\ 9000",
                    },
                    {
                        "file": blue,
                        "seconds": 1,
                        "motion": "zoom_in",
                        "transition": "flash",
                    },
                    {"file": movie, "start": 0.5, "seconds": 1, "fit": "blur"},
                ],
            },
            timeout=300,
        )
        video, audio, seconds = probe(clip)
        check(
            "reel is 1080x1920",
            (video["width"], video["height"]) == (1080, 1920),
            video,
        )
        check("length follows beats and seconds", abs(seconds - 3.0) < 0.15, seconds)
        check("has a sound track", audio, got)
        first, second, third = (mid_pixel(clip, t) for t in (0.5, 1.7, 2.5))
        check(
            "scenes are in order",
            first[0] > 180 and second[2] > 180 and third[1] > 80 and third[0] < 80,
            (first, second, third),
        )
        check(
            "flash starts white", min(mid_pixel(clip, 1.0)) > 180, mid_pixel(clip, 1.0)
        )
        ffmpeg(
            "-ss", "0.3", "-i", clip, "-frames:v", "1", os.path.join(OUT, "caption.png")
        )
        ffmpeg(
            "-ss", "2.5", "-i", clip, "-frames:v", "1", os.path.join(OUT, "blur.png")
        )

        client.ok(
            "create_document",
            {"name": doc, "width": 640, "height": 360, "background": "#ffff00"},
        )
        moving = os.path.join(OUT, "doc.gif")
        client.ok(
            "render_clip",
            {
                "path": moving,
                "width": 321,
                "height": 181,
                "audio": music,
                "scenes": [{"document": doc, "seconds": 1, "motion": "pan_left"}],
            },
            timeout=300,
        )
        video, _, _ = probe(moving)
        check(
            "open document renders to gif with even size",
            (video["width"], video["height"]) == (320, 180),
            video,
        )
        scored = os.path.join(OUT, "music.webm")
        client.ok(
            "render_clip",
            {
                "path": scored,
                "size": "square",
                "audio": music,
                "scenes": [{"file": red, "seconds": 2, "motion": "shake"}],
            },
            timeout=300,
        )
        _, audio, seconds = probe(scored)
        check(
            "short music is padded to the clip",
            audio and abs(seconds - 2.0) < 0.15,
            seconds,
        )

        one = [{"file": red, "seconds": 1}]
        refused(
            client,
            "existing output is kept",
            "render_clip",
            {"path": clip, "scenes": one},
            "overwrite",
        )
        bad = os.path.join(OUT, "bad.mp4")
        for name, scenes, needle in (
            ("beats without bpm", [{"file": red, "beats": 4}], "bpm"),
            ("both file and document", [{"file": red, "document": doc}], "exactly one"),
            ("missing file", [{"file": red + ".nope"}], "No file"),
            ("start past the end", [{"file": movie, "start": 9}], "past the end"),
            ("music start past the end", one, "past the end"),
            ("zero length", [{"file": red, "seconds": 0}], "last"),
            ("not a video", [{"file": __file__}], "ffmpeg"),
        ):
            extra = {"audio": music, "audio_start": 9} if "music" in name else {}
            refused(
                client,
                name,
                "render_clip",
                dict(extra, path=bad, scenes=scenes),
                needle,
            )
        refused(
            client,
            "negative music start",
            "render_clip",
            {"path": bad, "scenes": one, "audio": music, "audio_start": -1},
            "negative",
        )
        check("failures leave no output", not os.path.exists(bad))
        refused(
            client,
            "output equal to input",
            "render_clip",
            {"path": movie, "overwrite": True, "scenes": [{"file": movie}]},
            "input",
        )

        section("render_clip: odd inputs")
        cuts = os.path.join(OUT, "cuts.mp4")
        small = {"width": 320, "height": 200}
        client.ok(
            "render_clip",
            dict(
                small,
                path=cuts,
                scenes=[{"file": movie, "start": 0.00001, "seconds": 0.2}] * 20,
            ),
            timeout=300,
        )
        pcm = ffmpeg("-i", cuts, "-vn", "-ac", "1", "-ar", "48000", "-f", "s16le", "-")
        check(
            "sound does not drift across cuts",
            abs(len(pcm) / 96000.0 - 4.0) < 0.1,
            len(pcm) / 96000.0,
        )
        wide, numbered, first_frame = (
            os.path.join(OUT, n) for n in ("wide.mp4", "shot%d.png", "shot1.png")
        )
        # 160x200 stored with 2:1 pixels, so it is shown as 320x200.
        ffmpeg("-f", "lavfi", "-i", "color=red:s=160x200:d=1", "-vf", "setsar=2", wide)
        shutil.copy(blue, first_frame)
        shutil.copy(red, numbered)
        square = os.path.join(OUT, "square.mp4")
        client.ok(
            "render_clip",
            dict(
                small,
                path=square,
                fit="contain",
                scenes=[{"file": wide}, {"file": numbered, "seconds": 1}],
            ),
            timeout=300,
        )
        edge = list(
            ffmpeg(
                "-i",
                square,
                "-frames:v",
                "1",
                "-vf",
                "crop=2:2:20:100,scale=1:1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            )
        )
        check("anamorphic video keeps its shape", edge[0] > 180, edge)
        literal = mid_pixel(square, 1.5)
        check("a % in a picture's name is literal", literal[0] > 180, literal)

        wordy = os.path.join(OUT, "wordy.mp4")
        client.ok(
            "render_clip",
            {
                "path": wordy,
                "width": 640,
                "height": 360,
                "scenes": [
                    {"file": red, "seconds": 0.2, "caption": "long caption " * 20}
                ],
            },
            timeout=300,
        )
        foot = ffmpeg(
            "-i",
            wordy,
            "-frames:v",
            "1",
            "-vf",
            "crop=iw:6:0:ih-6",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        )
        check("a long caption ends inside the frame", max(foot[1::3]) < 60, max(foot))

        section("export_slides")
        deck = os.path.join(OUT, "deck.pdf")
        for name, colour in (("one", "#ff0000"), ("two", "#0000ff")):
            client.ok(
                "create_layer", {"document": doc, "name": name, "type": "paintlayer"}
            )
            client.ok(
                "draw",
                {
                    "document": doc,
                    "layer": name,
                    "commands": [
                        {
                            "type": "rect",
                            "x": 50 if name == "one" else 350,
                            "y": 50,
                            "w": 200,
                            "h": 200,
                            "fill": colour,
                        }
                    ],
                },
            )
        got, _ = client.ok(
            "export_slides",
            {
                "path": deck,
                "document": doc,
                "layers": ["one", "two"],
                "background": "Background",
            },
        )
        pages = pdf_pages(deck)
        check(
            "one 16:9 page per layer",
            got["slides"] == 2
            and len(pages) == 2
            and all(abs(w - 960) < 2 and abs(h - 540) < 2 for w, h in pages),
            (got, pages),
        )
        info, _ = client.ok("inspect_document", {"document": doc})
        check(
            "layer visibility restored",
            all(e["visible"] for e in info["layers"]),
            info["layers"],
        )
        client.ok(
            "run_python",
            {
                "code": "from krita import Krita, Selection\n"
                "d = [x for x in Krita.instance().documents() if x.name() == {0!r}][0]\n"
                "for name in ('one', 'two'):\n"
                "    d.nodeByName(name).setName('twin')\n"
                "s = Selection()\n"
                "s.select(1, 1, 9, 9, 255)\n"
                "d.setSelection(s)\n"
                "d.waitForDone()\n".format(doc)
            },
        )
        twins = os.path.join(OUT, "twins.pdf")
        got, _ = client.ok(
            "export_slides",
            {"path": twins, "document": doc, "background": "Background"},
        )
        check("a selection is not a slide", got["slides"] == 2, got)
        with open(twins, "rb") as handle:
            images = re.findall(rb"stream\r?\n(.*?)endstream", handle.read(), re.S)
        check(
            "layers sharing a name get their own slides",
            len(set(images)) == len(images),
            [len(i) for i in images],
        )
        mixed = os.path.join(OUT, "files.pdf")
        client.ok("export_slides", {"path": mixed, "files": [red, blue]})
        pages = pdf_pages(mixed)
        check(
            "image deck keeps each shape",
            len(pages) == 2 and pages[0][0] > pages[0][1] and pages[1][0] < pages[1][1],
            pages,
        )
        refused(
            client,
            "existing deck is kept",
            "export_slides",
            {"path": deck, "files": [red]},
            "overwrite",
        )
        refused(
            client,
            "unknown layer is named",
            "export_slides",
            {"path": bad + ".pdf", "document": doc, "layers": ["nope"]},
            "nope",
        )
    finally:
        client.call("close_document", {"document": doc, "discard_changes": True})
        client.close()
    print(
        "\n{0} passed, {1} failed; output in {2}".format(
            len(test_mcp.PASS), len(test_mcp.FAIL), OUT
        )
    )
    return 1 if test_mcp.FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
