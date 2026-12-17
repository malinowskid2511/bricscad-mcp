"""bricscad-mcp: an MCP server that lets Claude see, understand and edit the drawing open in BricsCAD.

Claude starts this program (stdio). Every tool forwards to the BricsCAD plug-in through bridge.call().
"""

from __future__ import annotations

import asyncio
import base64
import os
import time
from pathlib import Path
from typing import Any, Literal

import anyio
from mcp.server.fastmcp import FastMCP, Image

from . import bridge

INSTRUCTIONS = """\
You are connected to BricsCAD, a DWG CAD program, through the drawing the user has open.

How to work:
1. Look before you change anything: call drawing_info (units, layers in use, extents) and screenshot
   (what the user sees). Use list_entities / get_selection / get_entities for exact geometry.
2. Entities are identified by their handle (a hex string such as "2F3"). Coordinates are world (WCS)
   coordinates in drawing units; angles are in degrees, counter-clockwise from the X axis.
3. Prefer the specific tools (draw_*, add_*, set_properties, transform_entities, erase_entities).
   Each call is one undo step in BricsCAD, so the user can press U to take it back.
4. For anything else use run_command (any BricsCAD command) or run_lisp (any LISP expression).
   Command input must be complete: use the dash versions of commands that open dialogs
   (-LAYER, -INSERT, -HATCH, -PLOT ...), and give every answer the command asks for.
5. After changing the drawing, check the result (screenshot or list_entities) and tell the user what changed.
6. If the user's request is ambiguous or would delete or change a lot, describe the plan and ask first.
7. The user watches BricsCAD while you work. For anything with many steps (a floor plan, a part, a layout):
   zoom to the area you will work in first, build in a logical order (walls, openings, doors, furniture,
   labels, dimensions) and call show_message at the start of each phase so they can follow along.
   If they want to watch it slowly, use set_live_mode.
"""

mcp = FastMCP("bricscad", instructions=INSTRUCTIONS)

Point = list[float]
"""[x, y] or [x, y, z] in drawing units."""


WRITE_TOOLS = {
    "create_or_update_layer", "draw_line", "draw_polyline", "draw_circle", "draw_arc", "add_text",
    "add_dimension", "insert_block", "set_properties", "transform_entities", "erase_entities",
}

# Pause after each change so the user can watch the drawing being built (0 = full speed).
_pace_seconds = max(0.0, float(os.environ.get("BRICSCAD_MCP_PACE_MS", "0") or 0) / 1000)


async def _call(tool: str, **args: Any) -> Any:
    result = await anyio.to_thread.run_sync(lambda: bridge.call(tool, args))
    if _pace_seconds and tool in WRITE_TOOLS:
        await asyncio.sleep(_pace_seconds)
    return result


async def _wait_for(path: str, timeout: float) -> bool:
    end = time.monotonic() + timeout
    p = Path(path)
    while time.monotonic() < end:
        if p.exists():
            return True
        await asyncio.sleep(0.1)
    return False


def _remove(*paths: str | None) -> None:
    for p in paths:
        if p:
            Path(p).unlink(missing_ok=True)


# ============================================================================ understand


@mcp.tool()
async def drawing_info() -> dict:
    """Overview of the open drawing: file, units, current layer and space, extents, entity counts by type,
    the current view and whether a command is running. Call this first."""
    return await _call("drawing_info")


@mcp.tool()
async def list_layers() -> dict:
    """All layers with color, linetype and on/frozen/locked state, and which one is current."""
    return await _call("list_layers")


@mcp.tool()
async def list_blocks() -> dict:
    """Block definitions in the drawing, with their attribute tags and how many times each is inserted."""
    return await _call("list_blocks")


@mcp.tool()
async def list_entities(
    types: list[str] | None = None,
    layers: list[str] | None = None,
    in_view: bool = False,
    limit: int = 200,
    offset: int = 0,
    detail: bool = False,
) -> dict:
    """Entities in the current space (model or paper), with handle, type, layer, color and geometry.

    types: DXF names to keep, e.g. ["LINE", "LWPOLYLINE", "CIRCLE", "TEXT", "MTEXT", "INSERT", "DIMENSION", "HATCH"].
    layers: layer names to keep.
    in_view: only entities visible in the current view (what the user is looking at).
    limit / offset: page through large drawings (limit max 2000); 'more' in the result says if there are more.
    detail: include every polyline vertex and all block attributes.
    """
    return await _call(
        "list_entities", types=types, layers=layers, in_view=in_view, limit=limit, offset=offset, detail=detail
    )


