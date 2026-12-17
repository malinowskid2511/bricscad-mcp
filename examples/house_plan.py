"""Example: draw a single-storey house floor plan in BricsCAD through the bricscad-mcp tools.

House 20 x 12 m with an attached 6 x 6 m garage: 3 bedrooms, walk-in wardrobe, 2 bathrooms, kitchen,
2 home offices, living room, entrance, hall, utility room and garage. Units: millimetres.
Walls are wide polylines (filled), doors have swings, every room has furniture, a name and its net area.

It is drawn the way a person would watch it being built: the view is set first, then walls, windows,
doors, furniture room by room, labels and dimensions, with a progress note in BricsCAD's command line
for each phase and a short pause after every element.

Run (BricsCAD open with the plug-in loaded, an empty drawing in mm):
    server\\.venv\\Scripts\\python.exe examples\\house_plan.py            # watchable pace (120 ms per element)
    server\\.venv\\Scripts\\python.exe examples\\house_plan.py --pace 0   # full speed
"""

from __future__ import annotations

import argparse
import asyncio
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from bricscad_mcp import bridge, server  # noqa: E402

CALLS = 0
PACE = 0.12  # seconds after each change; set from --pace


def call(tool: str, **args):
    global CALLS
    CALLS += 1
    result = bridge.call(tool, args)
    if PACE and tool in server.WRITE_TOOLS:
        time.sleep(PACE)
    return result


def say(text: str):
    """Progress note in BricsCAD's command line (and here)."""
    print("  ", text)
    try:
        bridge.call("message", {"text": text})
    except bridge.BridgeError:
        pass  # older plug-in without the message tool


EXT, INT = 300, 120  # wall thicknesses
EXTERIOR_LINES = {150, 19850, 11850, 26150, 6300}


def thickness(coord: float) -> int:
    return EXT if coord in EXTERIOR_LINES else INT


# ----------------------------------------------------------------------------- layers

LAYERS = {
    "A-WALL": "7", "A-DOOR": "3", "A-GLAZ": "4", "A-FURN": "8",
    "A-ANNO-TEXT": "2", "A-ANNO-AREA": "51", "A-ANNO-DIMS": "1",
}


# ----------------------------------------------------------------------------- primitives

def wall(axis: str, c: float, a: float, b: float, t: int, openings=(), extend: bool = False):
    """Wall on centre line c ('h': y=c from x=a..b, 'v': x=c from y=a..b), split around openings."""
    if extend:
        a, b = a - t / 2, b + t / 2
    cuts = sorted(openings)
    start = a
    for s, e in cuts + [(b, b)]:
        if s - start > 1:
            pts = [[start, c], [s, c]] if axis == "h" else [[c, start], [c, s]]
            call("draw_polyline", points=pts, width=t, layer="A-WALL")
        start = e


def door(axis: str, c: float, s: float, e: float, t: int, side: int, hinge: str):
    """Door leaf + 90 degree swing. side: +1 swings toward +y/+x, -1 toward -y/-x. hinge: 's' or 'e'."""
    w = e - s
    h_along = s if hinge == "s" else e
    along = 1 if hinge == "s" else -1
    if axis == "h":
        hp = (h_along, c + side * t / 2)
        open_dir, along_dir = (0, side), (along, 0)
    else:
        hp = (c + side * t / 2, h_along)
        open_dir, along_dir = (side, 0), (0, along)
    leaf_end = [hp[0] + open_dir[0] * w, hp[1] + open_dir[1] * w]
    call("draw_line", start=list(hp), end=leaf_end, layer="A-DOOR")
    a1 = math.degrees(math.atan2(along_dir[1], along_dir[0])) % 360
    a2 = math.degrees(math.atan2(open_dir[1], open_dir[0])) % 360
    if (a2 - a1) % 360 != 90:
        a1, a2 = a2, a1
    call("draw_arc", center=list(hp), radius=w, start_angle=a1, end_angle=a2, layer="A-DOOR")


