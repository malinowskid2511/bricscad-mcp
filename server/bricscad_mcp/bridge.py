"""Talks to the BricsCAD plug-in over the local named pipe \\\\.\\pipe\\bricscad-mcp.

One request per connection: write a line of JSON {"tool", "args"}, read a line of JSON back.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

PIPE_PATH = os.environ.get("BRICSCAD_MCP_PIPE", r"\\.\pipe\bricscad-mcp")
RUNS_DIR = Path.home() / ".bricscad-mcp" / "runs"


class BridgeError(RuntimeError):
    """BricsCAD could not be reached, or it reported an error."""


NOT_RUNNING = (
    "BricsCAD is not reachable. Open BricsCAD V26, load the plug-in with NETLOAD "
    "(BricsCadMcp.Plugin.dll) and, if needed, type MCPSTART."
)


def call(tool: str, args: dict[str, Any] | None = None, connect_timeout: float = 10.0) -> Any:
    """Send one tool call to the plug-in and return its result (raises BridgeError on failure)."""
    payload = json.dumps(
        {"tool": tool, "args": {k: v for k, v in (args or {}).items() if v is not None}},
        ensure_ascii=False,
    ).encode("utf-8") + b"\n"

    start = time.monotonic()
    deadline = start + connect_timeout
    while True:
        try:
            pipe = open(PIPE_PATH, "r+b", buffering=0)  # noqa: SIM115
            break
        except FileNotFoundError:
            # Between two calls the plug-in briefly has no pipe open; only give up if it stays missing.
            if time.monotonic() - start > 2.0:
                raise BridgeError(NOT_RUNNING) from None
            time.sleep(0.02)
        except OSError:
            # The pipe exists but is busy with another call: wait for it.
            if time.monotonic() > deadline:
                raise BridgeError("BricsCAD is busy with another request. Try again.") from None
            time.sleep(0.05)

    with pipe:
        pipe.write(payload)
        chunks: list[bytes] = []
        while True:
            chunk = pipe.read(1 << 16)
            if not chunk:
                break
            chunks.append(chunk)
            if chunk.endswith(b"\n"):
                break

    raw = b"".join(chunks).strip()
    if not raw:
        raise BridgeError("BricsCAD closed the connection without an answer.")
    reply = json.loads(raw.decode("utf-8"))
    if not reply.get("ok"):
        raise BridgeError(reply.get("error") or "Unknown error in BricsCAD.")
    return reply.get("result")
