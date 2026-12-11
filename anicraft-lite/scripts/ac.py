#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a anicraft/
# app: AniCraft 0.3.0 (e2e8a68d6)
"""anicraft-lite: 2D animation and game sprites with AniCraft (ArtCraft's Adobe Animate) from plan lines.

A plan is lines like `stage 320x240 fps=12 frames=24`, `circle 20 at=40,120 color=#ff3300`,
`move to=280,120 frames=1-24 ease=QuadInOut`. `make` checks every line first, builds the whole
animation in one headless AniCraft run and saves OUT by its ending (.gif .webp .apng .png sprite
sheet, a folder of PNG frames, .mp4 .webm .svg .json .html .anicraft).
Run with no arguments for help. Standard library only; lite.py sits next to this file.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lite import detached, end_process  # noqa: E402
from lite import plan_and_out  # noqa: E402
from lite import (App, Failed, Problems, check_steps, command_doc, decode_png, describe,  # noqa: E402
                  did_you_mean, encode_png, fail, fmt, guard_outputs, parse_step, plan_lines, png_alpha,
                  read_plan_text, refuse_existing, report, resolve, settings, sheet, step_files)
from lite import in_sandbox  # noqa: E402

APP = App("ai.storyteller.anicraft", "anicraft-cli")
STATE = Path(os.environ.get("ANICRAFT_LITE_STATE") or Path.home() / ".cache" / "anicraft-lite")
LIVE_PORT = 9881  # not AniCraft's usual 9878, so the user's own open app is never driven
TOKEN_ENV = "ANICRAFT_CONTROL_TOKEN"  # in the environment (the Flatpak passes it in); never argv (ps shows it)
SAVING = ("file.export", "file.save", "file.publish")  # OUT's ending decides how it is saved
OUTSIDE = ("desktop.integrate", "desktop.remove", "plugin.install", "plugin.remove", "macro.save", "macro.rename",
           "macro.move", "macro.delete", "macro.import", "prefs.recent_pin", "prefs.recent_remove", "prefs.recent_clear",
           "file.delete_template", "file.discard_recovery", "brush.preset_import", "filter.preset_import")
OUTS = {".gif": "gif", ".webp": "webp", ".apng": "apng", ".png": "sprite-sheet", ".mp4": "video", ".webm": "video",
        ".svg": "svg", ".json": "lottie", ".html": "html", ".anicraft": "document"}
PICTURES = (".png", ".jpg", ".jpeg", ".svg")
EASE_FAMILIES = ("Quad", "Cubic", "Quart", "Quint", "Sine", "Back", "Circ", "Bounce", "Elastic")
EASES = ["Linear", "Smooth"] + [f + d for f in EASE_FAMILIES for d in ("In", "Out", "InOut")]
EASE_ALIASES = {"in": "QuadIn", "out": "QuadOut", "inout": "QuadInOut", "in-out": "QuadInOut", "ease": "QuadInOut",
                "easeinout": "QuadInOut", "bounce": "BounceOut", "elastic": "ElasticOut", "back": "BackOut",
                "none": "Linear"}
SHAPES = ("rect", "ellipse", "circle", "star", "polygon", "line", "path", "text", "image")
ANIMS = ("move", "spin", "wiggle", "scale", "fade", "tint", "brightness", "shake", "morph")
EFFECTS = {"glow": "glow", "shadow": "drop_shadow", "blur": "blur", "bevel": "bevel"}
COMMON = ("at", "name", "rotate", "opacity", "size", "pivot")  # size = starting scale, percent
PIVOTS = {"center": (0.5, 0.5), "middle": (0.5, 0.5), "top": (0.5, 0), "bottom": (0.5, 1), "left": (0, 0.5), "right": (1, 0.5),
          "top-left": (0, 0), "top-right": (1, 0), "bottom-left": (0, 1), "bottom-right": (1, 1)}
NAMED_COLORS = {"red": "#ff0000", "green": "#00aa00", "blue": "#0000ff", "yellow": "#ffff00", "orange": "#ff8800",
                "purple": "#8800cc", "pink": "#ff66aa", "black": "#000000", "white": "#ffffff", "gray": "#808080",
                "grey": "#808080", "cyan": "#00ffff", "magenta": "#ff00ff", "brown": "#8b4513", "gold": "#ffcc00"}

USAGE = {
    "stage": "stage WxH [fps=24] [frames=N | seconds=S] [background=#ffffff|none] [loop=true]",
    "rect": "rect WxH [at=X,Y] [color=#rrggbb] [stroke=#rrggbb] [thick=2] [radius=0] [name=] [rotate=] [opacity=]",
    "ellipse": "ellipse WxH [at=X,Y] [color=] [stroke=] [thick=] [name=]",
    "circle": "circle RADIUS [at=X,Y] [color=] [stroke=] [thick=] [name=]",
    "star": "star RADIUS [points=5] [inner=0.5] [at=X,Y] [color=] [name=]",
    "polygon": "polygon RADIUS [sides=6] [at=X,Y] [color=] [name=]",
    "line": "line X0,Y0 X1,Y1 [color=#000000] [thick=3] [name=]",
    "path": "path SVG-PATH-DATA [color=] [stroke=] [thick=] [name=]   (e.g. path M10 10 L90 10 L50 80 Z)",
    "text": "text WORDS [size=32] [color=#000000] [font=] [bold=true] [italic=true] [at=X,Y] [name=]",
    "image": "image FILE (.png .jpg .svg) [width=W | size=PERCENT] [at=X,Y] [name=]",
    "move": "move to=X,Y [from=X,Y] [frames=A-B] [ease=QuadInOut] [on=NAME]",
    "spin": "spin [turns=1 | degrees=360] [pivot=top|bottom|...|X,Y] [frames=A-B] [ease=] [on=NAME]",
    "wiggle": "wiggle [degrees=15] [times=2] [pivot=top|bottom|...|X,Y] [frames=A-B] [on=NAME]   (swing back and forth)",
    "scale": "scale to=PERCENT [from=PERCENT] [frames=A-B] [ease=] [on=NAME]   (or to=X,Y for width,height %)",
    "fade": "fade to=0-100 [from=0-100] [frames=A-B] [ease=] [on=NAME]   (opacity %)",
    "tint": "tint to=#rrggbb [amount=100] [frames=A-B] [on=NAME]",
    "brightness": "brightness to=-100..100 [frames=A-B] [on=NAME]",
    "shake": "shake [amount=6] [frames=A-B] [on=NAME]",
    "morph": "morph rect WxH|ellipse WxH|circle R|star R|polygon R [at=X,Y] [color=] frames=A-B [ease=] [on=NAME]",
    "effect": "effect glow|shadow|blur|bevel [color=] [blur=8] [strength=100] [distance=4] [angle=45] [on=NAME]",
    "frame": "frame N [keep=true]   (then draw that frame's pictures; `frame end` stops)",
    "output": "output [scale=1] [repeat=true|false|N] [columns=8] [padding=0]",
    "step": "step ID key=value ...   (any AniCraft command: anicraft-lite commands WORD)",
}

HELP = """anicraft-lite: 2D animation and game sprites with AniCraft (ArtCraft's Adobe Animate).

  make PLAN OUT [--on DOC.anicraft]   build the PLAN (a file, or lines in quotes) and save OUT:
                         .gif .webp .apng (animated), .png (sprite sheet + .json frame map),
                         a folder (one PNG per frame), .mp4 .webm .svg .json (Lottie) .html .anicraft
  check PLAN             report every mistake in a PLAN without running it
  export DOC OUT         save a .anicraft document as any of the OUT kinds above
  info FILE              size, frame rate, frames and layers of a document (or of what make saved)
  look FILE [FRAME...] [--only NAME]   colours of frames (1 = first), 3x3 grid, where things are;
                         --only NAME: one object alone (its name= on its drawing line)
  frame FILE N OUT.png   save frame N as a picture
  sheet FILE OUT.png [N] N frames in one picture to look at (default 8), frames printed per row
  commands [WORD]        AniCraft's commands (for `step` lines)
  params ID              one command's parameters
  eases                  names for ease=
  fonts                  names for font=
  formats                the OUT endings and what they save
  guide WORDS            search AniCraft's built-in user guide
  start [DOC]            open AniCraft with remote control (its own window)
  show PLAN              add a PLAN's drawing to the document open in the started app
  do ID [key=value ...]  run one command in the started app
  save OUT               save the open document (.anicraft) from the started app
  quit                   close the app that start opened

FILE for info/look/frame/sheet: a .anicraft, a .png, or anything `make` saved (its document is kept).
Plan lines (one per line; # comments ok; frames count from 1; at=X,Y is the centre, 0,0 top left):
  stage 320x240 fps=12 frames=24 background=#ffffff
  circle 20 at=40,120 color=#ff3300 name=ball
  move to=280,120 frames=1-24 ease=QuadInOut
  text Hello! size=40 at=160,40          fade from=0 to=100 frames=1-6
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


# ---------- AniCraft's lists ----------

_CMDS: dict = {}


def commands() -> dict:
    if not _CMDS:
        _CMDS.update({c["id"]: c.get("params") for c in APP.json("commands")})
    return _CMDS


def ease(v, where: str, chk: Problems):
    if v is None:
        return None
    s = str(v)
    low = {e.lower(): e for e in EASES}
    key = s.lower().replace("_", "").replace(" ", "")
    if key in low:
        return low[key]
    if key in EASE_ALIASES:
        return EASE_ALIASES[key]
    fam = [f for f in EASE_FAMILIES if key[:4] == f.lower()[:4]]
    hint = f'; did you mean "{fam[0]}Out"?' if fam else did_you_mean(s, EASES)
    chk.add(where, f'ease must be one of: Linear, Smooth, or {"/".join(EASE_FAMILIES)} + In/Out/InOut '
                   f'such as QuadInOut or BounceOut (not "{s}"){hint}')
    return None


def color(chk: Problems, d: dict, key: str, where: str, default=None):
    """#rrggbb, with the hex for a colour name ("red" -> #ff0000)."""
    v = d.get(key, default)
    if isinstance(v, str) and v.lower() in NAMED_COLORS:
        chk.add(where, f"{key} must look like #rrggbb: {v} is {key}={NAMED_COLORS[v.lower()]}")
        return default
    return chk.color(d, key, where, default)


def nums(s, n: int):
    """'10,20' -> [10.0, 20.0] (n numbers) or None."""
    try:
        v = [float(x) for x in str(s).split(",")]
    except ValueError:
        return None
    return v if len(v) == n else None


def size_wh(s):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)", str(s or ""))
    return (float(m.group(1)), float(m.group(2))) if m else None


def image_size(p: Path):
    """(w, h) of a PNG or JPEG from its header; None for others."""
    data = p.read_bytes()[:65536]
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    if data[:2] == b"\xff\xd8":
        i = 2
        while i < len(data) - 9:
            if data[i] != 0xFF:
                i += 1
                continue
            mark, ln = data[i + 1], struct.unpack(">H", data[i + 2:i + 4])[0]
            if mark in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return w, h
            i += 2 + ln
    return None


# ---------- the plan ----------

def check_raw(s: dict, chk: Problems, inputs: list, base: Path, live: bool = False) -> bool:
    """A raw `step`/`do` command: its id and params (lite's check_steps), refusing any step that may
    write or change a file (lite's step_files) and AniCraft commands that change files or settings
    outside the animation. The existing files reading steps name join `inputs` (OUT never replaces
    them): AniCraft reads a relative name from the folder the command runs in, so they count there
    and in the plan's folder (where `image` lines look first). True when the step is fine."""
    before, ident = len(chk.items), s["id"]
    if ident.startswith(SAVING):
        chk.add(s["_where"], f'leave out "{ident}": ' + ("save the open document with: anicraft-lite save OUT.anicraft"
                                                         if live else "OUT's ending decides how it is saved"))
    elif ident in ("file.new", "file.open") and not live:
        chk.add(s["_where"], f'leave out "{ident}": OUT\'s ending decides how it is saved')
    elif ident in OUTSIDE:
        chk.add(s["_where"], f'leave out "{ident}": it changes files or settings outside the animation (saved '
                             "commands, presets, plug-ins, the recent list, the desktop launcher); "
                             + ("only the open document is changed" if live
                                else "only OUT is saved, and no other file is changed"))
    else:
        check_steps([s], commands(), chk, lookup="anicraft-lite commands WORD", inputs=inputs, base=Path.cwd(),
                    refuse_writes=True)
    if len(chk.items) > before:
        return False
    if base != Path.cwd():
        inputs.extend(f for f in step_files(ident, s["params"], command_doc(commands().get(ident)), base=base).reads
                      if f not in inputs)
    return True


def write_png(dst: Path, data: bytes) -> None:
    """Write a picture `frame`/`sheet` made, or say plainly why it can't be written."""
    try:
        dst.write_bytes(data)
    except OSError as e:
        fail(f"can't write {dst.name if len(dst.name) <= 60 else dst.name[:57] + '...'}: "
             f"{e.strerror or e}: pick another name (in your home folder or /tmp)")


class Obj:
    def __init__(self, kind, where, name):
        self.kind, self.where, self.name = kind, where, name
        self.draw: list = []          # steps that draw it
        self.anims: list = []         # (where, word, opts, arg)
        self.effects: list = []
        self.morphs: list = []
        self.state: dict = {}         # x, y, scale_x, scale_y, rotation, alpha
        self.raw = False              # kept as a raw shape (morph) instead of a symbol


class Plan:
    """Parse and check every line; collect problems; then `steps()` gives AniCraft's script."""

    def __init__(self, text: str, base: Path, chk: Problems, existing: dict | None = None):
        self.chk, self.base = chk, base
        self.w, self.h, self.fps, self.frames, self.bg = 640, 480, 24, None, "#ffffff"
        self.blocks: list = []        # Obj, or ("frames", [entries]) in stacking order, or ("step", s)
        self.output = {}
        self.names: dict = {}
        self.existing = existing      # info of a document given with --on
        self.ends = [(1, "")]        # (frame, line) of every frame the plan reaches
        self.loop = False
        self.inputs: list[Path] = []  # every file the plan reads (pictures, in frame blocks too; raw steps' files)
        frames_block, current = None, None
        last_obj = None
        for where, line in plan_lines(text):
            opts, rest = settings(" " + line)
            rest = rest.strip()
            word, _, arg = rest.partition(" ")
            word, arg = word.lower(), arg.strip()
            if word in ("step", "steps"):
                s = parse_step(where, line.partition(" ")[2], chk)
                if s and check_raw(s, chk, self.inputs, base):
                    self.blocks.append(("step", s))
                continue
            if word == "stage":
                self.stage(where, arg, opts)
            elif word == "output":
                self.out_line(where, arg, opts)
            elif word == "frame":
                chk.keys(opts, ("keep",), where, USAGE["frame"])
                if arg == "end":
                    frames_block, current = None, None
                    continue
                try:
                    n = int(arg)
                    assert n >= 1
                except (ValueError, AssertionError):
                    chk.add(where, f"frame needs a frame number from 1; usage: {USAGE['frame']}")
                    continue
                if frames_block is None:
                    frames_block = ("frames", [])
                    self.blocks.append(frames_block)
                entries = frames_block[1]
                if entries and n <= entries[-1]["n"]:
                    chk.add(where, f"frame {n} comes after frame {entries[-1]['n']}: frame numbers must go up")
                    continue
                current = {"n": n, "keep": chk.flag(opts, "keep", where), "where": where, "draws": []}
                entries.append(current)
                self.ends.append((n, where))
            elif word in SHAPES:
                o = self.shape(where, word, arg, opts, in_frame=current is not None)
                if o is None:
                    continue
                if current is not None:
                    current["draws"].append(o)
                else:
                    self.blocks.append(o)
                    last_obj = o
            elif word in ANIMS or word == "effect":
                target = last_obj
                if "on" in opts:
                    target = self.names.get(str(opts["on"]))
                    if target is None:
                        chk.add(where, f'no object named "{opts["on"]}"{did_you_mean(str(opts["on"]), self.names)} '
                                       "(give it name=... on its drawing line, above this one)")
                        continue
                if target is None:
                    chk.add(where, f"{word} needs something drawn above it (rect, circle, text, image...)" +
                            (" outside frame-by-frame drawing (frame N): those frames are already the animation"
                             if current is not None else ""))
                    continue
                if word == "effect":
                    self.effect(where, arg, opts, target)
                else:
                    self.anim(where, word, arg, opts, target)
            else:
                words = list(USAGE)
                hint = did_you_mean(word, words)
                chk.add(where, f'"{word}" is not a plan word{hint}' +
                        ("" if hint else f'. Words: {", ".join(words)}'))
        self.length = self.frames or max(e for e, _ in self.ends)
        for e, at in self.ends:
            if self.frames and e > self.frames:
                chk.add(at or "stage", f"this uses frame {e} but the stage has frames={self.frames}: "
                                       f"raise frames= on the stage line or end it sooner")

    # --- lines ---
    def stage(self, where, arg, opts):
        chk = self.chk
        chk.keys(opts, ("fps", "frames", "seconds", "background", "loop"), where, USAGE["stage"])
        self.loop = chk.flag(opts, "loop", where)
        if arg:
            wh = size_wh(arg)
            if not wh or not (16 <= wh[0] <= 8192 and 16 <= wh[1] <= 8192):
                chk.add(where, f"stage size must be like 320x240 (16 to 8192); usage: {USAGE['stage']}")
            else:
                self.w, self.h = int(wh[0]), int(wh[1])
        self.fps = chk.number(opts, "fps", where, 24, 1, 120)
        if "frames" in opts and "seconds" in opts:
            chk.add(where, "give frames= or seconds=, not both")
        f = chk.number(opts, "frames", where, None, 1, 100000)
        s = chk.number(opts, "seconds", where, None, 0.05, 3600)
        self.frames = int(f) if f else (max(1, round(s * self.fps)) if s else None)
        bg = opts.get("background", "#ffffff")
        if bg == "none":
            self.bg = None
        elif color(chk, opts, "background", where, "#ffffff"):
            self.bg = bg

    def out_line(self, where, arg, opts):
        chk = self.chk
        if "loop" in opts and "repeat" not in opts:  # an older name for repeat=
            opts["repeat"] = opts.pop("loop")
        chk.keys(opts, ("scale", "repeat", "columns", "padding"), where, USAGE["output"])
        if arg:
            chk.add(where, f'"{arg}"? usage: {USAGE["output"]}')
        if "scale" in opts:
            self.output["scale"] = chk.number(opts, "scale", where, 1, 0.05, 16)
        if "repeat" in opts:
            v = opts["repeat"]
            if not (isinstance(v, bool) or (isinstance(v, int) and v >= 1)):
                chk.add(where, "repeat must be true (forever), false (play once) or how many times it plays")
            else:
                self.output["loop"] = v
        for k in ("columns", "padding"):
            if k in opts:
                v = chk.number(opts, k, where, None, 0 if k == "padding" else 1, 256)
                if v is not None:
                    self.output[k] = int(v)

    def shape(self, where, kind, arg, opts, in_frame):
        chk = self.chk
        extra = {"rect": ("color", "stroke", "thick", "radius"), "ellipse": ("color", "stroke", "thick"),
                 "circle": ("color", "stroke", "thick"), "star": ("color", "stroke", "thick", "points", "inner"),
                 "polygon": ("color", "stroke", "thick", "sides"), "line": ("color", "thick"),
                 "path": ("color", "stroke", "thick"), "text": ("color", "font", "bold", "italic"),
                 "image": ("width",)}[kind]
        chk.keys(opts, COMMON + extra, where, USAGE[kind])
        n = len(self.names) + 1
        name = str(opts.get("name") or f"{kind}{n}")
        if name in self.names:
            chk.add(where, f'the name "{name}" is used twice: give each object its own name=')
        o = Obj(kind, where, name)
        cx, cy = self.w / 2, self.h / 2
        if "at" in opts:
            at = nums(opts["at"], 2)
            if not at:
                chk.add(where, f"at must be X,Y (the centre, from the top left), like at=160,120")
            else:
                cx, cy = at
        fill = color(chk, opts, "color", where, "#000000" if kind in ("text", "line") else "#3080ff")
        stroke = color(chk, opts, "stroke", where, None)
        thick = chk.number(opts, "thick", where, 3 if kind == "line" else 2, 0.1, 200)
        style = {"fill": fill, "stroke": stroke, "stroke_width": thick, "object": True}
        if kind in ("rect", "ellipse"):
            wh = size_wh(arg)
            if not wh:
                chk.add(where, f"{kind} needs a size like 40x30; usage: {USAGE[kind]}")
                return None
            p = {"x": cx - wh[0] / 2, "y": cy - wh[1] / 2, "w": wh[0], "h": wh[1], **style}
            if kind == "rect" and "radius" in opts:
                p["radius"] = chk.number(opts, "radius", where, 0, 0, 10000)
            o.draw.append((f"draw.{kind}", p))
            o.box = wh
        elif kind == "circle":
            r = self.positive(arg, where, kind)
            if r is None:
                return None
            o.draw.append(("draw.ellipse", {"x": cx - r, "y": cy - r, "w": 2 * r, "h": 2 * r, **style}))
            o.box = (2 * r, 2 * r)
        elif kind in ("star", "polygon"):
            r = self.positive(arg, where, kind)
            if r is None:
                return None
            p = {"cx": cx, "cy": cy, "outer": r, "shape": kind, **style}
            k = "points" if kind == "star" else "sides"
            p["sides"] = int(chk.number(opts, k, where, 5 if kind == "star" else 6, 3, 64))
            if kind == "star" and "inner" in opts:
                p["point_size"] = chk.number(opts, "inner", where, 0.5, 0.05, 1)
            o.draw.append(("draw.star", p))
            o.box = (2 * r, 2 * r)
        elif kind == "line":
            pts = arg.split()
            a = nums(pts[0], 2) if len(pts) == 2 else None
            b = nums(pts[1], 2) if len(pts) == 2 else None
            if not (a and b):
                chk.add(where, f"usage: {USAGE['line']}")
                return None
            o.draw.append(("draw.line", {"x0": a[0], "y0": a[1], "x1": b[0], "y1": b[1], "stroke": fill,
                                         "stroke_width": thick, "object": True}))
            cx, cy = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            o.box = (abs(b[0] - a[0]), abs(b[1] - a[1]))
            o.ends = (a, b)
        elif kind == "path":
            if not re.match(r"^[Mm]\s*-?\d", arg):
                chk.add(where, f"path needs SVG path data starting with M; usage: {USAGE['path']}")
                return None
            o.draw.append(("draw.path", {"d": arg, **style}))
            o.state["free"] = True  # its centre is wherever the path is
        elif kind == "text":
            if not arg:
                chk.add(where, f"text needs words; usage: {USAGE['text']}")
                return None
            p = {"text": arg.replace("\\n", "\n"), "size": chk.number(opts, "size", where, 32, 2, 2000),
                 "color": fill}
            for k in ("bold", "italic"):
                if k in opts:
                    p[k] = chk.flag(opts, k, where)
            if "font" in opts:
                fonts = font_names()
                if fonts and str(opts["font"]) not in fonts:
                    chk.add(where, f'no font "{opts["font"]}"{did_you_mean(str(opts["font"]), fonts)}; '
                                   "list them: anicraft-lite fonts")
                p["font"] = str(opts["font"])
            o.draw.append(("text.create", p))
        elif kind == "image":
            try:
                f = resolve(arg, self.base, "image")
            except Failed as e:
                chk.add(where, str(e))
                return None
            if f.suffix.lower() not in PICTURES:
                chk.add(where, f"image must be {' '.join(PICTURES)}, not {f.suffix or 'a file without an ending'}")
                return None
            o.file = f
            self.inputs.append(f)
            scale = 1.0
            if "width" in opts:
                wh = image_size(f)
                w = chk.number(opts, "width", where, None, 1, 100000)
                if not wh:
                    chk.add(where, "width= works for .png/.jpg pictures; for .svg use size=PERCENT")
                elif w:
                    scale = w / wh[0]
            if image_size(f):
                o.box = image_size(f)  # as drawn; the starting scale is applied in pivot()
            o.draw.append(("file.import", {"path": str(f), "cx": cx, "cy": cy}))
            o.state["scale"] = scale * 100
        start = 100.0 if kind == "text" else chk.number(opts, "size", where, 100, 1, 10000)
        if kind == "image":
            start = o.state.pop("scale") * ((chk.number(opts, "size", where, 100, 1, 10000)) / 100)
        o.state.update({"x": cx, "y": cy, "scale_x": start, "scale_y": start,
                        "rotation": chk.number(opts, "rotate", where, 0, -36000, 36000),
                        "alpha": chk.number(opts, "opacity", where, 100, 0, 100)})
        if "pivot" in opts:
            self.pivot(where, o, opts["pivot"])
        if in_frame:
            o.state["in_frame"] = True
        else:
            self.names[name] = o
        return o

    def pivot(self, where, o, v):
        """pivot=top|bottom|...|X,Y: the point it turns and scales about (stage X,Y as drawn)."""
        xy = nums(v, 2)
        if xy:
            pt = xy
        elif str(v) in ("start", "end") and getattr(o, "ends", None):
            pt = o.ends[0] if v == "start" else o.ends[1]
        elif str(v) in PIVOTS:
            box = getattr(o, "box", None)
            if not box:
                self.chk.add(where, f"pivot={v} needs a known size: for {o.kind} give pivot=X,Y")
                return
            fx, fy = PIVOTS[str(v)]
            sc = o.state.get("scale_x", 100) / 100
            pt = (o.state["x"] + (fx - 0.5) * box[0] * sc, o.state["y"] + (fy - 0.5) * box[1] * sc)
        else:
            names = list(PIVOTS) + (["start", "end"] if o.kind == "line" else [])
            self.chk.add(where, f'pivot must be X,Y or one of: {", ".join(names)} (not "{v}")'
                                f"{did_you_mean(str(v), names)}")
            return
        if getattr(o, "pivot_at", None) and tuple(o.pivot_at) != tuple(pt):
            self.chk.add(where, f'"{o.name}" already has another pivot: give pivot= once, on its drawing line')
            return
        o.pivot_at = tuple(pt)

    def positive(self, arg, where, kind):
        try:
            v = float(arg)
            assert v > 0
            return v
        except (ValueError, AssertionError):
            self.chk.add(where, f"{kind} needs a radius (a number above 0); usage: {USAGE[kind]}")
            return None

    def span(self, where, opts, word):
        """frames=A-B (1-based, inclusive) -> (A, B); default the whole stage."""
        v = opts.get("frames")
        if v is None:
            return 1, self.frames or 0  # 0: the plan's length, filled in later
        m = re.fullmatch(r"(\d+)-(\d+)", str(v))
        if not m or not (1 <= int(m.group(1)) < int(m.group(2))):
            self.chk.add(where, f"frames must be A-B with A before B, like frames=1-12 (frames count from 1); "
                                f"usage: {USAGE[word]}")
            return None
        a, b = int(m.group(1)), int(m.group(2))
        self.ends.append((b, where))
        return a, b

    def anim(self, where, word, arg, opts, o):
        chk = self.chk
        allowed = {"move": ("to", "from"), "spin": ("turns", "degrees", "pivot"), "scale": ("to", "from", "pivot"),
                   "wiggle": ("degrees", "times", "pivot"),
                   "fade": ("to", "from"), "tint": ("to", "amount"), "brightness": ("to",), "shake": ("amount",),
                   "morph": ("at", "color", "points", "inner", "sides")}[word]
        chk.keys(opts, allowed + ("frames", "ease", "on"), where, USAGE[word])
        if word != "morph" and arg:
            chk.add(where, f'"{arg}" is not key=value; usage: {USAGE[word]}')
        sp = self.span(where, opts, word)
        e = ease(opts.get("ease"), where, chk)
        if "pivot" in opts and word in ("spin", "scale", "wiggle"):
            self.pivot(where, o, opts["pivot"])
        if word == "morph":
            if o.kind not in ("rect", "ellipse", "circle", "star", "polygon"):
                chk.add(where, "morph works on rect, ellipse, circle, star and polygon (not text, image or path)")
                return
            if any(a[1] != "morph" for a in o.anims) or o.effects:
                chk.add(where, f'"{o.name}" can\'t both morph and move/spin/scale/fade/effect: use two objects')
                return
            kind, _, size = arg.partition(" ")
            fake = self.shape(where, kind if kind in SHAPES else "rect",
                              size, {k: v for k, v in opts.items() if k in ("at", "color", "points", "inner", "sides")},
                              in_frame=True) if kind in ("rect", "ellipse", "circle", "star", "polygon") else None
            if fake is None:
                if kind not in ("rect", "ellipse", "circle", "star", "polygon"):
                    chk.add(where, f"usage: {USAGE['morph']}")
                return
            if "frames" not in opts:
                chk.add(where, f"morph needs frames=A-B; usage: {USAGE['morph']}")
                return
            if "color" not in opts:  # keep the starting colour
                fake.draw[0][1]["fill"] = o.draw[0][1].get("fill")
            if sp is None:
                return
            o.raw = True
            o.anims.append((where, "morph", {"span": sp, "ease": e, "draw": fake.draw[0]}))
            return
        if any(a[1] == "morph" for a in o.anims):
            chk.add(where, f'"{o.name}" morphs, so it can\'t also {word}: use two objects')
            return
        props, vals = [], {}
        st = o.state
        if word == "move":
            to, fr = nums(opts.get("to"), 2), nums(opts.get("from"), 2) if "from" in opts else None
            if not to or ("from" in opts and not fr):
                chk.add(where, f"move needs to=X,Y (the centre); usage: {USAGE['move']}")
                return
            vals = {"x": (fr[0] if fr else None, to[0]), "y": (fr[1] if fr else None, to[1])}
        elif word == "spin":
            deg = chk.number(opts, "degrees", where, None, -360000, 360000)
            turns = chk.number(opts, "turns", where, None, -1000, 1000)
            d = deg if deg is not None else 360 * (turns if turns is not None else 1)
            vals = {"rotation": (None, ("+", d))}
        elif word == "wiggle":
            vals = {"wiggle": (chk.number(opts, "degrees", where, 15, -360, 360),
                               chk.number(opts, "times", where, 2, 0.5, 1000))}
        elif word == "scale":
            def pct(v):
                p = nums(v, 2) or ([nums(v, 1)[0]] * 2 if nums(v, 1) else None)
                return p
            to, fr = pct(opts.get("to")), pct(opts.get("from")) if "from" in opts else None
            if not to or ("from" in opts and not fr):
                chk.add(where, f"scale needs to=PERCENT (100 = as drawn); usage: {USAGE['scale']}")
                return
            vals = {"scale_x": (fr[0] if fr else None, to[0]), "scale_y": (fr[1] if fr else None, to[1])}
        elif word == "fade":
            to = chk.number(opts, "to", where, None, 0, 100)
            fr = chk.number(opts, "from", where, None, 0, 100)
            if to is None:
                if "to" not in opts:
                    chk.add(where, f"fade needs to=0-100 (opacity %); usage: {USAGE['fade']}")
                return
            vals = {"alpha": (fr, to)}
        elif word == "tint":
            col = color(chk, opts, "to", where, None)
            amount = chk.number(opts, "amount", where, 100, 0, 100)
            if not col:
                if "to" not in opts:
                    chk.add(where, f"tint needs to=#rrggbb; usage: {USAGE['tint']}")
                return
            r, g, b = (int(col[i:i + 2], 16) for i in (1, 3, 5))
            vals = {"tint": (None, amount), "tint_red": (None, r), "tint_green": (None, g), "tint_blue": (None, b)}
        elif word == "brightness":
            to = chk.number(opts, "to", where, None, -100, 100)
            if to is None:
                if "to" not in opts:
                    chk.add(where, f"brightness needs to=-100..100; usage: {USAGE['brightness']}")
                return
            vals = {"brightness": (None, to)}
        elif word == "shake":
            vals = {"shake": (None, chk.number(opts, "amount", where, 6, 0.5, 1000))}
        if sp is not None:
            o.anims.append((where, word, {"span": sp, "ease": e, "vals": vals}))

    def effect(self, where, arg, opts, o):
        chk = self.chk
        chk.keys(opts, ("color", "blur", "strength", "distance", "angle", "on"), where, USAGE["effect"])
        if arg not in EFFECTS:
            chk.add(where, f'effect must be one of: {", ".join(EFFECTS)} (not "{arg}"){did_you_mean(arg, EFFECTS)}')
            return
        if o.raw or any(a[1] == "morph" for a in o.anims):
            chk.add(where, f'"{o.name}" morphs, so it can\'t have an effect: use two objects')
            return
        f = {"type": EFFECTS[arg]}
        blur = chk.number(opts, "blur", where, 8, 0, 255)
        f["blur_x"] = f["blur_y"] = blur
        if arg != "blur":
            if "color" in opts and color(chk, opts, "color", where):
                f["color"] = opts["color"] if arg != "bevel" else None
                if arg == "bevel":
                    f.pop("color")
                    f["highlight_color"] = opts["color"]
            f["strength"] = chk.number(opts, "strength", where, 100, 0, 1000)
        if arg in ("shadow", "bevel"):
            f["distance"] = chk.number(opts, "distance", where, 4, -255, 255)
            f["angle"] = chk.number(opts, "angle", where, 45, -360, 360)
        o.effects.append(f)

    # --- AniCraft script ---
    def steps(self) -> list[dict]:
        # loop=true: one more frame is built, equal to frame 1, and left out when saving, so the
        # saved frames repeat without a doubled frame. Changes ending on the last frame end there.
        L = self.length + 1 if self.loop else self.length
        out: list[dict] = []
        add = lambda where, cmd, **p: out.append({"_where": where, "cmd": cmd, "params": p})  # noqa: E731
        if self.existing is None:
            add("stage", "doc.set_stage", **({"background": self.bg} if self.bg else {}))
        first = self.existing is None
        for blk in self.blocks:
            if isinstance(blk, tuple) and blk[0] == "step":
                s = blk[1]
                out.append({"_where": s["_where"], "cmd": s["id"], "params": s["params"]})
                continue
            if isinstance(blk, tuple) and blk[0] == "frames":
                self.frame_layer(blk[1], add, first, L)
                first = False
                continue
            o = blk
            self.object(o, add, first, L)
            first = False
        return out

    def new_layer(self, add, where, name, first, image):
        if image:
            return  # file.import makes its own layer
        if first:
            add(where, "layer.rename", name=name)
        else:
            add(where, "layer.new", name=name)
        add(where, "timeline.goto", frame=0)

    def draw(self, o, add, active=False):
        for cmd, p in o.draw:
            if cmd == "file.import" and active:
                p = {**p, "layer": "active"}
            add(o.where, cmd, **p)

    def object(self, o, add, first, L):
        w = o.where
        self.new_layer(add, w, o.name, first, o.kind == "image")
        if o.kind == "image":
            add(w, "timeline.goto", frame=0)
        if o.raw:
            o.draw = [(c, {**p, "object": False}) for c, p in o.draw]
        self.draw(o, add)
        if o.kind == "image":
            add(w, "layer.rename", name=o.name)
        st = o.state
        if o.raw:  # morphs: raw shapes, one shape tween per morph
            if L > 1:
                add(w, "timeline.resize_span", frames=L, frame=0)
            for where, _, a in o.anims:
                (A, B), e = a["span"], a["ease"]
                B = self.end(B, L)
                if A > 1:
                    add(where, "timeline.insert_keyframe", frame=A - 1)
                add(where, "timeline.insert_blank_keyframe", frame=B - 1)
                add(where, "timeline.goto", frame=B - 1)
                cmd, p = a["draw"]
                add(where, cmd, **{**p, "object": False})
                add(where, "timeline.create_shape_tween", frame=A - 1, **({"easing": e} if e else {}))
            return
        kind = "movie_clip" if o.effects else "graphic"
        add(w, "modify.convert_to_symbol", name=o.name, kind=kind)
        tr = {}
        if not st.get("free"):
            tr.update(x=st["x"], y=st["y"])
        if st["scale_x"] != 100:
            tr.update(sx=st["scale_x"] / 100, sy=st["scale_y"] / 100)
        if st["rotation"]:
            tr["rotation"] = st["rotation"]
        rot = tr.pop("rotation", None)
        if tr:
            add(w, "element.set_transform", **tr)
        if getattr(o, "pivot_at", None):
            add(w, "modify.transformation_point", x=o.pivot_at[0], y=o.pivot_at[1])
        if rot:
            add(w, "element.set_transform", rotation=rot)
        if st["alpha"] != 100:
            add(w, "element.set_alpha", alpha=st["alpha"] / 100)
        if o.effects:
            add(w, "element.set_filters", filters=o.effects)
        if not o.anims:
            if L > 1:
                add(w, "timeline.resize_span", frames=L, frame=0)
            return
        add(w, "timeline.create_motion_tween", frame=0)
        add(w, "timeline.resize_span", frames=L, frame=0)
        cur = {"x": st["x"], "y": st["y"], "scale_x": st["scale_x"], "scale_y": st["scale_y"],
               "rotation": st["rotation"], "alpha": st["alpha"], "brightness": 0, "tint": 0,
               "tint_red": 255, "tint_green": 255, "tint_blue": 255}
        last_end: dict = {}
        for where, word, a in o.anims:
            A, B = a["span"]
            B = self.end(B, L)
            if word == "wiggle":  # a key every frame: a sine swing that ends where it began
                deg, times = a["vals"]["wiggle"]
                self.key(add, where, "rotation", cur["rotation"], A - 1, last_end)
                for f in range(A, B):
                    t = (f - (A - 1)) / (B - A)
                    add(where, "motion.set_key", property="rotation", frame=f,
                        value=round(cur["rotation"] + deg * math.sin(2 * math.pi * times * t), 3))
                last_end["rotation"] = B
                continue
            if word == "shake":
                amt = a["vals"]["shake"][1]
                pattern = [(1, 0.4), (-0.8, -0.6), (0.6, 0.9), (-1, 0.2), (0.3, -1), (-0.5, 0.7)]
                for prop in ("x", "y"):
                    self.key(add, where, prop, cur[prop], A - 1, last_end)
                for i, f in enumerate(range(A, B - 1)):
                    dx, dy = pattern[i % len(pattern)]
                    add(where, "motion.set_key", property="x", value=cur["x"] + dx * amt, frame=f)
                    add(where, "motion.set_key", property="y", value=cur["y"] + dy * amt, frame=f)
                for prop in ("x", "y"):
                    add(where, "motion.set_key", property=prop, value=cur[prop], frame=B - 1)
                    last_end[prop] = B
                continue
            for prop, (fr, to) in a["vals"].items():
                if fr is not None:
                    cur[prop] = fr
                self.key(add, where, prop, cur[prop], A - 1, last_end)
                if isinstance(to, tuple):  # spin: relative
                    to = cur[prop] + to[1]
                add(where, "motion.set_key", property=prop, value=to, frame=B - 1)
                cur[prop] = to
                last_end[prop] = B
                if a["ease"]:
                    add(where, "motion.set_ease", easing=a["ease"], property=prop)

    def end(self, B, L):
        """The last frame of a change: the whole animation when not given; with loop=true a change
        ending on the stage's last frame ends one frame later, on the copy of frame 1."""
        if not B:
            return L
        return L if self.loop and B == L - 1 else B

    def key(self, add, where, prop, value, frame, last_end):
        """Pin a property's value where a change starts, so it holds still until then."""
        if last_end.get(prop, 0) - 1 > frame:
            msg = (f"this overlaps an earlier change of the same object's {'position' if prop in 'xy' else prop.split('_')[0]} "
                   f"(ending at frame {last_end[prop]}): start it at frame {last_end[prop]} or later, "
                   "or use a second object")
            if f"{where}: {msg}" not in self.chk.items:
                self.chk.add(where, msg)
        if prop not in last_end and frame > 0:  # its first change: hold the starting value from frame 1
            add(where, "motion.set_key", property=prop, value=value, frame=0)
        add(where, "motion.set_key", property=prop, value=value, frame=frame)

    def frame_layer(self, entries, add, first, L):
        where = entries[0]["where"]
        if first:
            add(where, "layer.rename", name="frames")
        else:
            add(where, "layer.new", name="frames")
        for i, e in enumerate(entries):
            n = e["n"] - 1
            if n > 0 or i > 0:
                add(e["where"], "timeline.insert_keyframe" if e["keep"] else "timeline.insert_blank_keyframe",
                    frame=n)
            add(e["where"], "timeline.goto", frame=n)
            for o in e["draws"]:
                for cmd, p in o.draw:
                    p = dict(p)
                    if cmd == "file.import":
                        p["layer"] = "active"
                        sc = o.state["scale_x"]
                        add(o.where, cmd, **p)
                        if sc != 100:  # a picture in a frame: scale it about its centre
                            add(o.where, "modify.convert_to_symbol", name=f"{o.name}-f{e['n']}", kind="graphic")
                            add(o.where, "element.set_transform", x=o.state["x"], y=o.state["y"],
                                sx=sc / 100, sy=sc / 100)
                        continue
                    if cmd == "text.create":
                        p["x"], p["y"] = o.state["x"], o.state["y"]
                        add(o.where, cmd, **p)
                        add(o.where, "modify.convert_to_symbol", name=f"{o.name}-f{e['n']}", kind="graphic")
                        add(o.where, "element.set_transform", x=o.state["x"], y=o.state["y"])
                        continue
                    add(o.where, cmd, **p)
        last = entries[-1]["n"] - 1
        if L - last > 1:
            add(where, "timeline.resize_span", frames=L - last, frame=last)


# ---------- running AniCraft ----------

def tmpdir() -> Path:
    d = STATE / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(dir=d))


