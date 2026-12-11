#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a vectorcraft/
# app: VectorCraft 0.25.1 (89be1ce0f)
"""vectorcraft-lite: draw vector art with VectorCraft (ArtCraft's Illustrator) from plain plan lines.

A plan is lines like `canvas 512x512`, `circle 200 fill=#ff6600`, `text ACME size=80 font=Inter`,
`subtract ring hole`, `align logo center`; `make` checks every line against VectorCraft's own lists,
draws it in one headless VectorCraft (its MCP server) and saves each OUT by its ending (.svg .png
.pdf .eps .ai ...). Run with no arguments for help. Standard library only; lite.py sits next to this file.
"""
from __future__ import annotations

import gzip
import json
import math
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lite import detached, end_process  # noqa: E402
from lite import plan_and_out  # noqa: E402
from lite import (App, Failed, Mcp, Problems, decode_png, describe, did_you_mean, fail, fmt,  # noqa: E402
                  guard_outputs, parse_step, plan_lines, png_alphas, read_plan_text, report, resolve, settings,
                  step_files)
from lite import in_sandbox  # noqa: E402
from urllib.parse import unquote, urlparse  # noqa: E402

APP = App("ai.storyteller.vectorcraft", "vectorcraft-cli")
STATE = Path(os.environ.get("VECTORCRAFT_LITE_STATE") or Path.home() / ".cache" / "vectorcraft-lite")
LIVE_PORT = 7961  # not VectorCraft's usual 7979, so the user's own open app is never driven
OUTS = (".svg", ".png", ".pdf", ".eps", ".ai", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".psd",
        ".svgz", ".dxf", ".emf", ".vectorcraft")
RASTER = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".psd")
PER_ARTBOARD = (".svg", ".svgz", ".eps", ".dxf", ".emf") + RASTER  # one file per artboard; PDF/.ai: one page each
READS = (".svg", ".svgz", ".pdf", ".ai", ".eps", ".vectorcraft", ".png", ".jpg", ".jpeg", ".webp", ".gif",
         ".tif", ".tiff", ".bmp", ".psd", ".dxf", ".emf", ".wmf", ".heic", ".jxl", ".afdesign")
PICTURES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp", ".psd", ".heic", ".jxl")
ICON_SIZES = (16, 32, 48, 64, 128, 256, 512, 1024)

UNITS = {"px": (1.0, "Pixels"), "pt": (1.0, "Points"), "mm": (72 / 25.4, "Millimeters"),
         "cm": (72 / 2.54, "Centimeters"), "in": (72.0, "Inches")}
CANVASES = {"square": (1080, 1080, "px"), "instagram": (1080, 1350, "px"), "story": (1080, 1920, "px"),
            "hd": (1920, 1080, "px"), "youtube": (1280, 720, "px"), "icon": (1024, 1024, "px"),
            "a3": (297, 420, "mm"), "a4": (210, 297, "mm"), "a5": (148, 210, "mm"), "letter": (8.5, 11, "in"),
            "poster": (18, 24, "in"), "card": (3.5, 2, "in")}
COLORS = {"black": "#000000", "white": "#ffffff", "red": "#e53935", "green": "#43a047", "blue": "#1e88e5",
          "yellow": "#fdd835", "orange": "#fb8c00", "purple": "#8e24aa", "pink": "#ec407a", "grey": "#9e9e9e",
          "gray": "#9e9e9e", "brown": "#6d4c41", "cyan": "#00bcd4", "magenta": "#d81b60", "teal": "#00897b",
          "navy": "#1a237e", "gold": "#ffc107", "silver": "#bdbdbd", "lime": "#c0ca33", "maroon": "#800000"}
EFFECTS = {"shadow": "stylize.dropShadow", "glow": "stylize.outerGlow", "inner-glow": "stylize.innerGlow",
           "blur": "blur.gaussian", "feather": "stylize.feather", "round": "stylize.roundCorners",
           "roughen": "distort.roughen", "zigzag": "distort.zigZag", "pucker": "distort.puckerBloat",
           "twist": "distort.twist", "scribble": "stylize.scribble", "tweak": "distort.tweak",
           "offset": "path.offsetPath", "extrude": "threeD.extrude", "inflate-3d": "threeD.inflate",
           "revolve": "threeD.revolve", "halftone": "addon.color.halftone", "grain": "texture.grain",
           "arc": "warp.arc", "arc-lower": "warp.arcLower", "arc-upper": "warp.arcUpper", "arch": "warp.arch",
           "bulge": "warp.bulge", "flag": "warp.flag", "wave": "warp.wave", "fish": "warp.fish",
           "rise": "warp.rise", "fisheye": "warp.fisheye", "inflate": "warp.inflate", "squeeze": "warp.squeeze",
           "warp-twist": "warp.twist", "shell-lower": "warp.shellLower", "shell-upper": "warp.shellUpper"}
TRACES = {"logo": "Flat Logo", "color": "6 Colors", "colors": "16 Colors", "bw": "Black and White Logo",
          "photo": "High Fidelity Photo", "lineart": "Line Art", "sketch": "Sketched Art",
          "silhouette": "Silhouettes", "outline": "Outline", "gray": "Shades of Gray", "3": "3 Colors",
          "6": "6 Colors", "16": "16 Colors"}
STYLE = ("fill", "stroke", "weight", "opacity", "gradient", "angle", "radial", "dash", "cap", "join", "rotate",
         "name", "shadow")
HOWS = ("left", "hcenter", "right", "top", "vcenter", "bottom", "center", "middle", "centre")
SHAPES = ("rect", "circle", "ellipse", "polygon", "star", "line", "path")
BOOLEANS = {"unite": "object.pathfinder.unite", "subtract": "object.pathfinder.minusFront",
            "intersect": "object.pathfinder.intersect", "exclude": "object.pathfinder.exclude",
            "divide": "object.pathfinder.divide"}
ALIASES = {"rectangle": "rect", "square": "rect", "box": "rect", "oval": "ellipse", "union": "unite",
           "merge": "unite", "combine": "unite", "add": "unite", "minus": "subtract", "difference": "subtract",
           "cut": "subtract", "punch": "subtract", "label": "text", "title": "text", "caption": "text",
           "heading": "text", "words": "text", "picture": "image", "img": "image", "photo": "image",
           "place": "image", "vectorize": "trace", "vectorise": "trace", "colour": "recolor",
           "recolour": "recolor", "mask": "clip", "outlines": "outline", "remove": "delete",
           "duplicate": "copy", "repeat": "copy", "triangle": "polygon", "page": "artboard", "polyline": "path",
           "arrange": "order", "transform": "move", "mirror": "flip", "resize": "scale", "paint": "style"}
HINTS = {
    "export": "saving is make's OUT (its ending decides the file); sizes go on an output line",
    "save": "saving is make's OUT (its ending decides the file); sizes go on an output line",
    "background": "use canvas WxH bg=#rrggbb (or a rect over the whole canvas)",
    "bg": "use canvas WxH bg=#rrggbb", "color": "use style NAME fill=#rrggbb (or fill= on the shape's line)",
    "fill": "use style NAME fill=#rrggbb (or fill= on the shape's line)",
    "stroke": "use style NAME stroke=#rrggbb weight=4", "gradient": "use gradient=#a,#b on the shape's line",
    "shadow": "use effect NAME shadow (or shadow=true on the shape's line)", "font": "use text WORDS font=NAME",
    "size": "for the picture size use canvas WxH; for PNG pixels use output size=1024",
    "icon": "draw it with shapes; for icon sizes use output sizes=16,32,64 (or the icons command)",
    "logo": "draw it with shapes and text lines", "arc": "use text WORDS arc=top radius=R, or path M ... A ...",
    "curve": "use path with SVG data (M x y C ...), e.g. path M 10 80 C 40 10 65 10 95 80",
    "bezier": "use path with SVG data (M x y C ...)", "polygon3": "use polygon R sides=3",
}
USAGE = {
    "canvas": "canvas WxH [unit=px|mm|in|pt] [bg=#rrggbb]   (or canvas square|instagram|story|hd|youtube|icon|"
              "a4|a3|a5|letter|poster|card; default 512x512 px, transparent)",
    "artboard": "artboard NAME [WxH] [bg=#rrggbb]   (a new page/icon beside the last; positions after it are "
                "inside it; the first one names the canvas)",
    "rect": "rect X,Y W,H [radius=R] [STYLE]   (X,Y = top-left corner; rect W,H alone is centred)",
    "circle": "circle CX,CY R [STYLE]   (circle R alone is centred)",
    "ellipse": "ellipse CX,CY RX,RY [STYLE]   (ellipse RX,RY alone is centred)",
    "polygon": "polygon CX,CY R [sides=6] [STYLE]   (polygon R alone is centred; sides=3 is a triangle)",
    "star": "star CX,CY R [inner=R2] [points=5] [STYLE]   (star R alone is centred; inner defaults to R/2)",
    "line": "line X1,Y1 X2,Y2 [stroke=#000000] [weight=2] [cap=round] [dash=6,4] [name=N]",
    "path": "path SVG-PATH-DATA [STYLE]   (e.g. path M 10 10 L 90 10 L 50 80 Z fill=#ff0000)",
    "text": "text WORDS [at=X,Y] [size=48] [font=NAME] [style=Bold] [color=#rrggbb] [align=center|left|right] "
            "[width=W] [name=N]   (at = the middle of the letters; also arc=top|bottom radius=R [center=X,Y], "
            "on=PATHNAME, box=W,H)",
    "image": "image FILE [at=X,Y] [width=W] [name=N]   (default: fitted inside the canvas, centred)",
    "trace": "trace FILE [preset=logo|color|colors|bw|photo|lineart|sketch|silhouette|...] [colors=N] [at=X,Y] "
             "[width=W] [background=drop|keep] [name=N]   (a picture becomes vector shapes; its background "
             "colour is left out unless background=keep)",
    "unite": "unite NAME NAME ... [name=N]   (one shape; it keeps the first one's look)",
    "subtract": "subtract NAME NAME ... [name=N]   (the first shape minus the others)",
    "intersect": "intersect NAME NAME [name=N]   (only where they overlap)",
    "exclude": "exclude NAME NAME [name=N]   (where they don't overlap)",
    "divide": "divide NAME NAME ... [name=N]   (cut into pieces, grouped)",
    "group": "group NAME NAME ... [name=N]",
    "align": "align NAME ... left|hcenter|right|top|vcenter|bottom|center [to=canvas|together|NAME]",
    "distribute": "distribute NAME NAME NAME ... horizontal|vertical [gap=N]",
    "move": "move NAME ... by=DX,DY | to=X,Y (top-left) | center=X,Y",
    "rotate": "rotate NAME ... DEGREES [around=X,Y]   (clockwise)",
    "scale": "scale NAME ... PERCENT [PERCENT_Y]",
    "flip": "flip NAME ... horizontal|vertical",
    "copy": "copy NAME [count=1] [by=DX,DY] [rotate=DEG] [around=X,Y] [name=N]   (copies: NAME-2, NAME-3 ...)",
    "style": "style NAME ... [fill=] [stroke=] [weight=] [opacity=] [gradient=#a,#b] [angle=] [radial=true] "
             "[dash=] [shadow=true]",
    "effect": "effect NAME ... KIND [key=value ...]   (kinds: vectorcraft-lite effects)",
    "recolor": "recolor [NAME ...] #from #to [#from #to ...]   (no names: everything)",
    "sticker": "sticker NAME ... [border=12] [color=#ffffff] [shadow=true] [name=N]   (a die-cut border round the "
               "art, grouped with it)",
    "order": "order NAME front|back|forward|backward",
    "clip": "clip NAME ... with=SHAPE   (only what is inside SHAPE shows)",
    "outline": "outline [NAME ...]   (text becomes shapes, so the fonts don't matter; no names: all text)",
    "delete": "delete NAME ...",
    "output": "output [size=PX] [scale=N] [ppi=N] [sizes=16,32,64] [background=#rrggbb] [quality=1-100]",
    "step": "step ID key=value ...   (any VectorCraft command: vectorcraft-lite commands WORD; $NAME = a "
            "drawn object; as=NAME names what it makes)",
}
# commands that write or change files on disk although neither their names nor their descriptions say
# "writes"/"exports" (VectorCraft 0.25.1): id -> (why, the params that make it write when set and not false;
# None: always)
WRITERS = {
    "links.unembed": ("it writes the image's pixels to a file", None),
    "links.relink": ("copy=true copies the picture into the document's folder", ("copy",)),
    "addon.document.batchTraceFolder": ("it saves a traced file for each picture into destinationFolder", None),
    "document.compare": ("diffPath= writes a PNG of the differences", ("diffPath",)),
    "text.addFontFiles": ("it copies font files into VectorCraft's Fonts folder", None),
    "swatch.library.copyToUser": ("it copies the library into VectorCraft's user library folder", None),
    "color.loadProfile": ("it keeps a copy of the profile in VectorCraft's Color Profiles folder", None),
    "library.delete": ("it deletes the library's file", None),
    "file.newProfiles.edit": ("it writes the New Document profile file", None),
    "file.newProfiles.reset": ("it deletes a New Document profile file", None),
    "file.recovery.discard": ("it deletes crash copies on disk", None),
    "file.recovery.restore": ("it moves crash copies on disk", None),
    "plugin.install": ("it writes the plug-in into VectorCraft's plug-in store", None),
    "plugin.remove": ("it uninstalls a plug-in and deletes its files", None),
    "plugin.reload": ("it installs plug-ins from a folder", None),
    "plugin.retry": ("it installs plug-ins", None),
    "plugin.setEnabled": ("it changes the plug-in folder's list", None),
    "plugin.clearCache": ("it deletes plug-in cache files", None),
    "prefs.set": ("it changes VectorCraft's saved preferences", None),
    "prefs.reset": ("it changes VectorCraft's saved preferences", None),
    "prefs.import": ("it changes VectorCraft's saved preferences", None),
    "script.run": ("it runs a script, which can write any file", None),
    "script.startup.run": ("it runs scripts, which can write any file", None),
    "action.batch": ("it plays steps on every file of a folder and can save them", None),
    "ui.action.play": ("the action it plays can save or export files", None),
    "ui.action.playAt": ("the action it plays can save or export files", None),
}
# commands that run other commands, each checked as a step line: id -> where the steps are
# (command.batch {commands: [{command, params}]}, perspective.draw {command, params})
NESTED = {"command.batch": "commands", "perspective.draw": None}
# commands lite.step_files takes for writers that write no file: paint.editGradient's text tells how
# exports draw gradients, text.missingFonts' that File > Package writes a Fonts folder,
# document.serialize hands the file's text back, and webExport.loadColorTable reads a colour table
NO_FILES = {"paint.editGradient", "text.missingFonts", "document.serialize", "webExport.loadColorTable"}


