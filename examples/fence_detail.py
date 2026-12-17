"""Example: detailed construction drawing of a fence with an underground cable crossing, drawn live in BricsCAD
through the bricscad-mcp tools.

Sheet A1 at 1:20 (model space in mm):
  - Elevation A with section below ground: 4 bays of 2.5 m, steel posts, pickets, rails, precast plinth boards,
    drilled-pier footings below the frost line on gravel, anchor bars
  - Cable crossing between footings 3 and 4: trench 400 x 900, sand bedding, conduit, cable, warning tape
  - Plan, section B-B along the trench, detail C of the trench at 1:10
  - Notes, bill of materials, title block

Run (BricsCAD open with the plug-in loaded, an empty drawing in mm):
    server\\.venv\\Scripts\\python.exe examples\\fence_detail.py                  # watchable pace
    server\\.venv\\Scripts\\python.exe examples\\fence_detail.py --record frames  # also save frames for a GIF
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from bricscad_mcp import bridge, server  # noqa: E402

PACE = 0.04
RECORD: Path | None = None
SNAP_EVERY = 8
CALLS = WRITES = FRAMES = 0


# ============================================================================ connector helpers

def snap(force: bool = False):
    global FRAMES
    if RECORD and (force or WRITES % SNAP_EVERY == 0):
        r = bridge.call("screenshot", {"area": "drawing", "max_width": 1100})
        (RECORD / f"frame_{FRAMES:04d}.png").write_bytes(base64.b64decode(r["png_base64"]))
        FRAMES += 1


def call(tool: str, **args):
    global CALLS, WRITES
    CALLS += 1
    r = bridge.call(tool, args)
    if tool in server.WRITE_TOOLS:
        WRITES += 1
        if PACE:
            time.sleep(PACE)
        snap()
    return r


def say(text: str):
    print("  ", text)
    try:
        bridge.call("message", {"text": text})
    except bridge.BridgeError:
        pass
    snap(force=True)


def lisp(expr: str) -> str | None:
    r = asyncio.run(server.run_lisp(expr))
    if r.get("error"):
        raise RuntimeError(f"LISP error: {r['error']} in {expr[:120]}")
    return r.get("value")


def hatch(handles: list[str], pattern: str, scale: float = 10, angle: float = 0, layer: str = "F-HATCH"):
    """Hatch the closed boundaries (first = outer, others = islands) through BricsCAD's -HATCH command."""
    global WRITES
    sel = " ".join(f'(handent "{h}")' for h in handles)
    props = "" if pattern == "SOLID" else f"{scale} {angle} "
    lisp(f'(setq mcp:ol (getvar "CLAYER")) (setvar "CLAYER" "{layer}") '
         f'(command "_.-HATCH" "_P" "{pattern}" {props}"_S" {sel} "" "") (setvar "CLAYER" mcp:ol) T')
    WRITES += 1
    snap()


def H(result) -> str:
    return result["handle"]


def rect(x1, y1, x2, y2, layer, **kw) -> str:
    return H(call("draw_polyline", points=[[x1, y1], [x2, y1], [x2, y2], [x1, y2]], closed=True, layer=layer, **kw))


def poly(pts, layer, closed=False, **kw) -> str:
    return H(call("draw_polyline", points=[list(p) for p in pts], closed=closed, layer=layer, **kw))


def line(x1, y1, x2, y2, layer, **kw) -> str:
    return H(call("draw_line", start=[x1, y1], end=[x2, y2], layer=layer, **kw))


def circle(x, y, r, layer, **kw) -> str:
    return H(call("draw_circle", center=[x, y], radius=r, layer=layer, **kw))


def text(x, y, s, h=50, layer="F-TEXT", justify="ML", width=0):
    call("add_text", text=s, position=[x, y], height=h, justify=justify, layer=layer, width=width)


def label(px, py, tx, ty, s, h=50, right=None):
    """Leader: dot at the feature, line to the text, text beside the line end (right of it by default)."""
    circle(px, py, 12, "F-TEXT")
    line(px, py, tx, ty, "F-TEXT")
    if right is None:
        right = tx >= px
    text(tx + (25 if right else -25), ty, s, h=h, justify="ML" if right else "MR")


def dim(p1, p2, at, kind="horizontal", txt=None):
    call("add_dimension", kind=kind, point1=list(p1), point2=list(p2), dim_line_point=list(at), text=txt, layer="F-DIMS")