def doc_info(doc: Path) -> dict:
    return APP.json("info", str(doc))


def run_script(doc: Path, steps: list[dict], saved: Path) -> list:
    script = doc.parent / "script.json"
    script.write_text(json.dumps([{"cmd": s["cmd"], "params": s["params"]} for s in steps]))
    try:
        out = APP.cli("run", str(doc), str(script), "--save", str(saved))
    except Failed as e:
        m = re.match(r"step (\d+): (.*)", str(e))
        if m and int(m.group(1)) - 1 < len(steps):
            s = steps[int(m.group(1)) - 1]
            print(f"FAILED at {s['_where']}: {m.group(2)}")
            print("nothing was saved; fix that line and run again.")
            sys.exit(1)
        fail(f"AniCraft: {e}")
    return json.loads(out)


def text_fits(plan: Plan, steps: list[dict], results: list) -> None:
    """Warn about text wider than the stage, with a size that fits (a cut-off word is easy to miss)."""
    for s, r in zip(steps, results):
        if s["cmd"] == "text.create" and isinstance(r, dict) and r.get("width"):
            size = s["params"].get("size", 32)
            if r["width"] > plan.w * 0.96:
                fit = int(size * plan.w * 0.9 / r["width"])
                print(f"warning: {s['_where']}: the text is {r['width']:.0f} px wide but the stage is {plan.w}: "
                      f"it is cut off; use size={fit} (or split it into two text lines)")