def window(axis: str, c: float, s: float, e: float, t: int):
    if axis == "h":
        call("draw_polyline", points=[[s, c - t / 2], [e, c - t / 2], [e, c + t / 2], [s, c + t / 2]], closed=True, layer="A-GLAZ")
        call("draw_line", start=[s, c], end=[e, c], layer="A-GLAZ")
    else:
        call("draw_polyline", points=[[c - t / 2, s], [c - t / 2, e], [c + t / 2, e], [c + t / 2, s]], closed=True, layer="A-GLAZ")
        call("draw_line", start=[c, s], end=[c, e], layer="A-GLAZ")


def rect(x1, y1, x2, y2, layer="A-FURN", **kw):
    return call("draw_polyline", points=[[x1, y1], [x2, y1], [x2, y2], [x1, y2]], closed=True, layer=layer, **kw)


def circle(x, y, r, layer="A-FURN"):
    call("draw_circle", center=[x, y], radius=r, layer=layer)


def line(x1, y1, x2, y2, layer="A-FURN"):
    call("draw_line", start=[x1, y1], end=[x2, y2], layer=layer)


def text(x, y, s, h=250, layer="A-ANNO-TEXT", justify="MC"):
    call("add_text", text=s, position=[x, y], height=h, justify=justify, layer=layer)


def room(name: str, x1, x2, y1, y2, label_at=None, h=250):
    """Room label with net floor area (inside wall faces)."""
    w = (x2 - x1) - thickness(x1) / 2 - thickness(x2) / 2
    d = (y2 - y1) - thickness(y1) / 2 - thickness(y2) / 2
    area = w * d / 1e6
    x, y = label_at or ((x1 + x2) / 2, (y1 + y2) / 2)
    text(x, y, name, h=h)
    text(x, y - h * 1.6, f"{area:.1f} m²", h=h * 0.7, layer="A-ANNO-AREA")
    return area


# ----------------------------------------------------------------------------- furniture blocks

def bed(cx, top, width, length=2000):
    x1, x2 = cx - width / 2, cx + width / 2
    rect(x1, top - length, x2, top)
    rect(x1 + 50, top - length, x2 - 50, top - 450)            # duvet
    if width >= 1400:
        rect(x1 + 80, top - 420, cx - 40, top - 80)             # two pillows
        rect(cx + 40, top - 420, x2 - 80, top - 80)
    else:
        rect(x1 + 100, top - 420, x2 - 100, top - 80)


def nightstands(cx, top, width):
    rect(cx - width / 2 - 550, top - 450, cx - width / 2 - 50, top)
    rect(cx + width / 2 + 50, top - 450, cx + width / 2 + 550, top)


def closet(x1, y1, x2, y2):
    rect(x1, y1, x2, y2)
    if (x2 - x1) < (y2 - y1):
        line((x1 + x2) / 2, y1, (x1 + x2) / 2, y2)              # hanging rail
    else:
        line(x1, (y1 + y2) / 2, x2, (y1 + y2) / 2)


def desk(x1, y1, x2, y2, chair):
    rect(x1, y1, x2, y2)
    circle(chair[0], chair[1], 250)


def toilet(tank_x1, tank_y1, tank_x2, tank_y2, bowl, r=200):
    rect(tank_x1, tank_y1, tank_x2, tank_y2)
    circle(bowl[0], bowl[1], r)


def sink(x1, y1, x2, y2, basins):
    rect(x1, y1, x2, y2)
    for bx, by in basins:
        circle(bx, by, 160)


def chairs_around(x1, y1, x2, y2, per_long=3):
    step = (x2 - x1) / per_long
    for i in range(per_long):
        cx = x1 + step * (i + 0.5)
        rect(cx - 225, y1 - 500, cx + 225, y1 - 50)
        rect(cx - 225, y2 + 50, cx + 225, y2 + 500)


# ----------------------------------------------------------------------------- the plan