def break_line(x, y_top, y_bot, layer="F-GROUND"):
    m = (y_top + y_bot) / 2
    poly([(x, y_top), (x, m + 60), (x - 60, m + 20), (x + 60, m - 20), (x, m - 60), (x, y_bot)], layer)


def level(x, y, s):
    poly([(x, y), (x - 45, y + 70), (x + 45, y + 70)], "F-TEXT", closed=True)
    text(x + 70, y + 70, s, h=50)


def title(x, y, s, h=100):
    text(x, y, s, h=h, justify="BL")
    line(x, y - 30, x + len(s) * h * 0.62, y - 30, "F-TEXT")


# ============================================================================ geometry (mm)

POSTS = [0, 2500, 5000, 7500, 10000]
PIER_R, PIER_D, GRAVEL_T, EMBED = 150, 1000, 100, 650
POST_W, POST_TOP = 80, 1850
PICKET_W, PITCH, PICKET_Y = 40, 100, (300, 1800)
RAILS_Y = [(400, 440), (1600, 1640)]
BOARD_H = 250
SOIL_BOTTOM = -1300
# cable crossing in bay 3 (between posts at 5000 and 7500)
TR_X1, TR_X2, TR_BOT = 6050, 6450, -900
SAND_BED_TOP, SAND_TOP, TAPE_Y = -800, -590, -440
CON_C, CON_R, CON_RI = -745, 55, 50
CAB_R = 12
CAB_C = CON_C - CON_RI + CAB_R

LAYERS = {
    "F-FRAME": "7", "F-POST": "4", "F-INFILL": "7", "F-PLINTH": "8", "F-FOUND": "9", "F-GROUND": "7",
    "F-HATCH": "8", "F-HATCH-SOIL": "33", "F-HATCH-SAND": "41", "F-ELEC": "6", "F-TAPE": "1",
    "F-HIDDEN": "8", "F-AXIS": "2", "F-BEYOND": "8", "F-TEXT": "2", "F-DIMS": "3",
}


def bays():
    return list(zip(POSTS, POSTS[1:]))


def pickets(xa):
    clear = (xa + POST_W / 2, xa + 2500 - POST_W / 2)
    n = 24
    start = clear[0] + ((clear[1] - clear[0]) - ((n - 1) * PITCH + PICKET_W)) / 2
    return [start + i * PITCH for i in range(n)], clear


# ============================================================================ views

def setup():
    say("Fence with cable crossing: setting up layers and the A1 sheet (1:20)")
    for name, color in LAYERS.items():
        call("create_or_update_layer", name=name, color=color)
    rect(-1200, -8200, 15620, 3680, "F-FRAME")
    rect(-800, -7800, 15220, 3280, "F-FRAME", width=20)