def out_kind(out: str) -> tuple[Path, str]:
    dst = Path(out).expanduser()
    is_dir = out.endswith("/") or (dst.is_dir()) or not dst.suffix
    dst = dst.resolve()
    if not in_sandbox(dst):
        fail(f"{dst} is outside your home folder and /tmp, where AniCraft can't write")
    if is_dir:
        if dst.exists() and not dst.is_dir():
            fail(f"{dst} is a file, not a folder")
        if not dst.parent.is_dir():
            fail(f"no such folder: {dst.parent}")
        return dst, "png-sequence"
    if not dst.parent.is_dir():
        fail(f"no such folder: {dst.parent}")
    kind = OUTS.get(dst.suffix.lower())
    if not kind:
        fail(f"can't save {dst.suffix}: use .gif .webp .apng (animated), .png (sprite sheet), a folder name "
             "(PNG frames), .mp4 .webm .svg .json (Lottie) .html or .anicraft")
    return dst, kind


def targets(dst: Path, kind: str, frames: int, inputs) -> list[Path]:
    """Every file exporting to dst writes: a sprite sheet's .json frame map beside it, a folder's
    frame_00001.png ... (and any input already there under a frame's name, whatever the count)."""
    if kind == "sprite-sheet":
        return [dst, dst.with_suffix(".json")]
    if kind == "png-sequence":
        named = [Path(i) for i in inputs if Path(i).parent == dst and re.fullmatch(r"frame_\d+\.png", Path(i).name)]
        return [dst] + [dst / f"frame_{n:05}.png" for n in range(1, frames + 1)] + named
    return [dst]


