#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a cadcraft/
# app: CADCraft 0.21.0 (8c0f7658a)
"""cadcraft-lite: exact 2D drawings with CADCraft (ArtCraft's AutoCAD) from plain plan lines.

A plan is lines like `rect 0,0 size=100x60 round=5 name=plate`, `hole 20,20 d=6`, `dims plate`,
`hatch plate pattern=ansi31`; `make` checks every line against CADCraft's own lists, draws them in one
headless CADCraft session (MCP over stdio), checks `expect` lines, and saves OUT by its ending.
Run with no arguments for help. Standard library only; lite.py sits next to this file.
"""
from __future__ import annotations

import base64
import json
import math
import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lite import detached, end_process  # noqa: E402
from lite import plan_and_out  # noqa: E402
from lite import (HOME, App, Control, Failed, Mcp, Problems, check_steps, command_doc,  # noqa: E402
                  decode_png, did_you_mean, fail, fmt, guard_outputs, out_path, parse_step, plan_lines, raw_value,
                  read_plan_text, report, resolve, settings)
from lite import step_files as shared_step_files  # noqa: E402

APP = App("ai.storyteller.cadcraft", "cadcraft-cli")
CTL = Control("cadcraft", 7968)  # CADCRAFT_LITE_STATE moves its folder; 7968, not the app's usual 7979
STATE = CTL.dir
KINDS = (".dxf", ".dwg", ".dwt", ".pdf", ".svg", ".png")
READS = (".dxf", ".dwg", ".dwt", ".svg", ".svgz", ".pdf")
# units word -> (INSUNITS, metric drawing, drawing units per paper millimetre)
UNITS = {"mm": (4, True, 1.0), "cm": (5, True, 0.1), "m": (6, True, 0.001),
         "in": (1, False, 1 / 25.4), "ft": (2, False, 1 / 304.8)}
UNIT_NAMES = {v[0]: k for k, v in UNITS.items()}
UNIT_ALIASES = {"millimeters": "mm", "millimetres": "mm", "mm": "mm", "cm": "cm", "centimeters": "cm",
                "m": "m", "meters": "m", "metres": "m", "in": "in", "inch": "in", "inches": "in",
                "ft": "ft", "feet": "ft", "foot": "ft"}
# paper -> (name CADCraft takes, width mm, height mm, margin mm), portrait sizes
PAPERS = {"A0": (841, 1189, 5), "A1": (594, 841, 5), "A2": (420, 594, 5), "A3": (297, 420, 5),
          "A4": (210, 297, 5), "A5": (148, 210, 5), "A6": (105, 148, 5), "B3": (353, 500, 5),
          "B4": (250, 353, 5), "B5": (176, 250, 5), "Letter": (215.9, 279.4, 6.35),
          "Legal": (215.9, 355.6, 6.35), "Tabloid": (279.4, 431.8, 6.35), "ANSI A": (215.9, 279.4, 6.35),
          "ANSI B": (279.4, 431.8, 6.35), "ANSI C": (431.8, 558.8, 6.35), "ANSI D": (558.8, 863.6, 6.35),
          "ANSI E": (863.6, 1117.6, 6.35), "ARCH A": (228.6, 304.8, 6.35), "ARCH B": (304.8, 457.2, 6.35),
          "ARCH C": (457.2, 609.6, 6.35), "ARCH D": (609.6, 914.4, 6.35), "ARCH E": (914.4, 1219.2, 6.35)}
SCALES = [(10, 1), (5, 1), (2, 1), (1, 1), (1, 2), (1, 5), (1, 10), (1, 20), (1, 25), (1, 50), (1, 100),
          (1, 200), (1, 250), (1, 500), (1, 1000), (1, 2000), (1, 2500), (1, 5000)]
COLORS = ("red", "yellow", "green", "cyan", "blue", "magenta", "white", "black")
COLOR_WORDS = {"grey": 8, "gray": 8, "lightgrey": 9, "lightgray": 9, "orange": 30, "brown": 34, "pink": 221,
               "purple": 200, "darkgreen": 94, "darkblue": 170, "darkred": 14}
WEIGHTS = (0, 0.05, 0.09, 0.13, 0.15, 0.18, 0.2, 0.25, 0.3, 0.35, 0.4, 0.5, 0.53, 0.6, 0.7, 0.8, 0.9, 1.0,
           1.06, 1.2, 1.4, 1.58, 2.0, 2.11)
ALIGN = {"left": "L", "center": "C", "centre": "C", "right": "R", "middle": "MC", "l": "L", "c": "C", "r": "R",
         **{k.lower(): k for k in ("TL", "TC", "TR", "ML", "MC", "MR", "BL", "BC", "BR", "M")}}
LT_ALIASES = {"solid": "Continuous", "continuous": "Continuous", "dotted": "DOT", "dots": "DOT", "dash": "DASHED",
              "dashes": "DASHED", "centre": "CENTER", "centerline": "CENTER", "hidden-line": "HIDDEN",
              "dash-dot": "DASHDOT", "dashdotted": "DASHDOT", "fence": "FENCELINE1"}
VERSIONS = (2000, 2004, 2007, 2010, 2013, 2018)
SAVE_IDS = ("save", "saveas", "qsave", "export", "exportpdf", "plot", "publish", "pdfbook", "wblock", "-wblock",
            "document.bytes", "layout.saveas", "tableexport", "quit", "close", "closeall", "new", "open")
# the params by which a raw step reads a file (insert/minsert/xattach file=, imageattach/import path=, hatch
# patternFile=...): each such file is an input of the plan, never overwritten by OUT. The tool hands the app
# the absolute path it checked: the headless app runs in the folder the tool started in, not the plan's.
FILE_KEYS = ("file", "path", "patternfile", "template")
NOT_FILES = ("arraypath", "array")  # their path= is an object's handle
# raw steps that WRITE a file (command: (param, (setting, value) it writes on, or None)): the job's other
# outputs, checked with OUT before anything runs (never an input; an existing one needs --replace)
WRITES = {"dataextraction": ("file", None), "eattext": ("file", None), "layout": ("path", ("option", "saveas")),
          "stylesmanager": ("path", ("action", "save")), "plottermanager": ("path", ("action", "save"))}
# raw steps whose file params are files they READ, though their names and docs don't say so (lite's
# step_files() would take an existing one for a file the step might change): each file is an input
READERS = ("blocklibrary", "blocklibraries", "hatch.patterns", "recover", "-xref", "datalink", "drawingrecovery")
# raw steps that run code: script lines and AutoLISP can write files themselves ((open F "w"), a saveas line)
CODE = {"lisp": ("code",), "script": ("path", "data"), "appload": ("path", "data", "text")}
LISP_FILES = re.compile(r"\(\s*(open|vl-file-[a-z-]+|startapp)\b", re.I)  # LISP that opens, copies... files
LISP_CMD = re.compile(r'\(\s*(?:command|command-s|vl-cmdf)\s+"[_.]*(-?[\w.-]+)', re.I)  # (command "saveas" ...)
START = Path.cwd()  # the folder the tool was started in (a plan file moves the current one to its own)

NAME = re.compile(r"[A-Za-z_][\w-]*$")
NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
PT = re.compile(rf"({NUM}),({NUM})$")
REL = re.compile(rf"@({NUM}),({NUM})$")
POLAR = re.compile(rf"@({NUM})<({NUM})$")

COMMON = ("name", "layer", "color")
# bare words a line may hold anywhere (rect 0,0 size=40x20 center name=r): taken out before the settings, so
# the last key= doesn't swallow them, and handed to the word after its points
BARE = {"rect": ("center", "centre", "centered"), "pline": ("close", "closed"), "walls": ("close", "closed"),
        "sheet": ("landscape", "portrait")}
USAGE = {
    "units": "units mm|cm|m|in|ft   (first line; a new drawing is in mm unless you say)",
    "layer": "layer NAME [color=red|1-255|#rrggbb] [linetype=dashed] [weight=0.35]   (later lines go on it)",
    "sheet": "sheet A4|A3|A2|A1|A0|Letter|Tabloid|ANSI B|ARCH D... [portrait] [scale=1:50]   (PDF/PNG paper)",
    "textsize": "textsize H   (text and dimension height in drawing units; default: sized to the drawing)",
    "version": "version 2000|2004|2007|2010|2013|2018   (DXF/DWG version; default 2018)",
    "line": "line X,Y X,Y [X,Y ...]   (points: X,Y, or @DX,DY from the last point, or @LENGTH<ANGLE)",
    "pline": "pline X,Y X,Y ... [close] [round=R] [width=W]   (one polyline)",
    "rect": "rect X1,Y1 X2,Y2  or  rect X,Y size=WxH [center] [round=R] [chamfer=D] [angle=DEG]   (angle= turns "
            "it about its first corner, or about its centre with center)",
    "circle": "circle X,Y r=R  (or d=D)",
    "hole": "hole X,Y d=D   (a circle, for drilled/cut holes)",
    "holes": "holes X,Y count=N pcd=D d=D [start=DEG]  or  holes X,Y rows=N cols=N dx=D dy=D d=D",
    "slot": "slot X1,Y1 X2,Y2 w=W   (rounded slot; the points are the centres of its round ends)",
    "arc": "arc X,Y r=R from=DEG to=DEG  (counterclockwise)  or  arc X1,Y1 X2,Y2 X3,Y3 (through 3 points)",
    "polygon": "polygon X,Y sides=N r=R [edge=true] [angle=DEG]   (r to the corners; edge=true: to the flats)",
    "ellipse": "ellipse X,Y rx=A ry=B [angle=DEG]",
    "point": "point X,Y",
    "text": "text X,Y WORDS [h=H] [align=left|center|right|middle|TL..BR] [angle=DEG]   (\\n starts a new line)",
    "leader": "leader X,Y X,Y WORDS   (arrow at the first point, words at the last)",
    "door": "door X,Y w=900 [angle=0] [swing=left|right] [wall=NAME]   (hinge at X,Y; the opening runs along "
            "angle; wall= cuts the opening in those walls)",
    "window": "window X1,Y1 X2,Y2 t=200 [wall=NAME]   (along X1,Y1-X2,Y2, t deep to its left; wall= cuts it)",
    "walls": "walls X,Y X,Y ... [close] t=200 [side=out|in|center|left|right]",
    "grid": "grid X,Y cols=N rows=N size=S   (or w=W h=H cells; X,Y is the bottom-left corner)",
    "tiles": "tiles X,Y size=S rows=ROW|ROW|...   (# = wall, . = floor, a letter = a label; top row first)",
    "north": "north X,Y [size=S]   (north arrow)",
    "titleblock": "titleblock [title=] [by=] [date=] [number=] [material=] [company=] [scale=1:50]   (needs a "
                  "sheet line; scale= is the sheet's plot scale)",
    "dim": "dim X1,Y1 X2,Y2 [offset=D] [aligned=true] [text=WORDS]   (+offset above/right, - below/left)",
    "dims": "dims NAMES [offset=D]   (overall width below and height on the left)",
    "dimradius": "dimradius NAME [at=X,Y]",
    "dimdiameter": "dimdiameter NAME [at=X,Y]",
    "dimangle": "dimangle VX,VY X1,Y1 X2,Y2 [r=R]   (the angle at VX,VY between the two points)",
    "hatch": "hatch NAMES [pattern=ANSI31] [scale=S] [angle=DEG]  or  hatch at=X,Y [pattern=...]",
    "move": "move NAMES by=DX,DY",
    "copy": "copy NAMES by=DX,DY [count=N] [name=NEW]",
    "rotate": "rotate NAMES angle=DEG [about=X,Y] [copy=true] [name=NEW]   (about: default their centre)",
    "scale": "scale NAMES factor=F [about=X,Y] [copy=true] [name=NEW]",
    "mirror": "mirror NAMES X1,Y1 X2,Y2 [keep=false] [name=NEW]   (keeps the originals unless keep=false)",
    "offset": "offset NAME distance=D [side=out|in|X,Y] [name=NEW]",
    "array": "array NAMES rows=N cols=N dx=D dy=D [name=NEW]  or  array NAMES count=N center=X,Y [angle=360] "
             "[rotate=false]",
    "fillet": "fillet NAME r=R   (rounds every corner of a polyline or rect)",
    "chamfer": "chamfer NAME d=D   (cuts every corner of a polyline or rect)",
    "erase": "erase NAMES",
    "explode": "explode NAMES [name=NEW]",
    "block": "block NAME from=NAMES [base=X,Y]   (the objects become one block reference)",
    "insert": "insert BLOCK|FILE.dxf at=X,Y [scale=S] [angle=DEG] [name=NEW]",
    "measure": "measure NAMES   (prints size, length, area after drawing)",
    "expect": "expect NAME area=A|perimeter=P|length=L|width=W|height=H|radius=R|count=N [tol=0.01]",
    "step": "step ID key=value ...   (any CADCraft command: cadcraft-lite commands WORD; $NAME = its handles)",
}
WORDS = tuple(USAGE)
HINTS = {  # words models reach for -> what to write instead
    "rectangle": "rect", "square": "rect X,Y size=WxH", "box": "rect", "polyline": "pline", "lwpolyline": "pline",
    "poly": "pline (or polygon)", "circ": "circle", "drill": "hole", "bolt": "holes X,Y count=N pcd=D d=D",
    "label": "text", "mtext": "text (\\n starts a new line)", "note": "text", "dimension": "dim",
    "dimlinear": "dim", "dimaligned": "dim ... aligned=true", "angle": "dimangle", "radius": "dimradius NAME",
    "diameter": "dimdiameter NAME", "fill": "hatch NAMES pattern=solid", "solid": "hatch NAMES pattern=solid",
    "color": "layer NAME color=red (or color= on a drawing line)", "linetype": "layer NAME linetype=dashed",
    "delete": "erase", "remove": "erase", "duplicate": "copy", "translate": "move", "resize": "scale",
    "flip": "mirror", "round": "fillet NAME r=R", "pattern": "array", "polar": "array NAMES count=N center=X,Y",
    "save": "leave it out: OUT's ending decides the file", "export": "leave it out: OUT's ending decides the file",
    "plot": "use a sheet line; OUT.pdf decides", "paper": "sheet", "page": "sheet", "unit": "units",
    "wall": "walls", "room": "rect (or walls ... close t=200)", "tile": "tiles", "map": "tiles",
    "title": "titleblock title=...", "frame": "titleblock", "border": "titleblock", "area": "measure or expect",
    "length": "measure or expect", "check": "expect", "assert": "expect", "verify": "expect",
}


# ---------- small helpers ----------

def num(v, where: str, what: str, chk: Problems, low=None, high=None, positive=False):
    if isinstance(v, bool) or v is None:
        chk.add(where, f"{what} needs a number")
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        chk.add(where, f"{what} must be a number, not {json.dumps(v)}")
        return None
    if positive and x <= 0:
        chk.add(where, f"{what} must be more than 0")
        return None
    if (low is not None and x < low) or (high is not None and x > high):
        chk.add(where, f"{what} must be from {fmt(low)} to {fmt(high)}, not {fmt(x)}")
        return None
    return x


def pt_value(v, where: str, what: str, chk: Problems):
    m = PT.match(str(v).strip()) if v is not None else None
    if not m:
        chk.add(where, f"{what} must be a point X,Y such as 10,20, not {json.dumps(v)}")
        return None
    return (float(m.group(1)), float(m.group(2)))


def size_value(v, where: str, chk: Problems):
    m = re.fullmatch(rf"({NUM})[x×X*]({NUM})", str(v).strip())
    if not m or float(m.group(1)) <= 0 or float(m.group(2)) <= 0:
        chk.add(where, f"size must be WIDTHxHEIGHT such as 100x60, not {json.dumps(v)}")
        return None
    return float(m.group(1)), float(m.group(2))