def elevation():
    say("Elevation A: ground line, posts and caps")
    poly([(-700, 0), (10900, 0)], "F-GROUND", width=12)
    for x in POSTS:
        rect(x - POST_W / 2, 0, x + POST_W / 2, POST_TOP, "F-POST")
        rect(x - 50, POST_TOP, x + 50, POST_TOP + 20, "F-POST")

    say("Elevation A: plinth boards in steel holders")
    for xa, xb in bays():
        rect(xa + 40, 0, xa + 60, BOARD_H, "F-POST")              # holder flanges
        rect(xb - 60, 0, xb - 40, BOARD_H, "F-POST")
        b = rect(xa + 60, 0, xb - 60, BOARD_H, "F-PLINTH")
        hatch([b], "CONC_PRECAST", 4, 0, "F-HATCH")

    for i, (xa, xb) in enumerate(bays(), 1):
        say(f"Elevation A: bay {i}, pickets and rails")
        xs, clear = pickets(xa)
        for x in xs:
            rect(x, PICKET_Y[0], x + PICKET_W, PICKET_Y[1], "F-INFILL")
        edges = [clear[0]] + [v for x in xs for v in (x, x + PICKET_W)] + [clear[1]]
        for y1, y2 in RAILS_Y:
            for s, e in zip(edges[0::2], edges[1::2]):
                if e - s > 1:
                    rect(s, y1, e, y2, "F-INFILL")

    say("Below ground: drilled pier footings 300 x 1000, gravel beds, embedded posts, anchor bars")
    for x in POSTS:
        rect(x - POST_W / 2, 0, x + POST_W / 2, -EMBED, "F-POST")                 # embedded post
        pw = POST_W / 2
        foot = poly([(x - PIER_R, 0), (x - pw, 0), (x - pw, -EMBED), (x + pw, -EMBED), (x + pw, 0),
                     (x + PIER_R, 0), (x + PIER_R, -PIER_D), (x - PIER_R, -PIER_D)], "F-FOUND", closed=True)
        hatch([foot], "CONCRETE1", 6, 0)
        grav = rect(x - PIER_R, -PIER_D, x + PIER_R, -PIER_D - GRAVEL_T, "F-FOUND")
        hatch([grav], "GRAVEL1", 4, 0)
        line(x - 110, -EMBED + 100, x + 110, -EMBED + 100, "F-POST", color="4")

    say("Below ground: cable trench between footings 3 and 4")
    trench = poly([(TR_X1, 0), (TR_X1, TR_BOT), (TR_X2, TR_BOT), (TR_X2, 0)], "F-GROUND")
    sand = rect(TR_X1, TR_BOT, TR_X2, SAND_TOP, "F-HATCH-SAND")
    con = circle((TR_X1 + TR_X2) / 2, CON_C, CON_R, "F-ELEC")
    hatch([sand, con], "SAND", 4, 0, "F-HATCH-SAND")
    circle((TR_X1 + TR_X2) / 2, CON_C, CON_RI, "F-ELEC")
    cab = circle((TR_X1 + TR_X2) / 2, CAB_C, CAB_R, "F-ELEC")
    hatch([cab], "SOLID", layer="F-ELEC")
    back = rect(TR_X1, SAND_TOP, TR_X2, 0, "F-HATCH-SOIL")
    hatch([back], "EARTH1", 12, 45, "F-HATCH-SOIL")
    poly([(TR_X1 + 15, TAPE_Y), (TR_X2 - 15, TAPE_Y)], "F-TAPE", width=10)
    del trench

    say("Below ground: soil")
    soil = []
    soil.append(rect(-700, 0, -PIER_R, SOIL_BOTTOM, "F-HATCH-SOIL"))
    soil.append(rect(10000 + PIER_R, 0, 10900, SOIL_BOTTOM, "F-HATCH-SOIL"))
    for xa, xb in bays():
        a, b = xa + PIER_R, xb - PIER_R
        if xa == 5000:
            pts = [(a, 0), (TR_X1, 0), (TR_X1, TR_BOT), (TR_X2, TR_BOT), (TR_X2, 0), (b, 0), (b, SOIL_BOTTOM), (a, SOIL_BOTTOM)]
        else:
            pts = [(a, 0), (b, 0), (b, SOIL_BOTTOM), (a, SOIL_BOTTOM)]
        soil.append(poly(pts, "F-HATCH-SOIL", closed=True))
    for x in POSTS:
        soil.append(rect(x - PIER_R, -PIER_D - GRAVEL_T, x + PIER_R, SOIL_BOTTOM, "F-HATCH-SOIL"))
    for s in soil:
        hatch([s], "EARTH1", 28, 0, "F-HATCH-SOIL")
    break_line(-700, 150, SOIL_BOTTOM - 100)
    break_line(10900, 150, SOIL_BOTTOM - 100)

    say("Elevation A: dimensions, levels and labels")
    for xa, xb in bays():
        dim((xa, POST_TOP + 20), (xb, POST_TOP + 20), ((xa + xb) / 2, 2350))
    dim((0, POST_TOP + 20), (10000, POST_TOP + 20), (5000, 2650))
    dim((10040, 0), (10040, BOARD_H), (10400, 125), "vertical")
    dim((10040, 0), (10040, PICKET_Y[1]), (10600, 900), "vertical")
    dim((10050, 0), (10050, POST_TOP + 20), (10800, 900), "vertical")
    dim((10040, 0), (10040, -EMBED), (10400, -325), "vertical")
    dim((10150, 0), (10150, -PIER_D), (10600, -500), "vertical")
    dim((10150, -PIER_D), (10150, -PIER_D - GRAVEL_T), (10800, -1050), "vertical")
    for a, b in [(5150, TR_X1), (TR_X1, TR_X2), (TR_X2, 7350)]:
        dim((a, -1000 if a == 5150 else TR_BOT), (b, -1000 if b == 7350 else TR_BOT), ((a + b) / 2, -1500))
    level(-450, 0, "±0.00 GL")
    label(0, POST_TOP + 20, 250, 2120, "Post cap 100x100x20")
    label(2540, 1500, 2800, 2120, "Post SHS 80x80x3, hot-dip galvanised")
    label(5600, PICKET_Y[1], 5850, 2120, "Pickets 40x20 at 100 pitch")
    label(8250, 1640, 8450, 2120, "Rail SHS 40x40")
    label(1250, 120, 300, -1700, "Plinth board, precast concrete 2420x250x50, in steel holders", right=True)
    label(100, -300, 300, -1850, "Footing: drilled pier Ø300, concrete C20/25, depth 1.00 m (below frost line)")
    label(100, -EMBED + 100, 300, -2000, "Post embedded 650, anchor bar Ø12 through post")
    label(100, -1050, 300, -2150, "Gravel bed 8/16, 100 mm, compacted")
    label(TR_X2, -300, 7900, -1850, "Cable crossing: trench 400 x 900 between footings 3 and 4")
    text(7925, -2000, "clear distance to footings ≥ 0.90 m - see section B-B and detail C", h=45)
    title(-600, 2950, "ELEVATION A (street side) WITH SECTION BELOW GROUND   1:20")