@mcp.tool()
async def get_entities(handles: list[str]) -> dict:
    """Full details of specific entities, by handle."""
    return await _call("get_entities", handles=handles)


@mcp.tool()
async def get_selection(detail: bool = True) -> dict:
    """The entities the user has selected in BricsCAD right now (empty if nothing is selected).
    Use this when the user says "this", "these" or "the selected ...". """
    return await _call("get_selection", detail=detail)


# ============================================================================ see


@mcp.tool()
async def screenshot(area: Literal["drawing", "window"] = "drawing", max_width: int = 1600) -> list:
    """A picture of what the user sees in BricsCAD.

    area: "drawing" = the drawing window only; "window" = the whole BricsCAD window with ribbon and panels.
    max_width: longest side of the image in pixels.
    """
    r = await _call("screenshot", area=area, max_width=max_width)
    image = Image(data=base64.b64decode(r["png_base64"]), format="png")
    return [image, f"BricsCAD {r['area']} {r['width']}x{r['height']} px (captured by {r['method']})."]


@mcp.tool()
async def zoom(
    mode: Literal["extents", "window", "entities", "center"] = "extents",
    corner1: Point | None = None,
    corner2: Point | None = None,
    handles: list[str] | None = None,
    center: Point | None = None,
    height: float | None = None,
    padding: float = 0.05,
) -> dict:
    """Change what the user sees.

    extents: the whole drawing. window: the box corner1..corner2. entities: fit the given handles.
    center: center the view on 'center' showing 'height' drawing units vertically.
    padding: extra margin as a fraction of the size (0.05 = 5% on each side).
    """
    return await _call(
        "zoom", mode=mode, corner1=corner1, corner2=corner2, handles=handles, center=center, height=height, padding=padding
    )


# ============================================================================ change

_COMMON = """
    Optional on every drawing tool: layer (created if missing), color ("ByLayer", "ByBlock", "red", 1-255 or "r,g,b"),
    linetype (e.g. "DASHED", "CENTER"; loaded if needed), linetype_scale."""


def _doc(extra: str):
    def deco(f):
        f.__doc__ = (f.__doc__ or "") + extra
        return f

    return deco


@mcp.tool()
async def create_or_update_layer(
    name: str,
    color: str | None = None,
    linetype: str | None = None,
    description: str | None = None,
    on: bool | None = None,
    frozen: bool | None = None,
    locked: bool | None = None,
    make_current: bool = False,
) -> dict:
    """Create a layer, or change an existing one (only the arguments you give are changed).
    make_current: new entities drawn by the user go on this layer."""
    return await _call(
        "create_or_update_layer", name=name, color=color, linetype=linetype, description=description,
        on=on, frozen=frozen, locked=locked, make_current=make_current,
    )


@mcp.tool()
@_doc(_COMMON)
async def draw_line(
    start: Point, end: Point, layer: str | None = None, color: str | None = None,
    linetype: str | None = None, linetype_scale: float | None = None,
) -> dict:
    """Draw a straight line from start to end."""
    return await _call("draw_line", start=start, end=end, layer=layer, color=color, linetype=linetype, linetype_scale=linetype_scale)


@mcp.tool()
@_doc(_COMMON)
async def draw_polyline(
    points: list[Point], closed: bool = False, bulges: list[float] | None = None, width: float = 0,
    layer: str | None = None, color: str | None = None, linetype: str | None = None, linetype_scale: float | None = None,
) -> dict:
    """Draw a 2D polyline through points (use closed=true for rectangles and other closed shapes).
    bulges: optional arc bulge per vertex (0 = straight, 1 = semicircle, tan(angle/4)). width: constant width."""
    return await _call(
        "draw_polyline", points=points, closed=closed, bulges=bulges, width=width,
        layer=layer, color=color, linetype=linetype, linetype_scale=linetype_scale,
    )


@mcp.tool()
@_doc(_COMMON)
async def draw_circle(
    center: Point, radius: float, layer: str | None = None, color: str | None = None,
    linetype: str | None = None, linetype_scale: float | None = None,
) -> dict:
    """Draw a circle."""
    return await _call("draw_circle", center=center, radius=radius, layer=layer, color=color, linetype=linetype, linetype_scale=linetype_scale)