def own_frames(folder: Path) -> list[Path]:
    """The frame_00001.png ... files a folder export writes (and a --replace removes first): nothing else."""
    return sorted(f for f in folder.glob("frame_*.png") if re.fullmatch(r"frame_\d+\.png", f.name)
                  and (f.is_symlink() or f.is_file()))  # a link goes, not what it points to


def picture_inputs(name: str) -> list[Path]:
    """What frame/sheet read: the saved file, or a folder and the PNG frames in it."""
    p = Path(name).expanduser().resolve()
    return [p] + (sorted(p.glob("*.png")) if p.is_dir() else [])


def export(doc: Path, dst: Path, kind: str, output: dict, bg: bool, frames: int, last: int | None = None) -> str:
    """Save the document as kind; returns a short description of what was written."""
    if kind == "document":
        shutil.copyfile(doc, dst)
        return f"{dst.stat().st_size // 1024} KB"
    opts = {}
    if kind in ("gif", "webp", "apng", "sprite-sheet", "png-sequence", "video") and output.get("scale", 1) != 1:
        opts["scale"] = output["scale"]
    if kind in ("gif", "webp", "apng") and "loop" in output:
        opts["loop"] = output["loop"]
    if kind == "sprite-sheet":
        opts["columns"] = output.get("columns", min(frames, 8))
        opts["padding"] = output.get("padding", 0)
    if kind in ("webp", "apng", "sprite-sheet", "png-sequence", "lottie"):
        opts["background"] = bg
    if kind == "png-sequence":
        dst.mkdir(exist_ok=True)
        for old in own_frames(dst):  # only with --replace (guard_outputs refused a busy folder otherwise)
            old.unlink()
    args = ["export", str(doc), "--format", kind, "--out", str(dst), "--overwrite", "yes"]
    if last and kind not in ("svg",):  # loop=true: the extra copy of frame 1 is not saved
        args += ["--from", "1", "--to", str(last)]
    if opts:
        args += ["--options", json.dumps(opts)]
    res = json.loads(APP.cli(*args) or "{}")
    if kind == "png-sequence":
        names = sorted(f.name for f in own_frames(dst))
        listed = ", ".join(names) if len(names) <= 12 else f"{names[0]}, {names[1]} ... {names[-1]}"
        return f"{len(names)} PNG frames: {listed}"
    if not dst.exists():
        fail(f"AniCraft reported success but {dst} is not there")
    extra = ""
    if kind == "sprite-sheet":
        extra = (f", sheet {res.get('width')}x{res.get('height')}, {res.get('columns')} columns x {res.get('rows')} rows; "
                 f"frame map {dst.with_suffix('.json')} (each frame's x, y, w, h and duration in ms)")
    return f"{max(1, dst.stat().st_size // 1024)} KB{extra}"