def saves(ident: str) -> bool:
    """A save/export/print command: its own advice (OUT's ending, the output line, live: save OUT)."""
    return bool(re.search(r"(^|\.)(export|save|saveAs|print)", ident, re.I)) or \
        ident.startswith(("file.save", "document.save"))


def is_set(v) -> bool:
    """A switch or value that is on: not left out, null, false, 0, "" or "false"."""
    return v not in (None, False, 0, "", "false")


def step_refusal(ident: str, params, doc, inputs=(), base: Path | None = None,
                 cmds: dict | None = None) -> tuple[str | None, list[Path]]:
    """Why a raw step (a plan's step line, do) must be left out, or None; and the existing files it reads
    (inputs too). Saving/exporting has its own advice; then vc's WRITERS; then lite.step_files. The steps a
    command.batch or perspective.draw runs are checked the same way (cmds: the command list, for their docs)."""
    if saves(ident):
        return "OUT's ending decides the file, and an output line sets sizes", []
    p = params if isinstance(params, dict) else {}
    if ident in NESTED:
        key = NESTED[ident]
        inner = p.get(key) if key else [p]
        reads = []
        for i, st in enumerate(inner if isinstance(inner, list) else [], 1):
            sub = st.get("command") if isinstance(st, dict) else None
            if not isinstance(sub, str):
                continue  # the app names a step without a command
            sub_doc = ((cmds or {}).get(sub) or {}).get("params")
            why, r = step_refusal(sub, st.get("params"), sub_doc, [*inputs, *reads], base, cmds)
            if why:
                return f'its step {f"{i} " if key else ""}"{sub}": {why}', []
            reads += [f for f in r if f not in reads]
        return None, reads
    if ident in NO_FILES:
        return None, []
    if ident in WRITERS and (WRITERS[ident][1] is None or any(is_set(p.get(k)) for k in WRITERS[ident][1])):
        return f"{WRITERS[ident][0]}; only OUT is saved, and no other file is changed", []
    files = step_files(ident, params, doc, inputs, base)
    if files.writes:
        return f"{files.writes}; only OUT is saved, and no other file is changed", []
    return None, files.reads


STYLE_HELP = ("STYLE: fill=#rrggbb|none stroke=#rrggbb weight=N opacity=0-100 gradient=#a,#b[,#c] angle=DEG "
              "radial=true dash=6,4 cap=round rotate=DEG shadow=true name=N")

HELP = """vectorcraft-lite: draw vector art with VectorCraft (ArtCraft's Illustrator), checked before anything runs.

  make PLAN OUT [OUT...]    draw the PLAN (a file, or the lines in quotes) and save each OUT by its ending:
                            .svg .png .pdf .eps .ai .jpg .webp .gif .tif .psd .svgz .dxf .emf .vectorcraft
                            (name@2x.png / name@3x.png: 2 or 3 times the pixels)
  edit IN PLAN OUT [OUT...] open IN (.svg .pdf .ai .eps .png ...), draw the PLAN on it, save OUT; IN is never changed
  convert IN OUT [OUT...] [--size PX | --scale N]   IN in other formats (logo.svg -> logo.pdf logo.png)
  icons IN OUTDIR [SIZES]   PNGs of IN at icon sizes (default 16,32,48,64,128,256,512,1024): OUTDIR/NAME-16.png
  check PLAN                report every mistake in a PLAN without drawing
  look FILE [FILE...]       describe a file: size, pages, objects, text, fonts, colours, 3x3 colour grid
  fonts [WORD]              font families (fonts NAME: its styles)
  effects [WORD]            effect kinds for effect lines, with their settings
  traces                    trace presets for trace lines
  commands [WORD]           VectorCraft's commands (for step lines)
  params ID                 one command's parameters
  start [FILE]              open VectorCraft with remote control (its own window and settings)
  show PLAN                 draw a PLAN in the started app (no saving; names carry over to the next show)
  do ID [key=value ...]     run one command in the started app
  save OUT                  save the started app's document by OUT's ending
  quit                      close the app that start opened

Plan lines (one per line; # comments ok; positions in canvas pixels, 0,0 = top-left, y goes down):
  canvas 512x512 bg=#ffffff          circle 256,256 200 fill=#ff6600     rect 56,56 400,400 radius=60
  star 120 fill=#ffffff              text ACME size=80 font=Inter style=SemiBold color=#222222 at=256,300
  subtract circle1 circle2           align text1 hcenter                 effect star1 shadow
  output sizes=16,32,64              step ID key=value   (any VectorCraft command; see: commands WORD)
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


# ---------- the app: headless (MCP) or the open window (control channel) ----------

class Headless:
    """One `vectorcraft-cli mcp --headless` process for the whole job."""

    def __init__(self) -> None:
        self.mcp = Mcp(APP.launch("mcp", "--headless"), APP)

    def run(self, ident: str, params: dict | None = None):
        try:
            return self.mcp.tool_json("command_run", {"id": ident, "params": params or {}})
        except Failed as e:
            raise Failed(str(e).removeprefix("command_run: "))

    def commands(self) -> list:
        return self.mcp.tool_json("command_list", {})


class Live:
    """The started app's control channel: JSON lines on 127.0.0.1, `auth` with the token first."""

    def __init__(self) -> None:
        try:
            st = json.loads((STATE / "state.json").read_text())
            token = (STATE / "control.token").read_text().strip()
        except (OSError, ValueError):
            fail("the app is not started: run vectorcraft-lite start")
        try:
            self.sock = socket.create_connection(("127.0.0.1", st["port"]), timeout=600)
        except OSError:
            fail("the app is not running: run vectorcraft-lite start")
        self.file, self.n = self.sock.makefile("r", encoding="utf-8"), 0
        self.call("auth", {"token": token})

    def call(self, method: str, params: dict):
        self.n += 1
        self.sock.sendall((json.dumps({"id": self.n, "method": method, "params": params}) + "\n").encode())
        line = self.file.readline()
        if not line:
            fail("the app closed the connection")
        reply = json.loads(line)
        if reply.get("ok") is False or reply.get("error"):
            err = reply.get("error")
            raise Failed(err.get("message", json.dumps(err)) if isinstance(err, dict) else str(err))
        return reply.get("result")

    def run(self, ident: str, params: dict | None = None):
        return self.call("engine.execute", {"id": ident, "params": params or {}})

    def commands(self) -> list:
        r = self.call("engine.commands", {})
        return r.get("commands", r) if isinstance(r, dict) else r


class Catalog:
    """VectorCraft's own lists (commands, fonts, effects, trace presets), each fetched once, when needed."""

    def __init__(self, eng) -> None:
        self.eng, self._c = eng, {}

    def commands(self) -> dict:
        if "commands" not in self._c:
            self._c["commands"] = {c["id"]: c for c in self.eng.commands()}
        return self._c["commands"]

    def fonts(self) -> list[str]:
        if "fonts" not in self._c:
            self._c["fonts"] = self.eng.run("text.fontList", {})["families"]
        return self._c["fonts"]

    def styles(self, family: str) -> list[str]:
        key = "styles:" + family
        if key not in self._c:
            try:
                self._c[key] = self.eng.run("text.fontList", {"family": family}).get("styles", [])
            except Failed:
                self._c[key] = []
        return self._c[key]

    def effects(self) -> dict:
        if "effects" not in self._c:
            self._c["effects"] = {e["id"]: e for e in self.eng.run("effect.list", {})["catalog"]}
        return self._c["effects"]

    def traces(self) -> list[str]:
        if "traces" not in self._c:
            self._c["traces"] = [p["name"] for p in self.eng.run("imageTrace.presets", {})["presets"]]
        return self._c["traces"]


def sig_params(sig) -> set[str] | None:
    """Top-level parameter names of a VectorCraft params text such as `{cx, cy, radius1, points=5,
    rotation?: deg} → {id}` or `{a} or {b}`; None when it names none or is open-ended (…)."""
    if not isinstance(sig, str) or not sig.strip().startswith("{"):
        return None
    s = sig.strip()
    names, opened = set(), [False]
    depth, seg, quote, i = 0, "", False, 0

    def take(seg: str) -> None:
        t = seg.strip()
        if t.startswith(("…", "...")):
            opened[0] = True
            return
        for k, piece in enumerate(t.split("|")):
            m = re.match(r"\s*([A-Za-z_]\w*)(\?)?(?=\s*([?=:,(]|$))", piece)
            if m and (k == 0 or m.group(2) or m.group(3) == ":"):
                names.add(m.group(1))
            elif k == 0:
                return
    while i < len(s):
        ch = s[i]
        if quote:
            quote = ch != '"'
            if depth == 1 and quote:
                seg += "x"
            i += 1
            continue
        if ch == '"':
            quote = True
        elif ch in "{[(":
            depth += 1
            seg = "" if depth == 1 else seg + " "
        elif ch in "}])":
            depth -= 1
            if depth == 0:
                take(seg)
                seg = ""
                m = re.match(r"\s*(?:or|\|)\s*\{", s[i + 1:])
                if not m:
                    break
                i += m.end()
                continue
        elif depth == 1 and ch in ",;":
            take(seg)
            seg = ""
        elif depth == 1:
            seg += ch
        i += 1
    return None if opened[0] or not names else names


# ---------- reading a plan ----------

NAME_RE = re.compile(r"[A-Za-z][\w-]*$")


def num(v, where, what, chk, low=None, high=None):
    try:
        x = float(v)
    except (TypeError, ValueError):
        chk.add(where, f"{what} must be a number, not {json.dumps(v)}")
        return None
    if (low is not None and x < low) or (high is not None and x > high):
        rng = f"from {fmt(low)} to {fmt(high)}" if low is not None and high is not None else \
            f"at least {fmt(low)}" if low is not None else f"at most {fmt(high)}"
        chk.add(where, f"{what} must be {rng}, not {fmt(x)}")
        return None
    return x


def pair(v, where, what, chk, usage=""):
    """'X,Y' -> (x, y), or None with a problem."""
    parts = str(v).split(",")
    try:
        vals = [float(p) for p in parts]
        if len(vals) == 2:
            return vals[0], vals[1]
    except ValueError:
        pass
    chk.add(where, f'{what} must be two numbers like 120,80, not "{v}"' + (f"; usage: {usage}" if usage else ""))
    return None


def color(v, where, what, chk, allow_none=True):
    s = str(v).strip().lower()
    if allow_none and s in ("none", "transparent"):
        return "none"
    if s in COLORS:
        return COLORS[s]
    if re.fullmatch(r"#?[0-9a-f]{6}", s):
        return "#" + s.lstrip("#")
    if re.fullmatch(r"#[0-9a-f]{3}", s):
        return "#" + "".join(c * 2 for c in s[1:])
    chk.add(where, f'{what} must look like #ff6600{" or none" if allow_none else ""}, not "{v}"'
                   f"{did_you_mean(s, COLORS)}")
    return None


class Item:
    def __init__(self, where: str, word: str, args: list[str], rest: str, opts: dict) -> None:
        self.where, self.word, self.args, self.rest, self.opts = where, word, args, rest, opts
        self.data: dict = {}