def color_value(v, where: str, chk: Problems):
    s = str(v).strip().lower()
    if s in COLORS or s in ("bylayer", "byblock"):
        return {"bylayer": "ByLayer", "byblock": "ByBlock"}.get(s, s)
    if s in COLOR_WORDS:
        return COLOR_WORDS[s]
    if re.fullmatch(r"\d{1,3}", s) and 1 <= int(s) <= 255:
        return int(s)
    if re.fullmatch(r"#[0-9a-f]{6}", s):
        return ",".join(str(int(s[i:i + 2], 16)) for i in (1, 3, 5))
    if re.fullmatch(r"\d{1,3},\d{1,3},\d{1,3}", s):
        return s
    chk.add(where, f'color "{v}"? use a name ({", ".join(COLORS + tuple(COLOR_WORDS))}), 1-255, or #rrggbb'
                   f"{did_you_mean(s, COLORS + tuple(COLOR_WORDS))}")
    return None


def nice(x: float) -> float:
    """The nearest 1-2-5 step (0.5, 1, 2, 5, 10, 20, 50...)."""
    if x <= 0:
        return 1.0
    e = math.floor(math.log10(x))
    best = min((abs(math.log10(x) - math.log10(m * 10 ** e)), m * 10 ** e) for m in (1, 2, 5, 10))
    return best[1]


def ratio(s: str):
    m = re.fullmatch(rf"({NUM})\s*:\s*({NUM})", str(s).strip())
    if not m or float(m.group(1)) <= 0 or float(m.group(2)) <= 0:
        return None
    return float(m.group(1)), float(m.group(2))


def paper_key(name: str):
    low = {k.lower().replace(" ", ""): k for k in PAPERS}
    return low.get(name.lower().replace(" ", "").replace("iso", ""))


def digits(x: float, other: float | None = None) -> tuple[str, str]:
    """x (and other) with as many decimals as it takes to tell them apart, or to show x is not 0 (at least
    2, at most 12): 268.2743 and 268.27, not 268.27 twice."""
    def dec(v, n):
        t = f"{v:.{n}f}".rstrip("0").rstrip(".")
        return "0" if t in ("-0", "") else t
    for n in range(2, 13):
        a, b = dec(x, n), dec(other, n) if other is not None else ""
        if (a != b) if other is not None else (a != "0" or x == 0):
            break
    return a, b


def polar(p, d, a):
    return (p[0] + d * math.cos(math.radians(a)), p[1] + d * math.sin(math.radians(a)))


def L(p):
    return [round(p[0], 9), round(p[1], 9)]


# ---------- the plan ----------

