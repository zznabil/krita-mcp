![Krita Raw MCP](docs/banner.png)

<div align="center">

# Krita Raw MCP

**Every Krita utensil, in an AI agent's hand.**

[![release](https://img.shields.io/github/v/release/zznabil/krita-raw-mcp?color=8a3f6e)](https://github.com/zznabil/krita-raw-mcp/releases)
![Krita](https://img.shields.io/badge/Krita-5.2%2B-3daee9)
![Python](https://img.shields.io/badge/Python-stdlib%20only-3776ab)
[![license](https://img.shields.io/badge/license-CC0-2b8a3e)](LICENSE)

<img src="docs/demo-paint.gif" width="820" alt="An agent painting a sunset in Krita, step by step">

*Paint. Look at the canvas. Fix it.*

</div>

## See it work

| Fix in place, don't redraw | Editable vectors |
| :---: | :---: |
| <img src="docs/demo-patch.gif" width="390" alt="A typo and a wire are replaced by name"> | <img src="docs/demo-vector.gif" width="390" alt="Shapes are aligned, moved, restyled and relabelled"> |
| **Layers, filters, styles** | **Big drawings, layer by layer** |
| <img src="docs/demo-filters.gif" width="390" alt="Filters and layer styles applied in turn"> | <img src="docs/demo-network.gif" width="390" alt="A campus network diagram being drawn"> |

<sub>Recorded from a running Krita. <code>python docs/make_demos.py</code> replays the first four through real MCP calls; the network drawing was scripted shape by shape.</sub>

## One label fix, counted

Changing one link tag (its box and its text) in the network diagram above
replaced 2 of its 997 shapes. Rebuilding the layers would reload all 997.
This counts shapes, not time: the canvas still repaints.

```mermaid
xychart-beta
    title "Shapes rewritten in a 997-shape diagram"
    x-axis ["rebuild the layers", "add_svg replace"]
    y-axis "shapes" 0 --> 1000
    bar [997, 2]
```

```mermaid
stateDiagram-v2
    direction LR
    [*] --> Draw
    Draw --> Look: get_image
    Look --> Patch: fault found
    Patch --> Look: replace=true
    Look --> Done: clean
    Done --> [*]
```

## How it fits together

```mermaid
flowchart LR
    A([AI agent]) -- MCP over stdio --> S[mcp_server.py]
    S -- "loopback HTTP + token" --> P[Krita plugin]
    P -- GUI thread --> K[(libkis)]
    K --> C{{your canvas}}
    C -. "PNG back to the agent" .-> A
```

## The toolbox

```mermaid
pie showData
    title 62 actions in 9 tool groups, plus api and run_python
    "app" : 10
    "layer" : 10
    "document" : 9
    "vector" : 8
    "paint" : 7
    "export" : 7
    "select_transform" : 5
    "inspect" : 4
    "animation" : 2
```

> [!WARNING]
> Vector edits cannot be undone. `run_python` runs any code inside Krita.
> Closing documents can sometimes crash Krita, so save your work.

## Get started

```mermaid
flowchart LR
    1[1 · install the plugin] --> 2[2 · start Krita, self-test] --> 3[3 · connect your agent] --> 4([ask it to paint])
```


<details>
<summary><b>Requirements and install</b></summary>
<br>

### Requirements

- **Krita 5.2+** (developed and tested against 5.3.3)
- **Python 3.8+** on your PATH, for the MCP server
- An MCP client — Claude Code, Claude Desktop, or anything else that speaks MCP

The MCP server uses **only the Python standard library**. There is nothing to
`pip install` and no virtualenv to manage.

### Install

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
health: Krita 5.3.5, plugin 3.1.0, 71 operations
  [ok] krita_instance         5.3.5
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

</details>

<details>
<summary><b>Prompts to try</b></summary>
<br>

> Make a 1200×800 poster in Krita: a sunset over mountains reflected in water,
> on separate layers. Show me the result when you're done.

> Open `photo.jpg`, add a 40% opacity black layer, and put the title
> "SUMMER 1998" in the bottom left. Export it as `poster.png`.

> What layers are in my open document? Set the top one to multiply at 60%.

</details>

## Under the hood

Open only what you need.

<details>
<summary><b>All tools and the <code>api</code> tool</b></summary>
<br>

11 tools: 9 groups holding 62 actions, plus `api` and `run_python`. Call a group
with the action and that action's arguments:

```json
{"action": "create_layer", "args": {"document": "Poster", "name": "Sky"}}
```

Each group's description lists its actions with their arguments. For the full
schema of one action, call `{"action": "help", "args": {"action": "create_layer"}}`.
A wrong call answers with that schema.

| Tool | For | Actions |
| --- | --- | --- |
| `app` | Krita itself | `status`, `start_krita`, `self_test`, `list_actions`, `trigger_action`, `inspect_dialog`, `answer_dialog`, `list_capabilities`, `list_brush_presets`, `list_fonts` |
| `document` | Files, canvas, guides, restore points | `create_document`, `open_document`, `save_document`, `close_document`, `transform_image`, `set_guides`, `checkpoint`, `list_checkpoints`, `restore_checkpoint` |
| `inspect` | Look and check | `inspect_document`, `get_image`, `get_pixel`, `compare_images` |
| `layer` | Layers, styles, filters | `create_layer`, `set_layer`, `delete_layer`, `duplicate_layer`, `move_layer`, `merge_layer_down`, `set_layer_style`, `apply_filter`, `add_adjustment`, `set_adjustment` |
| `paint` | Pixels | `draw`, `paint_stroke`, `paint_symmetry`, `fill_gradient`, `flat_fill`, `place_image`, `offset_wrap` |
| `select_transform` | Selections and warping | `set_selection`, `select_shape`, `transform_layer`, `perspective_layer`, `warp_layer` |
| `vector` | Editable shapes and text | `add_svg`, `add_text`, `list_shapes`, `edit_text`, `transform_shapes`, `style_shapes`, `align_shapes`, `remove_shapes` |
| `animation` | Keyframes | `import_animation`, `set_frame` |
| `export` | Write and convert files | `export_document`, `export_pdf`, `export_svg`, `export_cmyk`, `export_slices`, `export_frames`, `render` |
| `api` | Any Krita scripting method | see below |
| `run_python` | Any script inside Krita; takes `{"code": ...}` | — |

`run_python` is on its own, so a client can ask approval for it separately.

### `api`: every Krita method

`api` reads the method list from the running Krita, so it covers what that Krita
exposes.

It discloses that list level by level, so an agent loads only what it needs:

| Call | Returns |
| --- | --- |
| `{}` | targets and class names |
| `{"target": "node"}` | that class's own method names, and what it inherits |
| `{"help": "gradient"}` | signatures of matching methods in every class |
| `{"target": "node", "help": "opacity"}` | signatures of matching methods, inherited ones included |

`help` never calls anything. Then call the method:

```json
{"target": "node:Sky", "method": "setOpacity", "params": [128]}
{"target": "krita", "method": "filter", "params": ["invert"]}
{"target": "$1", "method": "apply", "params": ["Sky", 0, 0, 100, 100]}
```

- Targets: `krita`, `window`, `view`, `canvas`, `document`, `node`,
  `node:<layer>`, `selection`, a class name, or a `$` handle. `new` on a class
  builds a `Selection`, `InfoObject`, `ManagedColor` or `Filter`.
- Objects come back as `$1`, `$2`… handles. Use one as a target or an argument.
  Closing a document, by any route, drops all handles.
- Arguments are positional JSON: colours `"#rrggbb"`, points `[x,y]`, rects
  `[x,y,w,h]`, paths `[[x,y],...,"Z"]`, layers and resources by name, bytes as
  `{"base64": ...}`.
- `api` calls Krita as it is, with three guards. `Document.close` and
  `Window.close` are blocked. `saveAs`, `exportImage`, `setFileName` and
  `Node.save` need `"overwrite": true` to point at an existing file. Calls that
  read or write a file run in batch mode, so no options dialog can stall Krita.
  `save` still writes over the opened file.

**Upgrading from 2.x:** the recipe actions are gone, with the `diagram`,
`building`, `chart`, `page`, `comic` and `media` tools. Build the same results
from the actions above and `api`, or stay on the 2.0 release.

- Removed: `build_diagram`, `place_icon`, `list_icons`, `connect_shapes`,
  `update_connectors`, `annotate`, `label_diagram`, `redact`, `layout_check`,
  `check_contrast`, `check_palette`, `tile_preview`, `floor_plan`,
  `add_dimension`, `title_block`, `scale_bar`, `place_symbols`, `draw_run`,
  `takeoff`, `plot_chart`, `plot_function`, `math_figure`, `add_table`,
  `add_qr_code`, `storyboard_sheet`, `timeline`, `calendar_page`,
  `kanban_board`, `book_cover`, `contact_sheet`, `ad_set`, `manga_template`,
  `panel_layout`, `speech_balloon`, `effect_lines`, `screentone`, `render_clip`,
  `apply_look`, `add_glow`, `make_meme`, `export_sprite_sheet`,
  `export_slides`, `export_book`, `export_variants`, `colorways`.
- Moved: `flat_fill` is in `paint`; `import_animation` and `set_frame` are in
  `animation`.
- Connectors drawn by 2.x stay as ordinary shapes. They no longer follow the
  shapes they joined.

**Upgrading from 1.x:** every kept tool is now an action with the same name and
arguments. Relative file paths, deleting a locked layer and unknown blending
modes or filter values are refused.

### Things the actions do not do

- Video: `export_frames`, then run `ffmpeg` yourself.
- Liquify and adding single animation frames are not supported.
- While a Krita dialog is open, only `status`, `list_actions`, `inspect_dialog`
  and `answer_dialog` run. Native Windows file pickers cannot be driven.
- `paint_stroke` below 100% opacity and `perspective_layer` write pixels
  directly, so Krita cannot undo them: `checkpoint` first. Warp masks do not move
  with their layer.

### Addressing layers

Layers are reported in docker order, top first. Reference one by name
(`"Sky"`), path through groups (`"Background/Sky"`), index path (`"#0/#1"`), or
`"uuid:…"`. Omit it for the active layer. Listings return all of these, so
there's always an unambiguous way to name a layer.

### Vector shapes

`add_svg` maps one SVG pixel to one canvas pixel at any document resolution. An
unknown layer name creates that vector layer. A `<g>` arrives as one shape, so
give it an `id` to name it.

To fix part of a drawing, call `add_svg` with `replace: true` and only the
changed elements. A shape whose name matches an `id` is replaced where it sits,
new ids go on top, and every other shape is left alone. Hand edits to a replaced
shape are lost, so read it with `list_shapes` first. Replacements that are
hidden or have no size are refused; this is a safety net, not a full visibility
test (an element with `opacity="0"` is accepted). A locked layer refuses
`add_svg`.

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

</details>

<details>
<summary><b>Why it is built this way</b></summary>
<br>

### Why it's useful

An agent can't see what it's doing in most creative tools. Here it can:
`get_image` renders the canvas and hands back a PNG, so the agent draws, looks at
the result, notices the gradient banded or the reflection looks like a
staircase, and fixes it. That loop is the whole point.

It works on real Krita documents — your layers, your colour profiles, your
`.kra` files — not a sandbox.

### How it works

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

</details>

<details>
<summary><b>What this fork changes</b></summary>
<br>

**Krita itself, as raw tools**

- No ready-made recipes. Every action is one Krita utensil; the agent decides
  how to combine them.
- `api` calls any Krita scripting method on any Krita object.
- `run_python` runs any script inside Krita.

**Agent workflow**

- `start_krita` starts Krita and waits for the bridge, so an agent needs no
  manual step.
- `render` turns an `.svg` or `.kra` into PNG, `.kra` and other formats, with
  Krita open or closed.
- `add_svg`, `list_shapes`, `edit_text` and `remove_shapes` keep drawings as
  editable vector shapes.
- `add_svg` and `render` make `<use>`, `<symbol>` and inherited fonts survive
  Krita's SVG importer.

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

</details>

<details>
<summary><b>Things worth knowing and known issues</b></summary>
<br>

### Things worth knowing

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

### Known issue: closing documents can crash Krita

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

</details>

<details>
<summary><b>Troubleshooting</b></summary>
<br>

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

</details>

<details>
<summary><b>Testing and development</b></summary>
<br>

### Testing

```bash
python check.py                    # release gate: all tests in a fresh Krita
python mcp_server.py --selftest    # quick health check inside Krita
python test_mcp.py                 # full suite, 94 checks, needs Krita
python test_mcp.py -v              # ...printing every tool result
python test_fork.py                # SVG, token file and request handling
python test_schema.py              # tool argument schemas, no Krita needed
python test_api.py                 # the api tool, needs Krita
python test_diagram.py             # shapes, checkpoints, dialogs, needs Krita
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
python mcp_server.py --list-tools   # tools and their actions
python mcp_server.py --call status
python mcp_server.py --call draw --params-file commands.json
```

### Development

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
toolset.py                 groups the actions into the public tools
tools_<area>.py            action schemas, one file per family
test_<area>.py             live tests for that family
test_fork.py               offline tests for this fork's changes
install.ps1 / install.sh   install and enable the plugin
dev_reload.ps1             hot-reload during development
test_mcp.py                end-to-end suite over real JSON-RPC
stress_close.py            soak test for the close path
example_poster.py          worked example, and the client the examples share
example_banner.py          paints this README's banner
docs/make_demos.py         records the README GIFs
pykrita/
  krita_mcp.desktop        plugin manifest
  krita_mcp/
    __init__.py            registers the extension
    extension.py           lifetime, menu actions, settings
    httpserver.py          loopback HTTP, auth, discovery file, tracing
    mainthread.py          worker thread -> GUI thread hand-off
    ops.py                 the operations
    ops_api.py             any Krita scripting method
    ops_diagram.py         shape edits, checkpoints, frames and dialogs
    ops_art.py             brush, transform, filter and print operations
    ops_publish.py         slices, PDF, SVG, text and guides
    ops_paint.py           gradients, symmetry, offset and image comparison
    ops_studio.py          flat colouring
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

</details>

<details>
<summary><b>Platform support</b></summary>
<br>

This fork was tested on **Windows 11 with Krita 5.3.5**; upstream on Windows 10
with Krita 5.3.3. The Linux and macOS code paths are implemented — resource
folders, config locations, the installer — but have not been run there.

</details>

## License and credit

A fork of [SanSaSane/krita-mcp](https://github.com/SanSaSane/krita-mcp). [CC0 1.0 Universal](LICENSE) — public domain. Do whatever you like with it.

Not affiliated with Krita or any vendor named in the demos.