class Plan:
    """Plan lines checked against what VectorCraft offers, every problem collected in chk."""

    def __init__(self, text: str, base: Path, cat: Catalog, chk: Problems, existing=(), editing=False,
                 known=()) -> None:
        self.cat, self.chk, self.base, self.editing = cat, chk, base, editing
        self.known = list(known)  # files read outside the plan (edit's IN): only for step refusals' wording
        self.items: list[Item] = []
        self.canvas = None   # (w, h, unit)
        self.bg = None
        self.output: dict = {}
        self.names: dict[str, str] = {n: "the file" for n in existing}   # name -> where it was made
        self.counts: dict[str, int] = {}
        self.inputs: list[Path] = []
        self.artboards = 1
        self.drawn = False
        for where, line in plan_lines(text):
            self.line(where, line)

    # names
    def new_name(self, where: str, kind: str, opts: dict) -> str | None:
        name = opts.get("name")
        if name is None:
            n = self.counts.get(kind, 0) + 1
            while f"{kind}{n}" in self.names:
                n += 1
            self.counts[kind] = n
            name = f"{kind}{n}"
        name = str(name)
        if not NAME_RE.match(name):
            self.chk.add(where, f'name "{name}" must start with a letter (letters, digits, - and _ only)')
            return None
        if name in self.names:
            self.chk.add(where, f'the name "{name}" is already used ({self.names[name]}): pick another')
            return None
        self.names[name] = where
        return name

    def refs(self, where: str, words: list[str], usage: str, at_least: int = 1) -> list[str]:
        out = []
        for w in words:
            w = w.lstrip("$")
            if w == "all":
                out.append(w)
            elif w.endswith("*") and any(n.startswith(w[:-1]) for n in self.names):
                out.append(w)
            elif w in self.names:
                out.append(w)
            else:
                known = ", ".join(list(self.names)[-12:]) or "none yet"
                self.chk.add(where, f'nothing is named "{w}" above this line{did_you_mean(w, self.names)} '
                                    f"(names so far: {known})")
        if len(words) < at_least:
            self.chk.add(where, f"needs {at_least} name(s) or more; usage: {usage}")
        return out

    def style(self, where: str, opts: dict, word: str) -> dict:
        """Check STYLE settings; return them cleaned."""
        st = {}
        for key in ("fill", "stroke"):
            if key in opts:
                if (c := color(opts[key], where, key, self.chk)) is not None:
                    st[key] = c
        if "gradient" in opts:
            cols = [color(c, where, "gradient", self.chk, False) for c in str(opts["gradient"]).split(",")]
            if len(cols) < 2:
                self.chk.add(where, "gradient needs two colours or more: gradient=#ff6600,#ffcc00")
            elif None not in cols:
                st["gradient"] = cols
        for key, low, high in (("weight", 0, 1000), ("opacity", 0, 100), ("angle", -360, 360),
                               ("rotate", -360, 360)):
            if key in opts and (v := num(opts[key], where, key, self.chk, low, high)) is not None:
                st[key] = v
        if "radial" in opts:
            st["radial"] = self.chk.flag(opts, "radial", where)
        if "dash" in opts:
            try:
                st["dash"] = [float(x) for x in str(opts["dash"]).split(",")]
            except ValueError:
                self.chk.add(where, f'dash must be numbers like 6,4, not "{opts["dash"]}"')
        if "cap" in opts:
            st["cap"] = self.chk.choice(opts, "cap", where, ("butt", "round", "square"))
        if "join" in opts:
            st["join"] = self.chk.choice(opts, "join", where, ("miter", "round", "bevel"))
        if "shadow" in opts:
            v = opts["shadow"]
            st["shadow"] = True if v is True else (color(v, where, "shadow", self.chk, False) if v is not False else None)
        return st

    def need(self, where: str, args: list, n: int, word: str) -> bool:
        if len(args) != n:
            self.chk.add(where, f"{word} takes {n} value(s) before the settings, not {len(args)}; "
                                f"usage: {USAGE[word]}")
            return False
        return True

    def file(self, where: str, name: str, word: str) -> Path | None:
        try:
            p = resolve(name, self.base, word)
        except Failed as e:
            self.chk.add(where, str(e))
            return None
        if p.suffix.lower() not in READS:
            self.chk.add(where, f"VectorCraft can't read {p.suffix or 'a file without an ending'} files: "
                                f"use {' '.join(READS)}")
            return None
        self.inputs.append(p)
        return p

    def line(self, where: str, line: str) -> None:
        chk = self.chk
        head = line.split(" ")[0]
        word = head.lower()
        opts, rest = settings(" " + line)
        rest = rest.strip()
        args_text = rest[len(head):].strip()
        triangle = word == "triangle"
        word = ALIASES.get(word, word)
        if word == "steps":
            word = "step"
        if triangle:
            opts.setdefault("sides", 3)
        args = args_text.split()
        it = Item(where, word, args, args_text, opts)

        def keys(allowed):
            chk.keys(opts, allowed, where, USAGE.get(word, ""))

        if word == "canvas":
            keys(("unit", "bg"))
            if self.items or self.drawn:
                chk.add(where, "canvas must be the first line")
            if self.editing:
                chk.add(where, "edit keeps IN's own size: leave out the canvas line (add a rect for a background)")
            spec = args_text.lower().replace(" ", "")
            unit = str(opts.get("unit", "px")).lower()
            if m := re.fullmatch(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)(px|pt|mm|cm|in)?", spec):
                w, h, unit = float(m.group(1)), float(m.group(2)), m.group(3) or unit
            elif spec in CANVASES:
                w, h, unit = CANVASES[spec]
            else:
                chk.add(where, f'canvas "{args_text}"? usage: {USAGE["canvas"]}{did_you_mean(spec, CANVASES)}')
                return
            if unit not in UNITS:
                chk.add(where, f'unit must be one of: {", ".join(UNITS)} (not "{unit}")')
                return
            if not (0 < w * UNITS[unit][0] <= 16000 and 0 < h * UNITS[unit][0] <= 16000):
                chk.add(where, "canvas sides must be more than 0 and at most 16000 px")
                return
            self.canvas = (w, h, unit)
            if "bg" in opts:
                self.bg = color(opts["bg"], where, "bg", chk)
            return
        if word == "output":
            keys(("size", "scale", "ppi", "sizes", "background", "quality"))
            o = self.output
            if "size" in opts and (v := num(opts["size"], where, "size", chk, 1, 16384)) is not None:
                o["size"] = v
            if "scale" in opts and (v := num(opts["scale"], where, "scale", chk, 0.01, 64)) is not None:
                o["scale"] = v
            if "ppi" in opts and (v := num(opts["ppi"], where, "ppi", chk, 1, 2400)) is not None:
                o["ppi"] = v
            if "sizes" in opts:
                try:
                    o["sizes"] = [int(x) for x in str(opts["sizes"]).split(",")]
                    if not all(1 <= x <= 16384 for x in o["sizes"]):
                        raise ValueError
                except ValueError:
                    chk.add(where, f'sizes must be pixel sizes like 16,32,64, not "{opts["sizes"]}"')
            if "background" in opts:
                o["background"] = color(opts["background"], where, "background", chk)
            if "quality" in opts and (v := num(opts["quality"], where, "quality", chk, 1, 100)) is not None:
                o["quality"] = int(v)
            if len([k for k in ("size", "scale", "ppi") if k in o]) > 1:
                chk.add(where, "give one of size=, scale= or ppi=, not several")
            if args:
                chk.add(where, f'output takes only settings, not "{args_text}"; usage: {USAGE["output"]}')
            return
        if word == "artboard":
            keys(("bg",))
            it.data["bg"] = color(opts["bg"], where, "bg", chk) if "bg" in opts else None
            if not args or not NAME_RE.match(args[0]):
                chk.add(where, f"artboard needs a NAME (letters, digits, - and _); usage: {USAGE['artboard']}")
                return
            it.data["name"] = args[0]
            if len(args) > 1:
                if m := re.fullmatch(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)", args[1].lower()):
                    it.data["size"] = (float(m.group(1)), float(m.group(2)))
                else:
                    chk.add(where, f'artboard size "{args[1]}" must look like 64x64; usage: {USAGE["artboard"]}')
            it.data["first"] = not self.drawn and self.artboards == 1 and \
                not any(i.word == "artboard" for i in self.items) and not self.editing
            if not it.data["first"]:
                self.artboards += 1
            self.items.append(it)
            return

        if word in SHAPES:
            self.shape(it)
        elif word == "text":
            self.text(it)
        elif word in ("image", "trace"):
            self.picture(it)
        elif word in BOOLEANS or word == "group":
            keys(("name",))
            it.data["refs"] = self.refs(where, args, USAGE[word], 1 if word == "group" else 2)
            if word == "divide" or word == "group":
                it.data["name"] = self.new_name(where, word if word == "group" else "pieces", opts)
            else:
                it.data["name"] = opts.get("name") or (args[0].lstrip("$") if args else None)
                if "name" in opts:
                    if args:
                        self.names.pop(args[0].lstrip("$"), None)  # renamed: the old name is gone
                    self.new_name(where, "x", opts)
            for r in args[1:] if word in BOOLEANS and word != "divide" else []:
                self.names.pop(r.lstrip("$"), None)  # the others are used up
        elif word == "align":
            keys(("to",))
            hows = [a for a in args if a.lower() in HOWS]
            names = [a for a in args if a not in hows]
            for a in list(names):
                if a.lstrip("$") not in self.names and (hint := did_you_mean(a.lower(), HOWS)):
                    chk.add(where, f'"{a}" is neither a name nor a way to align{hint}')
                    names.remove(a)
            if not hows:
                chk.add(where, f"say how to align: left, hcenter, right, top, vcenter, bottom or center; "
                               f"usage: {USAGE['align']}")
            it.data["hows"] = [{"middle": "vcenter", "centre": "center"}.get(h.lower(), h.lower()) for h in hows]
            it.data["refs"] = self.refs(where, names, USAGE["align"])
            to = str(opts.get("to", "canvas"))
            if to not in ("canvas", "together", "artboard", "page"):
                self.refs(where, [to], USAGE["align"])
            it.data["to"] = to
        elif word == "distribute":
            keys(("gap",))
            axis = [a for a in args if a.lower() in ("horizontal", "vertical", "across", "down")]
            names = [a for a in args if a not in axis]
            if len(axis) != 1:
                chk.add(where, f"say horizontal or vertical (once); usage: {USAGE['distribute']}")
            it.data["axis"] = {"across": "horizontal", "down": "vertical"}.get(axis[0], axis[0]) if axis else None
            it.data["refs"] = self.refs(where, names, USAGE["distribute"], 3 if "gap" not in opts else 2)
            if "gap" in opts:
                it.data["gap"] = num(opts["gap"], where, "gap", chk)
        elif word == "move":
            keys(("by", "to", "center"))
            it.data["refs"] = self.refs(where, args, USAGE["move"])
            given = [k for k in ("by", "to", "center") if k in opts]
            if len(given) != 1:
                chk.add(where, f"give one of by=DX,DY, to=X,Y or center=X,Y; usage: {USAGE['move']}")
            for k in given:
                it.data[k] = pair(opts[k], where, k, chk)
        elif word == "rotate":
            keys(("around",))
            if not args:
                chk.add(where, f"usage: {USAGE['rotate']}")
                return
            it.data["deg"] = num(args[-1], where, "degrees", chk, -360, 360)
            it.data["refs"] = self.refs(where, args[:-1], USAGE["rotate"])
            if "around" in opts:
                it.data["around"] = pair(opts["around"], where, "around", chk)
        elif word == "scale":
            keys(())
            nums = [a for a in args if re.fullmatch(r"-?\d+(\.\d+)?%?", a)]
            it.data["refs"] = self.refs(where, [a for a in args if a not in nums], USAGE["scale"])
            if len(nums) not in (1, 2):
                chk.add(where, f"usage: {USAGE['scale']}")
            else:
                it.data["pct"] = [num(n.rstrip("%"), where, "percent", chk, 1, 10000) for n in nums]
        elif word == "flip":
            keys(())
            axis = [a for a in args if a.lower() in ("horizontal", "vertical")]
            if len(axis) != 1:
                chk.add(where, f"usage: {USAGE['flip']}")
            it.data["axis"] = axis[0].lower() if axis else None
            it.data["refs"] = self.refs(where, [a for a in args if a not in axis], USAGE["flip"])
        elif word == "copy":
            keys(("count", "by", "rotate", "around", "name"))
            it.data["refs"] = self.refs(where, args[:1], USAGE["copy"])
            if len(args) != 1:
                chk.add(where, f"copy takes one NAME; usage: {USAGE['copy']}")
            count = num(opts.get("count", 1), where, "count", chk, 1, 500)
            it.data["count"] = int(count or 1)
            it.data["by"] = pair(opts["by"], where, "by", chk) if "by" in opts else None
            it.data["rotate"] = num(opts["rotate"], where, "rotate", chk, -360, 360) if "rotate" in opts else None
            it.data["around"] = pair(opts["around"], where, "around", chk) if "around" in opts else None
            if it.data["by"] is None and it.data["rotate"] is None:
                chk.add(where, f"say where the copies go: by=DX,DY and/or rotate=DEG; usage: {USAGE['copy']}")
            base = str(opts.get("name") or (args[0].lstrip("$") if args else "copy"))
            it.data["names"] = []
            for k in range(2, it.data["count"] + 2):
                n = f"{base}-{k}"
                if n not in self.names:
                    self.names[n] = where
                it.data["names"].append(n)
        elif word == "style":
            names = [a for a in args]
            chk.keys(opts, [k for k in STYLE if k != "name"], where, STYLE_HELP)
            it.data["refs"] = self.refs(where, names, USAGE["style"])
            it.data["style"] = self.style(where, opts, word)
            if not it.data["style"]:
                chk.add(where, f"say what to change; usage: {USAGE['style']}")
        elif word == "effect":
            self.effect(it)
        elif word == "recolor":
            keys(())
            cols = [a for a in args if a.startswith("#") or a.lower() in COLORS]
            names = [a for a in args if a not in cols]
            it.data["refs"] = self.refs(where, names, USAGE["recolor"], 0)
            pairs = [color(c, where, "colour", chk, False) for c in cols]
            if not pairs or len(pairs) % 2:
                chk.add(where, f"recolor needs colours in pairs (from, to); usage: {USAGE['recolor']}")
            it.data["map"] = {pairs[i]: pairs[i + 1] for i in range(0, len(pairs) - 1, 2)}
        elif word == "sticker":
            keys(("border", "color", "shadow", "name"))
            it.data["refs"] = self.refs(where, args, USAGE["sticker"])
            it.data["border"] = num(opts.get("border", 12), where, "border", chk, 0.5, 1000)
            it.data["color"] = color(opts.get("color", "#ffffff"), where, "color", chk, False)
            it.data["shadow"] = self.style(where, {"shadow": opts.get("shadow", False)}, "sticker").get("shadow")
            it.data["name"] = self.new_name(where, "sticker", opts)
        elif word == "order":
            keys(())
            how = [a for a in args if a.lower() in ("front", "back", "forward", "backward")]
            if len(how) != 1:
                chk.add(where, f"usage: {USAGE['order']}")
            it.data["how"] = how[0].lower() if how else None
            it.data["refs"] = self.refs(where, [a for a in args if a not in how], USAGE["order"])
        elif word == "clip":
            keys(("with",))
            it.data["refs"] = self.refs(where, args, USAGE["clip"])
            if "with" not in opts:
                chk.add(where, f"say which shape is the window: with=SHAPE; usage: {USAGE['clip']}")
            else:
                it.data["with"] = (self.refs(where, [str(opts["with"])], USAGE["clip"]) or [None])[0]
            it.data["name"] = self.new_name(where, "clip", {})
        elif word == "outline":
            keys(())
            it.data["refs"] = self.refs(where, args, USAGE["outline"], 0)
        elif word == "delete":
            keys(())
            it.data["refs"] = self.refs(where, args, USAGE["delete"])
            for a in args:
                self.names.pop(a.lstrip("$"), None)
        elif word == "step":
            self.step(it, line)
        elif word in HINTS:
            chk.add(where, f'"{head}" is not a plan word: {HINTS[word]}')
            if "name" in opts:
                self.names.setdefault(str(opts["name"]), where)
            return
        else:
            if "name" in opts:  # so later lines that use it don't add a second, misleading problem
                self.names.setdefault(str(opts["name"]), where)
            words = list(USAGE) + list(ALIASES)
            chk.add(where, f'"{head}" is not a plan word{did_you_mean(word, words)} Words: {", ".join(USAGE)}')
            return
        if word not in ("output",):
            self.items.append(it)
            if word not in ("artboard",):
                self.drawn = True

    def shape(self, it: Item) -> None:
        where, word, args, opts, chk = it.where, it.word, it.args, it.opts, self.chk
        extra = {"rect": ("radius",), "polygon": ("sides",), "star": ("inner", "points")}.get(word, ())
        chk.keys(opts, STYLE + extra, where, USAGE[word] + "   " + STYLE_HELP)
        d = it.data
        u = USAGE[word]
        if word == "path":
            if not re.match(r"^[Mm]\s*-?\d", it.rest):
                chk.add(where, f"path needs SVG path data starting with M x y; usage: {u}")
            elif re.search(r"[^MmLlHhVvCcSsQqTtAaZz0-9eE.,\s+-]", it.rest):
                bad = sorted(set(re.findall(r"[^MmLlHhVvCcSsQqTtAaZz0-9eE.,\s+-]", it.rest)))
                chk.add(where, f'path data has characters SVG paths don\'t use: {" ".join(bad)}; usage: {u}')
            d["d"] = it.rest
        elif word == "line":
            if self.need(where, args, 2, word):
                d["p1"], d["p2"] = pair(args[0], where, "start", chk, u), pair(args[1], where, "end", chk, u)
        elif word == "rect":
            if len(args) == 1:
                d["size"] = pair(args[0], where, "size", chk, u)
            elif self.need(where, args, 2, word):
                d["at"], d["size"] = pair(args[0], where, "corner", chk, u), pair(args[1], where, "size", chk, u)
            if "radius" in opts:
                d["radius"] = num(opts["radius"], where, "radius", chk, 0, 100000)
        elif word in ("circle", "polygon", "star"):
            if len(args) == 1:
                d["r"] = num(args[0], where, "radius", chk, 0.01, 100000)
            elif self.need(where, args, 2, word):
                d["c"], d["r"] = pair(args[0], where, "centre", chk, u), num(args[1], where, "radius", chk, 0.01)
            if word == "polygon":
                d["sides"] = int(num(opts.get("sides", 6), where, "sides", chk, 3, 1000) or 6)
            if word == "star":
                d["points"] = int(num(opts.get("points", 5), where, "points", chk, 3, 1000) or 5)
                if "inner" in opts:
                    d["inner"] = num(opts["inner"], where, "inner", chk, 0.01)
        elif word == "ellipse":
            if len(args) == 1:
                d["rr"] = pair(args[0], where, "radii", chk, u)
            elif self.need(where, args, 2, word):
                d["c"], d["rr"] = pair(args[0], where, "centre", chk, u), pair(args[1], where, "radii", chk, u)
        d["style"] = self.style(where, opts, word)
        d["name"] = self.new_name(where, word, opts)

    def text(self, it: Item) -> None:
        where, opts, chk = it.where, it.opts, self.chk
        allowed = ("at", "size", "font", "style", "color", "align", "width", "name", "arc", "radius", "center",
                   "on", "box", "opacity", "rotate", "stroke", "weight", "shadow", "tracking", "spacing")
        chk.keys(opts, allowed, where, USAGE["text"])
        d = it.data
        words = it.rest.replace("\\n", "\n")
        if not words.strip():
            chk.add(where, f"what should it say? usage: {USAGE['text']}")
        d["text"] = unquote_text(words)
        d["size"] = num(opts.get("size", 48), where, "size", chk, 0.1, 1296)
        d["color"] = color(opts.get("color", "#000000"), where, "color", chk, False)
        if "font" in opts:
            fam = self.font(where, str(opts["font"]))
            d["font"] = fam
            if fam and "style" in opts:
                styles = self.cat.styles(fam)
                st = {s.lower(): s for s in styles}.get(str(opts["style"]).lower())
                if styles and not st:
                    chk.add(where, f'{fam} has no style "{opts["style"]}"{did_you_mean(str(opts["style"]), styles)} '
                                   f'(its styles: {", ".join(styles)})')
                d["style_"] = st or opts["style"]
        elif "style" in opts:
            styles = self.cat.styles("Source Sans 3")
            st = {s.lower(): s for s in styles}.get(str(opts["style"]).lower())
            if not st:
                chk.add(where, f'the default font Source Sans 3 has no style "{opts["style"]}" (its styles: '
                               f'{", ".join(styles)}); pick a font= too (vectorcraft-lite fonts NAME)')
            d["style_"] = st
        d["align"] = chk.choice(opts, "align", where, ("center", "left", "right"), "center")
        if "at" in opts and str(opts["at"]) != "center":
            d["at"] = pair(opts["at"], where, "at", chk, USAGE["text"])
        if "width" in opts:
            d["width"] = num(opts["width"], where, "width", chk, 1)
        for k in ("opacity", "rotate", "weight", "tracking", "spacing"):
            if k in opts:
                lo, hi = {"opacity": (0, 100), "rotate": (-360, 360), "weight": (0, 100),
                          "tracking": (-1000, 10000), "spacing": (-1000, 10000)}[k]
                d[k] = num(opts[k], where, k, chk, lo, hi)
        if "stroke" in opts:
            d["stroke"] = color(opts["stroke"], where, "stroke", chk)
        if "shadow" in opts:
            d["shadow"] = self.style(where, {"shadow": opts["shadow"]}, "text").get("shadow")
        modes = [k for k in ("arc", "on", "box") if k in opts]
        if len(modes) > 1:
            chk.add(where, f"use one of arc=, on= or box=, not {' and '.join(modes)}")
        if "arc" in opts:
            d["arc"] = chk.choice(opts, "arc", where, ("top", "bottom"))
            if "radius" not in opts:
                chk.add(where, "arc text needs radius=R (the inner edge of the letters, from the centre)")
            else:
                d["radius"] = num(opts["radius"], where, "radius", chk, 1)
            if "center" in opts:
                d["center"] = pair(opts["center"], where, "center", chk)
            if "at" in opts or "width" in opts:
                chk.add(where, "arc text takes center= and radius=, not at= or width=")
        elif "radius" in opts or "center" in opts:
            chk.add(where, "radius= and center= go with arc=top|bottom")
        if "on" in opts:
            d["on"] = (self.refs(where, [str(opts["on"])], USAGE["text"]) or [None])[0]
            self.names.pop(str(opts["on"]), None)  # the path becomes the text's baseline
        if "box" in opts:
            d["box"] = pair(opts["box"], where, "box", chk)
            if "at" not in opts:
                chk.add(where, "box text needs at=X,Y (its top-left corner)")
        d["name"] = self.new_name(where, "text", opts)

    def font(self, where: str, name: str) -> str | None:
        fams = self.cat.fonts()
        low = {f.lower(): f for f in fams}
        if name.lower() in low:
            return low[name.lower()]
        self.chk.add(where, f'no font "{name}"{did_you_mean(name, fams)}; list them: vectorcraft-lite fonts')
        return None

    def picture(self, it: Item) -> None:
        where, opts, chk, word = it.where, it.opts, self.chk, it.word
        allowed = ("at", "width", "name") + (("preset", "colors", "background") if word == "trace" else ())
        chk.keys(opts, allowed, where, USAGE[word])
        d = it.data
        if not it.rest:
            chk.add(where, f"which picture? usage: {USAGE[word]}")
        else:
            d["file"] = self.file(where, unquote_text(it.rest), word)
            if word == "trace" and d["file"] and d["file"].suffix.lower() not in PICTURES:
                chk.add(where, f"trace needs a picture ({' '.join(PICTURES)}); open a vector file with edit instead")
        if "at" in opts:
            d["at"] = pair(opts["at"], where, "at", chk, USAGE[word])
        if "width" in opts:
            d["width"] = num(opts["width"], where, "width", chk, 1)
        if word == "trace":
            p = str(opts.get("preset", "color"))
            names = self.cat.traces()
            low = {n.lower(): n for n in names}
            d["preset"] = TRACES.get(p.lower()) or low.get(p.lower())
            if not d["preset"]:
                chk.add(where, f'no trace preset "{p}"{did_you_mean(p, list(TRACES) + names)}; list them: '
                               "vectorcraft-lite traces")
            if "colors" in opts and (c := num(opts["colors"], where, "colors", chk, 2, 30)) is not None:
                d["colors"] = int(c)
            d["background"] = chk.choice(opts, "background", where, ("drop", "keep"), "drop")
        d["name"] = self.new_name(where, word, opts)

    def effect(self, it: Item) -> None:
        where, args, opts, chk = it.where, it.args, it.opts, self.chk
        cat = self.cat.effects()
        kinds = [a for a in args if a.lower() in EFFECTS or a in cat]
        names = [a for a in args if a not in kinds]
        if len(kinds) != 1:
            unknown = [a for a in names if a.lstrip("$") not in self.names]
            hint = did_you_mean(unknown[-1], list(EFFECTS) + list(cat)) if unknown else ""
            chk.add(where, f"say one effect kind{hint} (list: vectorcraft-lite effects); usage: {USAGE['effect']}")
            it.data["refs"] = self.refs(where, [a for a in names if a not in unknown[-1:]], USAGE["effect"])
            return
        eid = EFFECTS.get(kinds[0].lower(), kinds[0])
        it.data["refs"] = self.refs(where, names, USAGE["effect"])
        it.data["id"] = eid
        e = cat.get(eid)
        if not e:
            chk.add(where, f'VectorCraft has no effect "{eid}"; list them: vectorcraft-lite effects')
            return
        defaults = e.get("defaults") or {}
        allowed = set(defaults) | (sig_params(e.get("params")) or set())
        params = {}
        for k, v in opts.items():
            if k not in allowed:
                chk.add(where, f'{kinds[0]} has no setting "{k}"{did_you_mean(k, allowed)} '
                               f'(its settings: {", ".join(sorted(allowed)) or "none"})')
                continue
            dv = defaults.get(k)
            if isinstance(dv, bool) and not isinstance(v, bool):
                chk.add(where, f"{k} must be true or false")
            elif isinstance(dv, (int, float)) and not isinstance(dv, bool) and not isinstance(v, (int, float)):
                chk.add(where, f"{k} must be a number, not {json.dumps(v)}")
            elif isinstance(dv, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", dv):
                v = color(v, where, k, chk, False)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                rng = re.search(rf"\b{re.escape(k)}\??:[^,(]*\((-?[\d.]+)\s*\.\.\s*(-?[\d.]+)", e.get("params") or "")
                if rng:
                    num(v, where, k, chk, float(rng.group(1)), float(rng.group(2)))
            params[k] = v
        it.data["params"] = params

    def step(self, it: Item, line: str) -> None:
        where, chk = it.where, self.chk
        s = parse_step(where, line.partition(" ")[2], chk)
        if not s:
            return
        ident, params = s["id"], s["params"]
        alias = params.pop("as", None) if isinstance(params, dict) else None
        cmds = self.cat.commands()
        if saves(ident):
            chk.add(where, f'leave out "{ident}": {step_refusal(ident, params, None)[0]}')
            return
        if ident not in cmds:
            chk.add(where, f'no command "{ident}"{did_you_mean(ident, cmds) or "; look it up with: vectorcraft-lite commands WORD"}')
            return
        c = cmds[ident]
        if c.get("ui"):
            chk.add(where, f'"{ident}" works only in the open window: use it with start and do')
            return
        why, reads = step_refusal(ident, params, c.get("params"), self.known + self.inputs, self.base, cmds)
        if why:
            chk.add(where, f'leave out "{ident}": {why}')
            return
        self.inputs += [f for f in reads if f not in self.inputs]  # existing files a reading step names
        allowed = sig_params(c.get("params"))
        if allowed and isinstance(params, dict):
            for k in sorted(set(params) - allowed):
                chk.add(where, f'{ident} has no parameter "{k}"{did_you_mean(k, allowed)} '
                               f'(its parameters: {", ".join(sorted(allowed))})')
        for ref in re.findall(r"\$([A-Za-z][\w-]*)", json.dumps(params)):
            self.refs(where, [ref], USAGE["step"])
        for v in (params.values() if isinstance(params, dict) else []):  # a file a step reads is an input
            if isinstance(v, str) and Path(v).suffix.lower() in READS:
                p = Path(v).expanduser()
                p = p if p.is_absolute() else self.base / p
                if p.exists():
                    self.inputs.append(p.resolve())
        it.data.update(id=ident, params=params)
        it.data["name"] = self.new_name(where, "x", {"name": alias}) if alias else None


def unquote_text(s: str) -> str:
    s = s.strip()
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'" else s


# ---------- drawing ----------

class Build:
    """Runs a checked plan in VectorCraft, keeping each plan name's object id."""

    def __init__(self, eng, plan: Plan | None, names: dict | None = None) -> None:
        self.eng, self.plan = eng, plan
        self.ids: dict[str, int] = dict(names or {})
        self.looks: dict[str, dict] = {}    # name -> style given when drawn (kept through booleans)
        self.made_on: dict[str, int] = {}   # name -> artboard index
        self.k = 1.0
        self.ab = 0
        self.boards: list[dict] = []
        self.where = ""
        self.warnings: list[str] = []
        self.title = None

    # helpers
    def run(self, ident, params=None):
        try:
            return self.eng.run(ident, params or {})
        except Failed as e:
            print(f"FAILED at {self.where}: {e}")
            print("nothing was saved; fix that line and run again. Never write code to repair a plan.")
            sys.exit(1)

    def P(self, x, y):
        b = self.boards[self.ab]
        return b["x"] + x * self.k, b["y"] + y * self.k

    def L(self, v):
        return v * self.k

    def centre(self):
        b = self.boards[self.ab]
        return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2

    def refresh_boards(self):
        self.boards = self.run("document.inspect", {"depth": 0})["artboards"]

    def bounds(self, oid: int) -> dict:
        """An object's box; for type, the letters' own box (measured on an outlined copy)."""
        node = self.run("document.inspect", {"ids": [oid]})["nodes"][0]
        if node.get("kind") != "Type":
            return node["bounds"]
        dup = self.run("edit.duplicate", {"ids": [oid]})["ids"]
        self.run("select.set", {"ids": dup})
        out = self.run("type.createOutlines")["ids"]
        b = self.run("document.inspect", {"ids": out})["nodes"][0]["bounds"] or node["bounds"]
        self.run("edit.clear", {"ids": out})
        self.run("select.none")
        return b

    def expand(self, refs: list[str]) -> list[int]:
        out = []
        for r in refs:
            if r == "all":
                out += [n["id"] for n in self.top_nodes()]
            elif r.endswith("*"):
                out += [i for n, i in self.ids.items() if n.startswith(r[:-1])]
            elif r in self.ids:
                out.append(self.ids[r])
        return list(dict.fromkeys(out))

    def top_nodes(self) -> list[dict]:
        res = self.run("document.inspect", {"depth": 1})
        return [c for layer in res.get("layers", []) for c in layer.get("children", [])]

    def register(self, name: str | None, oid: int, look: dict | None = None):
        if name:
            self.ids[name] = oid
            self.made_on[name] = self.ab
            if look is not None:
                self.looks[name] = look
            self.run("object.setProps", {"ids": [oid], "name": name})

    def paint(self, oid: int, st: dict, kind: str):
        ids = [oid]
        if "gradient" in st:
            stops = [{"offset": i / (len(st["gradient"]) - 1), "color": c} for i, c in enumerate(st["gradient"])]
            g = {"kind": "radial" if st.get("radial") else "linear", "stops": stops}
            if not st.get("radial"):
                g["angle"] = st.get("angle", -90)  # default: top to bottom
            self.run("paint.setFill", {"ids": ids, "gradient": g})
        elif st.get("fill") == "none" or (kind == "line" and "fill" not in st):
            self.run("paint.setFill", {"ids": ids, "none": True})
        elif "fill" in st or kind != "restyle":
            self.run("paint.setFill", {"ids": ids, "color": st.get("fill", "#000000")})
        if st.get("stroke") == "none":
            self.run("paint.setStroke", {"ids": ids, "none": True})
        elif "stroke" in st or kind == "line":
            self.run("paint.setStroke", {"ids": ids, "color": st.get("stroke", "#000000")})
        elif kind != "restyle":
            self.run("paint.setStroke", {"ids": ids, "none": True})
        sp = {k: st[k] for k in ("cap", "join", "dash") if st.get(k) is not None}
        if "weight" in st or kind == "line" and "weight" not in st:
            sp["weight"] = st.get("weight", 2)
        if sp:
            self.run("stroke.set", {"ids": ids, **sp})
        if "opacity" in st:
            self.run("object.setProps", {"ids": ids, "opacity": st["opacity"]})
        if st.get("shadow"):
            p = {"color": st["shadow"]} if isinstance(st["shadow"], str) else {}
            self.run("effect.apply", {"ids": ids, "effect": "stylize.dropShadow", "params": p})
        if st.get("rotate"):
            self.run("object.rotate", {"ids": ids, "angle": -st["rotate"]})

    def move_to(self, oid: int, b: dict, x: float, y: float):
        dx, dy = x - b["x"], y - b["y"]
        if abs(dx) > 1e-6 or abs(dy) > 1e-6:
            self.run("object.move", {"ids": [oid], "dx": dx, "dy": dy})

    # the plan
    def start_document(self, canvas, bg):
        w, h, unit = canvas or (512, 512, "px")
        self.k, uname = UNITS[unit]
        p = {"width": w * self.k, "height": h * self.k, "units": uname}
        if self.title:
            p["name"] = self.title
        self.run("file.new", p)
        if bg and bg != "none":
            self.run("artboard.setProps", {"index": 0, "color": bg})
        self.refresh_boards()

    def items(self):
        for it in self.plan.items:
            self.where = it.where
            getattr(self, "do_" + it.word if it.word not in SHAPES else "do_shape")(it)

    def do_artboard(self, it):
        d = it.data
        w, h = d.get("size") or (None, None)
        if d["first"]:
            p = {"index": 0, "name": d["name"]}
            if w:
                p.update(width=self.L(w), height=self.L(h))
            if d["bg"] and d["bg"] != "none":
                p["color"] = d["bg"]
            self.run("artboard.setProps", p)
            self.ab = 0
        else:
            last = self.boards[-1]
            p = {"name": d["name"], "width": self.L(w) if w else last["width"],
                 "height": self.L(h) if h else last["height"]}
            if d["bg"] and d["bg"] != "none":
                p["color"] = d["bg"]
            self.ab = self.run("artboard.new", p)["index"]
        self.refresh_boards()

    def do_shape(self, it):
        d, w = it.data, it.word
        cx, cy = self.centre()
        if w == "rect":
            sw, sh = (self.L(v) for v in d["size"])
            x, y = self.P(*d["at"]) if d.get("at") else (cx - sw / 2, cy - sh / 2)
            p = {"x": x, "y": y, "width": sw, "height": sh}
            if d.get("radius"):
                p["radius"] = self.L(d["radius"])
            oid = self.run("shape.rectangle", p)["id"]
        elif w in ("circle", "polygon", "star"):
            x, y = self.P(*d["c"]) if d.get("c") else (cx, cy)
            r = self.L(d["r"])
            if w == "circle":
                oid = self.run("shape.ellipse", {"x": x - r, "y": y - r, "width": 2 * r, "height": 2 * r})["id"]
            elif w == "polygon":
                oid = self.run("shape.polygon", {"cx": x, "cy": y, "radius": r, "sides": d["sides"]})["id"]
            else:
                inner = self.L(d["inner"]) if d.get("inner") else r / 2
                oid = self.run("shape.star", {"cx": x, "cy": y, "radius1": r, "radius2": inner,
                                              "points": d["points"]})["id"]
        elif w == "ellipse":
            x, y = self.P(*d["c"]) if d.get("c") else (cx, cy)
            rx, ry = (self.L(v) for v in d["rr"])
            oid = self.run("shape.ellipse", {"x": x - rx, "y": y - ry, "width": 2 * rx, "height": 2 * ry})["id"]
        elif w == "line":
            (x1, y1), (x2, y2) = self.P(*d["p1"]), self.P(*d["p2"])
            oid = self.run("shape.line", {"x1": x1, "y1": y1, "x2": x2, "y2": y2})["id"]
        else:
            oid = self.run("path.create", {"d": self.path_data(d["d"])})["id"]
        self.paint(oid, d["style"], w)
        self.register(d["name"], oid, d["style"])

    def path_data(self, data: str) -> str:
        """SVG path data in canvas units, moved onto the current artboard (absolute commands only move)."""
        b = self.boards[self.ab]
        if self.k == 1 and b["x"] == 0 and b["y"] == 0:
            return data
        out, cmd, idx, first = [], "M", 0, True
        for tok in re.findall(r"[A-Za-z]|-?\d*\.?\d+(?:[eE][-+]?\d+)?", data):
            if tok.isalpha():
                cmd, idx = tok, 0
                first = first and not out
                out.append(tok)
                continue
            v = float(tok) * self.k
            if cmd in "MLCSQT" or (cmd == "m" and first and idx < 2):  # a path's first m x y is absolute
                v += b["x"] if idx % 2 == 0 else b["y"]
            elif cmd == "H":
                v += b["x"]
            elif cmd == "V":
                v += b["y"]
            elif cmd == "A" and idx % 7 in (5, 6):
                v += b["x"] if idx % 7 == 5 else b["y"]
            elif cmd in "Aa" and idx % 7 in (2, 3, 4):
                v = float(tok)  # rotation and flags are not lengths
            out.append(fmt(v))
            idx += 1
        return " ".join(out)

    def do_text(self, it):
        d = it.data
        size = d["size"]
        base = {"size": size, "color": d["color"]}
        if d.get("font"):
            base["font"] = d["font"]
        if d.get("style_"):
            base["style"] = d["style_"]
        if d.get("arc"):
            cx, cy = self.P(*d["center"]) if d.get("center") else self.centre()
            r = self.L(d["radius"])
            if d["arc"] == "top":
                path = f"M {cx - r} {cy} A {r} {r} 0 0 1 {cx + r} {cy}"
            else:
                r += 0.7 * size  # the letters' tops sit on the radius, as the top text's feet do
                path = f"M {cx - r} {cy} A {r} {r} 0 0 0 {cx + r} {cy}"
            pid = self.run("path.create", {"d": path})["id"]
            res = self.run("text.createInPath", {"path": pid, "mode": "onPath", "text": d["text"],
                                                 "justify": "center", **base})
        elif d.get("on"):
            res = self.run("text.createInPath", {"path": self.ids[d["on"]], "mode": "onPath", "text": d["text"],
                                                 "justify": d["align"], **base})
            self.ids.pop(d["on"], None)
        elif d.get("box"):
            x, y = self.P(*d["at"])
            bw, bh = (self.L(v) for v in d["box"])
            res = self.run("text.create", {"x": x, "y": y, "text": d["text"], "justify": d["align"],
                                           "area": {"width": bw, "height": bh}, **base})
        else:
            x, y = self.P(*d["at"]) if d.get("at") else self.centre()
            res = self.run("text.create", {"x": x, "y": y, "text": d["text"], "justify": d["align"], **base})
        oid = res["id"]
        if res.get("warning"):
            self.warnings.append(f"{it.where}: {res['warning']}")
        if res.get("overflow"):
            self.warnings.append(f"{it.where}: the text doesn't fit (lines past the box or path are not drawn): "
                                 "make it smaller or the box/radius bigger")
        st = {}
        if d.get("tracking") is not None or d.get("spacing") is not None:
            st["tracking"] = d.get("tracking", d.get("spacing"))
        if d.get("stroke"):
            st["stroke"] = d["stroke"]
            st["strokeWidth"] = d.get("weight") or 1
        if st:
            self.run("text.setStyle", {"ids": [oid], **st})
        if d.get("width"):
            b = self.bounds(oid)
            new = min(1296, size * self.L(d["width"]) / max(b["width"], 0.01))
            self.run("text.setStyle", {"ids": [oid], "size": new})
        if not (d.get("arc") or d.get("on") or d.get("box")):
            x, y = self.P(*d["at"]) if d.get("at") else self.centre()
            b = self.bounds(oid)
            left = {"center": x - b["width"] / 2, "left": x, "right": x - b["width"]}[d["align"]]
            self.move_to(oid, b, left, y - b["height"] / 2)
        if d.get("opacity") is not None:
            self.run("object.setProps", {"ids": [oid], "opacity": d["opacity"]})
        if d.get("shadow"):
            p = {"color": d["shadow"]} if isinstance(d["shadow"], str) else {}
            self.run("effect.apply", {"ids": [oid], "effect": "stylize.dropShadow", "params": p})
        if d.get("rotate"):
            self.run("object.rotate", {"ids": [oid], "angle": -d["rotate"]})
        self.register(d["name"], oid, {})

    def do_image(self, it):
        self.picture(it)

    def do_trace(self, it):
        self.picture(it)

    def picture(self, it):
        d = it.data
        res = self.run("file.place", {"path": str(d["file"]), "link": False})
        oid = res["ids"][0]
        for w in res.get("warnings") or []:
            self.warnings.append(f"{it.where}: {w}")
        b = self.bounds(oid)
        board = self.boards[self.ab]
        if d.get("width"):
            f = self.L(d["width"]) / b["width"]
        elif d.get("at"):
            f = 1.0
        else:
            f = min(board["width"] / b["width"], board["height"] / b["height"])
        if abs(f - 1) > 1e-6:
            self.run("object.scale", {"ids": [oid], "sx": f * 100, "sy": f * 100, "origin": [b["x"], b["y"]]})
            b = self.bounds(oid)
        if d.get("at"):
            x, y = self.P(*d["at"])
        else:
            x, y = board["x"] + (board["width"] - b["width"]) / 2, board["y"] + (board["height"] - b["height"]) / 2
        self.move_to(oid, b, x, y)
        if it.word == "trace":
            p = {"id": oid, "preset": d["preset"]}
            if d.get("colors"):
                p["params"] = {"mode": "color", "palette": "limited", "colors": d["colors"]}
                p.pop("preset")
            bg = self.corner_color(oid, d["file"]) if d.get("background") == "drop" else None
            if bg:  # leave out the picture's background (its corner colour)
                p.setdefault("params", {}).update(ignoreWhite=True, ignoreBackground=True, ignoreColor=bg)
            r = self.run("imageTrace.makeAndExpand", p)
            oid = r["id"]
            if bg:
                self.drop_background(oid, bg, self.bounds(oid))
            print(f"traced {d['file'].name}: {r.get('paths', '?')} shapes, {r.get('colors', '?')} colours")
        self.register(d["name"], oid, {})

    def corner_color(self, oid: int, f: Path) -> str:
        """The placed picture's top-left pixel (the usual background): read from a PNG itself, else (JPEG,
        WebP, TIFF...) from a few of its pixels the app renders; white when it is see-through there."""
        if (c := corner_color(f)) is not None:
            return c
        try:
            info = self.eng.run("image.info", {"id": oid})
            b = self.bounds(oid)
            k = info["pixelWidth"] / b["width"]  # picture pixels per point, as placed
            self.run("select.set", {"ids": [oid]})
            tmp = STATE / "out"
            tmp.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=tmp) as t:
                out = Path(t) / "corner.png"
                self.eng.run("document.export", {"path": str(out), "rect": [b["x"], b["y"], 4 / k, 4 / k],
                                                 "scale": k, "selectedOnly": True, "includeArtboardFill": False,
                                                 "background": "transparent"})
                data = out.read_bytes()
            self.run("select.none")
            w, _, px = decode_png(data)
            alphas = png_alphas(data)
            i = w + 1 if w > 1 and len(px) > w + 1 else 0  # one pixel in from the corner: no edge blending
            if not alphas or alphas[i] == 255:
                return "#%02x%02x%02x" % px[i]
        except (Failed, OSError, KeyError, IndexError, TypeError, ZeroDivisionError):
            pass
        return "#ffffff"

    def drop_background(self, gid: int, bg: str, box: dict):
        """Delete the traced shapes in (about) the background colour that touch the picture's edge (some
        presets, such as Flat Logo, trace the background anyway; a JPEG's is never one exact colour)."""
        gone, todo = [], [self.run("document.inspect", {"ids": [gid]})["nodes"][0]]
        while todo:
            n = todo.pop()
            if n.get("children") and "Group" in n.get("kind", ""):
                todo += n["children"]
                continue
            b = n.get("bounds") or {}
            edge = b and (b["x"] <= box["x"] + 1 or b["y"] <= box["y"] + 1 or
                          b["x"] + b["width"] >= box["x"] + box["width"] - 1 or
                          b["y"] + b["height"] >= box["y"] + box["height"] - 1)
            if edge and near_color(str(n.get("fill", "")), bg):
                gone.append(n["id"])
        if gone:
            self.run("edit.clear", {"ids": gone})

    def boolean(self, it, op):
        d = it.data
        ids = self.expand(d["refs"])
        first = d["refs"][0] if d["refs"] else None
        if op == "subtract":
            self.run("object.arrange.bringToFront", {"ids": ids[1:]})
        res = self.run(BOOLEANS[op], {"ids": ids})
        for w in [res.get("warning")] if res.get("warning") else []:
            self.warnings.append(f"{it.where}: {w}")
        new = res["ids"]
        for r in d["refs"]:
            self.ids.pop(r, None)
        if op == "divide" or len(new) > 1:
            gid = self.run("object.group", {"ids": new})["id"]
            self.register(d["name"], gid, {})
            return
        look = self.looks.get(first, {})
        if look and op != "divide":
            self.paint(new[0], {k: v for k, v in look.items() if k not in ("rotate", "shadow")}, "restyle")
        self.register(d["name"], new[0], look)

    def do_unite(self, it):
        self.boolean(it, "unite")

    def do_subtract(self, it):
        self.boolean(it, "subtract")

    def do_intersect(self, it):
        self.boolean(it, "intersect")

    def do_exclude(self, it):
        self.boolean(it, "exclude")

    def do_divide(self, it):
        self.boolean(it, "divide")

    def do_group(self, it):
        gid = self.run("object.group", {"ids": self.expand(it.data["refs"])})["id"]
        self.register(it.data["name"], gid, {})

    def do_align(self, it):
        d = it.data
        ids = self.expand(d["refs"])
        boxes = {i: self.bounds(i) for i in ids}
        to = d["to"]
        if to in ("canvas", "artboard", "page"):
            t = self.boards[self.ab]
        elif to == "together":
            t = union(list(boxes.values()))
        else:
            key = self.ids[to.lstrip("$")]
            t = self.bounds(key)
            ids = [i for i in ids if i != key]
        for i in ids:
            b = boxes[i]
            x, y = b["x"], b["y"]
            for h in d["hows"]:
                if h in ("left",):
                    x = t["x"]
                elif h == "right":
                    x = t["x"] + t["width"] - b["width"]
                elif h in ("hcenter", "center"):
                    x = t["x"] + (t["width"] - b["width"]) / 2
                if h == "top":
                    y = t["y"]
                elif h == "bottom":
                    y = t["y"] + t["height"] - b["height"]
                elif h in ("vcenter", "center"):
                    y = t["y"] + (t["height"] - b["height"]) / 2
            self.move_to(i, b, x, y)

    def do_distribute(self, it):
        d = it.data
        ids = self.expand(d["refs"])
        horiz = d["axis"] == "horizontal"
        pos, size = ("x", "width") if horiz else ("y", "height")
        boxes = sorted(((self.bounds(i), i) for i in ids), key=lambda bi: bi[0][pos] + bi[0][size] / 2)
        if d.get("gap") is not None:
            gap = self.L(d["gap"])
        else:
            span = boxes[-1][0][pos] + boxes[-1][0][size] - boxes[0][0][pos]
            gap = (span - sum(b[size] for b, _ in boxes)) / max(1, len(boxes) - 1)
        at = boxes[0][0][pos]
        for b, i in boxes:
            self.move_to(i, b, at if horiz else b["x"], b["y"] if horiz else at)
            at += b[size] + gap

    def do_move(self, it):
        d = it.data
        for i in self.expand(d["refs"]):
            if d.get("by"):
                self.run("object.move", {"ids": [i], "dx": self.L(d["by"][0]), "dy": self.L(d["by"][1])})
                continue
            b = self.bounds(i)
            if d.get("to"):
                self.move_to(i, b, *self.P(*d["to"]))
            else:
                x, y = self.P(*d["center"])
                self.move_to(i, b, x - b["width"] / 2, y - b["height"] / 2)

    def do_rotate(self, it):
        d = it.data
        p = {"ids": self.expand(d["refs"]), "angle": -d["deg"]}
        if d.get("around"):
            p["origin"] = list(self.P(*d["around"]))
        if len(p["ids"]) > 1 and "origin" not in p:
            for i in p["ids"]:
                self.run("object.rotate", {"ids": [i], "angle": -d["deg"]})
        else:
            self.run("object.rotate", p)

    def do_scale(self, it):
        pct = it.data["pct"]
        for i in self.expand(it.data["refs"]):
            self.run("object.scale", {"ids": [i], "sx": pct[0], "sy": pct[-1], "strokes": True})

    def do_flip(self, it):
        axis = "vertical" if it.data["axis"] == "horizontal" else "horizontal"  # a left-right flip mirrors about a vertical line
        for i in self.expand(it.data["refs"]):
            self.run("object.reflect", {"ids": [i], "axis": axis})

    def do_copy(self, it):
        d = it.data
        src = self.expand(d["refs"])
        if not src:
            return
        cur = src[0]
        look = self.looks.get(d["refs"][0], {})
        for n in d["names"]:
            if d.get("by"):
                cur = self.run("object.move", {"ids": [cur], "dx": self.L(d["by"][0]), "dy": self.L(d["by"][1]),
                                               "copy": True})["ids"][0]
                if d.get("rotate") is not None:
                    p = {"ids": [cur], "angle": -d["rotate"]}
                    if d.get("around"):
                        p["origin"] = list(self.P(*d["around"]))
                    self.run("object.rotate", p)
            else:
                p = {"ids": [cur], "angle": -d["rotate"], "copy": True}
                if d.get("around"):
                    p["origin"] = list(self.P(*d["around"]))
                cur = self.run("object.rotate", p)["ids"][0]
            self.register(n, cur, look)

    def do_style(self, it):
        st = it.data["style"]
        for i in self.expand(it.data["refs"]):
            self.paint(i, st, "restyle")
        for r in it.data["refs"]:
            self.looks.setdefault(r, {}).update(st)

    def do_effect(self, it):
        ids = self.expand(it.data["refs"])
        self.run("effect.apply", {"ids": ids, "effect": it.data["id"], "params": it.data.get("params", {})})

    def do_recolor(self, it):
        ids = self.expand(it.data["refs"])
        if ids:
            self.run("select.set", {"ids": ids})
        else:
            self.run("select.all")
        res = self.run("recolor.apply", {"map": it.data["map"]})
        self.run("select.none")
        if not res.get("changed"):
            self.warnings.append(f"{it.where}: recolor changed nothing: those colours aren't used (see the colours "
                                 "that look prints)")

    def do_sticker(self, it):
        """A copy of the art, text outlined, united into one shape, grown by the border, behind the art."""
        d = it.data
        ids = self.expand(d["refs"])
        copies = self.run("edit.duplicate", {"ids": ids})["ids"]
        parts, todo = [], list(copies)
        while todo:
            node = self.run("document.inspect", {"ids": [todo.pop()]})["nodes"][0]
            if node["kind"] == "Type":
                self.run("select.set", {"ids": [node["id"]]})
                parts += self.run("type.createOutlines")["ids"]
            elif "Group" in node["kind"] and node["kind"] != "Clip Group":
                self.run("object.ungroup", {"ids": [node["id"]]})
                todo += [c["id"] for c in node.get("children", [])]
            else:
                parts.append(node["id"])
        shape = self.run("object.pathfinder.unite", {"ids": parts})["ids"] if len(parts) > 1 else parts
        self.run("select.set", {"ids": shape})
        border = self.run("object.path.offsetPath", {"offset": self.L(d["border"]), "joins": "round"})["ids"]
        self.run("edit.clear", {"ids": shape})
        self.run("select.none")
        self.paint(border[0], {"fill": d["color"], "stroke": "none", "shadow": d.get("shadow")}, "restyle")
        self.run("object.arrange.sendToBack", {"ids": border})
        gid = self.run("object.group", {"ids": border + ids})["id"]
        self.register(d["name"], gid, {})

    def do_order(self, it):
        op = {"front": "bringToFront", "back": "sendToBack", "forward": "bringForward",
              "backward": "sendBackward"}[it.data["how"]]
        self.run("object.arrange." + op, {"ids": self.expand(it.data["refs"])})

    def do_clip(self, it):
        d = it.data
        mask = self.ids[d["with"]]
        ids = [i for i in self.expand(d["refs"]) if i != mask]
        self.run("object.arrange.bringToFront", {"ids": [mask]})
        gid = self.run("object.clippingMask.make", {"ids": ids + [mask]})["id"]
        self.ids.pop(d["with"], None)
        self.register(d["name"], gid, {})

    def do_outline(self, it):
        refs = it.data["refs"]
        if refs:
            pairs = [(n, self.ids[n]) for n in refs if n in self.ids]
        else:
            nodes = self.run("document.inspect", {"kind": "Type"}).get("nodes", [])
            by_id = {v: k for k, v in self.ids.items()}
            pairs = [(by_id.get(n["id"]), n["id"]) for n in nodes]
        for name, oid in pairs:
            self.run("select.set", {"ids": [oid]})
            new = self.run("type.createOutlines")["ids"]
            self.run("select.none")
            if name and new:
                self.register(name, new[0], None)

    def do_delete(self, it):
        ids = self.expand(it.data["refs"])
        if ids:
            self.run("edit.clear", {"ids": ids})
        for r in it.data["refs"]:
            self.ids.pop(r, None)

    def do_step(self, it):
        d = it.data
        params = swap_names(d["params"], self.ids)
        res = self.run(d["id"], params)
        if d.get("name") and isinstance(res, dict):
            oid = res.get("id") or (res.get("ids") or [None])[0]
            if oid:
                self.register(d["name"], oid, {})

    def check_edges(self):
        """Warn of named objects that run off their artboard: a 3x3 colour grid can't show a cut-off edge."""
        for name, oid in self.ids.items():
            ab = self.made_on.get(name)
            if ab is None or ab >= len(self.boards):
                continue
            try:
                node = self.eng.run("document.inspect", {"ids": [oid]})["nodes"][0]
            except (Failed, KeyError, IndexError):
                continue
            b, t = node.get("bounds"), self.boards[ab]
            if not b:
                continue
            sides = []
            if b["x"] < t["x"] - 0.5:
                sides.append("left")
            if b["x"] + b["width"] > t["x"] + t["width"] + 0.5:
                sides.append("right")
            if b["y"] < t["y"] - 0.5:
                sides.append("top")
            if b["y"] + b["height"] > t["y"] + t["height"] + 0.5:
                sides.append("bottom")
            if sides:
                where = self.plan.names.get(name, "") if self.plan else ""
                self.warnings.append(f"{where + ': ' if where.startswith('line') else ''}{name} runs off the "
                                     f"{t['name'] if len(self.boards) > 1 else 'canvas'} at the "
                                     f"{' and '.join(sides)} (box {fmt(round((b['x'] - t['x']) / self.k))},"
                                     f"{fmt(round((b['y'] - t['y']) / self.k))} "
                                     f"{fmt(round(b['width'] / self.k))}x{fmt(round(b['height'] / self.k))})"
                                     + ("; width=N on its line fits the text to N" if node.get("kind") == "Type"
                                        else ""))