class Plan:
    """Plan lines -> ops [{where, do, ...}] with every problem collected in self.chk."""

    def __init__(self, text: str, lists: dict, editing: bool = False, layers=()) -> None:
        self.chk, self.lists, self.ops = Problems(), lists, []
        self.inputs: list[Path] = []  # every file the plan reads (insert FILE.dxf, a raw step's file=/path=)
        self.outputs: list[Path] = []  # every file a raw step writes besides OUT (dataextraction file=...)
        self.base = Path.cwd()  # the plan's folder
        self.names: dict[str, str] = {}
        self.layers = {lname.lower() for lname in layers} | {"0"}
        self.units, self.sheet, self.textsize, self.version = None, None, None, None
        self.titleblock, self.drawn, self.editing = None, False, editing
        self.last = (0.0, 0.0)
        for where, line in plan_lines(text):
            self.line(where, line)
        self.sheet_and_titleblock()
        for f in list(self.inputs):  # what an inserted drawing reads in turn: its xrefs and images
            self.inputs += [r for r in drawing_refs(f) if r not in self.inputs]

    def sheet_and_titleblock(self) -> None:
        """A title block frames a sheet, and its scale= is the sheet's plot scale (so label and print agree)."""
        tb = self.titleblock
        if not tb:
            return
        if not self.sheet:
            return self.chk.add(tb["where"], "a titleblock needs a sheet line first, e.g. sheet A3 (the paper it frames)")
        sc = ratio(tb["scale"]) if tb.get("scale") else None
        if sc and self.sheet["scale"] and sc != self.sheet["scale"]:
            a, b = self.sheet["scale"]
            self.chk.add(tb["where"], f"titleblock scale={tb['scale']} and the sheet line's scale={fmt(a)}:{fmt(b)} "
                                      f"disagree: give the scale once, on the sheet line")
        elif sc:
            self.sheet["scale"] = sc

    # --- pieces shared by the words ---
    def points(self, toks, where, what="points"):
        """X,Y / @DX,DY / @LEN<ANGLE tokens -> points; (points, the tokens that are not points)."""
        pts, rest = [], []
        for i, t in enumerate(toks):
            m, r, p = PT.match(t), REL.match(t), POLAR.match(t)
            if m:
                q = (float(m.group(1)), float(m.group(2)))
            elif r:
                q = (self.last[0] + float(r.group(1)), self.last[1] + float(r.group(2)))
            elif p:
                q = polar(self.last, float(p.group(1)), float(p.group(2)))
            else:
                rest = toks[i:]
                break
            pts.append(q)
            self.last = q
        return pts, rest

    def targets(self, tok: str, where: str):
        """NAME[,NAME...] / all / last / layer:NAME -> a list of target words (checked)."""
        out = []
        for t in [x for x in str(tok).split(",") if x]:
            if t in ("all", "last") or t.lower().startswith("layer:"):
                if t.lower().startswith("layer:") and t[6:].lower() not in self.layers:
                    self.chk.add(where, f'no layer "{t[6:]}" yet{did_you_mean(t[6:], self.layers)}: make it '
                                        f"with a layer line first")
                out.append(t)
            elif t in self.names:
                out.append(t)
            else:
                known = list(self.names)
                self.chk.add(where, f'no object named "{t}" before this line{did_you_mean(t, known)}'
                                    + ("" if known else " (give a drawing line name=" + t + " first)"))
        return out

    def new_name(self, opts, where):
        n = opts.get("name")
        if n is None:
            return None
        n = str(n)
        if not NAME.match(n) or n in ("all", "last"):
            self.chk.add(where, f'name "{n}" must be one word of letters, digits, _ or - (not all/last)')
            return None
        if n in self.names:
            self.chk.add(where, f'name "{n}" is already used on {self.names[n]}: pick another')
            return None
        self.names[n] = where
        return n

    def common(self, opts, where, op):
        """name= layer= color= on a line that makes objects."""
        if (n := self.new_name(opts, where)) is not None:
            op["name"] = n
        if "layer" in opts:
            lay = str(opts["layer"])
            if lay.lower() not in self.layers:
                self.chk.add(where, f'no layer "{lay}" yet{did_you_mean(lay, self.layers)}: add a line '
                                    f'"layer {lay} color=..." before this one')
            op["layer"] = lay
        if "color" in opts and (c := color_value(opts["color"], where, self.chk)) is not None:
            op["color"] = c
        return op

    def add(self, where, do, opts=None, **kw):
        op = {"where": where, "do": do, **kw}
        if opts is not None:
            self.common(opts, where, op)
        self.ops.append(op)
        return op

    def need(self, opts, key, where, word, **rules):
        if key not in opts:
            self.chk.add(where, f"{word} needs {key}=; usage: {USAGE[word]}")
            return None
        return num(opts[key], where, key, self.chk, **rules)

    # --- one line ---
    def line(self, where: str, line: str) -> None:
        chk = self.chk
        head = line.split(None, 1)[0]
        word = head.lower()
        if word in ("step", "steps"):
            return self.step(where, line.split(None, 1)[1] if " " in line.strip() else "")
        flags = []  # bare words such as center, close, portrait: anywhere on the line, not swallowed by a key=
        if BARE.get(word):
            parts = line.split()
            flags = list(dict.fromkeys(t.lower() for t in parts[1:] if t.lower() in BARE[word]))
            line = " ".join([parts[0]] + [t for t in parts[1:] if t.lower() not in BARE[word]])
        opts, rest = settings(" " + line)
        toks = rest.split()[1:] + (flags if word == "sheet" else flags[-1:])
        if word not in USAGE:
            if word in HINTS:
                chk.add(where, f'"{head}" is not a plan word: use {HINTS[word]}')
            else:
                dym = did_you_mean(word, WORDS)
                chk.add(where, f'"{head}" is not a plan word{dym}' + ("" if dym else "; words: " + ", ".join(WORDS))
                        + " (cadcraft-lite words shows them all)")
            return
        usage = USAGE[word]
        geometry = word not in ("units", "layer", "sheet", "textsize", "version", "measure", "expect", "titleblock")

        def keys(*allowed, common=True):
            chk.keys(opts, set(allowed) | (set(COMMON) if common else set()), where, usage)

        if word == "units":
            keys(common=False)
            u = UNIT_ALIASES.get(toks[0].lower()) if len(toks) == 1 else None
            if not u:
                chk.add(where, f"usage: {usage}")
            elif self.drawn:
                chk.add(where, "put the units line first, before anything is drawn")
            else:
                self.units = u
                self.add(where, "units", units=u)
            return
        if geometry:
            self.drawn = True
        if word == "layer":
            keys("color", "linetype", "weight", "lineweight", common=False)
            name = " ".join(toks)
            if not name:
                return chk.add(where, f"which layer? usage: {usage}")
            op = {"where": where, "do": "layer", "layer": name}
            if "color" in opts and (c := color_value(opts["color"], where, chk)) is not None:
                op["color"] = c
            lt = opts.get("linetype")
            if lt is not None:
                lts = self.lists["linetypes"]
                lt = LT_ALIASES.get(str(lt).lower(), lt)
                hit = {x.lower(): x for x in lts}.get(str(lt).lower())
                if not hit:
                    chk.add(where, f'no linetype "{lt}"{did_you_mean(str(lt), lts)}; list them: '
                                   f"cadcraft-lite names linetypes")
                op["linetype"] = hit
            w = opts.get("weight", opts.get("lineweight"))
            if w is not None and (w := num(w, where, "weight", chk, 0, 2.11)) is not None:
                op["weight"] = min(WEIGHTS, key=lambda x: abs(x - w))
            self.layers.add(name.lower())
            self.ops.append(op)
            return
        if word == "sheet":
            keys("scale", common=False)
            orient = "landscape"
            words = []
            for t in toks:
                if t.lower() in ("landscape", "portrait"):
                    orient = t.lower()
                else:
                    words.append(t)
            key = paper_key(" ".join(words)) if words else None
            if not key:
                chk.add(where, f'paper "{" ".join(words)}"? use one of: {", ".join(PAPERS)}'
                               f"{did_you_mean(' '.join(words), PAPERS)}")
                return
            sc = None
            if "scale" in opts and str(opts["scale"]).lower() != "fit":
                sc = ratio(opts["scale"])
                if not sc:
                    chk.add(where, f'scale must look like 1:50 or 2:1 (paper:real), or fit, not "{opts["scale"]}"')
            self.sheet = {"paper": key, "landscape": orient == "landscape", "scale": sc, "where": where}
            return
        if word == "textsize":
            keys(common=False)
            if len(toks) != 1 or (h := num(toks[0], where, "textsize", chk, positive=True)) is None:
                return chk.add(where, f"usage: {usage}") if len(toks) != 1 else None
            self.textsize = h
            return
        if word == "version":
            keys(common=False)
            if len(toks) != 1 or not toks[0].isdigit() or int(toks[0]) not in VERSIONS:
                return chk.add(where, f"usage: {usage}")
            self.version = int(toks[0])
            return
        if word == "titleblock":
            keys("title", "by", "date", "number", "material", "company", "scale", common=False)
            if toks:
                chk.add(where, f'put the words in settings, e.g. title="{" ".join(toks)}"; usage: {usage}')
            self.titleblock = {k: raw_value(opts, k) for k in opts}
            self.titleblock["where"] = where
            if "scale" in opts and str(opts["scale"]).lower() != "fit" and not ratio(opts["scale"]):
                chk.add(where, f'scale must look like 1:50 or 2:1 (paper:real), not "{opts["scale"]}"')
            return
        getattr(self, "w_" + word)(where, toks, opts, keys, usage)

    # --- drawing words ---
    def w_line(self, where, toks, opts, keys, usage):
        keys()
        pts, rest = self.points(toks, where)
        if len(pts) < 2 or rest:
            return self.chk.add(where, f"line needs two or more points{self.stray(rest)}; usage: {usage}")
        self.add(where, "cmd", opts, cmd="line", params={"points": [L(p) for p in pts]})

    def stray(self, rest):
        return f' ("{" ".join(rest)}" is not a point X,Y)' if rest else ""

    def w_pline(self, where, toks, opts, keys, usage):
        keys("round", "width", "closed")
        close = opts.get("closed") is True
        if toks and toks[-1].lower() in ("close", "closed"):
            close, toks = True, toks[:-1]
        pts, rest = self.points(toks, where)
        if len(pts) < 2 or rest:
            return self.chk.add(where, f"pline needs two or more points{self.stray(rest)}; usage: {usage}")
        p = {"vertices": [L(q) for q in pts], "closed": close}
        if "width" in opts and (w := num(opts["width"], where, "width", self.chk, 0)) is not None:
            p["width"] = w
        op = self.add(where, "cmd", opts, cmd="pline", params=p)
        if "round" in opts and (r := num(opts["round"], where, "round", self.chk, positive=True)) is not None:
            op["fillet"] = r

    def w_rect(self, where, toks, opts, keys, usage):
        keys("size", "round", "chamfer", "angle", "center")
        center = opts.get("center") is True
        if toks and toks[-1].lower() in ("center", "centre", "centered"):
            center, toks = True, toks[:-1]
        pts, rest = self.points(toks, where)
        p = {}
        if rest:
            return self.chk.add(where, f"rect takes points{self.stray(rest)}; usage: {usage}")
        if "size" in opts:
            sz = size_value(opts["size"], where, self.chk)
            if len(pts) != 1:
                return self.chk.add(where, f"rect with size= takes one point (its corner, or centre with center); "
                                           f"usage: {usage}")
            if not sz:
                return
            if center:
                p = {"p1": L(pts[0]), "dimensions": list(sz), "center": True}
            else:
                p = {"p1": L(pts[0]), "p2": L((pts[0][0] + sz[0], pts[0][1] + sz[1]))}
        elif len(pts) == 2:
            if pts[0][0] == pts[1][0] or pts[0][1] == pts[1][1]:
                return self.chk.add(where, "rect corners must differ in X and in Y (opposite corners)")
            p = {"p1": L(pts[0]), "p2": L(pts[1])}
        else:
            return self.chk.add(where, f"rect needs two corners, or one point and size=; usage: {usage}")
        if "round" in opts and (r := num(opts["round"], where, "round", self.chk, positive=True)) is not None:
            p["fillet"] = r
        if "chamfer" in opts and (c := num(opts["chamfer"], where, "chamfer", self.chk, positive=True)) is not None:
            p["chamfer"] = [c, c]
        if "angle" in opts and (a := num(opts["angle"], where, "angle", self.chk)) is not None:
            # CADCraft skews a rotated corner-form rect (40x20 at 30 deg came out 119.62 in area, at 90 not
            # turned), but turns the centre form exactly: so give it the centre, turned about the first corner
            if p.get("center"):
                c, (w, h) = pts[0], sz
            else:
                (x1, y1), (x2, y2) = p.pop("p1"), p.pop("p2")
                w, h = x2 - x1, y2 - y1
                c = polar((x1, y1), math.hypot(w, h) / 2, math.degrees(math.atan2(h, w)) + a)
            p.update(p1=L(c), dimensions=[abs(w), abs(h)], center=True, rotation=a)
        self.add(where, "cmd", opts, cmd="rectang", params=p)

    def radius(self, opts, where, word):
        if "r" in opts and "d" in opts:
            self.chk.add(where, "give r= or d=, not both")
            return None
        if "d" in opts:
            d = num(opts["d"], where, "d", self.chk, positive=True)
            return d / 2 if d else None
        if "r" in opts:
            return num(opts["r"], where, "r", self.chk, positive=True)
        if "radius" in opts:
            return num(opts["radius"], where, "radius", self.chk, positive=True)
        if "diameter" in opts:
            d = num(opts["diameter"], where, "diameter", self.chk, positive=True)
            return d / 2 if d else None
        self.chk.add(where, f"{word} needs r= or d=; usage: {USAGE[word]}")
        return None

    def w_circle(self, where, toks, opts, keys, usage, word="circle"):
        keys("r", "d", "radius", "diameter")
        pts, rest = self.points(toks, where)
        if len(pts) != 1 or rest:
            return self.chk.add(where, f"{word} takes one centre point{self.stray(rest)}; usage: {usage}")
        r = self.radius(opts, where, word)
        if r:
            self.add(where, "cmd", opts, cmd="circle", params={"center": L(pts[0]), "radius": r})

    def w_hole(self, where, toks, opts, keys, usage):
        self.w_circle(where, toks, opts, keys, usage, "hole")

    def w_holes(self, where, toks, opts, keys, usage):
        keys("count", "pcd", "start", "rows", "cols", "dx", "dy", "d", "r")
        pts, rest = self.points(toks, where)
        if len(pts) != 1 or rest:
            return self.chk.add(where, f"holes takes one point{self.stray(rest)}; usage: {usage}")
        r = self.radius(opts, where, "holes")
        centres = []
        if "count" in opts or "pcd" in opts:
            n = self.need(opts, "count", where, "holes", low=1, high=1000)
            pcd = self.need(opts, "pcd", where, "holes", positive=True)
            start = num(opts.get("start", 0), where, "start", self.chk)
            if n and pcd and start is not None:
                centres = [polar(pts[0], pcd / 2, start + 360 * i / int(n)) for i in range(int(n))]
        elif "rows" in opts or "cols" in opts:
            rows = num(opts.get("rows", 1), where, "rows", self.chk, 1, 1000)
            cols = num(opts.get("cols", 1), where, "cols", self.chk, 1, 1000)
            dx = num(opts.get("dx", 0), where, "dx", self.chk)
            dy = num(opts.get("dy", 0), where, "dy", self.chk)
            if (rows or 0) > 1 and "dy" not in opts or (cols or 0) > 1 and "dx" not in opts:
                self.chk.add(where, "holes with rows/cols needs dx= (between columns) and dy= (between rows)")
            elif None not in (rows, cols, dx, dy):
                centres = [(pts[0][0] + c * dx, pts[0][1] + rw * dy) for rw in range(int(rows)) for c in range(int(cols))]
        else:
            return self.chk.add(where, f"holes needs count= and pcd= (a bolt circle) or rows= cols= dx= dy=; "
                                       f"usage: {usage}")
        if r and centres:
            self.add(where, "many", opts, cmds=[("circle", {"center": L(c), "radius": r}) for c in centres])

    def w_slot(self, where, toks, opts, keys, usage):
        keys("w", "width")
        pts, rest = self.points(toks, where)
        if len(pts) != 2 or rest:
            return self.chk.add(where, f"slot takes two points{self.stray(rest)}; usage: {usage}")
        w = opts.get("w", opts.get("width"))
        w = num(w, where, "w", self.chk, positive=True) if w is not None else \
            self.chk.add(where, f"slot needs w= (its width); usage: {usage}")
        (x1, y1), (x2, y2) = pts
        n = math.hypot(x2 - x1, y2 - y1)
        if n == 0:
            return self.chk.add(where, "slot ends are the same point: use hole X,Y d=W")
        if w:
            r = w / 2
            nx, ny = -(y2 - y1) / n * r, (x2 - x1) / n * r
            v = [{"p": L((x1 - nx, y1 - ny)), "bulge": 0}, {"p": L((x2 - nx, y2 - ny)), "bulge": 1},
                 {"p": L((x2 + nx, y2 + ny)), "bulge": 0}, {"p": L((x1 + nx, y1 + ny)), "bulge": 1}]
            self.add(where, "cmd", opts, cmd="pline", params={"vertices": v, "closed": True})

    def w_arc(self, where, toks, opts, keys, usage):
        keys("r", "d", "from", "to", "start", "end")
        pts, rest = self.points(toks, where)
        if rest:
            return self.chk.add(where, f"arc takes points{self.stray(rest)}; usage: {usage}")
        if len(pts) == 3:
            return self.add(where, "cmd", opts, cmd="arc", params={"p1": L(pts[0]), "p2": L(pts[1]), "p3": L(pts[2])})
        if len(pts) != 1:
            return self.chk.add(where, f"usage: {usage}")
        r = self.radius(opts, where, "arc")
        a = opts.get("from", opts.get("start"))
        b = opts.get("to", opts.get("end"))
        if a is None or b is None:
            return self.chk.add(where, f"arc needs from= and to= (degrees, counterclockwise); usage: {usage}")
        a, b = num(a, where, "from", self.chk), num(b, where, "to", self.chk)
        if r and a is not None and b is not None:
            self.add(where, "cmd", opts, cmd="arc", params={"center": L(pts[0]), "radius": r, "start": a, "end": b})

    def w_polygon(self, where, toks, opts, keys, usage):
        keys("sides", "r", "d", "edge", "angle")
        pts, rest = self.points(toks, where)
        if len(pts) != 1 or rest:
            return self.chk.add(where, f"polygon takes one centre point{self.stray(rest)}; usage: {usage}")
        n = self.need(opts, "sides", where, "polygon", low=3, high=1024)
        r = self.radius(opts, where, "polygon")
        if n and r:
            p = {"sides": int(n), "center": L(pts[0]), "radius": r, "inscribed": opts.get("edge") is not True}
            if "angle" in opts and (a := num(opts["angle"], where, "angle", self.chk)) is not None:
                p["angle"] = a
            self.add(where, "cmd", opts, cmd="polygon", params=p)

    def w_ellipse(self, where, toks, opts, keys, usage):
        keys("rx", "ry", "angle")
        pts, rest = self.points(toks, where)
        if len(pts) != 1 or rest:
            return self.chk.add(where, f"ellipse takes one centre point{self.stray(rest)}; usage: {usage}")
        rx, ry = self.need(opts, "rx", where, "ellipse", positive=True), self.need(opts, "ry", where, "ellipse", positive=True)
        a = num(opts.get("angle", 0), where, "angle", self.chk)
        if rx and ry and a is not None:
            if ry > rx:
                rx, ry, a = ry, rx, a + 90
            major = polar((0, 0), rx, a)
            self.add(where, "cmd", opts, cmd="ellipse", params={"center": L(pts[0]), "major": L(major), "ratio": ry / rx})

    def w_point(self, where, toks, opts, keys, usage):
        keys()
        pts, rest = self.points(toks, where)
        if len(pts) != 1 or rest:
            return self.chk.add(where, f"usage: {usage}")
        self.add(where, "cmd", opts, cmd="point", params={"at": L(pts[0])})

    def w_text(self, where, toks, opts, keys, usage):
        keys("h", "height", "align", "angle", "width")
        pts, rest = self.points(toks[:1], where)
        words = " ".join(toks[1:]).strip()
        if len(pts) != 1 or not words:
            return self.chk.add(where, f"text needs a point and words, e.g. text 10,20 Kitchen h=5; usage: {usage}")
        words = words[1:-1] if len(words) > 1 and words[0] == words[-1] == '"' else words
        p = {"at": L(pts[0]), "text": words}
        h = opts.get("h", opts.get("height"))
        if h is not None and (h := num(h, where, "h", self.chk, positive=True)) is not None:
            p["height"] = h
        if "angle" in opts and (a := num(opts["angle"], where, "angle", self.chk)) is not None:
            p["rotation"] = a
        if "align" in opts:
            al = ALIGN.get(str(opts["align"]).lower())
            if not al:
                self.chk.add(where, f'align must be left, center, right, middle or TL..BR, not "{opts["align"]}"')
            p["justify"] = al
        cmd = "text"
        if "\\n" in words or "width" in opts:
            cmd = "mtext"
            p["text"] = words.replace("\\n", "\\P")
            if "width" in opts and (w := num(opts["width"], where, "width", self.chk, positive=True)) is not None:
                p["width"] = w
            if "justify" in p and len(p["justify"]) == 1:
                p["justify"] = "T" + p["justify"]
            if "justify" in p and p["justify"] == "M":
                p["justify"] = "MC"
        self.add(where, "text", opts, cmd=cmd, params=p)

    def w_leader(self, where, toks, opts, keys, usage):
        keys("h")
        pts, rest = self.points(toks, where)
        if len(pts) < 2 or not rest:
            return self.chk.add(where, f"leader needs two points then words; usage: {usage}")
        self.add(where, "leader", opts, points=[L(p) for p in pts], text=" ".join(rest))

    def w_door(self, where, toks, opts, keys, usage):
        keys("w", "width", "angle", "swing", "wall")
        pts, rest = self.points(toks, where)
        if len(pts) != 1 or rest:
            return self.chk.add(where, f"door takes one hinge point{self.stray(rest)}; usage: {usage}")
        w = opts.get("w", opts.get("width"))
        w = num(w, where, "w", self.chk, positive=True) if w is not None else \
            self.chk.add(where, f"door needs w= (its width); usage: {usage}")
        a = num(opts.get("angle", 0), where, "angle", self.chk)
        swing = str(opts.get("swing", "left")).lower()
        if swing not in ("left", "right"):
            return self.chk.add(where, "swing must be left or right")
        if w and a is not None and "wall" in opts:
            self.add(where, "opening", opts, kind="door", wall=self.targets(str(opts["wall"]), where),
                     a=L(pts[0]), b=L(polar(pts[0], w, a)), w=w, angle=a, swing=swing)
        elif w and a is not None:
            h = pts[0]
            if swing == "left":
                leaf, arc = polar(h, w, a + 90), {"center": L(h), "radius": w, "start": a, "end": a + 90}
            else:
                leaf, arc = polar(h, w, a - 90), {"center": L(h), "radius": w, "start": a - 90, "end": a}
            self.add(where, "many", opts, cmds=[("line", {"points": [L(h), L(leaf)]}), ("arc", arc)])

    def w_window(self, where, toks, opts, keys, usage):
        keys("t", "wall")
        pts, rest = self.points(toks, where)
        if len(pts) != 2 or rest:
            return self.chk.add(where, f"window takes two points{self.stray(rest)}; usage: {usage}")
        if "wall" in opts:  # the frame spans the wall, whichever side its points are on
            if "t" in opts:
                num(opts["t"], where, "t", self.chk, positive=True)
            return self.add(where, "opening", opts, kind="window", wall=self.targets(str(opts["wall"]), where),
                            a=L(pts[0]), b=L(pts[1]))
        t = self.need(opts, "t", where, "window", positive=True)
        (x1, y1), (x2, y2) = pts
        n = math.hypot(x2 - x1, y2 - y1)
        if t and n:
            nx, ny = -(y2 - y1) / n * t, (x2 - x1) / n * t
            box = [(x1, y1), (x2, y2), (x2 + nx, y2 + ny), (x1 + nx, y1 + ny)]
            mid = [(x1 + nx / 2, y1 + ny / 2), (x2 + nx / 2, y2 + ny / 2)]
            self.add(where, "many", opts, cmds=[("pline", {"vertices": [L(p) for p in box], "closed": True}),
                                               ("line", {"points": [L(p) for p in mid]})])

    def w_walls(self, where, toks, opts, keys, usage):
        keys("t", "side", "closed")
        close = opts.get("closed") is True
        if toks and toks[-1].lower() in ("close", "closed"):
            close, toks = True, toks[:-1]
        pts, rest = self.points(toks, where)
        if len(pts) < 2 or rest:
            return self.chk.add(where, f"walls needs two or more points{self.stray(rest)}; usage: {usage}")
        t = self.need(opts, "t", where, "walls", positive=True)
        sides = ("out", "in", "center") if close else ("center", "left", "right")
        side = str(opts.get("side", sides[0])).lower()
        if side not in sides:
            return self.chk.add(where, f"side must be one of: {', '.join(sides)} for "
                                       f"{'closed' if close else 'open'} walls (not {side})")
        if close and len(pts) < 3:
            return self.chk.add(where, "closed walls need three or more points")
        if t:
            self.add(where, "walls", opts, points=[L(p) for p in pts], closed=close, t=t, side=side)

    def w_grid(self, where, toks, opts, keys, usage):
        keys("cols", "rows", "size", "w", "h")
        pts, rest = self.points(toks, where)
        if len(pts) != 1 or rest:
            return self.chk.add(where, f"grid takes one corner point{self.stray(rest)}; usage: {usage}")
        cols, rows = self.need(opts, "cols", where, "grid", low=1, high=500), self.need(opts, "rows", where, "grid", low=1, high=500)
        if "size" in opts:
            cw = ch = num(opts["size"], where, "size", self.chk, positive=True)
        else:
            cw = self.need(opts, "w", where, "grid", positive=True)
            ch = self.need(opts, "h", where, "grid", positive=True)
        if cols and rows and cw and ch:
            x0, y0 = pts[0]
            c, r = int(cols), int(rows)
            cmds = [("line", {"points": [L((x0 + i * cw, y0)), L((x0 + i * cw, y0 + r * ch))]}) for i in range(c + 1)]
            cmds += [("line", {"points": [L((x0, y0 + j * ch)), L((x0 + c * cw, y0 + j * ch))]}) for j in range(r + 1)]
            self.add(where, "many", opts, cmds=cmds)

    def w_tiles(self, where, toks, opts, keys, usage):
        keys("size", "rows", "fill")
        pts, rest = self.points(toks, where)
        if len(pts) != 1 or rest:
            return self.chk.add(where, f"tiles takes one corner point (bottom left){self.stray(rest)}; usage: {usage}")
        s = self.need(opts, "size", where, "tiles", positive=True)
        rows = str(opts.get("rows", "")).strip('"').split("|") if "rows" in opts else []
        if not rows or not any(rows):
            return self.chk.add(where, f"tiles needs rows=, e.g. rows=#####|#..S#|#####; usage: {usage}")
        if not s:
            return
        x0, y0 = pts[0]
        walls, labels = [], []
        for j, row in enumerate(rows):
            y = y0 + (len(rows) - 1 - j) * s
            i = 0
            while i < len(row):
                ch = row[i]
                if ch == "#":
                    k = i
                    while k < len(row) and row[k] == "#":
                        k += 1
                    walls.append(((x0 + i * s, y), (x0 + k * s, y + s)))
                    i = k
                    continue
                if ch not in "._ -":
                    labels.append((ch, (x0 + (i + 0.5) * s, y + 0.5 * s)))
                i += 1
        width = max(len(r) for r in rows)
        self.add(where, "tiles", opts, walls=[(L(a), L(b)) for a, b in walls], labels=labels, size=s,
                 fill=opts.get("fill", True) is not False,
                 frame=(L((x0, y0)), L((x0 + width * s, y0 + len(rows) * s))))

    def w_north(self, where, toks, opts, keys, usage):
        keys("size")
        pts, rest = self.points(toks, where)
        if len(pts) != 1 or rest:
            return self.chk.add(where, f"usage: {usage}")
        s = num(opts["size"], where, "size", self.chk, positive=True) if "size" in opts else None
        self.add(where, "north", opts, at=L(pts[0]), size=s)

    # --- annotation ---
    def w_dim(self, where, toks, opts, keys, usage):
        keys("offset", "aligned", "text")
        pts, rest = self.points(toks, where)
        if len(pts) != 2 or rest:
            return self.chk.add(where, f"dim takes two points{self.stray(rest)} (for a circle: dimdiameter NAME); "
                                       f"usage: {usage}")
        off = num(opts["offset"], where, "offset", self.chk) if "offset" in opts else None
        if pts[0] == pts[1]:
            return self.chk.add(where, "dim points are the same point")
        self.add(where, "dim", opts, p1=L(pts[0]), p2=L(pts[1]), offset=off, aligned=opts.get("aligned") is True,
                 text=str(opts["text"]) if "text" in opts else None)

    def w_dims(self, where, toks, opts, keys, usage):
        keys("offset")
        if len(toks) != 1:
            return self.chk.add(where, f"usage: {usage}")
        t = self.targets(toks[0], where)
        off = num(opts["offset"], where, "offset", self.chk) if "offset" in opts else None
        self.add(where, "dims", opts, targets=t, offset=off)

    def w_dimradius(self, where, toks, opts, keys, usage, kind="radius"):
        keys("at")
        if len(toks) != 1:
            return self.chk.add(where, f"usage: {usage}")
        t = self.targets(toks[0], where)
        at = pt_value(opts["at"], where, "at", self.chk) if "at" in opts else None
        self.add(where, "dimr", opts, targets=t, kind=kind, at=L(at) if at else None)

    def w_dimdiameter(self, where, toks, opts, keys, usage):
        self.w_dimradius(where, toks, opts, keys, usage, "diameter")

    def w_dimangle(self, where, toks, opts, keys, usage):
        keys("r")
        pts, rest = self.points(toks, where)
        if len(pts) != 3 or rest:
            return self.chk.add(where, f"usage: {usage}")
        r = num(opts["r"], where, "r", self.chk, positive=True) if "r" in opts else None
        self.add(where, "dimangle", opts, v=L(pts[0]), p1=L(pts[1]), p2=L(pts[2]), r=r)

    def w_hatch(self, where, toks, opts, keys, usage):
        keys("pattern", "scale", "angle", "at")
        pats = self.lists["patterns"]
        pat = str(opts.get("pattern", "ANSI31"))
        hit = {p.lower(): p for p in pats}.get(pat.lower())
        if not hit:
            self.chk.add(where, f'no hatch pattern "{pat}"{did_you_mean(pat, pats)}; list them: '
                                f"cadcraft-lite names patterns")
        op = {"pattern": hit}
        if "scale" in opts:
            op["scale"] = num(opts["scale"], where, "scale", self.chk, positive=True)
        if "angle" in opts:
            op["angle"] = num(opts["angle"], where, "angle", self.chk)
        if "at" in opts:
            ps = [pt_value(v, where, "at", self.chk) for v in str(opts["at"]).split(";")]
            op["points"] = [L(p) for p in ps if p]
            if toks:
                self.chk.add(where, f"hatch takes NAMES or at=X,Y, not both; usage: {usage}")
        elif len(toks) == 1:
            op["targets"] = self.targets(toks[0], where)
        else:
            return self.chk.add(where, f"hatch which objects? usage: {usage}")
        self.add(where, "hatch", opts, **op)

    # --- changing objects ---
    def modify(self, where, toks, opts, keys, usage, word, allowed, n_pts=0):
        keys(*allowed)
        if not toks:
            self.chk.add(where, f"{word} which objects? usage: {usage}")
            return None, []
        t = self.targets(toks[0], where)
        pts, rest = self.points(toks[1:], where)
        if len(pts) != n_pts or rest:
            self.chk.add(where, f"usage: {usage}")
        return t, pts

    def opt_pt(self, opts, key, where):
        return L(pt_value(opts[key], where, key, self.chk) or (0, 0)) if key in opts else None

    def w_move(self, where, toks, opts, keys, usage):
        t, _ = self.modify(where, toks, opts, keys, usage, "move", ("by",))
        if "by" not in opts:
            return self.chk.add(where, f"move needs by=DX,DY; usage: {usage}")
        self.add(where, "move", None, targets=t, by=self.opt_pt(opts, "by", where))

    def w_copy(self, where, toks, opts, keys, usage):
        t, _ = self.modify(where, toks, opts, keys, usage, "copy", ("by", "count"))
        if "by" not in opts:
            return self.chk.add(where, f"copy needs by=DX,DY; usage: {usage}")
        n = num(opts.get("count", 1), where, "count", self.chk, 1, 10000)
        self.add(where, "copy", opts, targets=t, by=self.opt_pt(opts, "by", where), count=int(n or 1))

    def w_rotate(self, where, toks, opts, keys, usage):
        t, _ = self.modify(where, toks, opts, keys, usage, "rotate", ("angle", "about", "copy"))
        a = self.need(opts, "angle", where, "rotate")
        self.add(where, "rotate", opts, targets=t, angle=a, about=self.opt_pt(opts, "about", where),
                 copy=opts.get("copy") is True)

    def w_scale(self, where, toks, opts, keys, usage):
        t, _ = self.modify(where, toks, opts, keys, usage, "scale", ("factor", "about", "copy"))
        f = self.need(opts, "factor", where, "scale", positive=True)
        self.add(where, "scale", opts, targets=t, factor=f, about=self.opt_pt(opts, "about", where),
                 copy=opts.get("copy") is True)

    def w_mirror(self, where, toks, opts, keys, usage):
        t, pts = self.modify(where, toks, opts, keys, usage, "mirror", ("keep",), 2)
        if len(pts) == 2:
            self.add(where, "mirror", opts, targets=t, p1=L(pts[0]), p2=L(pts[1]), keep=opts.get("keep") is not False)

    def w_offset(self, where, toks, opts, keys, usage):
        t, _ = self.modify(where, toks, opts, keys, usage, "offset", ("distance", "side"))
        d = self.need(opts, "distance", where, "offset", positive=True)
        side = str(opts.get("side", "out")).lower()
        if side not in ("out", "in") and not PT.match(side):
            self.chk.add(where, f"side must be out, in or a point X,Y on the side to offset to, not {side}")
        self.add(where, "offset", opts, targets=t, distance=d, side=side)

    def w_array(self, where, toks, opts, keys, usage):
        t, _ = self.modify(where, toks, opts, keys, usage, "array",
                           ("rows", "cols", "dx", "dy", "count", "center", "angle", "rotate"))
        if "count" in opts or "center" in opts:
            n = self.need(opts, "count", where, "array", low=2, high=10000)
            if "center" not in opts:
                return self.chk.add(where, f"a polar array needs center=X,Y; usage: {usage}")
            a = num(opts.get("angle", 360), where, "angle", self.chk, -360, 360)
            self.add(where, "polar", opts, targets=t, count=int(n or 2), center=self.opt_pt(opts, "center", where),
                     angle=a, rotate=opts.get("rotate") is not False)
        else:
            rows = num(opts.get("rows", 1), where, "rows", self.chk, 1, 1000)
            cols = num(opts.get("cols", 1), where, "cols", self.chk, 1, 1000)
            if (rows or 1) > 1 and "dy" not in opts or (cols or 1) > 1 and "dx" not in opts:
                return self.chk.add(where, f"array needs dx= (between columns) and dy= (between rows); usage: {usage}")
            dx, dy = num(opts.get("dx", 0), where, "dx", self.chk), num(opts.get("dy", 0), where, "dy", self.chk)
            if (rows or 1) * (cols or 1) < 2:
                return self.chk.add(where, f"array needs rows= or cols= above 1; usage: {usage}")
            self.add(where, "grid_array", opts, targets=t, rows=int(rows or 1), cols=int(cols or 1), dx=dx, dy=dy)

    def w_fillet(self, where, toks, opts, keys, usage):
        t, _ = self.modify(where, toks, opts, keys, usage, "fillet", ("r",))
        r = self.need(opts, "r", where, "fillet", positive=True)
        self.add(where, "corners", None, targets=t, cmd="fillet", value={"radius": r})

    def w_chamfer(self, where, toks, opts, keys, usage):
        t, _ = self.modify(where, toks, opts, keys, usage, "chamfer", ("d",))
        d = self.need(opts, "d", where, "chamfer", positive=True)
        self.add(where, "corners", None, targets=t, cmd="chamfer", value={"d1": d, "d2": d})

    def w_erase(self, where, toks, opts, keys, usage):
        t, _ = self.modify(where, toks, opts, keys, usage, "erase", ())
        self.add(where, "erase", None, targets=t)

    def w_explode(self, where, toks, opts, keys, usage):
        t, _ = self.modify(where, toks, opts, keys, usage, "explode", ())
        self.add(where, "explode", opts, targets=t)

    def w_block(self, where, toks, opts, keys, usage):
        keys("from", "base")
        if len(toks) != 1 or not NAME.match(toks[0]):
            return self.chk.add(where, f"usage: {usage}")
        if "from" not in opts:
            return self.chk.add(where, f"block needs from=NAMES (the objects it is made of); usage: {usage}")
        t = self.targets(str(opts["from"]), where)
        self.lists.setdefault("blocks", set()).add(toks[0].lower())
        if toks[0] not in self.names:
            self.names[toks[0]] = where
        self.add(where, "block", None, block=toks[0], targets=t, base=self.opt_pt(opts, "base", where))

    def w_insert(self, where, toks, opts, keys, usage):
        keys("at", "scale", "angle")
        if len(toks) != 1 or "at" not in opts:
            return self.chk.add(where, f"usage: {usage}")
        src, f = toks[0], None
        if src.lower().endswith((".dxf", ".dwg")):
            try:
                f = str(resolve(str(read_path(src, self.base)), self.base, "insert"))
            except (Failed, OSError, ValueError) as e:
                return self.chk.add(where, str(e))
            self.inputs.append(Path(f))
        elif src.lower() not in self.lists.get("blocks", set()):
            return self.chk.add(where, f'no block "{src}" yet: make it with "block {src} from=NAMES" first, '
                                       f"or insert a FILE.dxf")
        sc = num(opts.get("scale", 1), where, "scale", self.chk, positive=True)
        a = num(opts.get("angle", 0), where, "angle", self.chk)
        p = {"name": Path(src).stem if f else src, "at": self.opt_pt(opts, "at", where), "scale": sc, "rotation": a}
        if f:
            p["file"] = f
        self.add(where, "cmd", opts, cmd="insert", params=p)

    # --- checks ---
    def w_measure(self, where, toks, opts, keys, usage):
        keys(common=False)
        if len(toks) != 1:
            return self.chk.add(where, f"usage: {usage}")
        self.add(where, "measure", None, targets=self.targets(toks[0], where))

    def w_expect(self, where, toks, opts, keys, usage):
        allowed = ("area", "perimeter", "length", "width", "height", "radius", "count")
        keys(*allowed, "tol", common=False)
        if len(toks) != 1:
            return self.chk.add(where, f"usage: {usage}")
        t = self.targets(toks[0], where)
        want = {k: num(v, where, k, self.chk, 0) for k, v in opts.items() if k in allowed}
        if not want:
            return self.chk.add(where, f"expect what? usage: {usage}")
        tol = num(opts.get("tol", 0.01), where, "tol", self.chk, 0)
        self.add(where, "expect", None, targets=t, want=want, tol=tol)

    def step(self, where, rest):
        s = parse_step(where, rest, self.chk)
        if not s:
            return
        self.drawn = True
        ident = s["id"]
        if ident.lower() in SAVE_IDS:
            return self.chk.add(where, f'leave out "{ident}": OUT\'s ending decides the file (a sheet line sets '
                                       "the PDF paper and scale)")
        check_steps([s], self.lists["commands"], self.chk, lookup="cadcraft-lite commands WORD",
                    refuse_writes=False)  # raw_step_check() below, with this tool's own WRITES and READERS
        s["params"] = step_files(ident, s["params"], self.base, self.chk, where, self.inputs, self.outputs)
        if ident in self.lists["commands"]:
            raw_step_check(ident, s["params"], self.lists["commands"], self.chk, where, self.inputs, self.base)
        for v in json.dumps(s["params"]).split('"'):
            if v.startswith("$") and NAME.match(v[1:]) and v[1:] not in self.names:
                self.chk.add(where, f'no object named "{v[1:]}" before this line{did_you_mean(v[1:], self.names)}')
        self.ops.append({"where": where, "do": "step", "cmd": ident, "params": s["params"]})