def kept(dst: Path) -> Path:
    return STATE / "docs" / (hashlib.sha1(str(dst).encode()).hexdigest()[:16] + ".anicraft")


def keep_doc(dst: Path, doc: Path, frames: int, see: bool | None, kind: str) -> None:
    """Keep the document behind OUT (and how it was saved), so look/sheet/frame/info work on OUT."""
    k = kept(dst)
    k.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(doc, k)
    k.with_suffix(".json").write_text(json.dumps({"frames": frames, "see_through": see, "kind": kind}))


def meta(doc: Path) -> dict:
    try:
        return json.loads(doc.with_suffix(".json").read_text())
    except (OSError, ValueError):
        return {}


def find_doc(name: str) -> Path | None:
    """A .anicraft itself, or the document kept for something `make` saved."""
    p = Path(name).expanduser().resolve()
    if p.suffix == ".anicraft" and p.exists():
        return p
    k = kept(p)
    return k if k.exists() else None


def load(arg: str, base_doc: Path | None) -> tuple[Plan, Path]:
    text, base = read_plan_text(arg, words=set(USAGE) | set(SHAPES))
    chk = Problems()
    existing = doc_info(base_doc) if base_doc else None
    plan = Plan(text, base, chk, existing)
    if existing:
        plan.w, plan.h = existing["stage"]["width"], existing["stage"]["height"]
        plan.length = max(plan.length, existing.get("frames", 1))
    steps = plan.steps() if not chk.items else []
    report(chk)
    return plan, steps


