![Krita × MCP](docs/banner.png)

# Krita MCP

An MCP server that lets an AI agent drive [Krita](https://krita.org): create
documents, build layer stacks, paint shapes and text, **add and edit vector
diagrams**, run filters, export files — and *look at the canvas it just made*.

> This is a fork of [SanSaSane/krita-mcp](https://github.com/SanSaSane/krita-mcp),
> tailored for coding agents such as omp, Codex and Claude Code. See
> [What this fork changes](#what-this-fork-changes).

The banner above was painted by Claude through this bridge. So was
[the example poster](docs/example-poster.png). No hand-editing, no image
libraries — just tool calls.

<p align="center">
  <img src="docs/example-poster.png" alt="A sunset landscape painted in Krita through the MCP" width="700">
</p>

---

## What this fork changes

**Agent workflow**

- `start_krita` starts Krita and waits for the bridge, so an agent needs no
  manual step.
- `render` turns an `.svg` or `.kra` into PNG, `.kra` and other formats, with
  Krita open or closed.
- `add_svg`, `list_shapes`, `edit_text` and `remove_shapes` keep diagrams as
  editable vector shapes.
- `add_svg` and `render` make `<use>`, `<symbol>` and inherited fonts survive
  Krita's SVG importer.

**Ready-made jobs** (see [Tools](#tools)): comics and manga, print and
publishing, floor plans and trade take-offs, charts, maths figures and
worksheets, storyboards, timelines and covers, planners, ad sets, memes and
video clips.

**Safety**

- Saving or exporting over an existing file needs `overwrite: true`.
- The token file is readable by its owner only (and SYSTEM on Windows). The
  bridge does not start if it cannot protect the file.
- `/health` needs the token, like every other route.
- A request that times out before it starts is cancelled. A sent request is
  never sent again.

**Fixes**

- `get_pixel` reads vector and group layers.
- A failing `run_python` script is reported as an error.

**Changed behaviour** to check when moving from upstream: `/health` without a
token now returns 401, and overwriting needs the flag above.

## Why it's useful

An agent can't see what it's doing in most creative tools. Here it can:
`get_image` renders the canvas and hands back a PNG, so the agent draws, looks at
the result, notices the gradient banded or the reflection looks like a
staircase, and fixes it. That loop is the whole point.

It works on real Krita documents — your layers, your colour profiles, your
`.kra` files — not a sandbox.

## Requirements

- **Krita 5.2+** (developed and tested against 5.3.3)
- **Python 3.8+** on your PATH, for the MCP server
- An MCP client — Claude Code, Claude Desktop, or anything else that speaks MCP

The MCP server uses **only the Python standard library**. There is nothing to
`pip install` and no virtualenv to manage.

## Install

### 1. Install the Krita plugin

Close Krita first — it rewrites its config on exit and would undo the enable
flag.

**Windows**

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

**Linux / macOS**

```bash
./install.sh
```

The script copies the plugin into Krita's `pykrita` folder and sets
`enable_krita_mcp=true` in `kritarc`.

Prefer to do it by hand? Copy `pykrita/krita_mcp/` and
`pykrita/krita_mcp.desktop` into Krita's resource folder under `pykrita/`, then
enable **MCP Bridge** in *Settings → Configure Krita → Python Plugin Manager*.

### 2. Start Krita and check it

```bash
python mcp_server.py --selftest
```

```
health: Krita 5.3.5, plugin 1.2.0, 60 operations
  [ok] krita_instance         5.3.3
  [ok] create_document        64x48
  [ok] pixel_channel_order    read back r=255 g=0 b=0 on a little-endian host
  [ok] pixel_roundtrip        read #0080ff
  [ok] draw                   pixel at 10,10 is #ff0000
  ...
9/9 checks passed
```

Inside Krita, *Tools → Scripts* now has **Start/Stop MCP Bridge** and
**MCP Bridge Status…**.

### 3. Connect your MCP client

**Claude Code**

```bash
claude mcp add krita -- python /absolute/path/to/mcp_server.py
```

**Codex** — add to `~/.codex/config.toml`:

```toml
[mcp_servers.krita]
command = "python"
args = ["/absolute/path/to/mcp_server.py"]
```

**omp** — add the same `krita` entry as below to `~/.omp/agent/mcp.json`.

**Claude Desktop** — add to `claude_desktop_config.json`
(`%APPDATA%\Claude\` on Windows, `~/Library/Application Support/Claude/` on
macOS):

```json
{
  "mcpServers": {
    "krita": {
      "command": "python",
      "args": ["/absolute/path/to/mcp_server.py"]
    }
  }
}
```

Restart the client. If Krita is closed, the agent calls `start_krita`; only
`render` works without it.

## Try it

> Make a 1200×800 poster in Krita: a sunset over mountains reflected in water,
> on separate layers. Show me the result when you're done.

> Open `photo.jpg`, add a 40% opacity black layer, and put the title
> "SUMMER 1998" in the bottom left. Export it as `poster.png`.

> What layers are in my open document? Set the top one to multiply at 60%.

## Tools

| Tool | What it does |
| --- | --- |
| `status` | Krita version and every open document |
| `inspect_document` | Canvas, colour space, full layer tree, selection |
| `create_document` / `open_document` | Make or load a document |
| `save_document` / `export_document` | Save in place or save-as; export to PNG/JPEG/etc. |
| `close_document` | Close a document (see *Known issue*) |
| `start_krita` | Start Krita and wait for the bridge |
| `render` | Convert `.svg`/`.kra` files, with Krita open or closed |
| `add_svg` | Add editable vector shapes from SVG |
| `list_shapes` | Name, type, bounds and text of each vector shape |
| `edit_text` | Find and replace label text in place |
| `remove_shapes` | Delete vector shapes by name or index |
| `transform_image` | resize canvas, scale, rotate, crop, flatten |
| `create_layer` / `set_layer` / `delete_layer` | Layer stack management |
| `duplicate_layer` / `move_layer` / `merge_layer_down` | Restacking and merging |
| `get_image` | Render the canvas and return a PNG Claude can see |
| `get_pixel` | Exact colour at one pixel |
| `draw` | Shapes, text, gradients, bitmaps onto a paint layer |
| `apply_filter` | Any Krita filter, whole layer or a region |
| `set_selection` | rect / all / none / invert / grow / shrink / feather |
| `list_capabilities` | Filter names and parameters, blending mode ids |
| `trigger_action` | Fire a Krita menu action by id (`edit_undo`, …); returns at once |
| `run_python` | Arbitrary Python inside Krita, full libkis access |
| `self_test` | End-to-end health check |

### Drawing

`draw` takes a list of commands rendered in order onto an RGBA/8-bit paint
layer: `fill_rect`, `rect` (optional corner radius), `ellipse`, `circle`,
`line`, `polyline`, `polygon`, `text`, `linear_gradient`, `radial_gradient`,
`image` (paste a base64 PNG), and `clear` (erase to transparency). Colours
accept `#rrggbb`, `#rrggbbaa`, SVG names, or `[r,g,b,a]`.

Geometry uses `w`/`h`; outline thickness is `stroke_width`, kept separate so
the two can't be confused. Only the union of affected pixels is read, painted
and written back, so a small shape on a huge canvas stays cheap.

### Diagram helpers

| Tool | What it does |
| --- | --- |
| `checkpoint` / `list_checkpoints` / `restore_checkpoint` | Save a restore point and go back to it; the file on disk is untouched until you save |
| `layout_check` | Report overlapping text, text across box edges, lines through text and off-canvas shapes |
| `transform_shapes` / `style_shapes` | Move, resize, rotate and restyle vector shapes without redrawing them |
| `connect_shapes` / `update_connectors` | Straight or elbow connectors that follow the shapes they join |
| `list_icons` / `place_icon` | Place built-in or your own SVG icons with a label |
| `import_animation` / `export_frames` | Make an animated layer from images; export frames as PNG |
| `list_actions` / `inspect_dialog` / `answer_dialog` | Find menu actions and drive the window they open |

Put your own SVG icons in `~/Pictures/krita-icons` (or set `KRITA_MCP_ICONS`).
While a Krita dialog is open, only `status`, `list_actions`, `inspect_dialog`
and `answer_dialog` run. Native Windows file pickers cannot be driven. Adding
single keyframes to an existing layer is not supported.

### Art and print

| Tool | What it does |
| --- | --- |
| `list_brush_presets` / `paint_stroke` | Paint a line or curve with a real brush preset, colour, size, opacity and per-point pressure |
| `place_image` | Put an image file on a new layer, with optional scaling |
| `transform_layer` / `perspective_layer` | Scale, shear, rotate and move a paint or group layer with its masks; warp it onto four corners |
| `warp_layer` | Warp a paint or group layer by dragging points; reversible, delete the mask to undo |
| `select_shape` | Ellipse, polygon or colour-range selections, with tolerance, feather and invert |
| `add_adjustment` / `set_adjustment` | Editable filter layers and filter masks you can change later |
| `set_layer_style` | Add or clear a drop shadow and outline |
| `export_cmyk` | Export a flattened CMYK copy for print; the open document stays RGB |

Pressure works by chaining short strokes, so whether it changes width or opacity
depends on the preset. A stroke below 100% opacity and `perspective_layer`
write pixels directly, so Krita cannot undo them: run `checkpoint` first.
Warp masks do not move with their layer, so position before warping. Locked
layers are refused, as are results over 100 megapixels. Liquify is not
supported.

### Engineering, architecture and trades

| Tool | What it does |
| --- | --- |
| `build_diagram` | A whole flow or network diagram in one call, laid out without overlaps |
| `redact` | Irreversibly remove rectangles from every paint layer, hidden ones included |
| `annotate` | Boxes, arrows, numbered callouts and notes over a screenshot |
| `align_shapes` | Align and space shapes; labels travel and connectors reroute |
| `floor_plan` | Walls, doors, windows and room areas in mm at a paper scale |
| `add_dimension`, `title_block`, `scale_bar` | Dimension lines, drawing border and title block, scale bar and north arrow |
| `place_symbols` | Electrical, plumbing and furniture symbols, to scale, with a legend |
| `draw_run` | Pipe, cable and duct runs in the usual line styles, with real lengths |
| `takeoff` | Quantities from symbols, runs and measured lengths and areas; priced bill and CSV |

### Designers, print and publishing

| Tool | What it does |
| --- | --- |
| `export_slices` | Each layer or group to its own trimmed PNG, with optional @2x/@3x |
| `export_pdf` | One-page PDF at an exact size, with bleed and crop marks |
| `export_svg` | Vector layers to an SVG the size of the canvas |
| `add_text`, `list_fonts` | Wrapped, editable text in a box; installed font families |
| `set_guides` | Guides by position, or a column and margin grid |
| `check_contrast` | WCAG contrast ratio with AA and AAA pass or fail |

### Painting, textures and game art

| Tool | What it does |
| --- | --- |
| `fill_gradient` | Linear or radial gradient on a paint layer, limited to the selection |
| `export_sprite_sheet` | Frames or layers to a PNG grid plus a JSON map |
| `paint_symmetry` | Brush strokes mirrored vertically, horizontally or both |
| `tile_preview`, `offset_wrap` | Check a texture for seams and move the seams into view |
| `compare_images` | What changed between two image files |

### Illustrators, mangaka and creative directors

| Tool | What it does |
| --- | --- |
| `panel_layout` | Comic panels with gutters and slanted dividers, numbered in reading order |
| `speech_balloon` | Balloons with tails and fitted, editable text, including vertical Japanese |
| `effect_lines`, `screentone` | Focus and speed lines; halftone tones |
| `manga_template` | B4 or A4 manuscript page with trim, bleed and frame guides |
| `export_book` | Pages to a PDF and/or CBZ, right to left by default |
| `flat_fill` | Flat colours under line art, with gap closing |
| `contact_sheet` | Mood board or review sheet from image files |
| `export_variants` | One artwork to several sizes around a focus point |
| `check_palette`, `colorways` | Find off-brand colours; export recoloured variants |

### Teaching, data and maths

| Tool | What it does |
| --- | --- |
| `plot_chart` | Bar, line, pie, scatter with trend line, histogram and box plot, from numbers or CSV |
| `plot_function` | Functions of x with grid, axes and legend |
| `math_figure` | Points, lines, vectors, polygons, circles, angles, curves and shaded area, with measures |
| `add_table` | Table from rows or CSV, with totals |
| `label_diagram` | Leader-line labels, or a numbered worksheet with an answer key |
| `add_qr_code` | Scannable vector QR code |

### Writing, film and production

| Tool | What it does |
| --- | --- |
| `storyboard_sheet` | Storyboard pages with shot notes and running time |
| `timeline` | Timeline or Gantt chart |
| `book_cover` | Print wrap cover with spine width, bleed and safe guides |

### Video, social media and memes

| Tool | What it does |
| --- | --- |
| `render_clip` | Images, documents and video cuts to MP4, WebM or GIF: camera moves, beat punches, captions, blurred vertical reframe, music (needs ffmpeg) |
| `apply_look` | phonk, aura, vhs, cinematic, noir, dreamy or deepfry grade on its own layer |
| `add_glow` | Aura glow around a cut-out subject or lettering |
| `make_meme` | Impact top and bottom text and/or a white caption bar |
| `export_slides` | Multi-page PDF deck from layers or images |

### Planners, project managers and marketing

| Tool | What it does |
| --- | --- |
| `calendar_page` | Month calendar with single and multi-day events |
| `kanban_board` | Board with card counts and work-in-progress limit warnings |
| `ad_set` | One campaign as PNG ads in several sizes, with A/B variants and contrast figures |

### Addressing layers

Layers are reported in docker order, top first. Reference one by name
(`"Sky"`), path through groups (`"Background/Sky"`), index path (`"#0/#1"`), or
`"uuid:…"`. Omit it for the active layer. Listings return all of these, so
there's always an unambiguous way to name a layer.

### Vector diagrams

`add_svg` maps one SVG pixel to one canvas pixel at any document resolution. An
unknown layer name creates that vector layer. A `<g>` arrives as one shape, so
give it an `id` to name it.

Limits:

- Vector shape changes are not undoable.
- `edit_text` matches within one text run.
- `edit_text` refuses a shape painted with a gradient or pattern. Remove it and
  add it again.
- `render` from the command line needs Krita either closed or open with the
  bridge enabled.

### Replacing files

The server tells agents this rule:

- Set `overwrite: true` only for files made in this task, or when the user asked.
- Otherwise ask the user first.
- `save_document` without a path overwrites the opened file. Save to a new path
  unless the user asked to update the original.

The tool enforces the flag. It cannot enforce the question.

## How it works

```
MCP client  ──stdio JSON-RPC──▶  mcp_server.py  ──HTTP──▶  Krita plugin  ──▶  libkis
                                  (stdlib only)   loopback   (GUI thread)
```

Krita only runs Python *inside* itself, and MCP servers are separate processes,
so there are two halves. They find each other through a small file in Krita's
data folder holding the port and a random per-session token. The bridge binds
loopback only and requires that token, so a web page can't drive your Krita.

**The GUI-thread rule.** libkis isn't thread-safe. The HTTP server answers on
worker threads, so every Krita call is marshalled to Krita's GUI thread through
a queued Qt signal and waited on with a deadline. If Krita's UI is blocked — a
modal dialog, a long filter — you get a clean `krita_busy` error at the
deadline instead of a hung tool call. **Requests never hang.**

## Things worth knowing

**Drawing bypasses undo.** `draw` writes pixels directly, which Krita's undo
history doesn't record. Draw onto a layer you can delete. `apply_filter` on a
whole layer *is* undoable; on a sub-region it isn't, and the response says
which you got.

**Blending modes can't be validated.** Krita 5.3 has no API to enumerate
composite ops and accepts any string, silently rendering unknown ids as Normal.
`set_layer` canonicalises the ids it knows and warns on anything else, so a typo
is visible rather than silent.

**Direct pixel access needs RGBA/8-bit.** `draw`, per-layer `get_pixel` and
per-layer `get_image` refuse other colour spaces with a clear message. The
merged `get_image` works regardless.

## Known issue: closing documents can crash Krita

`close_document` occasionally takes Krita down — roughly one close in five at
the end of a long editing session. A freshly created or lightly edited document
closes reliably.

The fault is inside Krita's own C++ teardown, after `Document.close()` has
returned. It reproduces identically through Krita's own *File → Close*, so it
isn't caused by using libkis and isn't something a plugin can prevent. Tried and
ruled out: draining the image scheduler, disabling autosave, clearing the
modified flag, forcing a GC, pumping the event loop, closing views first, and
saving before closing — that last one is the intuitive fix and it doesn't help.

**Prefer leaving documents open and closing them yourself in Krita.** The tool
description tells Claude the same. If Krita does die, nothing hangs: the next
call returns a clear "could not reach Krita" message.

## Troubleshooting

**"Could not reach the Krita MCP bridge"** — Krita isn't running, or the plugin
isn't enabled. Check *Tools → Scripts → MCP Bridge Status…*. If the menu entries
are missing, the plugin didn't load: enable it in the Python Plugin Manager and
restart Krita.

**Tools don't appear in the client** — restart it after editing the config, and
make sure the path to `mcp_server.py` is absolute.

**Port already in use** — the bridge scans upward from 9797 and writes whichever
port it got into the discovery file, so this normally resolves itself. Set a
different starting port with `port=` under `[krita_mcp]` in `kritarc`.

**Something crashed and you want to know why** — set `KRITA_MCP_TRACE=1` before
starting Krita to log every operation to `krita_mcp_trace.log` in Krita's data
folder, flushed per line. Krita is a GUI process with no console, so a trace
entry with no matching completion names the operation that killed it.

## Testing

```bash
python check.py                    # release gate: all tests in a fresh Krita
python mcp_server.py --selftest    # quick health check inside Krita
python test_mcp.py                 # full suite, 93 checks, needs Krita
python test_mcp.py -v              # ...printing every tool result
python test_fork.py                # SVG, token file and request handling
python test_schema.py              # tool argument schemas, no Krita needed
python test_diagram.py             # diagram tools, needs Krita
python test_art.py                 # art tools, needs Krita
python test_<area>.py              # one tool family, needs Krita
python example_poster.py           # paint the example poster
python example_banner.py           # paint this README's banner
```

`test_mcp.py` spawns `mcp_server.py` and speaks real JSON-RPC to it, so a pass
covers the whole chain: protocol handshake, tool schemas, every tool against a
live Krita, pixel-exact drawing results, and the error paths. It leaves the
vector test document open, because closing documents can crash Krita.

Diagnostics:

```bash
python mcp_server.py --list-tools
python mcp_server.py --call status
python mcp_server.py --call draw --params-file commands.json
```

## Development

```powershell
powershell -ExecutionPolicy Bypass -File dev_reload.ps1
```

Copies the plugin sources over and hot-reloads `krita_mcp.ops` inside the
running Krita, so operations can be edited without restarting it. Changes to
`extension.py`, `httpserver.py` or `mainthread.py` still need a restart — those
objects already exist.

### Layout

```
mcp_server.py              MCP server (stdlib only) + CLI
svgprep.py                 SVG rewrites Krita needs
tools_<area>.py            tool definitions, one file per family
test_<area>.py             live tests for that family
test_fork.py               offline tests for this fork's changes
install.ps1 / install.sh   install and enable the plugin
dev_reload.ps1             hot-reload during development
test_mcp.py                end-to-end suite over real JSON-RPC
stress_close.py            soak test for the close path
example_poster.py          worked example, and the client the examples share
example_banner.py          paints this README's banner
pykrita/
  krita_mcp.desktop        plugin manifest
  krita_mcp/
    __init__.py            registers the extension
    extension.py           lifetime, menu actions, settings
    httpserver.py          loopback HTTP, auth, discovery file, tracing
    mainthread.py          worker thread -> GUI thread hand-off
    ops.py                 the operations
    ops_diagram.py         diagram, animation and dialog operations
    ops_art.py             brush, transform, filter and print operations
    ops_layout.py          diagram layout, redaction and annotation
    ops_publish.py         slices, PDF, SVG, text and guides
    ops_paint.py           gradients, sprite sheets, symmetry and tiling
    ops_manga.py           panels, balloons, tones and books
    ops_studio.py          flats, contact sheets, variants and palettes
    ops_plan.py            floor plans and dimensions
    ops_trade.py           plan symbols, runs and take-off
    ops_edu.py             charts, function plots, tables and labels
    ops_math.py            maths figures and QR codes
    ops_story.py           storyboards, timelines and covers
    ops_biz.py             calendars, boards and ad sets
    ops_look.py            grades, glow and memes
    ops_motion.py          slides and video frames
    icons/                 built-in SVG icons for place_icon
    imaging.py             QImage <-> Krita pixels, colour parsing
```

### Configuration

Krita reads these from `kritarc` under `[krita_mcp]`:

| Key | Default | Meaning |
| --- | --- | --- |
| `autostart` | `true` | Start the bridge when Krita starts |
| `port` | `9797` | First port to try; scans upward if taken |

Environment variables, read by both halves:

| Variable | Meaning |
| --- | --- |
| `KRITA_MCP_STATE_DIR` | Override where the discovery file lives |
| `KRITA_MCP_TRACE` | Set to `1` before starting Krita to log every operation |
| `KRITA_EXE` | Krita program to launch, if not in the usual place |
| `KRITA_MCP_PORT` / `KRITA_MCP_TOKEN` | Skip discovery and connect directly |

## Platform support

This fork was tested on **Windows 11 with Krita 5.3.5**; upstream on Windows 10
with Krita 5.3.3. The Linux and macOS code paths are implemented — resource
folders, config locations, the installer — but have not been run there.

## License

[CC0 1.0 Universal](LICENSE) — public domain. Do whatever you like with it.