def read_path(name: str, base: Path) -> Path:
    """A file the plan reads: ~ expanded; a relative name is beside the plan, else in the folder the tool
    was started in (absolute, so the app, started there, reads the very file that was checked)."""
    p = Path(os.path.expanduser(name))
    if not p.is_absolute():
        p = START / p if not (base / p).exists() and (START / p).exists() else base / p
    return Path(os.path.abspath(p))


def step_files(ident: str, params, base: Path, chk: Problems, where: str, inputs: list, outputs: list):
    """A raw step's params with every file name (FILE_KEYS, at any depth) made absolute: a file it reads is
    found as read_path() finds it and added to inputs; a file it writes (WRITES) is relative to the folder the
    tool was started in, as OUT is, and added to outputs. A name that can't be a file is a plan problem."""
    w = WRITES.get(ident.lower())
    writes = w[0] if w and (w[1] is None or isinstance(params, dict) and
                            str(params.get(w[1][0], "")).lower() == w[1][1]) else None

    def walk(v, key="", top=False):
        if isinstance(v, dict):
            return {k: walk(x, k, top=v is params) for k, x in v.items()}
        if isinstance(v, list):
            return [walk(x, key) for x in v]
        if key.lower() not in FILE_KEYS or ident.lower() in NOT_FILES or not isinstance(v, str) or \
                not v.strip() or v.startswith("$"):
            return v
        if "\0" in v:
            chk.add(where, f"{key}= can't hold a NUL character: write the file name without it")
            return v
        out = top and key == writes
        try:
            p = Path(os.path.abspath(START / os.path.expanduser(v))) if out else read_path(v, base)
        except (OSError, ValueError) as e:
            chk.add(where, f"{key}=: not a file name ({e})")
            return v
        (outputs if out else inputs).append(p)
        return str(p)

    return walk(params)


def raw_step_check(ident: str, params, commands: dict, chk: Problems, where: str, inputs: list, base: Path) -> bool:
    """A raw step that may write or change a file is a plan problem (lite's step_files(), with this tool's
    own lists first): WRITES are guarded as outputs by step_files() above; READERS' files are inputs;
    script/LISP code is read for file writes. Existing files a reading step names join inputs. False if
    refused."""
    low = ident.lower()
    if low in WRITES or low in READERS:
        if low == "drawingrecovery" and isinstance(params, dict) and str(params.get("action", "")).lower() == "discard":
            chk.add(where, f'leave out "{ident}": action=discard deletes a recovery file; only OUT is saved, and '
                           "no other file is changed")
            return False
        return True
    if low in CODE:
        why = code_writes(low, params)
        if why:
            chk.add(where, f'leave out "{ident}": {why}; only OUT is saved, and no other file is changed (draw with '
                           "plan lines instead)")
            return False
        return True
    files = shared_step_files(ident, params, command_doc(commands.get(ident)), inputs, base)
    if files.writes:
        chk.add(where, f'leave out "{ident}": {files.writes}; only OUT is saved, and no other file is changed')
        return False
    inputs += [f for f in files.reads if f not in inputs]
    return True


def code_writes(cmd: str, params) -> str | None:
    """Why a lisp/script/appload step's code may write a file, or None: LISP that opens, copies or starts
    files ((open F "w") wrote a file headless), or a command (a script line, or LISP's (command "X" ...))
    that saves, exports, plots or runs another file."""
    if not isinstance(params, dict):
        return None
    texts = []
    for key in CODE[cmd]:
        v = params.get(key)
        if not isinstance(v, str) or not v:
            continue
        if key == "path":
            try:
                v = Path(v).read_text(errors="replace")
            except (OSError, ValueError):
                continue  # a missing file: the app says so
        elif key == "data":
            try:
                v = base64.b64decode(v, validate=False).decode("utf-8", "replace")
            except (ValueError, TypeError):
                continue
        texts.append(v)
    writers = {x.lstrip("-") for x in SAVE_IDS} | set(WRITES) | {"script", "appload", "lisp", "drawingrecovery"}
    for text in texts:
        if m := LISP_FILES.search(text):
            return f"its LISP calls ({m.group(1)} ...), which can write files"
        if (m := LISP_CMD.search(text)) and m.group(1).lower().lstrip("-") in writers:
            return f'its LISP runs (command "{m.group(1)}" ...), which writes files'
        if cmd == "script":
            for ln in text.splitlines():
                w = ln.strip().split(None, 1)[0].lstrip("_.").lower() if ln.strip() else ""
                if w.lstrip("-") in writers:
                    return f'its line "{ln.strip()[:60]}" writes files (or runs another file)'
    return None


