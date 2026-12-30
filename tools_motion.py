"""MCP tool definitions for the motion operations.

render_clip runs in this server process with ffmpeg; Krita is only asked to
flatten the open documents used as scenes. export_slides runs in Krita.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unicodedata

SIZES = {
    "landscape": (1920, 1080),
    "portrait": (1080, 1350),
    "reel": (1080, 1920),
    "square": (1080, 1080),
}
MOTIONS = (
    "none",
    "zoom_in",
    "zoom_out",
    "pan_left",
    "pan_right",
    "pan_up",
    "pan_down",
    "shake",
    "punch",
)
TRANSITIONS = ("cut", "fade", "flash")
FITS = ("cover", "contain", "blur")
STILLS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")
MAX_SECONDS = 600


def _run(command, folder):
    done = subprocess.run(
        command,
        cwd=folder,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=900,
    )
    if done.returncode:
        raise ValueError("ffmpeg failed: " + done.stderr.strip()[-600:])
    return done.stdout


def _tool(name):
    found = shutil.which(name)
    if not found:
        raise ValueError(
            "render_clip needs ffmpeg and ffprobe on PATH; {0} was not found.".format(
                name
            )
        )
    return found


def _probe(path, folder):
    """(has video, has audio, seconds) of a media file."""
    out = json.loads(
        _run(
            [_tool("ffprobe"), "-v", "error", "-show_entries", "stream=codec_type"]
            + ["-show_entries", "format=duration", "-of", "json", path],
            folder,
        )
    )
    kinds = {stream.get("codec_type") for stream in out.get("streams", [])}
    try:
        seconds = float(out.get("format", {}).get("duration"))
    except (TypeError, ValueError):
        seconds = 0.0
    return "video" in kinds, "audio" in kinds, seconds


def _existing(path):
    full = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(full):
        raise ValueError("No file at {0}".format(full))
    return full


def _fit(fit, width, height):
    size = "{0}:{1}".format(width, height)
    cover = "scale={0}:force_original_aspect_ratio=increase,crop={0}".format(size)
    contain = "scale={0}:force_original_aspect_ratio=decrease".format(size)
    if fit == "cover":
        return cover
    if fit == "contain":
        return contain + ",pad={0}:(ow-iw)/2:(oh-ih)/2".format(size)
    return (
        "split[a][b];[a]{0},gblur=sigma={1},eq=brightness=-0.12[bg];"
        "[b]{2}[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2"
    ).format(cover, max(8, width // 50), contain)


def _camera(motion, frames, period, fps):
    """zoompan z, x, y expressions; `on` is the output frame number."""
    last = max(1, frames - 1)
    mid_x, mid_y = "iw/2-iw/zoom/2", "ih/2-ih/zoom/2"
    room_x, room_y = "(iw-iw/zoom)", "(ih-ih/zoom)"
    forward = "on/{0}".format(last)
    back = "(1-on/{0})".format(last)
    return {
        "none": ("1", mid_x, mid_y),
        "zoom_in": ("1+0.18*" + forward, mid_x, mid_y),
        "zoom_out": ("1+0.18*" + back, mid_x, mid_y),
        "pan_left": ("1.18", room_x + "*" + back, mid_y),
        "pan_right": ("1.18", room_x + "*" + forward, mid_y),
        "pan_up": ("1.18", mid_x, room_y + "*" + back),
        "pan_down": ("1.18", mid_x, room_y + "*" + forward),
        "shake": (
            "1.1",
            room_x + "/2*(1+0.8*sin(on*2.3))",
            room_y + "/2*(1+0.8*cos(on*3.1))",
        ),
        "punch": (
            "1+0.22*max(0,1-mod(on,{0:.4f})/{1:.4f})".format(period, fps * 0.25),
            mid_x,
            mid_y,
        ),
    }[motion]


def _caption(text, index, width, height, folder):
    """Burn a caption in with libass, which falls back per character for
    Japanese, Arabic, emoji and the like (drawtext has a single font)."""
    size = max(12, int(min(width, height) * 0.075))
    columns = max(8, int(width * 0.86 / (size * 0.5)))
    lines = []
    for line in str(text).splitlines():
        wide = sum(unicodedata.east_asian_width(c) in "WF" for c in line)
        fit = columns // 2 if wide * 2 > len(line) else columns
        lines.extend(textwrap.wrap(line, fit) or [""])
    # Braces and backslashes are markup in ASS.
    body = "\\N".join(
        line.replace("\\", "\\\u2060").replace("{", "\\{").replace("}", "\\}")
        for line in lines
    )
    middle = min(int(height * 0.72), int(height * 0.84 - len(lines) * size * 0.6))
    name = "caption{0}.ass".format(index)
    with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\n") as out:
        out.write(
            "[Script Info]\nScriptType: v4.00+\nPlayResX: {w}\nPlayResY: {h}\n"
            "WrapStyle: 2\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, "
            "PrimaryColour, OutlineColour, Bold, Outline, Shadow, Alignment\n"
            "Style: c,Arial,{s},&H00FFFFFF,&H00000000,-1,{o},0,5\n\n[Events]\n"
            "Format: Start, End, Style, Text\n"
            "Dialogue: 0:00:00.00,9:00:00.00,c,{{\\pos({x},{y})}}{t}\n".format(
                w=width, h=height, s=size, o=max(2, size // 14),
                x=width // 2, y=middle, t=body))
    return ",ass=" + name


def _scene(index, scene, clip, folder, bridge):
    """Encode one scene to seg<index>.mp4 and return its length in frames."""
    fps, width, height, bpm = clip["fps"], clip["width"], clip["height"], clip["bpm"]
    where = "scenes[{0}]".format(index)
    if bool(scene.get("file")) == bool(scene.get("document") is not None):
        raise ValueError(where + " needs exactly one of file or document.")
    if scene.get("document") is not None:
        path = os.path.join(folder, "still{0}.png".format(index))
        exported = bridge.call(
            "export_document", {"document": scene["document"], "path": path})
        if exported.get("note"):
            clip["notes"].append("{0}: {1}".format(where, exported["note"]))
    else:
        path = _existing(scene["file"])
    still = os.path.splitext(path)[1].lower() in STILLS
    start = float(scene.get("start", 0))
    if start < 0:
        raise ValueError(where + ".start must not be negative.")
    has_audio, length = False, 0.0
    if not still:
        has_video, has_audio, length = _probe(path, folder)
        if not has_video:
            raise ValueError("{0}: {1} has no picture.".format(where, path))
        if length and start >= length:
            raise ValueError(
                "{0}.start {1} is past the end ({2:.1f} s).".format(
                    where, start, length
                )
            )

    if scene.get("beats") is not None:
        if not bpm:
            raise ValueError(where + " uses beats, so bpm is required.")
        seconds = float(scene["beats"]) * 60.0 / bpm
    elif scene.get("seconds") is not None:
        seconds = float(scene["seconds"])
    else:
        seconds = (length - start) if length else 3.0
    if not 0 < seconds <= MAX_SECONDS:
        raise ValueError(
            "{0} would last {1:.2f} s; use more than 0, at most {2}.".format(
                where, seconds, MAX_SECONDS
            )
        )
    frames = max(1, int(round(seconds * fps)))
    if not still and length and start + seconds > length + 0.05:
        clip["notes"].append(
            "{0}: the video ends after {1:.1f} s; its last frame is held for "
            "{2:.1f} s.".format(where, length - start, start + seconds - length))
    duration = "{0:.5f}".format(frames / float(fps))

    motion = scene.get("motion", "none")
    z, x, y = _camera(motion, frames, fps * 60.0 / bpm if bpm else frames, fps)
    # Twice the size while the camera moves, or zoompan visibly jitters.
    over = 1 if motion == "none" else 2
    chain = _fit(scene.get("fit", clip["fit"]), width * over, height * over)
    if not still:
        chain = (
            # Square the pixels first: the fit below ignores the aspect tag.
            "scale='round(iw*sar)':ih,setsar=1,"
            + "fps={0},tpad=stop_mode=clone:stop_duration={1},".format(fps, duration)
            + chain
        )
    chain += ",setsar=1,zoompan=z='{0}':x='{1}':y='{2}':d={3}:s={4}x{5}:fps={6}".format(
        z, x, y, frames if still else 1, width, height, fps
    )
    if scene.get("caption"):
        chain += _caption(scene["caption"], index, width, height, folder)
    transition = scene.get("transition", "cut")
    if transition != "cut":
        ramp = min(0.3 if transition == "fade" else 0.18, seconds / 2)
        chain += ",fade=t=in:st=0:d={0:.3f}".format(ramp)
        if transition == "flash":
            chain += ":color=white"

    command = [_tool("ffmpeg"), "-v", "error", "-y"]
    command += [] if still else ["-ss", "{0:.5f}".format(start)]
    if still and "%" in path:
        # Or ffmpeg reads shot%d.png as the numbered sequence shot1.png, ...
        command += ["-f", "image2", "-pattern_type", "none"]
    command += ["-i", path]
    if has_audio and not scene.get("mute"):
        sound = "0:a:0"
    else:
        command += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        sound = "1:a:0"
    command += ["-filter_complex", "[0:v]" + chain + "[v]", "-map", "[v]"]
    command += ["-map", sound, "-af", "apad", "-frames:v", str(frames)]
    command += ["-t", duration, "-c:v", "libx264", "-preset", "veryfast"]
    command += ["-crf", "18", "-pix_fmt", "yuv420p", "-r", str(fps)]
    # PCM, encoded once at the end: AAC padding would pile up at every cut.
    command += ["-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2"]
    _run(command + ["seg{0}.mov".format(index)], folder)
    return frames


def _render_clip(args, bridge):
    target = os.path.abspath(os.path.expanduser(args["path"]))
    extension = os.path.splitext(target)[1].lower()
    if extension not in (".mp4", ".webm", ".gif"):
        raise ValueError("path must end in .mp4, .webm or .gif.")
    if os.path.exists(target) and not args.get("overwrite"):
        raise ValueError(
            "{0} already exists. Pass overwrite=true to replace it.".format(target)
        )
    inputs = [s.get("file") for s in args["scenes"]] + [args.get("audio")]
    if any(
        item
        and os.path.normcase(os.path.abspath(os.path.expanduser(item)))
        == os.path.normcase(target)
        for item in inputs
    ):
        raise ValueError("The output must not be one of the input files.")
    width, height = SIZES[args.get("size", "reel")]
    width = int(args.get("width", width))
    height = int(args.get("height", height))
    fps = int(args.get("fps", 30))
    bpm = float(args.get("bpm", 0))
    if not (16 <= width <= 4096 and 16 <= height <= 4096):
        raise ValueError("width and height must be 16 to 4096.")
    if not 1 <= fps <= 60:
        raise ValueError("fps must be 1 to 60.")
    if bpm and not 20 <= bpm <= 400:
        raise ValueError("bpm must be 20 to 400.")
    clip = {
        "width": width - width % 2,
        "height": height - height % 2,
        "fps": fps,
        "bpm": bpm,
        "fit": args.get("fit", "cover"),
        "notes": [],
    }
    music = _existing(args["audio"]) if args.get("audio") else None
    audio_start = float(args.get("audio_start", 0))
    if audio_start < 0:
        raise ValueError("audio_start must not be negative.")
    ffmpeg = _tool("ffmpeg")

    with tempfile.TemporaryDirectory(prefix="krita-clip-") as folder:
        if music:
            _, has_audio, length = _probe(music, folder)
            if not has_audio:
                raise ValueError("{0} has no sound.".format(music))
            if length and audio_start >= length:
                raise ValueError(
                    "audio_start {0} is past the end ({1:.1f} s).".format(
                        audio_start, length
                    )
                )
        frames = 0
        for index, scene in enumerate(args["scenes"]):
            frames += _scene(index, scene, clip, folder, bridge)
            if frames > MAX_SECONDS * fps:
                raise ValueError("A clip is at most {0} s.".format(MAX_SECONDS))
        total = "{0:.5f}".format(frames / float(fps))
        with open(os.path.join(folder, "list.txt"), "w", encoding="utf-8") as out:
            for index in range(len(args["scenes"])):
                out.write("file 'seg{0}.mov'\n".format(index))
        base = [ffmpeg, "-v", "error", "-y"]
        _run(
            base
            + ["-f", "concat", "-safe", "0", "-i", "list.txt"]
            + ["-c", "copy", "joined.mov"],
            folder,
        )
        source = "joined.mov"
        if music:
            _run(
                base
                + ["-i", source, "-ss", "{0:.5f}".format(audio_start)]
                + ["-i", music, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy"]
                + ["-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", "-af", "apad"]
                + ["-t", total, "music.mov"],
                folder,
            )
            source = "music.mov"
        result = "result" + extension
        if extension == ".gif":
            options = [
                "-vf",
                "fps={0},scale='min(540,iw)':-2:flags=lanczos,split[a][b];"
                "[a]palettegen[p];[b][p]paletteuse".format(min(15, fps)),
            ]
        elif extension == ".webm":
            options = ["-c:v", "libvpx-vp9", "-crf", "32", "-b:v", "0"]
            options += ["-deadline", "realtime", "-cpu-used", "4", "-c:a", "libopus"]
        else:
            options = ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]
            options += ["-movflags", "+faststart"]
        _run(base + ["-i", source] + options + [result], folder)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        # Beside the target first, so a failed copy never leaves half a file.
        partial = target + ".part"
        try:
            shutil.move(os.path.join(folder, result), partial)
            os.replace(partial, target)
        finally:
            if os.path.exists(partial):
                os.remove(partial)
    result = {
        "path": target,
        "seconds": round(frames / float(fps), 3),
        "width": clip["width"],
        "height": clip["height"],
        "scenes": len(args["scenes"]),
        "bytes": os.path.getsize(target),
    }
    if clip["notes"]:
        result["notes"] = clip["notes"]
    return result


def build(tool, DOCUMENT_PROP, LAYER_PROP):
    text = {"type": "string"}
    number = {"type": "number"}
    flag = {"type": "boolean"}
    # The server module, whether it runs as a script or is imported.
    server = sys.modules[tool.__module__]
    fit = {
        "type": "string",
        "enum": list(FITS),
        "description": "cover crops (default), contain adds bars, blur fills "
        "behind with a blurred copy.",
    }
    scene = {
        "type": "object",
        "properties": {
            "file": dict(text, description="Image or video file."),
            "document": dict(DOCUMENT_PROP, description="Open document to use."),
            "seconds": number,
            "beats": dict(number, description="Length in beats; needs bpm."),
            "start": dict(number, description="Video in-point, seconds."),
            "motion": {"type": "string", "enum": list(MOTIONS)},
            "transition": {
                "type": "string",
                "enum": list(TRANSITIONS),
                "description": "How this scene comes in.",
            },
            "caption": text,
            "fit": fit,
            "mute": flag,
        },
        "additionalProperties": False,
    }
    return [
        tool(
            "render_clip",
            "Edit images, open documents and video cuts into an .mp4, .webm or "
            ".gif with ffmpeg: camera moves (punch hits every beat when bpm is "
            "set), fade or flash transitions, captions, blurred vertical reframe "
            "and a music track (`audio`). An open animated document shows "
            "its current frame.",
            {
                "path": text,
                "scenes": {"type": "array", "items": scene, "minItems": 1},
                "size": {
                    "type": "string",
                    "enum": sorted(SIZES),
                    "description": "Default reel (1080x1920).",
                },
                "width": {"type": "integer"},
                "height": {"type": "integer"},
                "fps": {"type": "integer", "description": "Default 30."},
                "bpm": number,
                "fit": fit,
                "audio": dict(text, description="Music file, replaces scene sound."),
                "audio_start": number,
                "overwrite": flag,
            },
            required=["path", "scenes"],
            local=lambda args: _render_clip(args, server.BRIDGE),
        ),
        tool(
            "export_slides",
            "Write a multi-page PDF deck: one slide per top-level layer or group "
            "(bottom first), or per name in `layers`, or per image in `files`.",
            {
                "path": dict(text, description="Output .pdf."),
                "document": DOCUMENT_PROP,
                "layers": {"type": "array", "items": text, "minItems": 1},
                "background": dict(text, description="Layer shown on every slide."),
                "files": {"type": "array", "items": text, "minItems": 1},
                "overwrite": flag,
            },
            required=["path"],
            op="export_slides",
        ),
    ]