def print_warnings(ws: list[str]) -> None:
    line = lambda w: int(m.group(1)) if (m := re.match(r"line (\d+):", w)) else 0  # noqa: E731
    for w in sorted(ws, key=line):
        print("warning: " + w)


def corner_color(p: Path) -> str | None:
    """The top-left pixel's colour of a PNG (the usual background); white where it is see-through; None when
    the file isn't a PNG lite can read (Build.corner_color then asks the app)."""
    try:
        data = p.read_bytes()
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return None
        w, h, px = decode_png(data)
        alphas = png_alphas(data)
        return "#%02x%02x%02x" % px[0] if not alphas or alphas[0] == 255 else "#ffffff"
    except (Failed, OSError, ValueError, IndexError):
        return None


def near_color(a: str, b: str, tol: int = 24) -> bool:
    """Two #rrggbb colours within tol on every channel (a traced JPEG background is #3565cc for #3366cb)."""
    if not (re.fullmatch(r"#[0-9a-fA-F]{6}", a) and re.fullmatch(r"#[0-9a-fA-F]{6}", b)):
        return a.lower() == b.lower()
    return all(abs(int(a[i:i + 2], 16) - int(b[i:i + 2], 16)) <= tol for i in (1, 3, 5))


def union(boxes: list[dict]) -> dict:
    x0 = min(b["x"] for b in boxes)
    y0 = min(b["y"] for b in boxes)
    x1 = max(b["x"] + b["width"] for b in boxes)
    y1 = max(b["y"] + b["height"] for b in boxes)
    return {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0}