def drawing_refs(path, seen=None, depth=0) -> list[Path]:
    """The files a DXF reads in turn, nested ones too: its xrefs (BLOCK records flagged 4, path in group 1)
    and its attached images and underlays (IMAGEDEF, PDF/DWF/DGNDEFINITION file names); a relative one from
    the DXF's own folder. Only files that exist. A DWG (binary) is not looked into."""
    path = Path(path)
    seen = set() if seen is None else seen
    if depth > 8 or path in seen or path.suffix.lower() != ".dxf" or not path.is_file():
        return []
    seen.add(path)
    found: list[Path] = []
    kind, rec = None, {}

    def take() -> None:
        name = rec.get("1")
        flags = rec.get("70", "0").strip()
        xref = kind == "BLOCK" and flags.lstrip("-").isdigit() and int(flags) & 4
        if name and (xref or kind in ("IMAGEDEF", "PDFDEFINITION", "DWFDEFINITION", "DGNDEFINITION")):
            try:
                f = Path(os.path.expanduser(name.strip().replace("\\", "/")))
                f = Path(os.path.abspath(f if f.is_absolute() else path.parent / f))
                if f.is_file() and f not in found:
                    found.append(f)
            except (OSError, ValueError):
                pass
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            if fh.read(18) == "AutoCAD Binary DXF":
                return []
            fh.seek(0)
            while True:
                code, val = fh.readline(), fh.readline()
                if not val:
                    break
                code, val = code.strip(), val.rstrip("\r\n")
                if code == "0":
                    take()
                    kind, rec = val.strip(), {}
                elif code in ("1", "70") and code not in rec:
                    rec[code] = val
            take()
    except OSError:
        return found
    for f in list(found):
        found += [r for r in drawing_refs(f, seen, depth + 1) if r not in found]
    return found


# ---------- the engines: headless MCP, or the open app ----------

class Headless:
    def __init__(self) -> None:
        self.mcp = Mcp(APP.launch("mcp"), APP)

    def run(self, cmd: str, params: dict):
        return self.mcp.tool_json("execute", {"command": cmd, "params": params})

    def commands(self) -> dict:
        return {c["id"]: c.get("params") for c in self.mcp.tool_json("list_commands", {})}

    def inspect(self, entities=False):
        return self.mcp.tool_json("inspect_drawing", {"entities": entities, "limit": 100000} if entities else {})

    def open(self, path: str):
        return self.mcp.tool_json("open", {"path": path})

    def render(self, path: str, width: int, height: int, window=None):
        a = {"path": path, "background": "white", "width": width, "height": height}
        if window:
            a["window"] = window
        self.mcp.tool("render", a)

    def close(self):
        try:
            self.mcp.proc.stdin.close()
            self.mcp.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            self.mcp.proc.kill()


class Live:
    def __init__(self) -> None:
        CTL.connect()

    def run(self, cmd: str, params: dict):
        return CTL.call("engine.execute", {"command": cmd, "params": params})

    def commands(self) -> dict:
        return {c["id"]: c.get("params") for c in CTL.call("engine.commands", {})}

    def inspect(self, entities=False):
        return CTL.call("drawing.inspect", {"entities": entities, "limit": 100000} if entities else {})

    def open(self, path: str):
        return self.run("open", {"path": path})

    def render(self, path: str, width: int, height: int, window=None):
        p = {"path": path, "background": "white", "width": width, "height": height}
        if window:
            p["window"] = window
        CTL.call("ui.render", p)

    def close(self):
        pass


def lists(eng) -> dict:
    """What a plan may name, from CADCraft itself: commands, hatch patterns, linetypes."""
    lt = eng.run("linetype", {})
    names = list(lt.get("library", [])) + [x["name"] for x in lt.get("loaded", [])]
    pats = eng.run("hatch.patterns", {})
    return {"commands": eng.commands(), "patterns": pats.get("standard", []) + pats.get("user", []),
            "linetypes": list(dict.fromkeys(names))}


# ---------- building ----------

class Stop(Exception):
    pass


