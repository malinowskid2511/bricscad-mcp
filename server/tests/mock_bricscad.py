"""A stand-in for the BricsCAD plug-in: serves the same named-pipe protocol with canned answers.

Lets the MCP server be tested without BricsCAD:  python tests/mock_bricscad.py  [pipe name]
"""

from __future__ import annotations

import _winapi
import base64
import json
import struct
import sys
import threading
import zlib
from pathlib import Path

RUNS = Path.home() / ".bricscad-mcp" / "runs"


def tiny_png(w: int = 4, h: int = 3) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    raw = b"".join(b"\x00" + b"\x20\x60\xa0" * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def answer(tool: str, args: dict) -> dict:
    RUNS.mkdir(parents=True, exist_ok=True)
    if tool == "ping":
        return {"pong": True, "plugin_version": "mock"}
    if tool == "drawing_info":
        return {"document": "mock.dwg", "units": "millimeters", "entity_count": 2,
                "entities_by_type": {"LINE": 1, "CIRCLE": 1}, "current_layer": "0"}
    if tool == "screenshot":
        return {"png_base64": base64.b64encode(tiny_png()).decode(), "width": 4, "height": 3,
                "area": "drawing", "method": "mock"}
    if tool == "draw_line":
        return {"handle": "2A", "type": "LINE", "layer": args.get("layer", "0"),
                "start": args["start"], "end": args["end"]}
    if tool == "message":
        return {"shown": True}
    if tool == "run_command":
        done = RUNS / "mock-cmd.done"
        done.write_text("done")
        return {"queued": True, "done_file": str(done), "echo": args}
    if tool == "run_lisp":
        out, done = RUNS / "mock-lisp.txt", RUNS / "mock-lisp.done"
        out.write_text("LISP-ERROR: bad argument type" if "boom" in args["expression"] else "42")
        done.write_text("done")
        return {"queued": True, "result_file": str(out), "done_file": str(done)}
    raise ValueError(f"Unknown tool '{tool}'.")


def serve(pipe_name: str, ready: threading.Event | None = None) -> None:
    path = rf"\\.\pipe\{pipe_name}"
    while True:
        h = _winapi.CreateNamedPipe(
            path, _winapi.PIPE_ACCESS_DUPLEX,
            0,  # PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT (all zero)
            1, 1 << 16, 1 << 16, 0, _winapi.NULL)
        if ready:
            ready.set()
        try:
            _winapi.ConnectNamedPipe(h, False)
            buf = b""
            while not buf.endswith(b"\n"):
                data, _ = _winapi.ReadFile(h, 1 << 16)
                buf += data
            req = json.loads(buf)
            try:
                reply = {"ok": True, "result": answer(req["tool"], req.get("args", {}))}
            except Exception as e:  # noqa: BLE001
                reply = {"ok": False, "error": str(e)}
            _winapi.WriteFile(h, json.dumps(reply).encode() + b"\n")
            try:
                _winapi.ReadFile(h, 1)  # wait until the client has read and closed
            except OSError:
                pass
        finally:
            _winapi.CloseHandle(h)


if __name__ == "__main__":
    serve(sys.argv[1] if len(sys.argv) > 1 else "bricscad-mcp")