def cmd_make(plan_arg: str, out: str, on: str | None) -> None:
    base_doc = None
    if on:
        try:
            base_doc = resolve(on, Path.cwd(), "--on")
        except Failed as e:
            fail(str(e))
        if base_doc.suffix != ".anicraft":
            fail("--on needs a .anicraft document")
    dst, kind = out_kind(out)
    if base_doc and dst == base_doc:
        fail("OUT is the --on document: pick a new name, inputs are never overwritten")
    plan, steps = load(plan_arg, base_doc)
    inputs = plan.inputs + ([base_doc] if base_doc else [])
    if "\n" not in plan_arg and Path(plan_arg).expanduser().is_file():
        inputs.append(Path(plan_arg).expanduser())
    guard_outputs(targets(dst, kind, plan.length, inputs), inputs)
    t = tmpdir()
    try:
        doc = t / "start.anicraft"
        if base_doc:
            shutil.copyfile(base_doc, doc)
        else:
            APP.cli("new", "--out", str(doc), "--width", str(plan.w), "--height", str(plan.h),
                    "--fps", fmt(plan.fps))
        built = t / "built.anicraft"
        results = run_script(doc, steps, built)
        text_fits(plan, steps, results)
        info = doc_info(built)
        frames = plan.length if plan.loop else info.get("frames", 1)
        what = export(built, dst, kind, plan.output, plan.bg is not None, frames, frames if plan.loop else None)
        see = plan.bg is None and kind in ("webp", "apng", "sprite-sheet", "png-sequence", "lottie")
        keep_doc(dst, built, frames, see, kind)
    finally:
        shutil.rmtree(t, True)
    st = info["stage"]
    loop = ", loops without a doubled frame" if plan.loop else ""
    see = ", see-through background" if see else ""
    print(f"saved {dst} ({st['width']}x{st['height']}, {frames} frame(s) at {fmt(st['fps'])} fps{loop}{see}, {what})")


def cmd_check(plan_arg: str) -> None:
    plan, steps = load(plan_arg, None)
    objs = sum(1 for b in plan.blocks if isinstance(b, Obj))
    print(f"ok: {objs} object(s), {plan.length} frame(s), {len(steps)} AniCraft step(s); nothing wrong found")