class Build:
    def __init__(self, eng, plan: Plan, new: bool, reopen=None) -> None:
        """reopen: how to start again from the beginning (close the drawing; for an edit, open IN again), so
        sizes picked before the drawing was whole can be picked again from all of it; None: can't (live)."""
        self.eng, self.plan, self.new, self.reopen = eng, plan, new, reopen
        self.pinned = None  # (units per paper mm, scale) picked from the whole drawing, for a second pass
        self.fresh()

    def fresh(self) -> None:
        self.names: dict[str, list[str]] = {}
        self.last: list[str] = []
        self.h = None  # annotation (text) height in drawing units, decided at the first annotation
        self.f = None  # drawing units per paper mm on the sheet
        self.scale_used = None  # the standard scale picked to fit the sheet
        self.early = False  # f was picked from the extents before every line was drawn
        self.drawing = False  # the plan's lines are being drawn
        self.notes: list[str] = []
        self.measures: list[str] = []
        self.where = "start"

    def x(self, cmd, params):
        try:
            return self.eng.run(cmd, params)
        except Failed as e:
            raise Stop(f"FAILED at {self.where}: {e}")

    def run(self) -> None:
        p = self.plan
        if self.new:
            u = p.units or "mm"
            self.x("new", {"metric": UNITS[u][1]})
            self.x("setvar", {"name": "INSUNITS", "value": UNITS[u][0]})
            self.units = u
        else:
            if "0" in {lay["name"] for lay in self.x("layer", {}).get("layers", [])}:
                self.x("layer.current", {"name": "0"})  # a saved file reopens on its last layer: start on 0
            ins = self.x("getvar", {"name": "INSUNITS"}).get("value")
            self.units = p.units or UNIT_NAMES.get(int(ins or 0), "mm")
            if p.units:
                self.x("setvar", {"name": "INSUNITS", "value": UNITS[p.units][0]})
        self.upm = UNITS[self.units][2]  # drawing units per paper mm
        self.x("linetype", {"load": "*"})
        cur = self.x("dimstyle.list", {}).get("current")
        st = self.x("dimstyle.list", {"name": cur}).get("style", {})
        self.style_text = float(st.get("textHeight") or 2.5) * float(st.get("scale") or 1) or 2.5
        self.layers = {lay["name"].lower(): lay["name"] for lay in self.x("layer", {}).get("layers", [])}
        self.drawing = True
        for op in p.ops:
            self.where = op["where"]
            made = getattr(self, "do_" + op["do"])(op) or []
            if made:
                if "layer" in op:
                    self.x("properties.set", {"handles": made, "layer": self.layers.get(op["layer"].lower(), op["layer"])})
                if "color" in op:
                    self.x("properties.set", {"handles": made, "color": op["color"]})
                if op.get("name"):
                    self.names[op["name"]] = list(made)
                self.last = list(made)
        self.drawing = False
        if self.early and self.rescale():
            return self.run()
        if p.titleblock:
            self.where = p.titleblock["where"]
            self.do_titleblock(p.titleblock)
        if any(op.get("linetype", "Continuous") != "Continuous" for op in p.ops if op["do"] == "layer"):
            self.where = "linetypes"
            self.x("ltscale", {"scale": 0.5 * self.factor()})  # the ISO patterns: dashes about 6 paper mm

    # --- helpers ---
    @staticmethod
    def made(res) -> list[str]:
        if not isinstance(res, dict):
            return []
        if res.get("handles"):
            return list(res["handles"])
        return [res["handle"]] if res.get("handle") else []

    def resolve(self, targets) -> list[str]:
        out = []
        for t in targets:
            if t == "last":
                out += self.last
            elif t == "all":
                out += [e["handle"] for e in self.entities()]
            elif t.lower().startswith("layer:"):
                out += [e["handle"] for e in self.entities(layer=self.layers.get(t[6:].lower(), t[6:]))]
            else:  # only those still in the drawing: the app ignores a gone handle without a word
                hs = self.names.get(t, [])
                alive = {o.get("handle") for o in self.x("properties", {"handles": hs}).get("objects", [])} if hs else set()
                self.names[t] = [h for h in hs if h in alive]
                out += self.names[t]
        if not out:
            raise Stop(f"FAILED at {self.where}: {', '.join(targets)} has no objects left (erased or exploded?)")
        return list(dict.fromkeys(out))

    def entities(self, **flt):
        res = self.x("entities", {"limit": 100000, **flt})
        return res.get("entities", [])

    def bounds(self, handles):
        res = self.x("properties", {"handles": handles})
        bs = [o["bounds"] for o in res.get("objects", []) if o.get("bounds")]
        if not bs:
            raise Stop(f"FAILED at {self.where}: those objects have no size")
        return (min(b[0][0] for b in bs), min(b[0][1] for b in bs), max(b[1][0] for b in bs), max(b[1][1] for b in bs))

    def extents(self):
        ext = self.eng.inspect().get("extents")
        if not ext or ext[0][0] > ext[1][0]:
            return None
        return ext

    def rescale(self) -> bool:
        """Text, dimensions and hatches were sized from the drawing as it was at the first of them; if the
        whole drawing needs another scale, start again with that one (True), or warn when that can't be."""
        used, scale = self.f, self.scale_used
        self.f = None
        final = self.factor()
        if abs(final - used) <= 1e-9 * final:
            return False
        if self.reopen is None:  # the open app: keep what is drawn; the title block still frames all of it
            self.notes.append(f"warning: text and dimensions were sized for {self.scale_text_of(scale, used)} "
                              f"before later lines grew the drawing to need {self.scale_text_of(self.scale_used, final)}"
                              ": add a textsize line (or a sheet scale=) before them")
            return False
        self.pinned = (final, self.scale_used)
        self.where = "start"
        try:
            self.reopen()
        except Failed as e:
            raise Stop(f"FAILED while starting again at the drawing's final scale: {e}")
        self.fresh()
        return True

    def scale_text_of(self, scale, f) -> str:
        return f"{scale[0]}:{scale[1]}" if scale else f"text {fmt(round(2.5 * f, 4))} high"

    def factor(self) -> float:
        """Drawing units per paper millimetre: from the sheet's scale, else to fit the sheet, else the drawing
        (from all of it: picked again after the last line if the first annotation came earlier)."""
        if self.f:
            return self.f
        p, sheet = self.plan, self.plan.sheet
        if self.pinned:
            self.f, self.scale_used = self.pinned
        elif sheet and sheet["scale"]:
            a, b = sheet["scale"]
            self.f = b / a * self.upm
        else:
            ext = self.extents()
            w, h = (ext[1][0] - ext[0][0], ext[1][1] - ext[0][1]) if ext else (0, 0)
            if sheet:  # the standard scale that fits the drawing on the sheet (inside a title block's frame)
                pw, ph = self.paper_size()
                room_w, room_h = pw - 2 * 10 - 10, ph - 2 * 10 - (45 if p.titleblock else 10)
                need = max(w / room_w, h / room_h, 1e-9) / self.upm
                self.scale_used = min(((a, b) for a, b in SCALES if b / a >= need), key=lambda s: s[1] / s[0],
                                      default=SCALES[-1])
                self.f = self.scale_used[1] / self.scale_used[0] * self.upm
            else:
                self.f = nice(max(w, h) / 250) if max(w, h) > 0 else self.upm
            self.early = self.drawing
        return self.f

    def paper_size(self):
        pw, ph, _ = PAPERS[self.plan.sheet["paper"]]
        return (ph, pw) if self.plan.sheet["landscape"] else (pw, ph)

    def text_h(self) -> float:
        if self.h is None:
            self.h = self.plan.textsize or 2.5 * self.factor()
            self.x("dimstyle.overrides", {"scale": self.h / self.style_text})
        return self.h

    # --- drawing ---
    def do_units(self, op):
        return []

    def do_layer(self, op):
        name = op["layer"]
        p = {k: op[k] for k in ("color", "linetype") if k in op}
        if "weight" in op:
            p["lineweight"] = op["weight"]
        if name.lower() in self.layers:
            name = self.layers[name.lower()]
            if p:
                self.x("layer.set", {"name": name, **p})
        else:
            self.x("layer.new", {"name": name, **p})
            self.layers[name.lower()] = name
        self.x("layer.current", {"name": name})
        return []

    def do_cmd(self, op):
        params = dict(op["params"])
        if op["cmd"] == "insert" and "file" in params:
            pass
        made = self.made(self.x(op["cmd"], params))
        if op.get("fillet") and made:
            self.x("fillet", {"handle": made[0], "polyline": True, "radius": op["fillet"]})
        return made

    def do_many(self, op):
        out = []
        for cmd, p in op["cmds"]:
            out += self.made(self.x(cmd, p))
        return out

    def do_opening(self, op):
        """A door or window in walls: cut a to b (moved onto each face) out of the two nearest faces, close the
        cut with jambs, and draw the door leaf from the face on its swing side, or the frame across the wall."""
        def near(p, verts):
            best = None
            for (x1, y1), (x2, y2) in zip(verts, verts[1:]):
                dx, dy = x2 - x1, y2 - y1
                t = max(0.0, min(1.0, ((p[0] - x1) * dx + (p[1] - y1) * dy) / ((dx * dx + dy * dy) or 1)))
                q = (x1 + t * dx, y1 + t * dy)
                d = math.hypot(p[0] - q[0], p[1] - q[1])
                if best is None or d < best[0]:
                    best = (d, q)
            return best
        faces = []
        mid = ((op["a"][0] + op["b"][0]) / 2, (op["a"][1] + op["b"][1]) / 2)
        for hd in self.resolve(op["wall"]):
            g = self.x("properties", {"handles": [hd]})["objects"][0].get("geometry", {})
            v = [(q["p"]["x"], q["p"]["y"]) for q in g.get("vertices", [])]
            if g.get("type") == "line":
                v = [(g["a"]["x"], g["a"]["y"]), (g["b"]["x"], g["b"]["y"])]
            if len(v) < 2:
                continue
            if g.get("closed"):
                v.append(v[0])
            faces.append((near(mid, v)[0], hd, v))
        faces.sort()
        if len(faces) < 2:
            raise Stop(f"FAILED at {self.where}: wall= needs walls with two faces (made by a walls line)")
        a, b = op["a"], op["b"]
        jambs = []
        for _, hd, v in faces[:2]:
            res = self.x("break", {"handle": hd, "p1": L(near(a, v)[1]), "p2": L(near(b, v)[1])})
            pieces = self.made(res)  # the face, kept or replaced, then any new piece: names follow them
            for k, hs in self.names.items():
                if hd in hs:
                    rest = [h for h in hs if h != hd]
                    self.names[k] = rest + [h for h in pieces if h not in rest]
            jambs.append((near(a, v)[1], near(b, v)[1]))
        (p, q), (r, s) = jambs
        out = self.made(self.x("line", {"points": [L(p), L(r)]}))
        out += self.made(self.x("line", {"points": [L(q), L(s)]}))
        if op["kind"] == "window":
            out += self.made(self.x("pline", {"vertices": [L(p), L(q), L(s), L(r)], "closed": True}))
            m1, m2 = ((p[0] + r[0]) / 2, (p[1] + r[1]) / 2), ((q[0] + s[0]) / 2, (q[1] + s[1]) / 2)
            return out + self.made(self.x("line", {"points": [L(m1), L(m2)]}))
        w, ang, side = op["w"], op["angle"], 90 if op["swing"] == "left" else -90
        n = (math.cos(math.radians(ang + side)), math.sin(math.radians(ang + side)))
        h = p if (p[0] - r[0]) * n[0] + (p[1] - r[1]) * n[1] >= 0 else r  # the face the leaf opens from
        start, end = (ang, ang + 90) if side > 0 else (ang - 90, ang)
        out += self.made(self.x("line", {"points": [L(h), L(polar(h, w, ang + side))]}))
        return out + self.made(self.x("arc", {"center": L(h), "radius": w, "start": start, "end": end}))

    def do_text(self, op):
        p = dict(op["params"])
        p.setdefault("height", self.text_h())
        return self.made(self.x(op["cmd"], p))

    def do_leader(self, op):
        h = self.text_h()
        made = self.made(self.x("mleader", {"points": op["points"], "text": op["text"]}))
        if made:
            self.x("properties.set", {"handles": made, "textHeight": h})
        return made

    def do_walls(self, op):
        pts, t, side = op["points"], op["t"], op["side"]
        made = self.made(self.x("pline", {"vertices": pts, "closed": op["closed"]}))
        base = made[0]
        (x1, y1), (x2, y2) = pts[0], pts[1]
        n = math.hypot(x2 - x1, y2 - y1) or 1
        lx, ly = -(y2 - y1) / n, (x2 - x1) / n  # left of the first segment
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        if op["closed"]:
            area2 = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1]))
            inward = 1 if area2 > 0 else -1  # counterclockwise: the inside is on the left
            pin = [mx + lx * inward * t / 4, my + ly * inward * t / 4]
            pout = [mx - lx * inward * t / 4, my - ly * inward * t / 4]
            if side == "out":
                return made + self.made(self.x("offset", {"handle": base, "distance": t, "side": pout}))
            if side == "in":
                return made + self.made(self.x("offset", {"handle": base, "distance": t, "side": pin}))
            a = self.made(self.x("offset", {"handle": base, "distance": t / 2, "side": pin}))
            b = self.made(self.x("offset", {"handle": base, "distance": t / 2, "side": pout}))
            self.x("erase", {"handles": [base]})
            return a + b
        pl, pr = [mx + lx * t / 4, my + ly * t / 4], [mx - lx * t / 4, my - ly * t / 4]
        if side == "center":
            a = self.made(self.x("offset", {"handle": base, "distance": t / 2, "side": pl}))
            b = self.made(self.x("offset", {"handle": base, "distance": t / 2, "side": pr}))
            self.x("erase", {"handles": [base]})
            faces = a + b
        else:
            faces = made + self.made(self.x("offset", {"handle": base, "distance": t, "side": pl if side == "left" else pr}))
        ends = []
        for f in faces:
            g = self.x("properties", {"handles": [f]})["objects"][0]["geometry"]
            v = g.get("vertices", [])
            ends.append(([v[0]["p"]["x"], v[0]["p"]["y"]], [v[-1]["p"]["x"], v[-1]["p"]["y"]]))
        caps = []
        if len(ends) == 2:
            caps += self.made(self.x("line", {"points": [ends[0][0], ends[1][0]]}))
            caps += self.made(self.x("line", {"points": [ends[0][1], ends[1][1]]}))
        return faces + caps

    def do_tiles(self, op):
        out = []
        for a, b in op["walls"]:
            r = self.made(self.x("rectang", {"p1": a, "p2": b}))
            out += r
            if op["fill"]:
                out += self.made(self.x("hatch", {"handles": r, "pattern": "SOLID"}))
        s = op["size"]
        for ch, at in op["labels"]:
            out += self.made(self.x("text", {"at": L(at), "text": ch, "height": s * 0.5, "justify": "MC"}))
        out += self.made(self.x("rectang", {"p1": op["frame"][0], "p2": op["frame"][1]}))
        return out

    def do_north(self, op):
        s = op["size"] or 5 * self.text_h()
        x, y = op["at"]
        tri = [[x, y + s], [x + s * 0.3, y - s * 0.4], [x, y - s * 0.15], [x - s * 0.3, y - s * 0.4]]
        out = self.made(self.x("pline", {"vertices": tri, "closed": True}))
        out += self.made(self.x("hatch", {"handles": out[:1], "pattern": "SOLID"}))
        out += self.made(self.x("text", {"at": [x, y + s * 1.15], "text": "N", "height": s * 0.4, "justify": "BC"}))
        return out

    # --- annotation ---
    def do_dim(self, op):
        h = self.text_h()
        (x1, y1), (x2, y2) = op["p1"], op["p2"]
        off = op["offset"] if op["offset"] is not None else 3 * h
        p = {"p1": op["p1"], "p2": op["p2"]}
        if op["text"]:
            p["text"] = op["text"]
        if op["aligned"]:
            n = math.hypot(x2 - x1, y2 - y1)
            p["at"] = [(x1 + x2) / 2 - (y2 - y1) / n * off, (y1 + y2) / 2 + (x2 - x1) / n * off]
            return self.made(self.x("dimaligned", p))
        if abs(x2 - x1) >= abs(y2 - y1):
            y = (max(y1, y2) if off >= 0 else min(y1, y2)) + off
            p["at"], p["rotation"] = [(x1 + x2) / 2, y], 0
        else:
            x = (max(x1, x2) if off >= 0 else min(x1, x2)) + off
            p["at"], p["rotation"] = [x, (y1 + y2) / 2], 90
        return self.made(self.x("dimlinear", p))

    def do_dims(self, op):
        h = self.text_h()
        x0, y0, x1, y1 = self.bounds(self.resolve(op["targets"]))
        off = op["offset"] if op["offset"] is not None else 4 * h
        a = self.made(self.x("dimlinear", {"p1": [x0, y0], "p2": [x1, y0], "at": [(x0 + x1) / 2, y0 - off],
                                           "rotation": 0}))
        b = self.made(self.x("dimlinear", {"p1": [x0, y0], "p2": [x0, y1], "at": [x0 - off, (y0 + y1) / 2],
                                           "rotation": 90}))
        return a + b

    def do_dimr(self, op):
        self.text_h()
        out = []
        for hd in self.resolve(op["targets"]):
            p = {"handle": hd}
            if op["at"]:
                p["at"] = op["at"]
            out += self.made(self.x("dim" + op["kind"], p))
        return out

    def do_dimangle(self, op):
        h = self.text_h()
        v, p1, p2 = op["v"], op["p1"], op["p2"]
        a1 = math.atan2(p1[1] - v[1], p1[0] - v[0])
        a2 = math.atan2(p2[1] - v[1], p2[0] - v[0])
        mid = math.atan2(math.sin(a1) + math.sin(a2), math.cos(a1) + math.cos(a2))
        r = op["r"] or min(math.hypot(p1[0] - v[0], p1[1] - v[1]), math.hypot(p2[0] - v[0], p2[1] - v[1])) * 0.6 or 5 * h
        at = [v[0] + r * math.cos(mid), v[1] + r * math.sin(mid)]
        return self.made(self.x("dimangular", {"vertex": v, "p1": p1, "p2": p2, "at": at}))

    def do_hatch(self, op):
        p = {"pattern": op["pattern"]}
        if op["pattern"] != "SOLID":
            p["scale"] = op.get("scale") or self.text_h() / 2.5
        if op.get("angle") is not None:
            p["angle"] = op["angle"]
        if "points" in op:
            p["points"] = op["points"]
        else:
            p["handles"] = self.resolve(op["targets"])
        return self.made(self.x("hatch", p))

    # --- changing ---
    def centre(self, handles):
        x0, y0, x1, y1 = self.bounds(handles)
        return [(x0 + x1) / 2, (y0 + y1) / 2]

    def do_move(self, op):
        hs = self.resolve(op["targets"])
        self.x("move", {"handles": hs, "delta": op["by"]})
        return []

    def do_copy(self, op):
        return self.made(self.x("copy", {"handles": self.resolve(op["targets"]), "delta": op["by"], "count": op["count"]}))

    def do_rotate(self, op):
        hs = self.resolve(op["targets"])
        return self.made(self.x("rotate", {"handles": hs, "base": op["about"] or self.centre(hs), "angle": op["angle"],
                                           "copy": op["copy"]})) if op["copy"] else \
            (self.x("rotate", {"handles": hs, "base": op["about"] or self.centre(hs), "angle": op["angle"]}) and [])

    def do_scale(self, op):
        hs = self.resolve(op["targets"])
        p = {"handles": hs, "base": op["about"] or self.centre(hs), "factor": op["factor"]}
        if op["copy"]:
            return self.made(self.x("scale", {**p, "copy": True}))
        self.x("scale", p)
        return []

    def do_mirror(self, op):
        hs = self.resolve(op["targets"])
        made = self.made(self.x("mirror", {"handles": hs, "p1": op["p1"], "p2": op["p2"], "erase": not op["keep"]}))
        return made

    def do_offset(self, op):
        out = []
        for hd in self.resolve(op["targets"]):
            side = op["side"]
            if side in ("out", "in"):
                x0, y0, x1, y1 = self.bounds([hd])
                c = [(x0 + x1) / 2, (y0 + y1) / 2]
                far = [x1 + (x1 - x0) + op["distance"] * 4 + 1, y1 + (y1 - y0) + op["distance"] * 4 + 1]
                pt = far if side == "out" else c
            else:
                pt = [float(v) for v in side.split(",")]
            out += self.made(self.x("offset", {"handle": hd, "distance": op["distance"], "side": pt}))
        return out

    def do_grid_array(self, op):
        hs = self.resolve(op["targets"])
        out = []
        for r in range(op["rows"]):
            for c in range(op["cols"]):
                if r == 0 and c == 0:
                    continue
                out += self.made(self.x("copy", {"handles": hs, "delta": [c * op["dx"], r * op["dy"]]}))
        return out

    def do_polar(self, op):
        hs = self.resolve(op["targets"])
        n, full = op["count"], op["angle"]
        step = full / n if abs(abs(full) - 360) < 1e-9 else full / (n - 1)
        cx, cy = op["center"]
        out = []
        if not op["rotate"]:
            bx, by = self.centre(hs)
        for i in range(1, n):
            a = step * i
            if op["rotate"]:
                out += self.made(self.x("rotate", {"handles": hs, "base": [cx, cy], "angle": a, "copy": True}))
            else:
                nx, ny = polar((cx, cy), math.hypot(bx - cx, by - cy), math.degrees(math.atan2(by - cy, bx - cx)) + a)
                out += self.made(self.x("copy", {"handles": hs, "delta": [nx - bx, ny - by]}))
        return out

    def do_corners(self, op):
        for hd in self.resolve(op["targets"]):
            self.x(op["cmd"], {"handle": hd, "polyline": True, **op["value"]})
        return []

    def do_erase(self, op):
        hs = self.resolve(op["targets"])
        self.x("erase", {"handles": hs})
        for k, v in self.names.items():
            self.names[k] = [h for h in v if h not in hs]
        return []

    def repoint(self, gone: str, now: list[str]) -> None:
        """Every name that held the object `gone` holds `now` instead (its pieces, or its block reference)."""
        for k, hs in self.names.items():
            if gone in hs:
                self.names[k] = list(dict.fromkeys(h for x in hs for h in (now if x == gone else [x])))

    def do_explode(self, op):
        out = []
        for hd in self.resolve(op["targets"]):  # one at a time, so each name follows its own pieces
            pieces = self.made(self.x("explode", {"handles": [hd]}))
            if pieces:
                self.repoint(hd, pieces)
            out += pieces
        return out

    def do_block(self, op):
        hs = self.resolve(op["targets"])
        base = op["base"] or [round(v, 9) for v in self.bounds(hs)[:2]]
        res = self.x("block", {"name": op["block"], "base": base, "handles": hs})
        made = [res["insert"]] if isinstance(res, dict) and res.get("insert") else []
        for hd in hs:  # the objects are now the block reference: their names move it
            self.repoint(hd, made)
        self.names[op["block"]] = made
        return made

    def do_step(self, op):
        def swap(v, key=""):
            if isinstance(v, str) and v.startswith("$") and v[1:] in self.names:
                hs = self.resolve([v[1:]])
                return hs if key == "handles" else hs[0]
            if isinstance(v, list):
                flat = []
                for x in v:
                    y = swap(x)
                    flat += y if isinstance(y, list) and isinstance(x, str) and x.startswith("$") else [y]
                return flat
            if isinstance(v, dict):
                return {k: swap(x, k) for k, x in v.items()}
            return v
        res = self.x(op["cmd"], swap(op["params"]))
        made = self.made(res)
        text = json.dumps(res)
        self.notes.append(f"{op['where']}: {op['cmd']} -> {text[:300]}")
        return made

    # --- checks ---
    def facts(self, hs):
        """What a set of objects measures: count, size, and area/perimeter/length where it means something."""
        d = {"count": len(hs)}
        x0, y0, x1, y1 = self.bounds(hs)
        d["width"], d["height"] = x1 - x0, y1 - y0
        area = per = length = 0.0
        has_area = has_len = False
        for hd in hs:
            try:
                a = self.eng.run("area", {"handle": hd})
                area += a["area"]
                per += a["perimeter"]
                has_area = True
            except Failed:
                pass
            try:
                ln = self.eng.run("lengthen", {"handle": hd})
                if ln.get("length") is not None:
                    length += ln["length"]
                    has_len = True
            except Failed:
                pass
        if has_area:
            d["area"], d["perimeter"] = area, per
        if has_len and not has_area:
            d["length"] = length
        if len(hs) == 1:
            o = self.x("properties", {"handles": hs})["objects"][0]
            g = o.get("geometry", {})
            if "radius" in g and g.get("type") in ("circle", "arc"):
                d["radius"] = g["radius"]
        return d

    def do_measure(self, op):
        for t in op["targets"]:
            d = self.facts(self.resolve([t]))
            parts = [f"{d['count']} object(s)", f"size {fmt(d['width'])} x {fmt(d['height'])}"]
            for k in ("radius", "length", "area", "perimeter"):
                if k in d:
                    parts.append(f"{k} {fmt(round(d[k], 4))}")
            self.measures.append(f"  {t} ({op['where']}): " + ", ".join(parts))
        return []

    def do_expect(self, op):
        hs = self.resolve(op["targets"])
        d = self.facts(hs)
        for k, want in op["want"].items():
            if want is None:
                continue
            got = d.get(k)
            if got is None:
                raise Stop(f"FAILED at {op['where']}: {', '.join(op['targets'])} has no {k} "
                           f"(it has: {', '.join(x for x in d if x != 'count')})")
            if abs(got - want) > op["tol"]:
                g, w = digits(got, want)
                raise Stop(f"FAILED at {op['where']}: expected {k} {w}, got {g} (off by {digits(got - want)[0]})")
        self.measures.append(f"  expect {', '.join(op['targets'])} ({op['where']}): ok")
        return []

    # --- the title block (after everything else) ---
    def do_titleblock(self, tb):
        f = self.factor()
        pw, ph = self.paper_size()
        ext = self.extents()
        fw, fh = (pw - 20) * f, (ph - 20) * f
        box_h = 35 * f
        if ext:
            cx, cy = (ext[0][0] + ext[1][0]) / 2, (ext[0][1] + ext[1][1]) / 2
            cy -= box_h / 2
        else:
            cx = cy = 0
        x0, y0 = cx - fw / 2, cy - fh / 2
        self.frame = [[x0, y0], [x0 + fw, y0 + fh]]
        if ext and (ext[0][0] < x0 or ext[1][0] > x0 + fw or ext[0][1] < y0 + box_h or ext[1][1] > y0 + fh):
            self.notes.append("warning: the drawing runs outside the title block's frame: use a bigger sheet "
                              "or a smaller scale")
        if "tblock" not in self.layers:
            self.x("layer.new", {"name": "TBLOCK", "color": "white"})
            self.layers["tblock"] = "TBLOCK"
        self.x("layer.current", {"name": self.layers["tblock"]})
        out = self.made(self.x("rectang", {"p1": [x0, y0], "p2": [x0 + fw, y0 + fh]}))
        bw = min(180, pw - 20) * f
        bx = x0 + fw - bw
        out += self.made(self.x("rectang", {"p1": [bx, y0], "p2": [x0 + fw, y0 + box_h]}))
        row = box_h / 3
        out += self.made(self.x("line", {"points": [[bx, y0 + 2 * row], [x0 + fw, y0 + 2 * row]]}))
        out += self.made(self.x("line", {"points": [[bx, y0 + row], [x0 + fw, y0 + row]]}))
        mid = bx + bw / 2
        out += self.made(self.x("line", {"points": [[mid, y0], [mid, y0 + 2 * row]]}))
        sc = self.scale_text()  # the scale it prints at: a titleblock scale= is the sheet's
        t = 2.5 * f
        cells = [(tb.get("title", "Untitled"), bx + 2 * f, y0 + 2 * row + row / 2, 5 * f),
                 ("BY: " + tb.get("by", ""), bx + 2 * f, y0 + row + row / 2, t),
                 ("DATE: " + tb.get("date", time.strftime("%Y-%m-%d")), mid + 2 * f, y0 + row + row / 2, t),
                 ("SCALE: " + sc + "   UNITS: " + self.units, bx + 2 * f, y0 + row / 2, t),
                 ("No: " + tb.get("number", "1"), mid + 2 * f, y0 + row / 2, t)]
        if tb.get("material") or tb.get("company"):
            extra = "   ".join(x for x in (tb.get("company"), "MATERIAL: " + tb["material"] if tb.get("material") else "") if x)
            cells.append((extra, bx + 2 * f, y0 + box_h + 2 * f, t))
        for text, x, y, hh in cells:
            out += self.made(self.x("text", {"at": [x, y], "text": text, "height": hh, "justify": "ML"}))
        self.names.setdefault("titleblock", out)

    def scale_text(self) -> str:
        sheet = self.plan.sheet
        if sheet and sheet["scale"]:
            a, b = sheet["scale"]
            return f"{fmt(a)}:{fmt(b)}"
        if self.scale_used:
            return f"{self.scale_used[0]}:{self.scale_used[1]}"
        return "NTS"