def swap_names(v, ids: dict):
    """$NAME in a step's params -> that object's id (also inside lists and "[$a,$b]" text)."""
    if isinstance(v, dict):
        return {k: swap_names(x, ids) for k, x in v.items()}
    if isinstance(v, list):
        return [swap_names(x, ids) for x in v]
    if isinstance(v, str) and "$" in v:
        if m := re.fullmatch(r"\$([A-Za-z][\w-]*)", v):
            return ids.get(m.group(1), v)
        text = re.sub(r"\$([A-Za-z][\w-]*)", lambda m: str(ids.get(m.group(1), m.group(0))), v)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    return v


# ---------- saving ----------

def svg_links(p: Path) -> list[Path]:
    """The local files an SVG links to (<image href="pic.png">): inputs too, never to be overwritten."""
    if p.suffix.lower() not in (".svg", ".svgz"):
        return []
    try:
        data = gzip.decompress(p.read_bytes()) if p.suffix.lower() == ".svgz" else p.read_bytes()
    except (OSError, EOFError, gzip.BadGzipFile):
        return []
    out = []
    for ref in re.findall(rb"""href\s*=\s*["']([^"'#][^"']*)["']""", data):
        ref = ref.decode("utf-8", "replace").strip()
        if ref.startswith("file:"):
            ref = urlparse(ref).path
        elif re.match(r"[a-zA-Z][\w+.-]*:", ref):  # data:, http:, ...
            continue
        f = (p.parent / unquote(ref).split("?")[0]).resolve()
        if f.is_file():
            out.append(f)
    return out