def cmd_export(doc: str, out: str) -> None:
    try:
        src = resolve(doc, Path.cwd(), "DOC")
    except Failed as e:
        fail(str(e))
    if src.suffix != ".anicraft":
        fail("export needs a .anicraft document (to remake something from a plan, use make)")
    dst, kind = out_kind(out)
    if dst == src:
        fail("OUT is DOC: pick a new name, inputs are never overwritten")
    info = doc_info(src)
    guard_outputs(targets(dst, kind, info.get("frames", 1), [src]), [src])
    bg = True
    what = export(src, dst, kind, {}, bg, info.get("frames", 1))
    keep_doc(dst, src, info.get("frames", 1), False, kind)
    print(f"saved {dst} ({info['stage']['width']}x{info['stage']['height']}, {info.get('frames', 1)} frame(s), {what})")


def need_doc(name: str) -> Path:
    d = find_doc(name)
    if not d and not Path(name).expanduser().exists():
        fail(f"no such file: {Path(name).expanduser().resolve()}")
    if not d:
        fail(f"{name}: not a .anicraft document, and not something anicraft-lite make saved "
             "(for a .png use look FILE)")
    return d


def cmd_info(name: str) -> None:
    info = doc_info(need_doc(name))
    st = info["stage"]
    print(f"{Path(name).name}: {st['width']}x{st['height']}, {fmt(st['fps'])} fps, {info.get('frames', 1)} frame(s) "
          f"({info.get('frames', 1) / st['fps']:.2f} s), background {st.get('background')}")
    for layer in info.get("layers", []):
        keys = ", ".join(f"{k['start'] + 1}-{k['start'] + k['duration']}"
                         + (f" {k['tween'].lower()} tween" if k.get("tween") else "")
                         + (f" motion({'/'.join(k['motion'])})" if k.get("motion") else "")
                         + ("" if k.get("elements") else " empty")
                         for k in layer.get("keyframes", []))
        print(f"  layer {layer['name']}: {keys}")


def render(doc: Path, frame: int, out: Path) -> tuple[int, int, list]:
    APP.cli("render", str(doc), "--frame", str(frame), "--out", str(out))
    return decode_png(out.read_bytes())


def only_layer(doc: Path, name: str, t: Path) -> Path:
    """A copy of the document showing one object's layer only (the stage colour stays)."""
    layers = {l["name"]: l["id"] for l in doc_info(doc).get("layers", [])}
    if name not in layers:
        fail(f'no object named "{name}"{did_you_mean(name, layers)} (objects: {", ".join(layers)})')
    script = t / "only.json"
    script.write_text(json.dumps([{"cmd": "layer.toggle_visible", "params": {"all": True, "on": False}},
                                  {"cmd": "layer.toggle_visible", "params": {"layer": layers[name], "on": True}}]))
    out = t / "only.anicraft"
    APP.cli("run", str(doc), str(script), "--save", str(out))
    return out