# ---------- saving ----------

def pdf_box(path: Path):
    m = re.search(rb"/MediaBox\s*\[\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)", path.read_bytes())
    return (float(m.group(3)) / 72 * 25.4, float(m.group(4)) / 72 * 25.4) if m else None


def part_name(dst: Path) -> Path:
    return dst.with_name("." + dst.stem + ".part" + dst.suffix.lower())


def save(b: Build, dst: Path) -> str:
    """Write the drawing to dst by its ending (via a hidden .part name); return the facts to print."""
    ext = dst.suffix.lower()
    part = part_name(dst)
    part.unlink(missing_ok=True)
    plan, eng = b.plan, b.eng
    note = ""
    try:
        if ext in (".dxf", ".dwg", ".dwt"):
            p = {"path": str(part)}
            if plan.version:
                p["version"] = plan.version
            res = eng.run("saveas", p)
            if res.get("notSaved"):
                b.notes.append(f"warning: {ext[1:].upper()} could not hold: {json.dumps(res['notSaved'])[:300]}")
            note = f"{ext[1:].upper()} {res.get('version', '')}".strip()
        elif ext == ".pdf":
            sheet = plan.sheet or {"paper": "A4", "landscape": True, "scale": None}
            p = {"path": str(part), "layout": "Model", "paper": sheet["paper"], "landscape": sheet["landscape"]}
            if plan.sheet is None:
                ext_ = b.extents()
                if ext_:
                    p["landscape"] = (ext_[1][0] - ext_[0][0]) >= (ext_[1][1] - ext_[0][1])
            # CADCraft reads a plot scale as paper units (mm on ISO papers, inches on ANSI/ARCH ones) per
            # drawing unit, whatever the drawing's units: so pass the number, worked out here
            pu = 25.4 if PAPERS[sheet["paper"]][2] > 6 else 1.0
            if getattr(b, "frame", None):
                p.update(fit=False, scale=1 / (b.factor() * pu), plotArea="window", window=b.frame)
                note = f"{sheet['paper']} {'landscape' if p['landscape'] else 'portrait'}, {b.scale_text()}"
            elif sheet.get("scale"):
                a, c = sheet["scale"]
                p.update(fit=False, scale=1 / (b.factor() * pu))
                note = f"{sheet['paper']} {'landscape' if p['landscape'] else 'portrait'}, {fmt(a)}:{fmt(c)}"
                fits(b, a, c)
            else:
                p["fit"] = True
                note = f"{sheet['paper']} {'landscape' if p['landscape'] else 'portrait'}, fitted to the page"
            eng.run("plot", p)
            box = pdf_box(part)
            if box:
                note += f", page {fmt(round(box[0]))} x {fmt(round(box[1]))} mm"
        elif ext == ".svg":
            eng.run("export", {"path": str(part)})
            note = "SVG"
        elif ext == ".png":
            win = getattr(b, "frame", None)
            e = win or b.extents()
            w, h = 2000, 1400
            if e:
                ew, eh = e[1][0] - e[0][0], e[1][1] - e[0][1]
                if ew > 0 and eh > 0:
                    if ew >= eh:
                        h = max(200, min(4000, round(w * eh / ew)))
                    else:
                        w = max(200, min(4000, round(h * ew / eh)))
            eng.render(str(part), w, h, win)
            note = f"PNG {w}x{h}, white background"
    except Failed as e:
        part.unlink(missing_ok=True)
        raise Stop(f"FAILED while saving {dst.name}: {e}")
    if not part.exists():
        raise Stop(f"FAILED while saving: CADCraft reported success but wrote no {dst.name}")
    part.replace(dst)
    return note


def fits(b: Build, a: float, c: float) -> None:
    ext = b.extents()
    if not ext:
        return
    pw, ph = b.paper_size()
    margin = PAPERS[b.plan.sheet["paper"]][2]
    w = (ext[1][0] - ext[0][0]) / b.upm * a / c
    h = (ext[1][1] - ext[0][1]) / b.upm * a / c
    if w > pw - 2 * margin + 0.01 or h > ph - 2 * margin + 0.01:
        b.notes.append(f"warning: at {fmt(a)}:{fmt(c)} the drawing is {fmt(round(w))} x {fmt(round(h))} mm on paper, "
                       f"bigger than {b.plan.sheet['paper']}'s printable {fmt(round(pw - 2 * margin))} x "
                       f"{fmt(round(ph - 2 * margin))} mm: pick a bigger sheet or a smaller scale")


def summary(eng, path: Path) -> str:
    """Re-read a saved DXF/DWG: object counts, layers, size."""
    eng.open(str(path))
    d = eng.inspect()
    ext = d.get("extents")
    size = ""
    if ext and ext[0][0] <= ext[1][0]:
        size = f", size {fmt(round(ext[1][0] - ext[0][0], 4))} x {fmt(round(ext[1][1] - ext[0][1], 4))}"
    counts = ", ".join(f"{v} {k}" for k, v in sorted(d.get("counts", {}).items()))
    lays = [lay["name"] for lay in d.get("layers", []) if lay["name"] not in ("Defpoints",)]
    return f"{d.get('entityCount', 0)} objects ({counts}), layers {', '.join(lays)}{size}"


# ---------- commands ----------

def load_plan(arg: str, eng, editing=False, layers=()) -> Plan:
    text, base = read_plan_text(arg, words=set(WORDS) | {"step"})
    os.chdir(base) if base != Path.cwd() else None
    plan = Plan(text, lists(eng), editing, layers)
    report(plan.chk)
    return plan


def finish(b: Build, dst: Path, eng) -> None:
    try:
        b.run()
        note = save(b, dst)
    except Stop as e:
        print(str(e))
        print("nothing was saved; fix that line and run again.")
        sys.exit(1)
    facts = note
    if dst.suffix.lower() in (".dxf", ".dwg", ".dwt"):
        facts += ", " + summary(eng, dst) + f", units {b.units}"
    print(f"saved {dst} ({facts})")
    for m in b.measures:
        print(m)
    for n in b.notes:
        print(n)


def early_out(out: str, inputs=(), kinds=KINDS) -> str:
    """OUT made absolute before a plan file moves the current folder; a new OUT's name, folder and ending
    are checked before the app starts. An existing OUT waits for out_file(): the plan may read it."""
    dst = Path(out).expanduser().resolve()
    not_a_folder(dst)
    if not dst.exists():
        out_path(str(dst), inputs, kinds)
    return str(dst)


def not_a_folder(dst: Path) -> None:
    if dst.is_dir():
        fail(f"{dst} is a folder: pick a file name for OUT")
    if part_name(dst).is_dir():
        fail(f"{part_name(dst)} is a folder in the way of saving {dst.name}: pick another name for OUT")


def out_file(out: str, inputs, kinds=KINDS, others=()) -> Path:
    """OUT and the job's other outputs (a raw step's file it writes) checked against EVERY file the job reads
    (IN, insert files, a raw step's files, the drawing's xrefs and images) before anything is written: never
    one of them, even with --replace (nor is OUT's hidden .part name); then an existing one needs --replace."""
    dst = Path(out).expanduser().resolve()
    not_a_folder(dst)
    ins = [Path(i).expanduser().resolve() for i in inputs]
    part = part_name(dst)
    guard_outputs([dst, *others] + [part for i in ins if i == part.resolve()][:1], ins)
    return out_path(str(dst), ins, kinds)


def referenced(eng) -> list[str]:
    """The files an open drawing reads: its xrefs and attached images (where the app found them)."""
    found = []
    for cmd, key in (("xref", "xrefs"), ("image", "images")):
        try:
            res = eng.run(cmd, {})
        except Failed:
            continue
        for x in (res or {}).get(key, []) if isinstance(res, dict) else []:
            found += [x[k] for k in ("foundAt", "path") if isinstance(x.get(k), str) and os.path.isabs(x[k])]
    return found


# what the open app has read (start FILE, show's insert files and raw steps' files, do's files, the drawing's
# xrefs and images): save never writes over one of them
LIVE_INPUTS = STATE / "inputs.json"


def live_inputs() -> list[str]:
    try:
        v = json.loads(LIVE_INPUTS.read_text())
    except (OSError, ValueError):
        return []
    return [str(x) for x in v] if isinstance(v, list) else []


def remember(paths, fresh=False) -> None:
    keep = dict.fromkeys(([] if fresh else live_inputs()) + [str(p) for p in paths])
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        LIVE_INPUTS.write_text(json.dumps(list(keep)))
    except OSError as e:
        fail(f"can't note what the app read in {LIVE_INPUTS}: {e}")


def cmd_make(out: str, plan_arg: str) -> None:
    out = early_out(out)
    eng = Headless()
    try:
        plan = load_plan(plan_arg, eng)
        dst = out_file(out, plan.inputs, others=plan.outputs)
        finish(Build(eng, plan, new=True, reopen=lambda: eng.run("close", {})), dst, eng)
    finally:
        eng.close()


def cmd_edit(src: str, out: str, plan_arg: str | None) -> None:
    try:
        inp = resolve(src, Path.cwd(), "IN")
    except Failed as e:
        fail(str(e))
    if inp.suffix.lower() not in READS:
        fail(f"can't open {inp.suffix or 'a file without an ending'}: CADCraft reads {' '.join(READS)}")
    out = early_out(out, [inp])
    eng = Headless()
    try:
        try:
            res = eng.open(str(inp))
        except Failed as e:
            fail(f"CADCraft could not open {inp.name}: {e}")
        for w in (res or {}).get("warnings", []) if isinstance(res, dict) else []:
            print(f"note: reading {inp.name} left out: {w}")
        layers = [lay["name"] for lay in eng.inspect().get("layers", [])]
        plan = load_plan(plan_arg, eng, True, layers) if plan_arg else Plan("", {"commands": {}, "patterns": [],
                                                                                 "linetypes": []})
        dst = out_file(out, [inp, *referenced(eng), *plan.inputs], others=plan.outputs)
        finish(Build(eng, plan, new=False, reopen=lambda: (eng.run("close", {}), eng.open(str(inp)))), dst, eng)
    finally:
        eng.close()


def cmd_check(plan_arg: str) -> None:
    eng = Headless()
    try:
        plan = load_plan(plan_arg, eng)
    finally:
        eng.close()
    print(f"ok: {len(plan.ops)} drawing line(s), nothing wrong found")


def describe_entity(e: dict, upm=1.0) -> str:
    g, t = e.get("geometry", {}), e.get("type", "?")
    P = lambda p: f"{fmt(round(p['x'], 4))},{fmt(round(p['y'], 4))}"  # noqa: E731
    kind = g.get("type")
    if kind == "line":
        a, b = g["a"], g["b"]
        return f"from {P(a)} to {P(b)}, length {fmt(round(math.hypot(b['x'] - a['x'], b['y'] - a['y']), 4))}"
    if kind == "circle":
        return f"centre {P(g['center'])}, r {fmt(round(g['radius'], 4))} (d {fmt(round(2 * g['radius'], 4))})"
    if kind == "arc":
        return (f"centre {P(g['center'])}, r {fmt(round(g['radius'], 4))}, from {fmt(round(math.degrees(g['start']), 2))}"
                f" to {fmt(round(math.degrees(g['end']), 2))} deg")
    if kind == "ellipse":
        rx = math.hypot(g["major"]["x"], g["major"]["y"])
        return f"centre {P(g['center'])}, rx {fmt(round(rx, 4))}, ry {fmt(round(rx * g['ratio'], 4))}"
    if kind in ("lwPolyline", "polyline"):
        v = g.get("vertices", [])
        xs = [q["p"]["x"] for q in v]
        ys = [q["p"]["y"] for q in v]
        arcs = sum(1 for q in v if q.get("bulge"))
        s = (f"{'closed' if g.get('closed') else 'open'}, {len(v)} vertices{f' ({arcs} arcs)' if arcs else ''}, "
             f"from {fmt(round(min(xs), 4))},{fmt(round(min(ys), 4))} to {fmt(round(max(xs), 4))},{fmt(round(max(ys), 4))}")
        return s
    if t in ("Text", "MText") or kind in ("text", "mtext"):
        txt = (g.get("value") or g.get("contents") or g.get("text") or "").replace("\\P", " / ")
        at = g.get("insert") or g.get("position") or g.get("at")
        if g.get("alignPt") and (g.get("halign") not in (None, "left") or g.get("valign") not in (None, "baseline")):
            at = g["alignPt"]  # a centred/right text sits on its alignment point
        return f'"{str(txt)[:60]}"' + (f" at {P(at)}" if isinstance(at, dict) else "") + \
            (f", h {fmt(round(g.get('height', 0), 4))}" if g.get("height") else "")
    if kind == "insert" or t == "Block Reference":
        return f"block {g.get('block')} at {P(g['insert'])}" if "insert" in g else f"block {g.get('block')}"
    if t == "Hatch" or kind == "hatch":
        return f"pattern {g.get('pattern') or g.get('name') or g.get('pattern_name', '?')}"
    if t == "Dimension" or kind == "dimension":
        m = g.get("measurement") or g.get("actual_measurement")
        return f"measures {fmt(round(m, 4))}" if isinstance(m, (int, float)) else (g.get("text") or "")
    return ""


def cmd_info(path: str, show_all: bool, layer: str | None) -> None:
    try:
        p = resolve(path, Path.cwd(), "FILE")
    except Failed as e:
        fail(str(e))
    eng = Headless()
    try:
        try:
            res = eng.open(str(p))
        except Failed as e:
            fail(f"CADCraft could not open {p.name}: {e}")
        d = eng.inspect()
        ins = eng.run("getvar", {"name": "INSUNITS"}).get("value")
        units = UNIT_NAMES.get(int(ins or 0), f"INSUNITS {ins}")
        flt = {"layer": layer} if layer else {}
        ents = eng.run("entities", {"limit": 100000, **flt}).get("entities", [])
        shapes = {s["handle"]: s for s in eng.run("shapes", {"limit": 100000, **flt}).get("shapes", [])}
        lay_info = {lay["name"]: lay for lay in eng.run("layer", {}).get("layers", [])}
    finally:
        eng.close()
    ext = d.get("extents")
    size = ""
    if ext and ext[0][0] <= ext[1][0]:
        size = (f", extents {fmt(round(ext[0][0], 4))},{fmt(round(ext[0][1], 4))} to {fmt(round(ext[1][0], 4))},"
                f"{fmt(round(ext[1][1], 4))} (size {fmt(round(ext[1][0] - ext[0][0], 4))} x "
                f"{fmt(round(ext[1][1] - ext[0][1], 4))})")
    print(f"{p.name}: units {units}, {d.get('entityCount', 0)} objects{size}")
    for w in (res or {}).get("warnings", []) if isinstance(res, dict) else []:
        print(f"note: reading left out: {w}")
    per_layer: dict = {}
    for e in eng_entities_all(ents):
        per_layer[e.get("layer", "0")] = per_layer.get(e.get("layer", "0"), 0) + 1
    print("layers:")
    for name, lay in lay_info.items():
        if name == "Defpoints" and not per_layer.get(name):
            continue
        flags = [x for x in ("off" if not lay.get("on", True) else "", "frozen" if lay.get("frozen") else "",
                             "locked" if lay.get("locked") else "") if x]
        lw = lay.get("lineweight")
        print(f"  {name}: {lay.get('color', '').lower()} {lay.get('colorRgb', '')}, {lay.get('linetype')}"
              + (f", weight {lw}" if lw not in (None, "Default") else "") + (f", {', '.join(flags)}" if flags else "")
              + f", {per_layer.get(name, 0)} objects")
    print("counts: " + ", ".join(f"{k} {v}" for k, v in sorted(d.get("counts", {}).items())))
    closed = [s for s in shapes.values()]
    if closed:
        tot = sum(s["area"] for s in closed)
        print(f"closed shapes: {len(closed)}, total area {fmt(round(tot, 4))}")
    limit = len(ents) if show_all else 60
    print(f"objects{' on ' + layer if layer else ''} (handle, type, layer, geometry):")
    for e in ents[:limit]:
        extra = describe_entity(e)
        s = shapes.get(e["handle"])
        if s:
            extra += f", area {fmt(round(s['area'], 4))}, perimeter {fmt(round(s['perimeter'], 4))}"
        print(f"  {e['handle']:>5} {e.get('type', '?'):<12} {e.get('layer', ''):<10} {extra}")
    if len(ents) > limit:
        print(f"  ... {len(ents) - limit} more (add --all to list every object, or --layer NAME)")