YP = -4200  # plan: fence axis


def plan():
    say("Plan: fence axis, footings (hidden), posts, plinth boards")
    line(-700, YP, 10700, YP, "F-AXIS", linetype="CENTER", linetype_scale=10)
    for x in POSTS:
        circle(x, YP, PIER_R, "F-HIDDEN", linetype="HIDDEN", linetype_scale=5)
        p = rect(x - 40, YP - 40, x + 40, YP + 40, "F-POST")
        hatch([p], "SOLID", layer="F-POST")
    for xa, xb in bays():
        rect(xa + 60, YP - 25, xb - 60, YP + 25, "F-PLINTH")

    say("Plan: pickets on the street side")
    for xa, xb in bays():
        xs, _ = pickets(xa)
        for x in xs:
            rect(x, YP - 45, x + PICKET_W, YP - 25, "F-INFILL")

    say("Plan: cable route crossing between footings 3 and 4")
    rect(TR_X1, YP - 1200, TR_X2, YP + 1200, "F-HIDDEN", linetype="HIDDEN", linetype_scale=5)
    cx = (TR_X1 + TR_X2) / 2
    poly([(cx, YP - 1200), (cx, YP + 1200)], "F-ELEC", width=20)
    text(cx, YP + 1300, "to gate drive / garden lighting", h=45, justify="BC")
    text(cx, YP - 1300, "from meter cabinet", h=45, justify="TC")
    for s in (-1, 1):                                            # section B-B cut marks, looking east
        y = YP + s * 1500
        poly([(cx, y - 120), (cx, y + 120)], "F-TEXT", width=25)
        line(cx, y, cx + 200, y, "F-TEXT")
        poly([(cx + 200, y - 35), (cx + 280, y), (cx + 200, y + 35)], "F-TEXT", closed=True)
        text(cx + 330, y, "B", h=90)
    line(1250, YP - 1550, 1250, YP - 1150, "F-TEXT")             # view A arrow
    poly([(1215, YP - 1230), (1250, YP - 1150), (1285, YP - 1230)], "F-TEXT", closed=True)
    text(1330, YP - 1450, "A", h=90)

    say("Plan: dimensions and labels")
    for xa, xb in bays():
        dim((xa, YP), (xb, YP), ((xa + xb) / 2, YP - 1650))
    for a, b in [(5150, TR_X1), (TR_X1, TR_X2), (TR_X2, 7350)]:
        dim((a, YP), (b, YP), ((a + b) / 2, YP + 650))
    dim((TR_X2, YP - 1200), (TR_X2, YP + 1200), (7900, YP - 300), "vertical")
    text(2000, YP - 900, "STREET SIDE", h=70, justify="MC")
    text(2000, YP + 900, "PROPERTY SIDE", h=70, justify="MC")
    label(10106, YP + 106, 9500, YP + 900, "Footing Ø300 (below ground)")
    label(cx, YP - 700, 7100, YP - 850, "Conduit Ø110 with cable YKY 5x6, depth 0.78 m")
    label(TR_X2, YP + 1000, 7100, YP + 1050, "Trench 400 wide (below ground)")
    title(-600, -2650, "PLAN   1:20")


