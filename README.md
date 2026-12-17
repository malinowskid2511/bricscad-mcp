# bricscad-mcp

An open-source [Model Context Protocol](https://modelcontextprotocol.io) connector for **BricsCAD V26**.
Write what you want in plain language ("put all the door blocks on a DOORS layer", "dimension the outer
walls", "what's the area of this room?"). Claude looks at the drawing, works out what is there and
makes the changes. Each change is one undo step, so you can take it back with `U`.

![A fence construction drawing being built live in BricsCAD](docs/fence-build.gif)

*Fence with an underground cable crossing, drawn live through the connector: 739 steps in 44 seconds, with
hatches, dimensions, leaders, a bill of materials and a title block.*

> **Status: 0.1, early.** Tested live in BricsCAD V26.2 (pl_PL), with the read, draw, edit, LISP, command and undo
> checks in `server/tests/live_*.py`. The build finds BricsCAD V26 in any language automatically.

## How it works

```
Claude (Desktop or Code)
   │  MCP over stdio
   ▼
bricscad-mcp server (Python, /server)     – defines the tools Claude can use
   │  named pipe \\.\pipe\bricscad-mcp   – local only, never on the network
   ▼
BricsCadMcp.Plugin.dll (.NET, /plugin)   – runs inside BricsCAD and uses its API
   ▼
your drawing
```

The plug-in runs every request on BricsCAD's main thread. Changes to the drawing run inside an internal
`MCPEXEC` command, so each one is a single entry in BricsCAD's undo history.

## Tools Claude gets

| Purpose | Tools |
|---|---|
| Understand the drawing | `drawing_info`, `list_layers`, `list_blocks`, `list_entities` (filter by type, layer, or what's in view), `get_entities`, `get_selection` |
| See it | `screenshot` (drawing area or whole window), `zoom` |
| Change it | `create_or_update_layer`, `draw_line`, `draw_polyline`, `draw_circle`, `draw_arc`, `add_text`, `add_dimension`, `insert_block`, `set_properties`, `transform_entities` (move/rotate/scale/mirror, with copy), `erase_entities`, `undo` |
| Anything else | `run_command` (any BricsCAD command, waits until it finishes), `run_lisp` (any LISP, returns the value) |
| Watch it being built | `show_message` (progress notes in BricsCAD's command line), `set_live_mode` (pause after every change, e.g. 150 ms, so you can watch it appear) |

The view repaints after every change. To start every session in live mode, set the environment variable
`BRICSCAD_MCP_PACE_MS` (for example `150`) for the server. In Claude Desktop, that goes in an `"env"` block in the server's config.

`run_command` and `run_lisp` give Claude every BricsCAD command, so it can also use FILLET, OFFSET, HATCH, ARRAY,
layouts, plotting, 3D, BIM and Mechanical tools.

### Live mode

Claude can build a drawing so you watch it appear instead of having it show up all at once. It frames the view
first, builds in a sensible order (walls before doors, structure before labels) and writes a short progress note
to BricsCAD's command line at each phase, such as `[Claude] Elevation A: bay 3, pickets and rails`. Ask for it
("draw it slowly so I can watch") or turn it on for every session with `BRICSCAD_MCP_PACE_MS`.

If your BricsCAD layout hides the command line, press `Ctrl+9` to show it, or `F2` for the full history.

## Examples

Both scripts call the bridge with the same tools Claude uses. Open an empty drawing (mm) in BricsCAD and run them
from the repository folder.

### Construction detail: fence with an underground cable crossing

[`examples/fence_detail.py`](examples/fence_detail.py) draws an A1 sheet at 1:20:

- **Elevation A with section below ground**: four 2.5 m bays, SHS 80×80 posts, 96 pickets, rails, precast plinth
  boards in steel holders, Ø300 drilled-pier footings 1.0 m deep (below the frost line) on gravel, anchor bars
- **Cable crossing** between footings 3 and 4: a 400 × 900 trench that keeps 0.90 m clear of each footing, with
  sand bedding and cover, a Ø110 conduit with a YKY 5×6 cable and warning tape 0.25 m above it
- **Plan**, **section B-B** along the trench and **detail C** of the trench at 1:10
- Soil, concrete, gravel and sand hatches, 32 dimensions, levels, leaders, notes, a bill of materials and a title block

![Fence construction drawing](docs/fence-detail.png)

```powershell
server\.venv\Scripts\python.exe examples\fence_detail.py                  # watchable pace
server\.venv\Scripts\python.exe examples\fence_detail.py --record frames  # also save PNG frames for a GIF
```

### Floor plan: furnished house with garage

[`examples/house_plan.py`](examples/house_plan.py) draws a 20 × 12 m single-storey house with 3 bedrooms, a kitchen,
2 bathrooms, a wardrobe, 2 home offices and a garage. It includes walls, doors with swings, windows, furniture,
room names with areas and dimensions.

![House floor plan](docs/house-plan.png)

```powershell
server\.venv\Scripts\python.exe examples\house_plan.py --pace 120
```

## Requirements

- Windows 10/11, BricsCAD **V26 Pro** or higher (Lite can't load .NET plug-ins)
- [.NET SDK 8](https://dotnet.microsoft.com/download), to build the plug-in
- Python 3.10 or later
- Claude Desktop or Claude Code

## Setup

### 1. Build the plug-in

```powershell
cd plugin
dotnet build -c Release
```

If BricsCAD isn't in `C:\Program Files\Bricsys\BricsCAD V26 en_US`, add `-p:BricsCadDir="<your BricsCAD folder>"`.
The result is `plugin\bin\Release\BricsCadMcp.Plugin.dll`.

### 2. Load it in BricsCAD

Type `NETLOAD` and choose `BricsCadMcp.Plugin.dll`. The command line shows `[MCP] bridge started ...`.

To load it every time BricsCAD starts, run `APPLOAD` and add the DLL to the **Startup Suite**.

Commands: `MCPSTATUS` (is it running?), `MCPSTOP`, `MCPSTART`.

### 3. Install the MCP server

```powershell
cd server
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
```

### 4. Connect Claude

**Claude Desktop**: open *Settings → Developer → Edit Config* and add the server to `claude_desktop_config.json`.
Use your own path in the `command` value:

```json
{
  "mcpServers": {
    "bricscad": {
      "command": "C:\\path\\to\\bricscad-mcp\\server\\.venv\\Scripts\\bricscad-mcp.exe"
    }
  }
}
```

Restart Claude Desktop.

**Claude Code**: with the `claude` CLI installed, run:

```powershell
claude mcp add bricscad -- "C:\path\to\bricscad-mcp\server\.venv\Scripts\bricscad-mcp.exe"
```

Without the CLI (for example in the Claude desktop app's Code tab), put a `.mcp.json` file in the folder you open
sessions in:

```json
{ "mcpServers": { "bricscad": { "type": "stdio", "command": "C:\\path\\to\\bricscad-mcp\\server\\.venv\\Scripts\\bricscad-mcp.exe" } } }
```

Start a new session in that folder and approve the `bricscad` server when asked.

### 5. Try it

With a drawing open in BricsCAD, ask Claude:

- "Take a screenshot of my drawing and describe what you see."
- "Create a layer WALLS in red and move all lines on layer 0 to it."
- "Draw a 5000 x 3000 rectangle at 0,0 and dimension its sides."
- "The selected circles should all have radius 12.5."
- "Count the blocks in this drawing by name and put a table of them at the top right."

## Safety

- The pipe only accepts connections from this computer. A web page can't reach it, the way it could reach a local HTTP port.
- Every change is one undo step. You can also ask Claude to "undo that".
- Claude is told to ask before large or destructive changes. Save your drawing before big edits all the same.
- `run_lisp` and `run_command` can do anything you can do in BricsCAD. Only connect Claude sessions you trust.

## Troubleshooting

| Problem | Fix |
|---|---|
| "BricsCAD is not reachable" | Make sure BricsCAD is open, the plug-in is loaded (`MCPSTATUS`) and only one BricsCAD is running. |
| "BricsCAD is in the middle of a command" | Finish the command or press Esc in BricsCAD. |
| Changes time out | Click into the BricsCAD window once. If that doesn't help, set the environment variable `BRICSCAD_MCP_WRITE_MODE=direct` before starting BricsCAD. |
| Screenshot is black or shows other windows | Graphics acceleration can block window capture, and the fallback copies the screen. Keep BricsCAD uncovered and not minimized. |
| A command hangs | It is waiting for input. Press Esc in BricsCAD. Dialog commands need their dash version (`-LAYER`, `-INSERT`, ...). |

## Development

```powershell
cd server
.venv\Scripts\python.exe tests\test_end_to_end.py   # MCP client -> server -> mock BricsCAD plug-in
.venv\Scripts\python.exe tests\live_check.py        # real BricsCAD, read-only
.venv\Scripts\python.exe tests\live_write_check.py  # real BricsCAD, changes then undoes them
```

BricsCAD keeps a loaded plug-in DLL open, so close BricsCAD before rebuilding the plug-in.

`server/tests/mock_bricscad.py` speaks the same pipe protocol as the plug-in, so you can work on the server without BricsCAD.

### Bridge protocol

The client connects to `\\.\pipe\bricscad-mcp`, writes one line of JSON and reads one line back:

```
→ {"tool": "draw_line", "args": {"start": [0,0], "end": [10,0], "layer": "A"}}
← {"ok": true, "result": {"handle": "2A", "type": "LINE", ...}}
← {"ok": false, "error": "Missing required argument 'end'."}
```

To add a tool, add a function to `plugin/Tools.cs`, register it in `Tools.All`, and add a matching
`@mcp.tool()` in `server/bricscad_mcp/server.py`.

## License

MIT. See [LICENSE](LICENSE). BricsCAD is a trademark of Bricsys NV. This project is not affiliated with Bricsys.