def all_inputs(paths) -> list[Path]:
    """Every file a job reads: the given ones and what SVGs among them link to."""
    out = []
    for p in paths:
        p = Path(p).expanduser().resolve()
        out += [p, *svg_links(p)]
    return list(dict.fromkeys(out))


def is_input(dst: Path, inputs) -> bool:
    return dst in inputs or (dst.exists() and any(i.exists() and os.path.samefile(dst, i) for i in inputs))


def out_targets(outs: list[str], inputs: list[Path]) -> list[Path]:
    """Each OUT: a known ending, in an existing folder the app can write (the Flatpak: home and /tmp only), never
    an input (not even a link to one)."""
    dsts = []
    for out in outs:
        dst = Path(out).expanduser().resolve()
        if is_input(dst, inputs):
            fail(f"{dst} is one of the input files: pick a new name, inputs are never overwritten")
        if not dst.parent.is_dir():
            fail(f"no such folder: {dst.parent}")
        if not in_sandbox(dst.parent):
            fail(f"{dst.parent} is outside your home folder and /tmp, where the VectorCraft Flatpak can't write")
        if dst.suffix.lower() not in OUTS:
            fail(f"can't save {dst.suffix or 'a file without an ending'}: use {' '.join(OUTS)}")
        dsts.append(dst)
    return dsts