def eng_entities_all(ents):
    return ents


def cmd_view(path: str, out: str, window: str | None) -> None:
    try:
        p = resolve(path, Path.cwd(), "FILE")
    except Failed as e:
        fail(str(e))
    dst = out_file(out, [p], (".png",))
    win = None
    if window:
        m = re.fullmatch(rf"({NUM}),({NUM}),({NUM}),({NUM})", window)
        if not m:
            fail("--window needs X0,Y0,X1,Y1, e.g. --window 0,0,100,60")
        x0, y0, x1, y1 = (float(v) for v in m.groups())
        win = [[x0, y0], [x1, y1]]
    eng = Headless()
    try:
        eng.open(str(p))
        guard_outputs([dst], [p, *referenced(eng)])  # nor an image the drawing shows
        e = win or eng.inspect().get("extents")
        w, h = 1600, 1100
        if e and e[1][0] > e[0][0] and e[1][1] > e[0][1]:
            ew, eh = e[1][0] - e[0][0], e[1][1] - e[0][1]
            if ew >= eh:
                h = max(200, round(w * eh / ew))
            else:
                w = max(200, round(h * ew / eh))
        eng.render(str(dst), w, h, win)
    except Failed as e:
        fail(str(e))
    finally:
        eng.close()
    w, h, px = decode_png(dst.read_bytes())
    ink = sum(1 for q in px if sum(q) < 600) / len(px)
    print(f"saved {dst} ({w}x{h}, white background, {ink * 100:.1f}% of it drawn on)")


def cmd_words(word: str | None) -> None:
    if word:
        w = word.lower()
        if w in USAGE:
            print(USAGE[w])
            return
        fail(f'no plan word "{word}"{did_you_mean(w, WORDS)}' + (f"; use {HINTS[w]}" if w in HINTS else ""))
    for w in WORDS:
        print(USAGE[w])


def cmd_names(what: str | None) -> None:
    kinds = ("patterns", "linetypes", "colors", "papers", "units")
    if what and what not in kinds:
        fail(f'names "{what}"? use one of: {", ".join(kinds)}{did_you_mean(what, kinds)}')
    need_app = what in (None, "patterns", "linetypes")
    got = {}
    if need_app:
        eng = Headless()
        try:
            got = lists(eng)
        finally:
            eng.close()
    if what in (None, "patterns"):
        print("patterns (hatch ... pattern=NAME): " + ", ".join(got["patterns"]))
    if what in (None, "linetypes"):
        print("linetypes (layer ... linetype=NAME): " + ", ".join(x for x in got["linetypes"] if x not in ("ByBlock", "ByLayer")))
    if what in (None, "colors"):
        print("colors: " + ", ".join(COLORS + tuple(COLOR_WORDS)) + ", or 1-255 (AutoCAD colour index), or #rrggbb")
    if what in (None, "papers"):
        print("papers (sheet NAME [portrait] [scale=1:50]): " + ", ".join(PAPERS))
    if what in (None, "units"):
        print("units: mm, cm, m, in, ft   (a new drawing is in mm)")


def catalog() -> dict:
    return {c["id"]: c for c in APP.json("commands")}


def cmd_commands(word: str | None) -> None:
    cmds = catalog()
    ids = [c for c, d in cmds.items() if not word or word.lower() in c.lower() or word.lower() in d.get("label", "").lower()]
    if not ids:
        fail(f'no command matches "{word}"; run commands with no word to list all')
    for c in ids:
        print(f"{c:28} {cmds[c].get('label', '')}")


def cmd_params(ident: str) -> None:
    cmds = catalog()
    if ident not in cmds:
        fail(f'no command "{ident}"{did_you_mean(ident, cmds)}')
    print(f"{ident} {cmds[ident].get('params', '')}")


# ---------- the open app ----------

def token_paths(port: int) -> list[Path]:
    """Where CADCraft writes its control token for PORT (it makes its own: there is no option to give
    one). The Flatpak's xdg-run folder; any other install its $XDG_RUNTIME_DIR, else ~/.cache, or the
    path it logs at startup (upstream cadcraft/SKILL.md: the token file is `cadcraft-control-<port>.token`
    in `$XDG_RUNTIME_DIR`, else `~/.cache`, and the app logs its path). Seen live on the 0.21.0 AppImage,
    2026-12-03: `$XDG_RUNTIME_DIR/cadcraft-control-<port>.token`, its path in app.log."""
    name = f"cadcraft-control-{port}.token"
    if APP.sandboxed():
        return [Path(f"/run/user/{os.getuid()}/.flatpak/{APP.id}/xdg-run/{name}")]
    found = []
    try:  # the path the app logged (start's log is fresh for this launch)
        log = (STATE / "app.log").read_text(errors="replace")
        # /run/user/1000/... on Linux and macOS, C:\Users\...\ on Windows
        found = [Path(m) for m in re.findall(r"((?:/|[A-Za-z]:[\\/])[^\s'\"]*" + re.escape(name) + ")", log)]
    except OSError:
        pass
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    places = [Path(runtime) / name] if runtime else []
    return list(dict.fromkeys(found + places + [HOME / ".cache" / name]))


def token_file(port: int) -> Path | None:
    return next((p for p in token_paths(port) if p.is_file()), None)


def app_pid(port: int, launched: subprocess.Popen | None = None) -> int | None:
    """The CADCraft that listens on our port. Natively the process start launched is the app itself
    (while it runs); under Flatpak `flatpak run` returns at once, so the app's sandbox process comes
    from flatpak ps."""
    if not APP.sandboxed():
        return launched.pid if launched and launched.poll() is None else None
    try:
        out = subprocess.run(["flatpak", "ps", "--columns=pid,child-pid,application"], capture_output=True,
                             text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    for ln in out.splitlines():
        parts = ln.split()
        if len(parts) == 3 and parts[2] == APP.id:
            for pid in parts[:2]:
                args = _cmdline(int(pid)) if pid.isdigit() else []
                if b"--control" in args and str(port).encode() in args:
                    return int(parts[0])
    return None


def _cmdline(pid: int) -> list[bytes]:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return []


def cmd_start(file: str | None, port: int) -> None:
    old = CTL.port()
    if old and CTL.port_open(old):
        print(f"already running on port {old}")
        return
    if CTL.port_open(port):
        fail(f"port {port} is busy: pick another with --port N")
    extra = []
    if file:
        try:
            extra.append(str(resolve(file, Path.cwd(), "FILE")))
        except Failed as e:
            fail(str(e))
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "config").mkdir(exist_ok=True)
    for p in token_paths(port):
        p.unlink(missing_ok=True)
    log = open(STATE / "app.log", "w")
    run = APP.launch("--control", str(port), *extra, gui=True, env={"CADCRAFT_CONFIG_DIR": str(STATE / "config")})
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, **detached())
    for _ in range(90):
        tok = token_file(port) if CTL.port_open(port) else None
        if tok:
            old_mask = os.umask(0o077)
            CTL.token_file.write_text(tok.read_text().strip())
            os.umask(old_mask)
            CTL.state.write_text(json.dumps({"port": port, "pid": app_pid(port, proc)}))
            remember(extra, fresh=True)  # the drawing's xrefs and images are asked for when saving
            print(f"CADCraft is open, remote control on port {port}")
            return
        APP.stopped(proc, STATE / "app.log")  # a native app that died at once
        time.sleep(0.5)
    fail(f"CADCraft did not start in 45 s; see {STATE / 'app.log'}")


def live_engine() -> Live:
    if not CTL.port() or not CTL.port_open(CTL.port()):
        fail("the app is not started: run cadcraft-lite start")
    return Live()


def cmd_show(plan_arg: str) -> None:
    eng = live_engine()
    layers = [lay["name"] for lay in eng.inspect().get("layers", [])]
    plan = load_plan(plan_arg, eng, True, layers)
    guard_outputs(plan.outputs, live_inputs() + referenced(eng) + plan.inputs)
    remember(plan.inputs)
    b = Build(eng, plan, new=bool(plan.units))
    try:
        b.run()
        eng.run("zoom", {"mode": "extents"})
    except Stop as e:
        print(str(e))
        print("the lines before it are drawn; fix that line and show the rest.")
        sys.exit(1)
    print(f"ok: {len(plan.ops)} line(s) drawn in the open app")
    for m in b.measures + b.notes:
        print(m)


def cmd_do(ident: str, rest: list[str]) -> None:
    eng = live_engine()
    chk, ins, outs = Problems(), [], []
    s = parse_step("do", " ".join([ident, *rest]), chk)
    if s:
        if s["id"].lower() in SAVE_IDS:
            chk.add("do", f'leave out "{s["id"]}": use cadcraft-lite save OUT')
        else:
            cmds = eng.commands()
            check_steps([s], cmds, chk, lookup="cadcraft-lite commands WORD", refuse_writes=False)
            s["params"] = step_files(s["id"], s["params"], Path.cwd(), chk, "do", ins, outs)
            if s["id"] in cmds:
                raw_step_check(s["id"], s["params"], cmds, chk, "do", ins, Path.cwd())
            for f in list(ins):
                ins += [r for r in drawing_refs(f) if r not in ins]
    report(chk, then="run")
    guard_outputs(outs, live_inputs() + referenced(eng) + ins)
    remember(ins)
    try:
        print(json.dumps(eng.run(s["id"], s["params"]))[:2000])
    except Failed as e:
        fail(str(e))


def cmd_save(out: str) -> None:
    dst = out_file(out, live_inputs())  # checked before the app is asked: never a file the app has read
    eng = live_engine()
    guard_outputs([dst], referenced(eng))
    b = Build(eng, Plan("", {"commands": {}, "patterns": [], "linetypes": []}), new=False)
    ins = eng.run("getvar", {"name": "INSUNITS"}).get("value")
    b.units = UNIT_NAMES.get(int(ins or 0), "mm")
    b.upm = UNITS[b.units][2]
    try:
        note = save(b, dst)
    except Stop as e:
        fail(str(e))
    print(f"saved {dst} ({note})")


def cmd_quit() -> None:
    try:
        st = json.loads(CTL.state.read_text())
    except (OSError, ValueError):
        fail("no app was started by cadcraft-lite")
    port = st.get("port")
    try:
        CTL.connect()
        CTL.call("app.quit", {})
    except (SystemExit, Failed, OSError):
        pass
    for _ in range(10):
        if not (port and CTL.port_open(port)):
            break
        time.sleep(0.5)
    pid = st.get("pid") or (app_pid(port) if port else None)
    if port and CTL.port_open(port) and pid:
        try:
            end_process(pid, group=False)
        except (ProcessLookupError, PermissionError):
            pass
    if port and not CTL.port_open(port):
        # CADCraft leaves its token file behind when it quits (seen on the 0.21.0 AppImage, 2026-12-03:
        # $XDG_RUNTIME_DIR/cadcraft-control-<port>.token outlived the app): a secret nobody needs now.
        for p in token_paths(port):
            p.unlink(missing_ok=True)
    CTL.forget()
    CTL.token_file.unlink(missing_ok=True)
    LIVE_INPUTS.unlink(missing_ok=True)
    print("closed")


HELP = """cadcraft-lite: exact 2D drawings with CADCraft (ArtCraft's AutoCAD), checked before anything is drawn.

  make OUT PLAN          draw the PLAN (a file, or the lines in quotes) in a new drawing and save OUT
                         (.dxf .dwg .dwt .pdf .svg .png; OUT's ending decides)
  edit IN OUT PLAN       open IN (.dxf .dwg .svg .pdf), apply the PLAN, save OUT; IN is never changed
  convert IN OUT         DWG <-> DXF, or a PDF/SVG/PNG of a drawing (add a PLAN with a sheet line for paper/scale)
  check PLAN             report every mistake in a PLAN without drawing
  info FILE [--all] [--layer NAME]   read a drawing back: units, size, layers, every object's geometry
  view FILE OUT.png [--window X0,Y0,X1,Y1]   a picture of a drawing (for models that see)
  words [WORD]           every plan word with its usage
  names [patterns|linetypes|colors|papers|units]   the names a plan can use
  commands [WORD]        CADCraft's commands (for step lines)
  params ID              one command's parameters
  start [FILE]           open CADCraft with remote control (its own settings folder)
  show PLAN              draw a PLAN in the open app (a units line starts a new drawing)
  do ID [key=value ...]  run one CADCraft command in the open app
  save OUT               save the open drawing (by OUT's ending)
  quit                   close the app that start opened

Plan lines (one per line; # comments ok; points are X,Y or @DX,DY or @LENGTH<ANGLE):
  units mm                         layer Cut color=red              sheet A3 scale=1:50
  rect 0,0 size=120x80 round=6 name=plate                         hole 15,15 d=6
  holes 60,40 count=6 pcd=50 d=5    slot 30,60 90,60 w=8           dims plate
  text 60,90 PLATE 3mm h=5          hatch plate pattern=ansi31     expect plate area=9569.1
  step ID key=value      (any CADCraft command; $NAME stands for the objects named NAME)
An existing OUT is refused: add --replace to remake your own output.
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


def main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return
    cmd, args = argv[0], argv[1:]
    need = {"make": 2, "edit": 3, "convert": 2, "check": 1, "info": 1, "view": 2, "words": 0, "names": 0,
            "commands": 0, "params": 1, "start": 0, "show": 1, "do": 1, "save": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run cadcraft-lite with no arguments for help')
    opts = {}
    for flag in ("--port", "--window", "--layer"):
        if flag in args:
            i = args.index(flag)
            if i + 1 >= len(args):
                fail(f"{flag} needs a value")
            opts[flag] = args[i + 1]
            del args[i:i + 2]
    show_all = "--all" in args
    args = [a for a in args if a != "--all"]
    stray = [a for a in args if a.startswith("--") and a not in ("--",)]
    if stray:
        fail(f'unknown option {stray[0]}; run cadcraft-lite with no arguments for help')
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run cadcraft-lite with no arguments for help")
    port = CTL.default_port
    if "--port" in opts:
        if not opts["--port"].isdigit():
            fail("--port needs a number")
        port = int(opts["--port"])
    if cmd == "make":
        args = plan_and_out(args, plan_first=False)  # either order works
    try:
        {"make": lambda: cmd_make(args[0], args[1]),
         "edit": lambda: cmd_edit(args[0], args[1], args[2]),
         "convert": lambda: cmd_edit(args[0], args[1], args[2] if len(args) > 2 else None),
         "check": lambda: cmd_check(args[0]),
         "info": lambda: cmd_info(args[0], show_all, opts.get("--layer")),
         "view": lambda: cmd_view(args[0], args[1], opts.get("--window")),
         "words": lambda: cmd_words(args[0] if args else None),
         "names": lambda: cmd_names(args[0] if args else None),
         "commands": lambda: cmd_commands(args[0] if args else None),
         "params": lambda: cmd_params(args[0]),
         "start": lambda: cmd_start(args[0] if args else None, port),
         "show": lambda: cmd_show(args[0]), "do": lambda: cmd_do(args[0], args[1:]),
         "save": lambda: cmd_save(args[0]), "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