def frames_of(name: str, wanted: list[int], only: str | None = None):
    """[(label, (w, h, px))] for the frames asked, from a document or PNG files."""
    p = Path(name).expanduser().resolve()
    if not p.exists() and not find_doc(name):
        fail(f"no such file: {p}")
    if p.is_dir() and not only:
        files = sorted(p.glob("*.png"))
        if not files:
            fail(f"no PNG frames in {p}")
        wanted = wanted or [1, len(files)]
        out = []
        for n in wanted:
            if not 1 <= n <= len(files):
                fail(f"frame {n}? {p} has {len(files)} frames")
            out.append((f"frame {n} ({files[n - 1].name}{see_through(files[n - 1])})",
                        decode_png(files[n - 1].read_bytes())))
        return out
    doc = find_doc(name)
    if doc is None and p.suffix == ".png" and p.exists() and not only:
        return [(p.name + see_through(p), decode_png(p.read_bytes()))]
    doc = doc or need_doc(name)
    total = meta(doc).get("frames") or doc_info(doc).get("frames", 1)
    wanted = wanted or sorted({1, (total + 1) // 2, total})
    t = tmpdir()
    try:
        if only:
            doc = only_layer(doc, only, t)
        out = []
        for n in wanted:
            if not 1 <= n <= total:
                fail(f"frame {n}? it has {total} frame(s) (frames count from 1)")
            out.append((f"frame {n} of {total}" + (f", {only} only" if only else ""), render(doc, n, t / f"{n}.png")))
        return out
    finally:
        shutil.rmtree(t, True)


def see_through(p: Path) -> str:
    """', 63% transparent' for a PNG with see-through pixels (they read as black below)."""
    try:
        a = png_alpha(p.read_bytes())
    except Failed:
        return ""
    return f", {a * 100:.0f}% transparent, shown as black" if a else ""


def cmd_look(name: str, frames: list[str], only: str | None) -> None:
    try:
        wanted = [int(f) for f in frames]
    except ValueError:
        fail("frame numbers are whole numbers from 1")
    p = Path(name).expanduser().resolve()
    doc = find_doc(name)
    if p.is_file() and p.suffix.lower() == ".png":
        tr = see_through(p)
        print(f"{p.name} (the saved file): " + (tr.strip(", ").replace(", shown as black", "") if tr
                                                 else "no transparent pixels"))
    elif doc and doc != p and meta(doc).get("kind") in ("webp", "apng", "lottie"):
        print(f"{p.name} (the saved file): " + ("see-through background (background=none)"
                                                 if meta(doc).get("see_through") else "solid background"))
    elif doc and doc != p and meta(doc).get("kind") in ("gif", "video"):
        print(f"{p.name} (the saved file): solid background (GIF and video can't be see-through)")
    for label, (w, h, px) in frames_of(name, wanted, only):
        describe(f"{label} ({w}x{h})", w, h, px)
        opaque = [i for i, c in enumerate(px) if c != px[0]]
        if opaque:
            xs, ys = [i % w for i in opaque], [i // w for i in opaque]
            what = only if only else "everything not the corner colour (all objects together; one object: --only NAME)"
            print(f"  {what}: x {min(xs)}-{max(xs)}, y {min(ys)}-{max(ys)}, "
                  f"centre {sum(xs) // len(xs)},{sum(ys) // len(ys)}")


def cmd_frame(name: str, n: str, out: str) -> None:
    dst = Path(out).expanduser().resolve()
    guard_outputs([dst], picture_inputs(name))
    if dst.suffix.lower() != ".png":
        fail("OUT must end in .png")
    if not n.isdigit():
        fail("N is a frame number from 1")
    (label, (w, h, px)), = frames_of(name, [int(n)])
    write_png(dst, encode_png(w, h, px))
    print(f"saved {dst} ({label}, {w}x{h})")


def cmd_sheet(name: str, out: str, count: str | None) -> None:
    dst = Path(out).expanduser().resolve()
    guard_outputs([dst], picture_inputs(name))
    if dst.suffix.lower() != ".png":
        fail("OUT must end in .png")
    doc = find_doc(name)
    p = Path(name).expanduser().resolve()
    total = (meta(doc).get("frames") or doc_info(doc).get("frames", 1)) if doc else \
        len(list(p.glob("*.png"))) if p.is_dir() else 0
    if not total:
        need_doc(name)
    k = min(int(count) if count and count.isdigit() else 8, total)
    wanted = sorted({1 + round(i * (total - 1) / max(1, k - 1)) for i in range(k)})
    frames = frames_of(name, wanted)
    cols = 4 if len(frames) <= 8 else 6
    W, H, px = sheet([f for _, f in frames], cols)
    write_png(dst, encode_png(W, H, px))
    print(f"saved {dst} ({len(frames)} frames, {cols} per row, left to right):")
    for r in range(0, len(wanted), cols):
        print(f"  row {r // cols + 1}: frames " + ", ".join(map(str, wanted[r:r + cols])))


def cmd_commands(word: str | None) -> None:
    ids = [c for c in commands() if not word or word.lower() in c.lower()]
    if not ids:
        fail(f'no command matches "{word}"')
    print("\n".join(ids))


def cmd_params(ident: str) -> None:
    cmds = commands()
    if ident not in cmds:
        fail(f'no command "{ident}"{did_you_mean(ident, cmds)}')
    print(f"{ident} {cmds[ident]}")


def cmd_eases() -> None:
    print("ease= names: Linear, Smooth, and each of " + ", ".join(EASE_FAMILIES) + " with In, Out or InOut")
    print("  e.g. QuadInOut (smooth start and stop), BackOut (overshoot), BounceOut (lands bouncing),")
    print("  ElasticOut (springy), SineIn (gentle start). Short: in, out, inout, bounce, elastic, back")


def font_names() -> list[str]:
    d = json.loads(APP.cli("exec", str(blank_doc()), "text.fonts", "{}"))
    return list(d.get("families", [])) if isinstance(d, dict) else []


def cmd_fonts() -> None:
    print("font= names (quote names with spaces: font=\"DejaVu Serif\"): " + ", ".join(font_names()))


def blank_doc() -> Path:
    d = STATE / "blank.anicraft"
    if not d.exists():
        d.parent.mkdir(parents=True, exist_ok=True)
        APP.cli("new", "--out", str(d), "--width", "64", "--height", "64", "--fps", "12")
    return d


def cmd_formats() -> None:
    print("OUT endings for make and export:")
    for ext, k in OUTS.items():
        print(f"  {ext:10} {k}")
    print("  FOLDER/    one PNG per frame (frame_00001.png ...)")
    print("  .png is a sprite sheet: all frames in a grid, with a .json frame map beside it (output columns=N)")


def cmd_guide(words: list[str]) -> None:
    out = APP.cli("guide", "search", " ".join(words))
    print(out.strip()[:4000] or "nothing found")


# ---------- the open app ----------

def app_cmd(extra: list[str], port: int, token: str):
    """The window with remote control, from whichever install is found. The token goes in the
    environment (TOKEN_ENV), never argv."""
    return APP.launch(*extra, "--control", str(port), gui=True, secret_env={TOKEN_ENV: token})


def bridge_cmd(port: int, token: str, write_root: str | None = None):
    """`anicraft-cli mcp --bridge PORT` to the started window, the token in its environment. It reads
    home and /tmp, all the Flatpak sees; a native app also / (it reaches what you can, and the tool lets
    any path through), 2026-12-03."""
    root = str(Path.home())
    reads = [root, "/tmp"] + ([] if APP.sandboxed() else ["/"])
    return APP.launch("mcp", "--bridge", str(port), *[a for r in reads for a in ("--automation-read-root", r)],
                      "--automation-write-root", write_root or root, secret_env={TOKEN_ENV: token})


def port_open(port: int) -> bool:
    import socket
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return True
    except OSError:
        return False


class Live:
    """The open AniCraft through `anicraft-cli mcp --bridge PORT` (the token travels in the bridge's
    environment: the Flatpak passes it into the sandbox, and a command line would show it to every user in ps)."""

    def __init__(self, write_root: str | None = None):
        try:
            self.st = json.loads((STATE / "state.json").read_text())
        except (OSError, ValueError):
            fail("the app is not started: run anicraft-lite start")
        from lite import Mcp
        self.mcp = Mcp(bridge_cmd(self.st["port"], self.st["token"], write_root), APP)

    def run(self, steps: list[dict]):
        return self.mcp.tool_json("anicraft_run_script",
                                  {"steps": [{"command": s["cmd"], "params": s["params"]} for s in steps]})


def cmd_start(doc: str | None, port: int) -> None:
    import secrets
    import time
    try:
        st = json.loads((STATE / "state.json").read_text())
        if port_open(st["port"]):
            print(f"already running on port {st['port']}")
            return
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if port_open(port):  # another program: the app would start without remote control, and we'd drive that one
        fail(f"port {port} is busy: pick another with --port N")
    STATE.mkdir(parents=True, exist_ok=True)
    if doc:
        try:
            extra = [str(resolve(doc, Path.cwd(), "DOC"))]
        except Failed as e:
            fail(str(e))
    else:  # an empty document; with none AniCraft opens its demo
        blank = STATE / "untitled.anicraft"
        blank.unlink(missing_ok=True)
        APP.cli("new", "--out", str(blank), "--width", "640", "--height", "480", "--fps", "24")
        extra = [str(blank)]
    token = secrets.token_hex(24)
    log = open(STATE / "app.log", "w")
    run = app_cmd(extra, port, token)
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, **detached())
    log.close()  # the app has its own copy
    old = os.umask(0o077)
    for _ in range(90):
        if port_open(port):
            (STATE / "state.json").write_text(json.dumps({"port": port, "pid": proc.pid, "token": token}))
            os.umask(old)
            print(f"AniCraft is open, remote control on port {port}")
            return
        APP.stopped(proc, STATE / "app.log")  # a native app that died at once
        time.sleep(0.5)
    os.umask(old)
    fail(f"AniCraft did not start in 45 s; see {STATE / 'app.log'}")


def cmd_show(plan_arg: str) -> None:
    text, base = read_plan_text(plan_arg, words=set(USAGE) | set(SHAPES))
    chk = Problems()
    live = Live()
    try:
        info = live.mcp.tool_json("anicraft_document", {})
    except Failed:
        info = {}
    plan = Plan(text, base, chk, existing=info if isinstance(info, dict) else {})
    if isinstance(info, dict) and info.get("stage"):
        plan.w, plan.h = info["stage"]["width"], info["stage"]["height"]
        plan.length = max(plan.length, info.get("frames", 1))
    steps = plan.steps() if not chk.items else []
    report(chk, then="changed")
    try:
        live.run(steps)
    except Failed as e:
        fail(f"AniCraft: {e} (nothing after the failing step was applied)")
    print(f"ok: {len(steps)} step(s) applied to the open document")


def cmd_do(ident: str, rest: list[str]) -> None:
    chk = Problems()
    s = parse_step("do", " ".join([ident, *rest]), chk)
    if s:
        check_raw(s, chk, [], Path.cwd(), live=True)
    report(chk, then="run")
    try:
        res = Live().mcp.tool_json("anicraft_run", {"command": s["id"], "params": s["params"]})
    except Failed as e:
        fail(str(e))
    print(json.dumps(res)[:2000])


def cmd_save(out: str) -> None:
    dst = Path(out).expanduser().resolve()
    refuse_existing(dst)
    if dst.suffix != ".anicraft":
        fail("save writes the open document: OUT must end in .anicraft (then: anicraft-lite export OUT X.gif)")
    try:
        Live(str(dst.parent)).mcp.tool_json("anicraft_run", {"command": "file.save_as", "params": {"path": str(dst),
                                                                                    "confirm": True}})
    except Failed as e:
        fail(str(e))
    if not dst.exists():
        fail(f"AniCraft reported success but {dst} is not there")
    print(f"saved {dst} ({dst.stat().st_size // 1024} KB)")


def cmd_quit() -> None:
    import signal
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("no app was started by anicraft-lite")
    try:
        end_process(st["pid"])
    except (ProcessLookupError, KeyError, PermissionError):
        pass
    (STATE / "state.json").unlink(missing_ok=True)
    print("closed")


def main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return
    cmd, args = argv[0], argv[1:]
    need = {"make": 2, "check": 1, "export": 2, "info": 1, "look": 1, "frame": 3, "sheet": 2, "commands": 0,
            "params": 1, "eases": 0, "fonts": 0, "formats": 0, "guide": 1, "start": 0, "show": 1, "do": 1,
            "save": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run anicraft-lite with no arguments for help')
    port, on, only = LIVE_PORT, None, None
    if "--only" in args:
        i = args.index("--only")
        if i + 1 >= len(args):
            fail("--only needs an object's name (its name= on its drawing line)")
        only = args[i + 1]
        del args[i:i + 2]
    if "--port" in args:
        i = args.index("--port")
        if i + 1 >= len(args) or not args[i + 1].isdigit():
            fail("--port needs a number")
        port = int(args[i + 1])
        del args[i:i + 2]
    if "--on" in args:
        i = args.index("--on")
        if i + 1 >= len(args):
            fail("--on needs a .anicraft document")
        on = args[i + 1]
        del args[i:i + 2]
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run anicraft-lite with no arguments for help")
    if cmd == "make":
        args = plan_and_out(args, plan_first=True)  # either order works
    try:
        {"make": lambda: cmd_make(args[0], args[1], on), "check": lambda: cmd_check(args[0]),
         "export": lambda: cmd_export(args[0], args[1]), "info": lambda: cmd_info(args[0]),
         "look": lambda: cmd_look(args[0], args[1:], only), "frame": lambda: cmd_frame(*args[:3]),
         "sheet": lambda: cmd_sheet(args[0], args[1], args[2] if len(args) > 2 else None),
         "commands": lambda: cmd_commands(args[0] if args else None), "params": lambda: cmd_params(args[0]),
         "eases": cmd_eases, "fonts": cmd_fonts, "formats": cmd_formats, "guide": lambda: cmd_guide(args),
         "start": lambda: cmd_start(args[0] if args else None, port), "show": lambda: cmd_show(args[0]),
         "do": lambda: cmd_do(args[0], args[1:]), "save": lambda: cmd_save(args[0]), "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