def board_name(stem: str, board: dict, suffix: str) -> str:
    """The file name the app gives one artboard of a multi-artboard export: {stem}-{artboard}.{ext}."""
    return f"{stem}-{board['name'].replace(' ', '-')}{suffix}"


def planned_files(dst: Path, boards: list[dict], sizes) -> list[Path]:
    ext = dst.suffix.lower()
    stems = [dst.stem] if not (sizes and ext in RASTER) else [f"{dst.stem}-{s}" for s in sizes]
    if len(boards) > 1 and ext in PER_ARTBOARD:
        return [dst.with_name(board_name(s, b, dst.suffix)) for s in stems for b in boards]
    return [dst.with_name(s + dst.suffix) for s in stems]


def guard(files: list[Path], inputs) -> None:
    """Every file the job writes, checked before any is written: no two alike, none an input, an existing
    one only with --replace."""
    seen = set()
    for f in files:
        if f in seen:
            fail(f"{f} would be written twice (two outputs share that name): give each OUT its own name")
        seen.add(f)
    guard_outputs(files, inputs)


def plan_boards(plan: Plan, start: list[dict] | None = None) -> list[dict]:
    """The artboards a plan ends with (names decide the per-artboard file names): the document's own
    (a new one: "Artboard 1"), the first artboard line renaming a new canvas, the rest added."""
    boards = [{"name": b.get("name") or f"Artboard {i + 1}"} for i, b in enumerate(start or [{}])]
    for it in plan.items:
        if it.word == "artboard" and it.data.get("name"):
            if it.data.get("first"):
                boards[0] = {"name": it.data["name"]}
            else:
                boards.append({"name": it.data["name"]})
    return boards


def written(dsts: list[Path], boards: list[dict], output: dict) -> list[Path]:
    return [f for dst in dsts for f in planned_files(dst, boards, output.get("sizes"))]


def save(eng, dsts: list[Path], output: dict, k: float = 1.0, inputs=()) -> None:
    """Export the document to each OUT (by its ending) in a scratch folder; check every file made against
    the inputs and what exists; only then move them all into place."""
    boards = eng.run("document.inspect", {"depth": 0})["artboards"]
    guard(written(dsts, boards, output), inputs)  # the real artboards (step lines may have added some)
    tmp_root = STATE / "out"
    tmp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp_root) as top:
        moves = export_all(eng, dsts, output, k, boards, Path(top))
        guard([final for _, final in moves], inputs)  # the names the app really used
        for f, final in moves:
            shutil.move(str(f), str(final))
            print(f"saved {final} ({facts(final)})")


def export_all(eng, dsts, output, k, boards, top: Path) -> list[tuple[Path, Path]]:
    moves = []
    longest = [max(b["width"], b["height"]) or 1 for b in boards]  # each artboard's own long side
    for n, dst in enumerate(dsts):
        ext = dst.suffix.lower()
        mult = 1.0
        if m := re.search(r"@(\d+(?:\.\d+)?)x$", dst.stem):
            mult = float(m.group(1))
        t = top / str(n)
        t.mkdir()
        jobs = []
        if ext in RASTER and (output.get("sizes") or "size" in output):
            # a pixel size is the long side of EACH artboard: one export per artboard, at its own scale
            sizes = [(f"{dst.stem}-{s}", s) for s in output["sizes"]] if output.get("sizes") else \
                [(dst.stem, output["size"] * mult)]
            for stem, s in sizes:
                for i, b in enumerate(boards):
                    name = board_name(stem, b, dst.suffix) if len(boards) > 1 else stem + dst.suffix
                    jobs.append((Path(t) / name, {"artboard": i, "scale": s / longest[i]}))
        else:
            p = {}
            if ext in RASTER:
                if "ppi" in output:
                    p["ppi"] = output["ppi"] * mult
                elif "scale" in output:
                    p["scale"] = output["scale"] * mult
                elif k != 1.0:
                    p["ppi"] = 300 * mult  # print canvases (mm, in): print resolution
                else:
                    p["scale"] = mult
            jobs.append((Path(t) / dst.name, p))
        made = []
        for path, p in jobs:
            p = {"path": str(path), **p}
            if ext.lstrip(".") == "jpeg":
                p["format"] = "jpg"
            if ext in RASTER:
                if output.get("background") and output["background"] != "none":
                    p["background"] = output["background"]
                if "quality" in output and ext in (".jpg", ".jpeg"):
                    p["quality"] = output["quality"]
                if "quality" in output and ext == ".webp":
                    p.update(lossless=False, quality=output["quality"])
                if len(boards) > 1 and "artboard" not in p:
                    p["useArtboards"] = True
            elif ext in (".svg", ".svgz", ".eps") and len(boards) > 1:
                p["range"] = "all"
            try:
                res = eng.run("document.export", p)
            except Failed as e:
                fail(f"saving {dst.name} failed: {e}; nothing was saved")
            for w in res.get("warnings") or []:
                print(f"note ({dst.name}): {w}")
            made += [Path(f) for f in res.get("files") or [res["path"]]]
        moves += [(f, dst.parent / f.name) for f in made]
    return moves


def facts(p: Path) -> str:
    kb = f"{max(1, p.stat().st_size // 1024)} KB"
    data = p.read_bytes()[:64]
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return f"{int.from_bytes(data[16:20], 'big')}x{int.from_bytes(data[20:24], 'big')} px, {kb}"
    if p.suffix.lower() in (".pdf", ".ai"):
        pages = len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", p.read_bytes()))
        return f"{pages} page(s), {kb}" if pages else kb
    if p.suffix.lower() == ".svg":
        m = re.search(rb'width="([\d.]+)[a-z]*" height="([\d.]+)', p.read_bytes()[:2000])
        return f"{m.group(1).decode()}x{m.group(2).decode()}, {kb}" if m else kb
    return kb


# ---------- commands ----------

def load_plan(arg: str, cat: Catalog, existing=(), editing=False, known=()) -> Plan:
    text, base = read_plan_text(arg, words=set(USAGE) | set(ALIASES) | {"step"})
    chk = Problems()
    plan = Plan(text, base, cat, chk, existing, editing, known)
    if not plan.items and not editing:
        chk.add("plan", f"nothing to draw; write lines such as: circle 200 fill=#ff6600 (words: {', '.join(USAGE)})")
    report(chk, then="drawn")
    return plan


def file_names(eng) -> list[str]:
    """Names of a file's own objects that a plan can use (SVG ids, layer object names)."""
    res = eng.run("document.inspect", {"depth": 2})
    out = []
    for layer in res.get("layers", []):
        for c in layer.get("children", []):
            n = c.get("name") or ""
            if NAME_RE.match(n) and c.get("kind") != "Type":
                out.append(n)
    return out


def file_ids(eng) -> dict:
    res = eng.run("document.inspect", {"depth": 2})
    return {c["name"]: c["id"] for layer in res.get("layers", []) for c in layer.get("children", [])
            if NAME_RE.match(c.get("name") or "") and c.get("kind") != "Type"}


def cmd_make(plan_arg: str, outs: list[str]) -> None:
    eng = Headless()
    cat = Catalog(eng)
    plan = load_plan(plan_arg, cat)
    inputs = all_inputs(plan.inputs)
    dsts = out_targets(outs, inputs)
    guard(written(dsts, plan_boards(plan), plan.output), inputs)  # before anything is drawn or written
    b = Build(eng, plan)
    b.where = "canvas"
    b.title = re.sub(r"@\d+(\.\d+)?x$", "", dsts[0].stem)
    b.start_document(plan.canvas, plan.bg)
    b.items()
    b.check_edges()
    print_warnings(b.warnings)
    save(eng, dsts, plan.output, b.k, inputs)


def cmd_edit(src: str, plan_arg: str, outs: list[str]) -> None:
    try:
        inp = resolve(src, Path.cwd(), "IN")
    except Failed as e:
        fail(str(e))
    if inp.suffix.lower() not in READS:
        fail(f"VectorCraft can't open {inp.suffix or 'a file without an ending'}: use {' '.join(READS)}")
    eng = Headless()
    try:
        res = eng.run("document.open", {"path": str(inp)})
    except Failed as e:
        fail(f"can't open {inp.name}: {e}")
    for w in res.get("warnings") or []:
        print(f"note ({inp.name}): {w}")
    cat = Catalog(eng)
    plan = load_plan(plan_arg, cat, existing=file_names(eng), editing=True, known=[inp])
    inputs = all_inputs([inp, *plan.inputs])
    dsts = out_targets(outs, inputs)
    own = eng.run("document.inspect", {"depth": 0})["artboards"]
    guard(written(dsts, plan_boards(plan, own), plan.output), inputs)
    b = Build(eng, plan, file_ids(eng))
    b.refresh_boards()
    b.items()
    b.check_edges()
    print_warnings(b.warnings)
    save(eng, dsts, plan.output, inputs=inputs)


def export_flags(args: list[str]) -> tuple[list[str], dict]:
    out, rest = {}, []
    i = 0
    while i < len(args):
        if args[i] in ("--size", "--scale", "--ppi") and i + 1 < len(args):
            try:
                out[args[i][2:]] = float(args[i + 1])
            except ValueError:
                fail(f"{args[i]} needs a number")
            i += 2
            continue
        rest.append(args[i])
        i += 1
    return rest, out


def open_file(eng, inp: Path) -> None:
    if inp.suffix.lower() not in READS:
        fail(f"VectorCraft can't open {inp.suffix or 'a file without an ending'}: use {' '.join(READS)}")
    try:
        res = eng.run("document.open", {"path": str(inp)})
    except Failed as e:
        fail(f"can't open {inp.name}: {e}")
    for w in res.get("warnings") or []:
        print(f"note ({inp.name}): {w}")


def cmd_convert(src: str, outs: list[str], output: dict) -> None:
    try:
        inp = resolve(src, Path.cwd(), "IN")
    except Failed as e:
        fail(str(e))
    inputs = all_inputs([inp])
    dsts = out_targets(outs, inputs)
    eng = Headless()
    open_file(eng, inp)
    save(eng, dsts, output, inputs=inputs)


def cmd_icons(src: str, outdir: str, sizes_arg: str | None) -> None:
    try:
        inp = resolve(src, Path.cwd(), "IN")
    except Failed as e:
        fail(str(e))
    try:
        sizes = [int(s) for s in (sizes_arg or "").replace(" ", "").split(",") if s] or list(ICON_SIZES)
        if not all(1 <= s <= 16384 for s in sizes):
            raise ValueError
    except ValueError:
        fail(f'SIZES must be pixel sizes like 16,32,64, not "{sizes_arg}"')
    d = Path(outdir).expanduser().resolve()
    if not d.parent.is_dir():
        fail(f"no such folder: {d.parent}")
    if d == inp.parent:
        fail("OUTDIR must be a different folder from IN's, so nothing there is overwritten")
    if d.exists() and not d.is_dir():
        fail(f"{d} is a file, not a folder: pick a folder name for OUTDIR")
    inputs = all_inputs([inp])
    eng = Headless()
    open_file(eng, inp)
    boards = eng.run("document.inspect", {"depth": 0})["artboards"]
    guard(written([d / f"{inp.stem}.png"], boards, {"sizes": sizes}), inputs)  # before OUTDIR is made
    d.mkdir(exist_ok=True)
    b = boards[0]
    if abs(b["width"] - b["height"]) > 0.5:  # icons are square: widen the page round the art, centred
        side = max(b["width"], b["height"])
        eng.run("artboard.setProps", {"index": 0, "x": b["x"] - (side - b["width"]) / 2,
                                      "y": b["y"] - (side - b["height"]) / 2, "width": side, "height": side})
        print(f"note: {inp.name} is {fmt(round(b['width']))}x{fmt(round(b['height']))}, not square: the icons "
              "show it centred on a square with clear sides")
    save(eng, [d / f"{inp.stem}.png"], {"sizes": sizes}, inputs=inputs)


