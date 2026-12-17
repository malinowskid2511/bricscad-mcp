"""End-to-end test: a real MCP client starts the server, which talks to the mock BricsCAD plug-in.

Run:  .venv\\Scripts\\python.exe tests\\test_end_to_end.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

sys.path.insert(0, str(Path(__file__).parent))
import mock_bricscad  # noqa: E402

PIPE = "bricscad-mcp-test"
EXPECTED_TOOLS = {
    "ping", "drawing_info", "list_layers", "list_blocks", "list_entities", "get_entities", "get_selection",
    "screenshot", "zoom", "create_or_update_layer", "draw_line", "draw_polyline", "draw_circle", "draw_arc",
    "add_text", "add_dimension", "insert_block", "set_properties", "transform_entities", "erase_entities",
    "run_command", "run_lisp", "undo", "show_message", "set_live_mode",
}


def text_of(result) -> str:
    return "\n".join(c.text for c in result.content if c.type == "text")


async def run(pipe_name: str) -> None:
    env = {**os.environ, "BRICSCAD_MCP_PIPE": rf"\\.\pipe\{pipe_name}"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "bricscad_mcp.server"], env=env)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
        await s.initialize()

        tools = {t.name for t in (await s.list_tools()).tools}
        missing = EXPECTED_TOOLS - tools
        assert not missing, f"missing tools: {missing}"
        print(f"ok  {len(tools)} tools listed")

        r = await s.call_tool("drawing_info", {})
        assert not r.isError and "mock.dwg" in text_of(r), text_of(r)
        print("ok  drawing_info")

        r = await s.call_tool("screenshot", {})
        images = [c for c in r.content if c.type == "image"]
        assert not r.isError and images and images[0].mimeType == "image/png", r
        print("ok  screenshot returns a PNG image")

        r = await s.call_tool("draw_line", {"start": [0, 0], "end": [100, 50], "layer": "Walls"})
        body = json.loads(text_of(r))
        assert body["handle"] == "2A" and body["layer"] == "Walls", body
        print("ok  draw_line")

        r = await s.call_tool("run_command", {"command": "_.ZOOM _E"})
        assert json.loads(text_of(r))["finished"] is True, text_of(r)
        print("ok  run_command waits for completion")

        r = await s.call_tool("run_lisp", {"expression": "(+ 40 2)"})
        assert json.loads(text_of(r))["value"] == "42", text_of(r)
        r = await s.call_tool("run_lisp", {"expression": "(boom)"})
        assert "bad argument" in json.loads(text_of(r))["error"], text_of(r)
        print("ok  run_lisp value and LISP error")

        r = await s.call_tool("show_message", {"text": "Drawing walls"})
        assert not r.isError and json.loads(text_of(r))["shown"] is True, text_of(r)
        print("ok  show_message")

        r = await s.call_tool("set_live_mode", {"pace_ms": 400})
        assert json.loads(text_of(r))["pace_ms"] == 400, text_of(r)
        t = time.monotonic()
        await s.call_tool("draw_line", {"start": [0, 0], "end": [1, 0]})
        slow = time.monotonic() - t
        await s.call_tool("drawing_info", {})  # reads are never paced
        await s.call_tool("set_live_mode", {"pace_ms": 0})
        t = time.monotonic()
        await s.call_tool("draw_line", {"start": [0, 0], "end": [1, 0]})
        fast = time.monotonic() - t
        assert slow >= 0.4 and fast < 0.3, (slow, fast)
        print(f"ok  set_live_mode paces changes ({slow:.2f}s at 400 ms, {fast:.2f}s at 0)")

        r = await s.call_tool("list_blocks", {})  # unknown to the mock -> error from "BricsCAD"
        assert r.isError and "Unknown tool" in text_of(r), text_of(r)
        print("ok  plug-in errors reach Claude as tool errors")


async def run_without_bricscad() -> None:
    env = {**os.environ, "BRICSCAD_MCP_PIPE": r"\\.\pipe\bricscad-mcp-nobody-home"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "bricscad_mcp.server"], env=env)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
        await s.initialize()
        r = await s.call_tool("ping", {})
        assert r.isError and "NETLOAD" in text_of(r), text_of(r)
        print("ok  clear message when BricsCAD is not running")


if __name__ == "__main__":
    ready = threading.Event()
    threading.Thread(target=mock_bricscad.serve, args=(PIPE, ready), daemon=True).start()
    ready.wait(5)
    asyncio.run(run(PIPE))
    asyncio.run(run_without_bricscad())
    print("ALL PASSED")