XB = 13000  # section B-B: fence axis


def section_bb():
    say("Section B-B along the trench: layers, conduit, cable, warning tape")
    x1, x2 = 11500, 14500
    poly([(x1 - 100, 0), (x2 + 100, 0)], "F-GROUND", width=12)
    s = rect(x1, TR_BOT, x2, SOIL_BOTTOM, "F-HATCH-SOIL")
    hatch([s], "EARTH1", 28, 0, "F-HATCH-SOIL")
    sand = rect(x1, TR_BOT, x2, SAND_TOP, "F-HATCH-SAND")
    con = rect(x1 + 20, CON_C - CON_R, x2 - 20, CON_C + CON_R, "F-ELEC")
    hatch([sand, con], "SAND", 4, 0, "F-HATCH-SAND")
    line(x1 + 20, CON_C - CON_RI, x2 - 20, CON_C - CON_RI, "F-ELEC")
    line(x1 + 20, CON_C + CON_RI, x2 - 20, CON_C + CON_RI, "F-ELEC")
    cab = rect(x1 + 20, CAB_C - CAB_R, x2 - 20, CAB_C + CAB_R, "F-ELEC")
    hatch([cab], "SOLID", layer="F-ELEC")
    back = rect(x1, SAND_TOP, x2, 0, "F-HATCH-SOIL")
    hatch([back], "EARTH1", 12, 45, "F-HATCH-SOIL")
    poly([(x1, TAPE_Y), (x2, TAPE_Y)], "F-TAPE", width=10)
    break_line(x1, 150, SOIL_BOTTOM - 100)
    break_line(x2, 150, SOIL_BOTTOM - 100)

    say("Section B-B: fence profile, post and footing beyond")
    rect(XB - 40, BOARD_H, XB + 40, POST_TOP, "F-BEYOND")
    rect(XB - 50, POST_TOP, XB + 50, POST_TOP + 20, "F-BEYOND")
    rect(XB - PIER_R, 0, XB + PIER_R, -PIER_D, "F-HIDDEN", linetype="HIDDEN", linetype_scale=5)
    rect(XB - PIER_R, -PIER_D, XB + PIER_R, -PIER_D - GRAVEL_T, "F-HIDDEN", linetype="HIDDEN", linetype_scale=5)
    b = rect(XB - 25, 0, XB + 25, BOARD_H, "F-PLINTH")
    hatch([b], "CONC_PRECAST", 2, 0)
    rect(XB - 45, PICKET_Y[0], XB - 25, PICKET_Y[1], "F-INFILL")
    for y1, y2 in RAILS_Y:
        rect(XB - 25, y1, XB + 15, y2, "F-INFILL")

    say("Section B-B: dimensions and labels")
    dim((x2, 0), (x2, TAPE_Y), (x2 + 250, TAPE_Y / 2), "vertical")
    dim((x2, 0), (x2, CAB_C), (x2 + 450, CAB_C / 2), "vertical")
    dim((x2, 0), (x2, TR_BOT), (x2 + 650, TR_BOT / 2), "vertical")
    text(x1 + 50, 1100, "STREET", h=60)
    text(x2 - 50, 1100, "PROPERTY", h=60, justify="MR")
    label(XB + 25, 150, XB + 350, 700, "Plinth board bridges the trench,")
    text(XB + 375, 610, "bears on the footings", h=50)
    level(x1 + 250, 0, "±0.00")
    title(11500, 2950, "SECTION B-B   1:20")


XD, YD, K = 12600, -2700, 2  # detail C: centre, ground level, enlargement (1:10 on a 1:20 sheet)