@mcp.tool()
@_doc(_COMMON)
async def draw_arc(
    center: Point, radius: float, start_angle: float, end_angle: float, layer: str | None = None,
    color: str | None = None, linetype: str | None = None, linetype_scale: float | None = None,
) -> dict:
    """Draw an arc counter-clockwise from start_angle to end_angle (degrees)."""
    return await _call(
        "draw_arc", center=center, radius=radius, start_angle=start_angle, end_angle=end_angle,
        layer=layer, color=color, linetype=linetype, linetype_scale=linetype_scale,
    )


@mcp.tool()
@_doc(_COMMON)
async def add_text(
    text: str, position: Point, height: float | None = None, rotation: float = 0, width: float = 0,
    justify: Literal["TL", "TC", "TR", "ML", "MC", "MR", "BL", "BC", "BR"] = "TL", style: str | None = None,
    layer: str | None = None, color: str | None = None,
) -> dict:
    """Add multiline text (MTEXT). position is the justify point; height in drawing units (default: TEXTSIZE);
    width 0 = no wrapping; rotation in degrees. Use \\P inside text for a new paragraph."""
    return await _call(
        "add_text", text=text, position=position, height=height, rotation=rotation, width=width,
        justify=justify, style=style, layer=layer, color=color,
    )


@mcp.tool()
@_doc(_COMMON)
async def add_dimension(
    point1: Point, point2: Point, dim_line_point: Point,
    kind: Literal["aligned", "horizontal", "vertical", "rotated"] = "aligned",
    rotation: float | None = None, text: str | None = None, layer: str | None = None, color: str | None = None,
) -> dict:
    """Add a linear dimension measuring point1..point2, with the dimension line passing through dim_line_point.
    rotation (degrees) is for kind="rotated". text overrides the measured value ("<>" = measured value)."""
    return await _call(
        "add_dimension", point1=point1, point2=point2, dim_line_point=dim_line_point, kind=kind,
        rotation=rotation, text=text, layer=layer, color=color,
    )


@mcp.tool()
@_doc(_COMMON)
async def insert_block(
    name: str, position: Point, scale: float = 1, rotation: float = 0,
    attributes: dict[str, str] | None = None, layer: str | None = None, color: str | None = None,
) -> dict:
    """Insert a block defined in this drawing (see list_blocks). attributes: {"TAG": "value"}.
    To insert a block from another DWG file, use run_command with -INSERT."""
    return await _call(
        "insert_block", name=name, position=position, scale=scale, rotation=rotation,
        attributes=attributes, layer=layer, color=color,
    )


@mcp.tool()
async def set_properties(
    handles: list[str],
    layer: str | None = None,
    color: str | None = None,
    linetype: str | None = None,
    linetype_scale: float | None = None,
    text: str | None = None,
    height: float | None = None,
    radius: float | None = None,
    attributes: dict[str, str] | None = None,
) -> dict:
    """Change properties of existing entities. Only the arguments you give are changed.
    text: new content for TEXT, MTEXT, attributes or a dimension override. height: text height.
    radius: circles and arcs. attributes: block attribute values {"TAG": "value"}."""
    return await _call(
        "set_properties", handles=handles, layer=layer, color=color, linetype=linetype,
        linetype_scale=linetype_scale, text=text, height=height, radius=radius, attributes=attributes,
    )


@mcp.tool()
async def transform_entities(
    handles: list[str],
    operation: Literal["move", "rotate", "scale", "mirror"],
    copy: bool = False,
    vector: Point | None = None,
    from_point: Point | None = None,
    to_point: Point | None = None,
    base_point: Point | None = None,
    angle: float | None = None,
    factor: float | None = None,
    point1: Point | None = None,
    point2: Point | None = None,
) -> dict:
    """Move, rotate, scale or mirror entities. copy=true leaves the originals and transforms copies.

    move: vector [dx, dy(, dz)] or from_point + to_point.
    rotate: base_point + angle (degrees, counter-clockwise).
    scale: base_point + factor.
    mirror: the mirror line point1..point2 (use copy=true to keep the original, like MIRROR).
    """
    return await _call(
        "transform_entities", handles=handles, operation=operation, copy=copy, vector=vector,
        from_point=from_point, to_point=to_point, base_point=base_point, angle=angle, factor=factor,
        point1=point1, point2=point2,
    )


