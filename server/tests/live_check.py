"""Read-only check against a real BricsCAD with the plug-in loaded. Changes nothing in the drawing.

Run:  .venv\\Scripts\\python.exe tests\\live_check.py
"""

from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bricscad_mcp import bridge  # noqa: E402

out = Path(__file__).parent / "live_screenshot.png"

for tool, args in [
    ("ping", {}),
    ("drawing_info", {}),
    ("list_layers", {}),
    ("list_entities", {"limit": 5, "in_view": True}),
    ("get_selection", {}),
    ("screenshot", {"max_width": 1200}),
]:
    try:
        r = bridge.call(tool, args)
    except Exception as e:  # noqa: BLE001
        print(f"FAIL {tool}: {e}")
        continue
    if tool == "screenshot":
        out.write_bytes(base64.b64decode(r.pop("png_base64")))
        r["saved_to"] = str(out)
    text = json.dumps(r, ensure_ascii=False)
    print(f"ok   {tool}: {text[:400]}{'...' if len(text) > 400 else ''}")