def detail_c():
    say("Detail C: cable trench at 1:10")
    def y(d):  # real depth (mm, negative) -> drawing y
        return YD + d * K
    w = (TR_X2 - TR_X1) / 2 * K
    xl, xr = XD - w, XD + w
    poly([(xl - 300, YD), (xr + 300, YD)], "F-GROUND", width=12)
    soil = poly([(xl - 200, YD), (xl, YD), (xl, y(TR_BOT)), (xr, y(TR_BOT)), (xr, YD), (xr + 200, YD),
                 (xr + 200, y(TR_BOT) - 200), (xl - 200, y(TR_BOT) - 200)], "F-HATCH-SOIL", closed=True)
    hatch([soil], "EARTH1", 20, 0, "F-HATCH-SOIL")
    sand = rect(xl, y(TR_BOT), xr, y(SAND_TOP), "F-HATCH-SAND")
    con = circle(XD, y(CON_C), CON_R * K, "F-ELEC")
    hatch([sand, con], "SAND", 6, 0, "F-HATCH-SAND")
    circle(XD, y(CON_C), CON_RI * K, "F-ELEC")
    cab = circle(XD, y(CAB_C), CAB_R * K, "F-ELEC")
    hatch([cab], "SOLID", layer="F-ELEC")
    back = rect(xl, y(SAND_TOP), xr, YD, "F-HATCH-SOIL")
    hatch([back], "EARTH1", 14, 45, "F-HATCH-SOIL")
    poly([(xl + 20, y(TAPE_Y)), (xr - 20, y(TAPE_Y))], "F-TAPE", width=16)

    say("Detail C: dimensions and specification")
    dim((xl, YD), (xr, YD), (XD, YD + 250), txt=str(TR_X2 - TR_X1))
    dim((xl, YD), (xl, y(TR_BOT)), (xl - 450, (YD + y(TR_BOT)) / 2), "vertical", txt=str(-TR_BOT))
    dim((xl, y(TR_BOT)), (xl, y(SAND_BED_TOP)), (xl - 250, y(TR_BOT) + 100), "vertical", txt="100")
    dim((XD - CON_R * K, y(CON_C)), (XD + CON_R * K, y(CON_C)), (XD, y(CON_C) - 260), txt="Ø110")
    dim((xr, y(CON_C + CON_R)), (xr, y(SAND_TOP)), (xr + 250, y(CON_C + CON_R) + 100), "vertical", txt="100")
    dim((xr, y(TAPE_Y)), (xr, y(CON_C + CON_R)), (xr + 450, y(TAPE_Y) - 100), "vertical", txt="250")
    dim((xr, YD), (xr, y(CAB_C)), (xr + 650, (YD + y(CAB_C)) / 2), "vertical", txt=str(-CAB_C))
    tx = 13850
    rows = [
        (xl + 120, YD - 300, "1  Backfill: native soil, compacted in layers ≤ 200 mm"),
        (xr - 60, y(TAPE_Y), "2  Warning tape, red, CAUTION ELECTRIC CABLE"),
        (xl + 120, y(SAND_TOP) - 60, "3  Sand cover 0/2, 100 mm above conduit"),
        (XD + CON_R * K * 0.7, y(CON_C) + CON_R * K * 0.7, "4  Protective conduit Ø110, PE double-wall"),
        (XD, y(CAB_C), "5  Cable YKY 5x6 mm², 0.6/1 kV, depth 0.78 m"),
        (xl + 120, y(TR_BOT) + 50, "6  Sand bedding 0/2, 100 mm; trench bottom -0.90"),
    ]
    for i, (px, py, s) in enumerate(rows):
        label(px, py, tx, YD - 150 - i * 330, s, h=40)
    title(11500, -2350, "DETAIL C - CABLE TRENCH   1:10")