@mcp.tool()
async def erase_entities(handles: list[str]) -> dict:
    """Delete entities. Tell the user what you are deleting; it can be undone with undo."""
    return await _call("erase_entities", handles=handles)


# ============================================================================ anything else


@mcp.tool()
async def run_command(command: str, timeout_seconds: float = 30) -> dict:
    """Run any BricsCAD command line input and wait until it finishes. Use for things the other tools don't cover
    (FILLET, OFFSET, HATCH, ARRAY, PURGE, AUDIT, layouts, plotting, 3D modelling, BIM, Mechanical...).

    Rules: prefix commands with "_." (e.g. "_.-LAYER") so they work in any language; separate inputs with a space
    or newline; a newline (or space) is Enter. Use dash versions of commands that open dialogs. Supply every
    answer the command needs: a command left waiting for input would receive the next input meant for something else.
    Selecting entities by handle: use (handent "2F3") inside run_lisp, or pass a point / "_L" (last) / "_ALL".
    Example: "_.OFFSET 10 (handent \\"2F3\\") 0,100 \\n" offsets that entity by 10 toward 0,100.
    The whole input is one undo step.
    """
    r = await _call("run_command", command=command)
    finished = await _wait_for(r["done_file"], timeout_seconds)
    _remove(r["done_file"])
    if not finished:
        return {
            "finished": False,
            "note": "The command did not finish in time. It may be waiting for input or a dialog may be open; "
            "check with a screenshot. The user can press Esc in BricsCAD.",
        }
    return {"finished": True, "note": "Done. Check the result with screenshot or list_entities."}


@mcp.tool()
async def run_lisp(expression: str, timeout_seconds: float = 30) -> dict:
    """Evaluate LISP (BricsCAD's AutoLISP-compatible LISP, with vl-/vla- functions) and return the value of the last
    expression, as LISP prints it. Several expressions are allowed. Good for queries and for batch changes, e.g.
    (sslength (ssget "_X" '((0 . "LINE")))) or (command "_.FILLET" (handent "2A") (handent "2B")).
    The whole evaluation is one undo step."""
    r = await _call("run_lisp", expression=expression)
    finished = await _wait_for(r["done_file"], timeout_seconds)
    result_path = Path(r["result_file"])
    value = result_path.read_text(encoding="utf-8", errors="replace").strip() if result_path.exists() else None
    _remove(r["done_file"], r["result_file"])
    if not finished:
        return {"finished": False, "note": "LISP did not finish in time (it may be waiting for input)."}
    if value is not None and value.startswith("LISP-ERROR: "):
        return {"finished": True, "error": value[len("LISP-ERROR: "):]}
    return {"finished": True, "value": value}


@mcp.tool()
async def undo(steps: int = 1) -> dict:
    """Undo the last steps in BricsCAD (each tool call that changed the drawing is one step)."""
    if steps < 1:
        raise ValueError("steps must be at least 1")
    r = await _call("run_command", command=f"_.UNDO {int(steps)}\n", undo_group=False)
    finished = await _wait_for(r["done_file"], 30)
    _remove(r["done_file"])
    return {"finished": finished, "undone_steps": steps}


@mcp.tool()
async def show_message(text: str) -> dict:
    """Show a short progress note in BricsCAD's command line, e.g. "Drawing exterior walls".
    Use it at the start of each phase of a multi-step job so the user can follow what you are doing."""
    return await _call("message", text=text)


@mcp.tool()
async def set_live_mode(pace_ms: int = 150) -> dict:
    """Slow down drawing so the user can watch it being built: pause pace_ms milliseconds after every change.
    100-300 is good for watching; 0 turns it off (full speed). Stays on for this session."""
    global _pace_seconds
    _pace_seconds = max(0, min(int(pace_ms), 5000)) / 1000
    return {"pace_ms": int(_pace_seconds * 1000)}


@mcp.tool()
async def ping() -> dict:
    """Check that BricsCAD and the plug-in are reachable."""
    return await _call("ping")


def main() -> None:
    bridge.RUNS_DIR.mkdir(parents=True, exist_ok=True)
    mcp.run()


if __name__ == "__main__":
    main()