def draw():
    say("House project: 20 x 12 m house with garage. Setting up layers.")
    for name, color in LAYERS.items():
        call("create_or_update_layer", name=name, color=color)

    # --- exterior walls (300) ----------------------------------------------------------
    say("Exterior walls (300 mm) with openings for doors and windows")
    wall("h", 150, 150, 19850, EXT, extend=True,
         openings=[(1500, 3300), (4500, 6300), (7600, 8600), (10200, 12000), (14100, 15600), (17600, 18800)])
    wall("h", 11850, 150, 19850, EXT, extend=True,
         openings=[(1500, 3300), (5100, 6000), (7500, 9300), (10900, 11900), (13500, 15300), (17100, 18900)])
    wall("v", 150, 150, 11850, EXT, extend=True, openings=[(1800, 3800), (8200, 10200)])
    wall("v", 19850, 150, 11850, EXT, extend=True, openings=[(2000, 2900), (8200, 10200)])
    say("Garage walls")
    wall("h", 150, 19850, 26150, EXT, extend=True, openings=[(21500, 24500)])
    wall("v", 26150, 150, 6300, EXT, extend=True, openings=[(2500, 3700)])
    wall("h", 6300, 19850, 26150, EXT, extend=True)

    # --- interior walls (120) ----------------------------------------------------------
    say("Interior walls (120 mm): hall, bedrooms, bathrooms, kitchen, offices")
    wall("h", 6600, 150, 19850, INT,
         openings=[(2800, 3700), (8000, 8900), (10800, 11600), (13500, 14400), (17200, 18100)])
    wall("h", 5400, 150, 19850, INT,
         openings=[(4500, 6600), (7350, 8850), (10000, 10900), (14000, 14900), (17200, 18100)])
    wall("v", 4500, 6600, 11850, INT, openings=[(7200, 8000), (9600, 10400)])
    for x in (6600, 10200, 12600, 16200):
        wall("v", x, 6600, 11850, INT)
    wall("h", 9000, 4500, 6600, INT)
    for x in (7200, 9000, 13200, 16500):
        wall("v", x, 150, 5400, INT)

    # --- windows -----------------------------------------------------------------------
    say("Windows")
    for s, e in [(1500, 3300), (4500, 6300), (10200, 12000), (14100, 15600), (17600, 18800)]:
        window("h", 150, s, e, EXT)
    for s, e in [(1500, 3300), (5100, 6000), (7500, 9300), (10900, 11900), (13500, 15300), (17100, 18900)]:
        window("h", 11850, s, e, EXT)
    for s, e in [(1800, 3800), (8200, 10200)]:
        window("v", 150, s, e, EXT)
    window("v", 19850, 8200, 10200, EXT)
    window("v", 26150, 2500, 3700, EXT)

    # --- doors -------------------------------------------------------------------------
    say("Doors and door swings")
    door("h", 150, 7600, 8600, EXT, +1, "s")          # front door
    door("h", 6600, 2800, 3700, INT, +1, "s")         # bedroom 1
    door("h", 6600, 8000, 8900, INT, +1, "e")         # bedroom 2
    door("h", 6600, 10800, 11600, INT, +1, "s")       # bathroom 2
    door("h", 6600, 13500, 14400, INT, +1, "s")       # bedroom 3
    door("h", 6600, 17200, 18100, INT, +1, "e")       # office 2
    door("h", 5400, 10000, 10900, INT, -1, "s")       # kitchen
    door("h", 5400, 14000, 14900, INT, -1, "e")       # office 1
    door("h", 5400, 17200, 18100, INT, -1, "s")       # utility
    door("v", 4500, 7200, 8000, INT, +1, "s")         # wardrobe
    door("v", 4500, 9600, 10400, INT, +1, "e")        # bathroom 1
    door("v", 19850, 2000, 2900, EXT, +1, "s")        # utility -> garage
    rect(21500, 300, 24500, 380, layer="A-DOOR")      # sectional garage door

    # --- furniture ---------------------------------------------------------------------
    say("Furnishing bedroom 1, walk-in wardrobe and bathroom 1")
    bed(2370, 11700, 1600); nightstands(2370, 11700, 1600)
    rect(300, 6900, 900, 7900)                                  # dresser
    # walk-in wardrobe
    closet(4560, 8340, 6540, 8940); closet(5940, 6660, 6540, 8340)
    # bathroom 1 (ensuite)
    rect(4700, 10900, 6400, 11650); rect(4800, 10980, 6300, 11570)   # bathtub
    toilet(6360, 9600, 6540, 10000, (6150, 9800))
    sink(5450, 9060, 6050, 9510, [(5750, 9285)])
    say("Furnishing bedroom 2 and bathroom 2")
    bed(8400, 11700, 1400); nightstands(8400, 11700, 1400)
    closet(6660, 7000, 7260, 8800)
    desk(9440, 7000, 10140, 8400, (9150, 7700))
    # bathroom 2
    rect(11640, 10800, 12540, 11700); line(11640, 10800, 12540, 11700); line(11640, 11700, 12540, 10800)  # shower
    toilet(10260, 9000, 10440, 9400, (10650, 9200))
    sink(12040, 8000, 12540, 9600, [(12290, 8400), (12290, 9200)])
    rect(10260, 10300, 10860, 10900)                            # washing machine
    circle(10560, 10600, 220)
    say("Furnishing bedroom 3 and office 2")
    bed(14400, 11700, 1400); nightstands(14400, 11700, 1400)
    closet(15540, 7000, 16140, 8800)
    desk(12660, 7700, 13360, 9100, (13650, 8400))
    # office 2
    desk(17200, 10900, 18800, 11700, (18000, 10450))
    rect(16260, 8000, 16610, 10400)                             # bookshelf
    rect(19000, 7000, 19700, 8200)                              # filing cabinet
    say("Furnishing living room and entrance")
    rect(900, 3900, 3900, 4800); rect(900, 2400, 1800, 3900)    # L-shaped sofa
    rect(2300, 2700, 3500, 3300)                                # coffee table
    rect(4200, 2600, 4600, 4400)                                # TV unit
    rect(4900, 1000, 6700, 1900)                                # dining table
    chairs_around(4900, 1000, 6700, 1900)
    # entrance
    rect(7260, 1600, 7660, 3400)                                # shoe cabinet
    rect(8540, 2000, 8940, 3600)                                # coat rack
    say("Kitchen: fridge, counters, sink, cooktop, dining table")
    rect(9060, 300, 9760, 1000)                                 # fridge
    line(9060, 300, 9760, 1000); line(9060, 1000, 9760, 300)
    rect(9760, 300, 13140, 900)                                 # counter along window
    rect(12540, 900, 13140, 4000)                               # counter along east wall
    sink(10700, 380, 11500, 820, [(10900, 600), (11300, 600)])
    for cx, cy in [(12690, 2650), (12990, 2650), (12690, 3050), (12990, 3050)]:
        circle(cx, cy, 110)                                     # cooktop
    rect(10100, 2400, 11700, 3300)                              # dining table
    chairs_around(10100, 2400, 11700, 3300, per_long=2)
    say("Furnishing office 1, utility room and garage")
    desk(14050, 300, 15650, 1100, (14850, 1550))
    rect(16090, 1500, 16440, 3800)                              # bookshelf
    rect(13260, 2000, 14060, 3800)                              # small sofa
    # utility
    for x in (17600, 18250):
        rect(x, 300, x + 600, 900); circle(x + 300, 600, 220)   # washer, dryer
    rect(16560, 1500, 16960, 4000)                              # shelves
    circle(19350, 4950, 300)                                    # water heater
    # garage
    rect(22050, 800, 23900, 5500)                               # car
    line(22150, 4000, 23800, 4000); line(22150, 1800, 23800, 1800)
    rect(23500, 5550, 25900, 6150)                              # workbench

    # --- room names and areas ----------------------------------------------------------
    say("Room names and net floor areas")
    areas = {
        "LIVING ROOM": room("LIVING ROOM", 150, 7200, 150, 5400, (2600, 1300)),
        "ENTRANCE": room("ENTRANCE", 7200, 9000, 150, 5400, (8100, 4200), h=200),
        "KITCHEN": room("KITCHEN", 9000, 13200, 150, 5400, (11000, 4300)),
        "OFFICE 1": room("OFFICE 1", 13200, 16500, 150, 5400, (14850, 4300)),
        "UTILITY": room("UTILITY", 16500, 19850, 150, 5400, (18100, 3200)),
        "GARAGE": room("GARAGE", 19850, 26150, 150, 6300, (21000, 3300)),
        "HALL": room("HALL", 150, 19850, 5400, 6600, (6100, 6100), h=200),
        "BEDROOM 1": room("BEDROOM 1", 150, 4500, 6600, 11850, (2370, 8700)),
        "WARDROBE": room("WARDROBE", 4500, 6600, 6600, 9000, (5250, 7700), h=170),
        "BATHROOM 1": room("BATHROOM 1", 4500, 6600, 9000, 11850, (5350, 10600), h=170),
        "BEDROOM 2": room("BEDROOM 2", 6600, 10200, 6600, 11850, (8400, 8800)),
        "BATHROOM 2": room("BATHROOM 2", 10200, 12600, 6600, 11850, (11100, 8300), h=200),
        "BEDROOM 3": room("BEDROOM 3", 12600, 16200, 6600, 11850, (14400, 8800)),
        "OFFICE 2": room("OFFICE 2", 16200, 19850, 6600, 11850, (18000, 9000)),
    }

    # --- dimensions --------------------------------------------------------------------
    say("Dimensions and title")
    D = dict(layer="A-ANNO-DIMS")
    call("add_dimension", kind="horizontal", point1=[0, 0], point2=[20000, 0], dim_line_point=[10000, -1200], **D)
    call("add_dimension", kind="horizontal", point1=[20000, 0], point2=[26300, 0], dim_line_point=[23000, -1200], **D)
    call("add_dimension", kind="horizontal", point1=[0, 0], point2=[26300, 0], dim_line_point=[13000, -2200], **D)
    call("add_dimension", kind="vertical", point1=[0, 0], point2=[0, 12000], dim_line_point=[-1200, 6000], **D)
    call("add_dimension", kind="vertical", point1=[26300, 0], point2=[26300, 6450], dim_line_point=[27500, 3200], **D)
    xs = [0, 4500, 6600, 10200, 12600, 16200, 20000]
    for a, b in zip(xs, xs[1:]):
        call("add_dimension", kind="horizontal", point1=[a, 12000], point2=[b, 12000], dim_line_point=[(a + b) / 2, 13200], **D)

    # --- title -------------------------------------------------------------------------
    total = sum(v for k, v in areas.items() if k != "GARAGE")
    text(0, -3400, "HOUSE PROJECT - GROUND FLOOR PLAN", h=450, justify="TL")
    text(0, -4100, f"3 bedrooms, walk-in wardrobe, 2 bathrooms, kitchen, 2 home offices.  "
                   f"Net living area {total:.1f} m², garage {areas['GARAGE']:.1f} m².  Units: mm.",
         h=220, layer="A-ANNO-AREA", justify="TL")
    return areas


async def main():
    global PACE
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--pace", type=int, default=120, help="pause in ms after each element (0 = full speed)")
    PACE = max(0, p.parse_args().pace) / 1000

    if bridge.call("drawing_info")["entity_count"]:
        sys.exit("The drawing is not empty: open a new drawing (mm) in BricsCAD first.")
    # Dimension text 2.5 mm on paper at 1:100 -> scale the current dimension style by 100.
    await server.run_lisp('(setvar "DIMSCALE" 100.0) (command "_.-DIMSTYLE" "_S" (getvar "DIMSTYLE") "_Y") (getvar "DIMSCALE")')
    # Frame the whole plot first, so every element appears in place as it is drawn.
    call("zoom", mode="window", corner1=[-2500, -4800], corner2=[28500, 14000], padding=0)
    t = time.time()
    areas = draw()
    call("zoom", mode="extents", padding=0.03)
    say("Done.")
    print(f"{CALLS} tool calls in {time.time() - t:.0f} s")
    for k, v in areas.items():
        print(f"  {k:<12} {v:6.1f} m²")


if __name__ == "__main__":
    asyncio.run(main())