def notes_bom_title():
    say("Notes, bill of materials and title block")
    notes = ("NOTES\\P"
             "1. Dimensions in mm, levels in m relative to finished ground level ±0.00.\\P"
             "2. Footings: drilled piers Ø300, concrete C20/25, depth 1.00 m (below the frost line), "
             "on 100 mm compacted gravel 8/16.\\P"
             "3. Posts: steel SHS 80x80x3, hot-dip galvanised, embedded 650 mm, anchor bar Ø12 through each post.\\P"
             "4. Infill: pickets 40x20 at 100 mm pitch on rails SHS 40x40; precast plinth boards 2420x250x50 in steel holders.\\P"
             "5. Cable crossing between footings 3 and 4: trench 400 x 900, clear distance to each footing ≥ 0.90 m.\\P"
             "6. Cable YKY 5x6 in conduit Ø110 at 0.78 m depth on 100 mm sand, 100 mm sand cover, "
             "red warning tape 0.25 m above the conduit.\\P"
             "7. Dig and backfill the trench before fitting the plinth board of bay 3; compact in layers ≤ 200 mm.\\P"
             "8. Locate existing underground services before drilling the footings.")
    text(-600, -6150, notes, h=50, justify="TL", width=7600)

    x0, x1, x2, x3 = 7300, 7600, 9850, 10600
    rows = [("Pos", "Item", "Qty"),
            ("1", "Post SHS 80x80x3, L = 2.50 m, galvanised", "5 pcs"),
            ("2", "Post cap 100x100x20", "5 pcs"),
            ("3", "Rail SHS 40x40, L = 2.42 m", "8 pcs"),
            ("4", "Picket 40x20, L = 1.50 m", "96 pcs"),
            ("5", "Plinth board 2420x250x50 + holders", "4 + 8"),
            ("6", "Concrete C20/25 (5 piers Ø300 x 1.0 m)", "0.35 m³"),
            ("7", "Gravel 8/16", "0.04 m³"),
            ("8", "Conduit Ø110 PE double-wall", "3.0 m"),
            ("9", "Cable YKY 5x6 mm²", "per route"),
            ("10", "Warning tape, red", "3.0 m")]
    top, rh = -6200, 140
    text(x0, top + 60, "BILL OF MATERIALS", h=60, justify="BL")
    rect(x0, top - rh * len(rows), x3, top, "F-FRAME")
    for i in range(1, len(rows)):
        line(x0, top - rh * i, x3, top - rh * i, "F-FRAME")
    for xv in (x1, x2):
        line(xv, top, xv, top - rh * len(rows), "F-FRAME")
    for i, (a, b, c) in enumerate(rows):
        yy = top - rh * i - rh / 2
        text(x0 + 40, yy, a, h=45)
        text(x1 + 40, yy, b, h=45)
        text(x2 + 40, yy, c, h=45)

    tx1, ty1, tx2, ty2 = 10900, -7800, 15220, -6200
    rect(tx1, ty1, tx2, ty2, "F-FRAME", width=10)
    for yy in (-6750, -7200, -7500):
        line(tx1, yy, tx2, yy, "F-FRAME")
    line(13000, -7800, 13000, -7200, "F-FRAME")
    text(tx1 + 80, -6380, "FENCE WITH UNDERGROUND CABLE CROSSING", h=95)
    text(tx1 + 80, -6620, "Construction details: elevation, plan, section B-B, detail C", h=55)
    text(tx1 + 80, -6980, "Drawn with Claude + bricscad-mcp (open source)", h=55)
    text(tx1 + 80, -7350, "Scale 1:20 (detail C 1:10)", h=50)
    text(13080, -7350, "Sheet A1   Dwg F-01   Rev A", h=50)
    text(tx1 + 80, -7650, "Units: mm, levels: m", h=50)
    text(13080, -7650, "Date: 2026-12-18", h=50)


def main():
    global PACE, RECORD
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--pace", type=int, default=40, help="pause in ms after each element (0 = full speed)")
    p.add_argument("--record", type=Path, help="folder to save PNG frames for a GIF")
    a = p.parse_args()
    PACE = max(0, a.pace) / 1000
    if a.record:
        RECORD = a.record
        RECORD.mkdir(parents=True, exist_ok=True)
        for f in RECORD.glob("frame_*.png"):
            f.unlink()

    if bridge.call("drawing_info")["entity_count"]:
        sys.exit("The drawing is not empty: open a new drawing (mm) in BricsCAD first.")
    ucs = lisp('(getvar "UCSICON")')
    lisp('(setvar "DIMSCALE" 20.0) (command "_.-DIMSTYLE" "_S" (getvar "DIMSTYLE") "_Y") (setvar "UCSICON" 0) T')
    call("zoom", mode="window", corner1=[-1300, -8300], corner2=[15720, 3780], padding=0)

    t = time.time()
    setup()
    elevation()
    plan()
    section_bb()
    detail_c()
    notes_bom_title()
    say("Done: fence with cable crossing, A1 sheet at 1:20.")
    for _ in range(3):
        snap(force=True)
    lisp(f'(setvar "UCSICON" {ucs or 3}) T')
    print(f"{CALLS} tool calls + hatches, {WRITES} drawing steps in {time.time() - t:.0f} s, {FRAMES} frames")


if __name__ == "__main__":
    main()