def describe_png(label: str, data: bytes) -> None:
    """lite.describe, with transparent parts shown as white (and how much is transparent)."""
    w, h, px = decode_png(data)
    alphas = png_alphas(data)
    if alphas:
        px = [tuple(min(255, c + 255 - a) for c in p) for p, a in zip(px, alphas)]
        clear = sum(1 for a in alphas if a == 0) / len(alphas)
        label += f", {clear:.0%} transparent (shown as white)"
        if clear > 0.999:
            print(f"warning: {label.split(' (')[0]} shows nothing: every pixel is transparent")
    describe(label, w, h, px)


def cmd_look(files: list[str]) -> None:
    eng = None
    for f in files:
        try:
            p = resolve(f, Path.cwd(), "FILE")
        except Failed as e:
            fail(str(e))
        data = p.read_bytes()
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
            try:
                describe_png(f"{p.name} ({w}x{h} PNG)", data)
                continue
            except Failed:
                pass  # a palette PNG: VectorCraft renders it below
        eng = eng or Headless()
        open_file(eng, p)
        info = eng.run("document.inspect", {})
        boards = info["artboards"]
        kinds: dict = {}
        texts = []

        def walk(nodes):
            for n in nodes:
                if n.get("kind") == "Layer":
                    walk(n.get("children", []))
                    continue
                kinds[n.get("kind", "?")] = kinds.get(n.get("kind", "?"), 0) + 1
                if n.get("kind") == "Type":
                    texts.append(n.get("text") or n.get("name"))
                if "Group" in n.get("kind", ""):
                    walk(n.get("children", []))
        walk(info.get("layers", []))
        b0 = boards[0] if boards else {"width": 0, "height": 0, "name": "?"}
        pages = f", {len(boards)} artboards: " + ", ".join(
            f"{b['name']} {fmt(round(b['width']))}x{fmt(round(b['height']))}" for b in boards) if len(boards) > 1 else ""
        print(f"{p.name}: {fmt(round(b0['width']))}x{fmt(round(b0['height']))} {info.get('units', '').lower()}"
              f"{pages}")
        print("  objects: " + (", ".join(f"{v} {k.lower()}" for k, v in sorted(kinds.items())) or "none"))
        if texts:
            print("  text: " + " | ".join(t.replace("\n", " / ") for t in texts[:12]))
            fonts = eng.run("text.fonts", {})
            print("  fonts: " + ", ".join(f"{x['family']} {x['style']}" + ("" if x["status"] == "exact" else
                                          f" ({x['status']})") for x in fonts))
        cols = eng.run("recolor.colors", {}).get("colors", [])
        if cols:
            print("  colours (most used first): " + " ".join(c["hex"] for c in cols[:10]) +
                  (f" (+{len(cols) - 10} more)" if len(cols) > 10 else ""))
        tmp = STATE / "out"
        tmp.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=tmp) as t:
            side = max(b0["width"], b0["height"]) or 1
            out = Path(t) / "look.png"
            eng.run("document.export", {"path": str(out), "artboard": 0, "scale": min(4.0, 300 / side)})
            describe_png(f"  {'artboard ' + b0['name'] if len(boards) > 1 else 'picture'}", out.read_bytes())


def cmd_fonts(word: str | None) -> None:
    eng = Headless()
    cat = Catalog(eng)
    fams = cat.fonts()
    low = {f.lower(): f for f in fams}
    if word and word.lower() in low:
        fam = low[word.lower()]
        print(f"{fam}: " + ", ".join(cat.styles(fam)) + f"   (text WORDS font=\"{fam}\" style=STYLE)"
              if " " in fam else f"{fam}: " + ", ".join(cat.styles(fam)) + f"   (text WORDS font={fam} style=STYLE)")
        return
    rows = [f for f in fams if not word or word.lower() in f.lower()]
    if not rows:
        fail(f'no font matches "{word}"; run fonts with no word to list all')
    if not word:
        rows = [f for f in rows if not f.startswith("Noto Sans ") or f in ("Noto Sans Mono",)]
        print("fonts (the Noto Sans script families are left out; fonts noto lists them):")
    print("  " + "\n  ".join(rows))
    print("good for logos and titles: Inter, Source Sans 3, TeX Gyre Adventor, URW Gothic, Nimbus Sans, "
          "Source Serif 4, TeX Gyre Pagella, JetBrains Mono. Styles: vectorcraft-lite fonts NAME")


def cmd_effects(word: str | None) -> None:
    eng = Headless()
    cat = Catalog(eng).effects()
    short = {v: k for k, v in EFFECTS.items()}
    rows = [e for e in cat.values() if not word or word.lower() in e["id"].lower() or word.lower() in
            short.get(e["id"], "") or word.lower() in e["label"].lower()]
    if not rows:
        fail(f'no effect matches "{word}"; run effects with no word to list all')
    for e in rows:
        name = short.get(e["id"], e["id"])
        sets = " ".join(f"{k}={json.dumps(v) if isinstance(v, (str, bool)) else fmt(v) if isinstance(v, (int, float)) else '...'}"
                        for k, v in (e.get("defaults") or {}).items() if not isinstance(v, (list, dict)) and v is not None)
        print(f"{name:14} {e['label'].rstrip('…')}" + (f" ({e['id']})" if name != e["id"] else "") +
              (f": {sets}" if sets else ""))
    if not word:
        print("use: effect NAME KIND key=value   e.g. effect badge shadow x=4 y=4 blur=6 opacity=50")


def cmd_traces() -> None:
    eng = Headless()
    names = Catalog(eng).traces()
    short = {}
    for k, v in TRACES.items():
        short.setdefault(v, []).append(k)
    for n in names:
        print(f"{n}" + (f"   (or: {', '.join(short[n])})" if n in short else ""))
    print('use: trace FILE preset=logo   (or preset="16 Colors"; colors=N picks N colours)')


def cmd_commands(word: str | None) -> None:
    cmds = Catalog(Headless()).commands()
    ids = [c for c, v in cmds.items() if not v.get("ui") and (not word or word.lower() in c.lower() or
                                                            word.lower() in (v.get("label") or "").lower())]
    if not ids:
        fail(f'no command matches "{word}"')
    for c in ids:
        print(f"{c:36} {cmds[c].get('label') or ''}")


def cmd_params(ident: str) -> None:
    cmds = Catalog(Headless()).commands()
    if ident not in cmds:
        fail(f'no command "{ident}"{did_you_mean(ident, cmds)}')
    print(f"{ident} {cmds[ident].get('params')}")


def cmd_check(plan_arg: str) -> None:
    eng = Headless()
    plan = load_plan(plan_arg, Catalog(eng))
    print(f"ok: {len(plan.items)} line(s), nothing wrong found")


# ---------- the open app ----------

def cmd_start(f: str | None, port: int) -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
        socket.create_connection(("127.0.0.1", st["port"]), timeout=1).close()
        print(f"already running on port {st['port']}")
        return
    except (OSError, ValueError, KeyError):
        pass
    extra = []
    if f:
        try:
            extra.append(str(resolve(f, Path.cwd(), "FILE")))
        except Failed as e:
            fail(str(e))
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        fail(f"port {port} is busy: pick another with --port N")
    except OSError:
        pass
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "config").mkdir(exist_ok=True)
    old = os.umask(0o077)
    token = secrets.token_hex(32)
    (STATE / "control.token").write_text(token)
    os.umask(old)
    # any install (2026-12-03): the found one's window; the token only in the environment, never argv
    run = APP.launch("--new-instance", "--control", str(port), *extra, gui=True,
                     env={"VECTORCRAFT_CONFIG_DIR": str(STATE / "config")},
                     secret_env={"VECTORCRAFT_CONTROL_TOKEN": token})
    log = open(STATE / "app.log", "w")
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, **detached())
    for _ in range(90):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            (STATE / "state.json").write_text(json.dumps({"port": port, "pid": proc.pid, "inputs": extra}))
            (STATE / "names.json").unlink(missing_ok=True)
            print(f"VectorCraft is open, remote control on port {port}")
            return
        except OSError:
            if proc.poll() is not None:
                break
            time.sleep(0.5)
    fail(f"VectorCraft did not start; see {STATE / 'app.log'}")


def live_names() -> dict:
    try:
        return json.loads((STATE / "names.json").read_text())
    except (OSError, ValueError):
        return {}


def cmd_show(plan_arg: str) -> None:
    eng = Live()
    names = live_names()
    cat = Catalog(eng)
    text, _ = read_plan_text(plan_arg, words=set(USAGE) | set(ALIASES) | {"step"})
    has_doc = True
    try:
        eng.run("document.inspect", {"depth": 0})
    except Failed:
        has_doc = False
    new_doc = not has_doc or any(line.split(" ")[0].lower() == "canvas" for _, line in plan_lines(text))
    plan = load_plan(plan_arg, cat, existing=[] if new_doc else list(names), editing=not new_doc,
                     known=live_inputs())
    remember_inputs(plan.inputs)
    b = Build(eng, plan, {} if new_doc else names)
    b.where = "canvas"
    if new_doc:
        b.start_document(plan.canvas, plan.bg)
    else:
        b.refresh_boards()
    b.items()
    b.check_edges()
    print_warnings(b.warnings)
    (STATE / "names.json").write_text(json.dumps(b.ids))
    print(f"ok: {len(plan.items)} line(s) drawn in the open app; names: {', '.join(b.ids) or 'none'}")


def cmd_do(ident: str, rest: list[str]) -> None:
    eng = Live()
    chk = Problems()
    s = parse_step("do", " ".join([ident, *rest]), chk)
    reads = []
    if s:
        cmds = Catalog(eng).commands()
        if saves(s["id"]):
            chk.add("do", f'leave out "{s["id"]}": save with vectorcraft-lite save OUT (its ending decides the file)')
        elif s["id"] not in cmds:
            chk.add("do", f'no command "{s["id"]}"{did_you_mean(s["id"], cmds)}')
        elif (r := step_refusal(s["id"], s["params"], cmds[s["id"]].get("params"), live_inputs(),
                                cmds=cmds))[0]:
            chk.add("do", f'leave out "{s["id"]}": {r[0]}')
        else:
            reads = r[1]
            allowed = sig_params(cmds[s["id"]].get("params"))
            for k in sorted(set(s["params"]) - (allowed or set(s["params"]))):
                chk.add("do", f'{s["id"]} has no parameter "{k}"{did_you_mean(k, allowed)}')
    report(chk, then="run")
    remember_inputs(reads)  # save never writes over a file a step read
    try:
        print(json.dumps(eng.run(s["id"], swap_names(s["params"], live_names())))[:2000])
    except Failed as e:
        fail(str(e))


def live_inputs() -> list[Path]:
    """Files the started app has read (start FILE, show's pictures): save never writes over them."""
    try:
        return all_inputs(json.loads((STATE / "state.json").read_text()).get("inputs") or [])
    except (OSError, ValueError, AttributeError):
        return []


def remember_inputs(paths) -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
        st["inputs"] = list(dict.fromkeys([*(st.get("inputs") or []), *map(str, paths)]))
        (STATE / "state.json").write_text(json.dumps(st))
    except (OSError, ValueError, AttributeError):
        pass


def cmd_save(outs: list[str]) -> None:
    inputs = live_inputs()
    dsts = out_targets(outs, inputs)
    eng = Live()
    try:
        eng.run("document.inspect", {"depth": 0})
    except Failed:
        fail("the open app has no document: run show PLAN (or start FILE) first")
    save(eng, dsts, {}, inputs=inputs)


def cmd_quit() -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("no app was started by vectorcraft-lite")
    try:
        end_process(st["pid"])
    except (ProcessLookupError, KeyError, PermissionError):
        pass
    (STATE / "state.json").unlink(missing_ok=True)
    (STATE / "names.json").unlink(missing_ok=True)
    print("closed")


def main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return
    cmd, args = argv[0], argv[1:]
    need = {"make": 2, "edit": 3, "convert": 2, "icons": 2, "check": 1, "look": 1, "fonts": 0, "effects": 0,
            "traces": 0, "commands": 0, "params": 1, "start": 0, "show": 1, "do": 1, "save": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run vectorcraft-lite with no arguments for help')
    port = LIVE_PORT
    if "--port" in args:
        i = args.index("--port")
        port = int(args[i + 1]) if i + 1 < len(args) and args[i + 1].isdigit() else fail("--port needs a number")
        del args[i:i + 2]
    args, flags = export_flags(args)
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run vectorcraft-lite with no arguments for help")
    if cmd == "make":
        args = plan_and_out(args, plan_first=True)  # either order works
    try:
        {"make": lambda: cmd_make(args[0], args[1:]), "edit": lambda: cmd_edit(args[0], args[1], args[2:]),
         "convert": lambda: cmd_convert(args[0], args[1:], flags),
         "icons": lambda: cmd_icons(args[0], args[1], args[2] if len(args) > 2 else None),
         "check": lambda: cmd_check(args[0]), "look": lambda: cmd_look(args),
         "fonts": lambda: cmd_fonts(args[0] if args else None),
         "effects": lambda: cmd_effects(args[0] if args else None), "traces": cmd_traces,
         "commands": lambda: cmd_commands(args[0] if args else None), "params": lambda: cmd_params(args[0]),
         "start": lambda: cmd_start(args[0] if args else None, port), "show": lambda: cmd_show(args[0]),
         "do": lambda: cmd_do(args[0], args[1:]), "save": lambda: cmd_save(args), "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
