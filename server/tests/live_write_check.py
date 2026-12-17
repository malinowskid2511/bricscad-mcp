"""Write-path check against a real BricsCAD. Every change it makes is undone or erased again,
so the drawing ends with the same entities it started with.

Run:  .venv\\Scripts\\python.exe tests\\live_write_check.py
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bricscad_mcp import bridge, server  # noqa: E402


def handles() -> set[str]:
    return {e["handle"] for e in bridge.call("list_entities", {"limit": 2000})["entities"]}


async def main() -> None:
    start = handles()
    try:
        # 1. a tool change, then reads, then undo(1) must remove exactly that change
        h = bridge.call("draw_line", {"start": [0, 0], "end": [500, 250], "color": "red"})["handle"]
        assert handles() == start | {h}
        bridge.call("drawing_info")
        bridge.call("get_entities", {"handles": [h]})
        bridge.call("screenshot", {"max_width": 400})
        await server.undo(1)
        assert handles() == start, "undo(1) after draw_line + reads did not remove the line"
        print("ok   draw_line, reads, undo(1) removes the line")

        # 2. LISP returns values (model space only)
        r = await server.run_lisp('(if (setq ss (ssget "_X" (list (cons 410 "Model")))) (sslength ss) 0)')
        assert r.get("value") == str(len(start)), r
        print(f"ok   run_lisp counted {r['value']} entities")

        # 3. a BricsCAD command, then undo(1)
        r = await server.run_command("_.LINE 0,0 -300,0 \n")
        assert r["finished"], r
        new = handles() - start
        assert len(new) == 1, f"LINE should add one entity, added {new}"
        await server.undo(1)
        assert handles() == start, "undo(1) after run_command did not remove the LINE"
        print("ok   run_command LINE, undo(1) removes it")

        # 4. transform with copy, set_properties, erase
        a = bridge.call("draw_circle", {"center": [0, 0], "radius": 50, "color": "green"})["handle"]
        copy = bridge.call("transform_entities", {"handles": [a], "operation": "move", "vector": [200, 0], "copy": True})
        b = copy["entities"][0]["handle"]
        bridge.call("set_properties", {"handles": [b], "radius": 75, "color": "blue"})
        got = bridge.call("get_entities", {"handles": [b]})["entities"][0]
        assert got["radius"] == 75 and got["center"][0] == 200, got
        bridge.call("erase_entities", {"handles": [a, b]})
        assert handles() == start
        print("ok   draw_circle, copy-move, set_properties, erase")
    finally:
        leftover = handles() - start
        if leftover:
            bridge.call("erase_entities", {"handles": sorted(leftover)})
            print(f"cleaned up {sorted(leftover)}")


asyncio.run(main())
print("ALL LIVE WRITE CHECKS PASSED")
