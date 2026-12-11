#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a effectcraft/
# app: EffectCraft 0.26.0 (c9339144c)
"""effectcraft-lite: motion graphics with EffectCraft (ArtCraft's After Effects) from plain plan lines.

A plan is lines like `comp 1920x1080 seconds=5`, `text SALE at=0.5 animate=typewriter`,
`move text1 from=off-left to=middle`, `effect Glow on=text1 radius=40`; `make` checks every line
against EffectCraft's own lists, builds the project in one headless EffectCraft and renders OUT.
Run with no arguments for help. Standard library only; lite.py sits next to this file.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lite  # noqa: E402
from lite import detached, end_process  # noqa: E402
from lite import plan_and_out  # noqa: E402
from lite import (App, Failed, Problems, check_steps, decode_png, describe, did_you_mean, encode_png,  # noqa: E402
                  fail, fmt, guard_outputs, out_path, parse_step, plan_lines, png_alpha, read_plan_text,
                  report, resolve, settings, sheet)
from lite import in_sandbox  # noqa: E402

APP = App("ai.storyteller.effectcraft", "effectcraft-cli")
STATE = Path(os.environ.get("EFFECTCRAFT_LITE_STATE") or Path.home() / ".cache" / "effectcraft-lite")
LIVE_PORT = 19881  # not one the user's own EffectCraft would use
VIDEO_OUT = {".mp4": [], ".mov": ["--prores", "hq"], ".webm": [], ".gif": []}
OUT_KINDS = (".mp4", ".mov", ".webm", ".gif", ".png", ".ecproj")
MEDIA = {"image": (".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".bmp", ".svg", ".psd", ".exr"),
         "video": (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".gif")}
# Sensible tops for effect settings whose slider range is misleading (others: twice the slider's top).
USUAL = {("Glow", "intensity"): (0, 2), ("Glow", "radius"): (0, 200), ("Gaussian Blur", "blurriness"): (0, 100),
         ("Directional Blur", "length"): (0, 200)}
CAP_MID = 0.36   # a capital's middle is this x size above the baseline (Inter)
LEADING = 1.2    # line spacing, x size
TEMPLATE_ANCHOR = {"lower-third": "bottom-left"}  # what a template's scale= grows from (else the middle)
# Seconds each text animation takes at speed=1 (measured on EffectCraft 0.26.0); jitter runs all the time.
ANIMATE_SECONDS = {"typewriter": 2.0, "fadeUpCharacters": 1.5, "bounceInWords": 1.5, "trackingIn": 1.6,
                   "scramble": 2.0, "blurIn": 1.4, "jitter": 0, "dropInLines": 1.4}
ANIMATE = {"typewriter": "typewriter", "fade-up": "fadeUpCharacters", "fadeup": "fadeUpCharacters",
           "bounce": "bounceInWords", "tracking": "trackingIn", "scramble": "scramble", "blur": "blurIn",
           "jitter": "jitter", "drop": "dropInLines"}
GRID = {"top-left": (0, 0), "top": (1, 0), "top-right": (2, 0), "left": (0, 1), "middle": (1, 1),
        "center": (1, 1), "right": (2, 1), "bottom-left": (0, 2), "bottom": (1, 2), "bottom-right": (2, 2)}
OFF = ("off-left", "off-right", "off-top", "off-bottom")
SHAPES = ("rect", "rounded", "ellipse", "star", "polygon")
SHAPE_ALIASES = {"circle": "ellipse", "oval": "ellipse", "square": "rect", "rectangle": "rect", "box": "rect",
                 "roundrect": "rounded", "rounded-rect": "rounded", "pill": "rounded"}
# Effects people mean most often: did-you-mean looks here first.
COMMON_FX = ("Gaussian Blur", "Glow", "Fill", "Drop Shadow", "Directional Blur", "Radial Blur", "Fast Box Blur",
             "Tint", "Hue/Saturation", "Brightness & Contrast", "Curves", "Levels", "Vignette", "Noise",
             "Turbulent Displace", "Wave Warp", "Stroke", "Gradient Ramp", "Venetian Blinds", "Linear Wipe")
EASES = ("smooth", "linear", "in", "out", "hold")
BLENDS = ("Normal", "Multiply", "Screen", "Add", "Overlay", "SoftLight", "HardLight", "Darken", "Lighten",
          "Difference", "ColorDodge", "ColorBurn")
REFUSE = ("render", "renderQueue", "file.save", "file.saveAs", "file.saveCopy", "file.saveCopyAsXml",
          "file.newProject", "file.openDemoProject", "app.quit")
RANGE = re.compile(r"^(-?\d+(?:\.\d+)?)-(-?\d+(?:\.\d+)?)$")
# Raw steps lite.check_steps lets through that write files anyway (read from `commands`, checked headless): a
# bare folder name has no / or ending (file.collectFiles folder=coll wrote coll/ with the project and its
# footage), a script can save whatever it likes (file.runScript steps=[file.saveAs ...]), and some write into
# fixed places (contentFill.generate: /tmp/effectcraft-fill/; help.enableLogging: /tmp/Logs/) or into
# EffectCraft's own folders, where they stay after the run (installs, downloads, deletions, settings).
SCRIPT = "it runs a script, which can save or write files"
SCRIPT_UI = "it works a script's window, and the script can then save or write files"
HELPER = "it starts effect helper programs (native code), which can write files"
OWN = "it adds or removes files in EffectCraft's own folders, which stay after this run"
SETTINGS = "it changes EffectCraft's own settings files, which stay after this run"
FILL = "it renders the fill as PNG files (in /tmp/effectcraft-fill when there is no outputDir=)"
WRITES = {"script.run": SCRIPT, "file.runScript": SCRIPT, "file.executeFile": SCRIPT,
          "file.runStartupScripts": SCRIPT, "file.runShutdownScripts": SCRIPT, "script.runTasks": SCRIPT,
          "window.scriptPanel": SCRIPT, "window.restoreScriptPanels": SCRIPT,
          "effect.helpers.scan": HELPER, "effect.helpers.load": HELPER,
          "contentFill.generate": FILL, "layer.newContentAwareFill": FILL,
          "file.collectFiles": "it copies the project and its footage into a folder",
          "help.enableLogging": "it writes a log file",
          "file.createProxy": "it renders a proxy file",
          "file.watchFolder.poll": "it renders the projects in a folder and writes their outputs there",
          "anim.savePreset": "it saves a preset file (path=)"}
WRITES.update(dict.fromkeys(  # scriptui.get, .list and .fileDialogs only look
    ("scriptui.click", "scriptui.set", "scriptui.mouse", "scriptui.close", "scriptui.resize", "scriptui.fileDialog"),
    SCRIPT_UI))
WRITES.update(dict.fromkeys(
    ("effect.plugins.install", "file.installScript", "file.installScriptUIPanel", "file.uninstallScript",
     "face.model.install", "face.model.download", "face.model.remove", "roto.model.install", "roto.model.download",
     "roto.model.remove", "library.install", "library.update", "library.uninstall", "library.refresh",
     "library.preview", "templates.delete", "storage.clear"), OWN))
WRITES.update(dict.fromkeys(  # headless keeps them for the run; the open app writes prefs.json, shortcuts.json...
    ("prefs.set", "prefs.reset", "script.settings.save", "playback.settings.set", "comp.savePreset",
     "comp.deletePreset", "shortcuts.set", "shortcuts.reset", "shortcuts.preset", "shortcuts.import",
     "window.saveWorkspace", "window.saveWorkspaceAs", "window.editWorkspaces", "window.assignWorkspaceShortcut",
     "mediaBrowser.addFavorite", "mediaBrowser.removeFavorite", "file.clearRecent", "file.clearRecentFootage",
     "anim.clearRecentPresets"), SETTINGS))
PURGE_DISK = ("all", "memoryAndDisk", "disk")  # edit.purge what= that deletes the disk cache (and any non-string)
FOLDER_KEY = re.compile(r"^(?:folders?|dirs?|directory)$|[a-z](?:Dir|Directory|Folder)$")
SAVE_KEYS = {"projectPath"}  # templates.create projectPath=NAME saves the new project there, ending or not
# EffectCraft's own file endings, on top of lite.MEDIA
EC_ENDS = {"ecproj", "ecprojx", "ecpreset", "ectemplate", "aep", "aepx", "lottie", "jsx", "js", "jsonl", "py",
           "fcpxml", "otio", "edl", "aaf", "omf", "wasm", "wat", "ofx", "tga"}

USAGE = {
    "comp": "comp WxH [fps=30] [seconds=5] [background=#000000]",
    "template": "template ID [CONTROL=value ...] [seconds=] [scale=100] [background=none]   "
                "(IDs and controls: effectcraft-lite templates)",
    "text": "text WORDS [at=0] [for=] [size=] [color=#ffffff] [font=] [where=middle|top|...|X,Y] "
            "[animate=typewriter|fade-up|bounce|tracking|scramble|blur|jitter|drop] [speed=1] [outline=#000000] "
            "[bold=true] [shadow=true] [glow=true|#66ccff] [on=SHAPE] [with=LAYER] [name=]",
    "shape": "shape rect|rounded|ellipse|star|polygon [size=WxH] [color=#ffffff] [where=] [outline=#] "
             "[width=4] [opacity=100] [at=] [for=] [name=]",
    "solid": "solid #RRGGBB [opacity=100] [at=] [for=] [name=]",
    "image": "image FILE [size=40|fit|fill] [where=] [opacity=] [at=] [for=] [blend=Screen] [glow=true] [under=true] [name=]",
    "video": "video FILE [size=fill|fit|40] [where=] [opacity=] [at=] [for=] [blend=] [under=true] [name=]",
    "move": "move LAYER from=WHERE to=WHERE [at=0] [for=1] [ease=smooth|linear|in|out|hold]   "
            "(WHERE: middle, top-left, ..., off-left, off-right, off-top, off-bottom, or X,Y)",
    "scale": "scale LAYER FROM-TO [at=] [for=1] [ease=]   (percent, e.g. scale logo 0-100)",
    "fade": "fade LAYER in|out|FROM-TO [at=] [for=0.5]",
    "spin": "spin LAYER FROM-TO [at=] [for=1] [ease=]   (degrees, e.g. spin star 0-360)",
    "wiggle": "wiggle LAYER [speed=3] [amount=20] [at=] [for=] [what=position|rotation|scale]   "
              "(drifts; the whole time unless at=/for= are given)",
    "shake": "shake LAYER [at=] [for=0.4] [amount=H/40] [speed=18]   (a quick camera-shake jolt)",
    "slam": "slam LAYER [at=] [for=0.35] [from=400]   (crashes in from big, overshoots, settles)",
    "pulse": "pulse LAYER [amount=10] [speed=1] [at=] [for=]   (grows by amount% and back, speed times a "
             "second, to the end unless for=; layers made with on=/with= it pulse too)",
    "effect": "effect NAME [on=LAYER] [at=] [for=] SETTING=VALUE|FROM-TO ...   (effectcraft-lite effects NAME)",
    "blend": "blend LAYER " + "|".join(BLENDS),
    "transparent": "transparent   (no background: OUT must be .mov, .webm, .png or a folder)",
    "step": "step ID key=value ...   (any EffectCraft command: effectcraft-lite commands WORD)",
}

HELP = """effectcraft-lite: motion graphics with EffectCraft (ArtCraft's After Effects), checked before anything runs.

  make PLAN OUT          build the PLAN (a file, or the lines in quotes) and save OUT: .mp4 .mov .webm
                         .gif, .png (one frame: add a still SECONDS line), a folder (PNG frames), or .ecproj
  check PLAN [OUT]       report every mistake in a PLAN (and OUT's name) without running it
  info FILE              size, length and frame rate of a video, picture or .ecproj (and how see-through)
  look FILE SECONDS...   describe frames: brightness, average colour, 3x3 colour grid, % see-through
  frame FILE SECONDS OUT.png   save one frame as a picture
  sheet FILE OUT.png [N] N frames of FILE in one picture; prints the time of each row
  templates              ready-made animations (lower thirds, titles, logo reveal...) and their controls
  effects [WORD]         effect names; an exact name lists its settings, ranges and choices
  fonts [WORD]           font names for font=
  commands [WORD]        EffectCraft's commands (for step lines)
  params ID              one command's parameters
  start                  open EffectCraft with remote control (its own window)
  show PLAN              build a PLAN in the open app
  do ID [key=value ...]  run one command in the open app
  save OUT               render or save what the open app has (as make's OUT)
  quit                   close the app that start opened
  --replace              (with make, frame, sheet, save) replace an OUT that already exists; inputs never

Plan lines (one per line; # comments ok; later lines draw on top):
  comp 1080x1920 seconds=6 background=#101830
  text BIG SALE at=0.5 for=4 size=160 animate=bounce glow=true
  shape rounded size=300x90 color=#ff0000 where=top-right name=badge
  text LIVE size=50 on=badge
  pulse badge amount=8
  shape rect size=900x12 color=#ff3366 where=bottom name=bar
  move bar from=off-left to=bottom at=0.3 for=0.8
  image ~/Pictures/logo.png size=30 where=top
  effect Gaussian Blur on=image1 blurriness=30-0 at=0 for=1
  template lower-third name="Ada Lovelace" title=Mathematician bar_color=#ff3366
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


# ---------- what EffectCraft offers ----------

_CAT: dict = {}


def app_version() -> str:
    """The catalog cache's key: changes when the install does (the Flatpak's commit, else the binary's path,
    size and time: any install, 2026-12-03). Fails saying how to install when none is found."""
    return hashlib.sha256(APP.stamp().encode()).hexdigest()[:16]


def catalog() -> dict:
    """Commands, effects, text animations, fonts and templates, from EffectCraft (cached per app build)."""
    if _CAT:
        return _CAT
    cache = STATE / f"catalog2-{app_version()}.json"
    try:
        _CAT.update(json.loads(cache.read_text()))
        return _CAT
    except (OSError, ValueError):
        pass
    cmds = APP.json("commands", "--json")
    _CAT["commands"] = {c["id"]: c.get("params") for c in cmds}
    _CAT["effects"] = {e["name"]: {"id": e["id"], "category": e.get("category", ""), "params": e["params"]}
                       for e in APP.json("exec", "effect.list", "--empty")}
    _CAT["presets"] = [p["id"] for p in APP.json("exec", "text.presets", "--empty")]
    _CAT["fonts"] = [f["family"] for f in APP.json("exec", "text.fonts", "--empty")["families"]]
    temps = {}
    for t in APP.json("exec", "templates.list", "--empty"):
        steps = json.dumps([{"command": "templates.create", "params": {"id": t["id"]}},
                            {"command": "essential.list", "params": {}}])
        proj = STATE / "tmp" / f"template-{os.getpid()}.ecproj"
        proj.parent.mkdir(parents=True, exist_ok=True)
        r = json.loads(APP.cli("run", "--commands", "-", "--empty", "--json", "--save-as", str(proj), input=steps))
        r = r["result"] if isinstance(r, dict) else r
        layers = APP.json("info", str(proj), "--json")["activeComp"]["layers"]
        proj.unlink(missing_ok=True)
        controls = {c["name"]: {"layer": c["layer"], "path": c["path"], "type": c["type"],
                                "value": c["value"] if isinstance(c["value"], str) else ""}
                    for c in r[1]["result"]["controls"]}
        temps[t["id"]] = {"name": t["name"], "description": t.get("description", ""), "width": t["width"],
                          "height": t["height"], "fps": t["frameRate"], "seconds": t["duration"],
                          "controls": controls,
                          "layers": [[la["id"], la["name"], la["type"]] for la in layers],
                          "background": [la["id"] for la in layers if "background" in la["name"].lower()]}
    _CAT["templates"] = temps
    STATE.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(_CAT))
    return _CAT


def schemas() -> dict:
    """{command id: prose signature} for lite.check_steps."""
    return catalog()["commands"]


def step_files_here(ident: str, params, base: Path) -> tuple[str | None, list[Path]]:
    """What lite.step_files can't judge for EffectCraft: (why the step writes files, or None; existing files
    a reading step names by a bare name). A non-reading step's folder=, outputDir=, footageDir=... writes
    into that folder whatever it is called (project.move's folder is a folder of the project); a path=,
    projectPath=, output=... value with a file ending (.ecproj, .png...) is a file it writes or changes.
    Then, whatever its params, a step in WRITES (scripts, helpers, EffectCraft's own files and settings,
    fixed output places) and an edit.purge that empties the disk cache."""
    p = params if isinstance(params, dict) else {}
    doc = schemas().get(ident) if isinstance(schemas().get(ident), str) else ""
    last = lite._words(re.split(r"[.:/]", ident)[-1])
    reading = any(w in lite.READ_VERBS for w in last) or "import" in lite._words(ident) or \
        bool(lite.READ_DOC.search(doc))
    ends = EC_ENDS | set(lite.MEDIA)
    reads: list[Path] = []
    for key in sorted(p):
        folder = bool(FOLDER_KEY.search(key)) and not re.search(rf"\b{re.escape(key)}\??: id\|name", doc)
        if not (folder or lite.PATH_KEYS.search(key)):
            continue
        for v in (p[key] if isinstance(p[key], list) else [p[key]]):
            if not isinstance(v, str) or not v.strip():
                continue
            end = re.search(r"(?<=[^.\s/])\.([A-Za-z][A-Za-z0-9]{0,11})/?$", v)
            named = folder or key in SAVE_KEYS or bool(end and end.group(1).lower() in ends)
            if not named:
                continue
            if not reading:
                what = "a folder the step writes into" if folder else "a file the step would write or change"
                return f"{key}={v} names {what}", []
            for b in (base, Path.cwd()):  # the plan's folder, and the app's own (relative names are read there)
                try:
                    f = (b / Path(v).expanduser()).resolve()
                except (OSError, RuntimeError, ValueError):
                    continue
                if f.is_file() and f not in reads:
                    reads.append(f)
    if ident in WRITES:  # after the params, which name the file or folder more exactly
        return WRITES[ident], []
    if ident == "edit.purge":
        # as the app reads it (checked headless): what= missing or not a string (null, 3, false, a list...)
        # purges "all"; a string is used as given, and only all/memoryAndDisk/disk delete the disk cache files
        what = p.get("what")
        if not isinstance(what, str) or what in PURGE_DISK:
            said = f"what={what}" if isinstance(what, str) else "it also" if "what" not in p else \
                f"what={json.dumps(what)} is read as what=all: it also"
            return f"{said} deletes EffectCraft's disk cache files (what=memory only empties memory)", []
    return None, reads


def check_raw_step(s: dict, chk: Problems, refuse_msg: str, inputs: list | None = None,
                   base: Path | None = None) -> None:
    """One `step` line or `do`: lite.check_steps (refused ids, unknown ids and params, steps that write
    files), then what it can't see for EffectCraft (step_files_here). Existing files reading steps name
    join inputs, which OUT may never be."""
    before = len(chk.items)
    check_steps([s], schemas(), chk, refuse=REFUSE, refuse_msg=refuse_msg, lookup="effectcraft-lite commands WORD",
                inputs=inputs, refuse_writes=True, base=base)
    if len(chk.items) > before or s["id"] not in schemas():
        return
    why, reads = step_files_here(s["id"], s["params"], base or Path.cwd())
    if why:
        chk.add(s["_where"], f'leave out "{s["id"]}": {why}; only OUT is saved, and no other file is changed')
    elif inputs is not None:
        inputs.extend(f for f in reads if f not in inputs)


def key_of(name: str) -> str:
    """Bar Color, bar_color, barcolor -> barcolor (so control names need no spaces or quotes)."""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def effect_guess(name: str) -> str:
    """'; did you mean "Gaussian Blur"?' for a misspelt effect: common effects first, then by prefix,
    then by the closest word of a name ("Blurr" -> the Blur effects), then by spelling."""
    names = list(catalog()["effects"])
    low = name.lower().strip()
    common = [n for n in COMMON_FX if n in catalog()["effects"]]
    pick = [n for n in common + names if n.lower().startswith(low)]
    if not pick:
        words = {w for n in names for w in re.split(r"[\s/&-]+", n.lower()) if w}
        close = difflib.get_close_matches(low, words, n=3, cutoff=0.75)
        pick = [n for n in common + names if any(w in close for w in re.split(r"[\s/&-]+", n.lower()))]
    if not pick:
        pick = difflib.get_close_matches(name, common, n=1, cutoff=0.7) or \
            difflib.get_close_matches(name, names, n=1, cutoff=0.6)
    seen = list(dict.fromkeys(pick))[:3]
    return "; did you mean " + " or ".join(f'"{n}"' for n in seen) + "?" if seen else ""


def find_effect(name: str) -> str | None:
    fx = catalog()["effects"]
    low = name.lower().strip()
    for n, e in fx.items():
        if n.lower() == low or e["id"].lower() == low:
            return n
    return None


# ---------- small parsers ----------

def pair(s, sep=","):
    try:
        parts = [float(v) for v in str(s).split(sep)]
    except ValueError:
        return None
    return parts if len(parts) == 2 else None


def size_wh(s):
    if isinstance(s, (int, float)):
        return [float(s), float(s)]
    return pair(s, "x")


# ---------- the plan ----------

class Plan:
    """Plan lines -> EffectCraft steps. Every problem goes into self.chk; nothing raises."""

    def __init__(self, text: str, base: Path, chk: Problems) -> None:
        self.chk, self.base = chk, base
        self.items = []          # (where, word, arg, opts)
        self.steps: list[dict] = []
        self.layers: dict = {}   # name -> {kind, w, h, start, end, fx}
        self.counts: dict = {}
        self.comp = {"w": 1920, "h": 1080, "fps": 30, "seconds": None, "background": "#000000"}
        self.template = None
        self.transparent = False
        self.still = None
        self.media: dict = {}    # path -> {"size": [w, h], "seconds": s, "type": ...}
        self.item: dict = {}     # path -> its project item's name, unique (two logo.png files from two folders)
        self.inputs: list[Path] = []  # every file the plan reads: media, and existing files reading steps name
        self.stack = 0           # layers in the comp so far (for under=true)
        self.video_under = False
        self.notes: list[str] = []  # warnings printed once the plan has no problems
        for where, line in plan_lines(text):
            opts, rest = settings(" " + line)
            rest = rest.strip()
            word, _, arg = rest.partition(" ")
            self.items.append((where, word.lower(), arg.strip(), opts, line))

    # -- helpers
    def add(self, where, cmd, **params):
        self.steps.append({"_where": where, "command": cmd, "params": params})

    def name_for(self, kind: str, opts: dict, where: str) -> str:
        self.counts[kind] = self.counts.get(kind, 0) + 1
        self.stack += 1
        name = str(opts.get("name") or f"{kind}{self.counts[kind]}")
        if name in self.layers:
            self.chk.add(where, f'there is already a layer named "{name}": give this one another name=')
        return name

    def past_end(self, where, t):
        total = self.comp["seconds"]
        if total and t is not None and t >= total:
            self.chk.add(where, f"at={fmt(t)} is past the end of the {fmt(total)} s video; "
                                f"use a smaller at= or a longer seconds= on the first line")

    def timing(self, where, opts, name):
        """at= / for= -> the layer's start and end (comp seconds)."""
        at = self.chk.number(opts, "at", where, 0, low=0)
        self.past_end(where, at)
        dur = self.chk.number(opts, "for", where, None, low=0.04)
        return at or 0, (at or 0) + dur if dur else None

    def place(self, where, value, kind, w, h, size=0.0):
        """A position name or X,Y -> the layer's [x, y] (text: its baseline)."""
        W, H = self.comp["w"], self.comp["h"]
        if value is None:
            value = "middle"
        xy = pair(value)
        lines = max(1, round(h / size)) if kind == "text" and size else 1
        lift = (lines - 1) * size * LEADING / 2  # the first baseline sits higher in a block of lines
        if xy:
            if kind == "text":  # X,Y is the middle of the text, as for every other layer
                return [xy[0], xy[1] + size * CAP_MID - lift], None
            return xy, None
        v = str(value).lower()
        if v in OFF:
            x, y = {"off-left": (-w / 2 - W * 0.05, H / 2), "off-right": (W + w / 2 + W * 0.05, H / 2),
                    "off-top": (W / 2, -h / 2 - H * 0.05), "off-bottom": (W / 2, H + h / 2 + H * 0.05)}[v]
            if kind == "text":
                y += size * 0.35
            return [x, y], None
        if v not in GRID:
            self.chk.add(where, f'where must be one of: {", ".join(GRID)}, {", ".join(OFF)}, or X,Y '
                                f'(not "{value}"){did_you_mean(v, list(GRID) + list(OFF))}')
            return [W / 2, H / 2], None
        gx, gy = GRID[v]
        mx, my = W * 0.06, H * 0.08
        if kind == "text":
            x = [mx, W / 2, W - mx][gx]
            y = [my + size * 0.8, H / 2 + size * CAP_MID - lift, H - my - 2 * lift][gy]
            return [x, y], ["left", "center", "right"][gx]
        x = [mx + w / 2, W / 2, W - mx - w / 2][gx]
        y = [my + h / 2, H / 2, H - my - h / 2][gy]
        return [x, y], None

    def layer(self, where, name):
        if name in self.layers:
            return self.layers[name]
        names = list(self.layers)
        self.chk.add(where, f'no layer named "{name}"{did_you_mean(name, names)} '
                            f'(layers so far: {", ".join(names) or "none"}; a line can only use layers made above it)')
        return None

    def key(self, where, name, path, a, b, t0, t1, ease):
        self.add(where, "prop.addKey", layer=name, path=path, time=t0, timeBase="comp", value=a)
        self.add(where, "prop.addKey", layer=name, path=path, time=t1, timeBase="comp", value=b)
        if ease == "linear":
            return
        self.add(where, "keys.select", timeBase="comp",
                 keys=[{"layer": name, "path": path, "time": t0}, {"layer": name, "path": path, "time": t1}])
        if ease == "hold":
            self.add(where, "keys.interpolation", interpolation="hold")
        else:
            self.add(where, "keys.easyEase", which={"smooth": "both", "in": "in", "out": "out"}[ease])

    def anim_times(self, where, opts, lay, default_for=1.0):
        at = self.chk.number(opts, "at", where, lay["start"] if lay else 0, low=0)
        if "at" in opts:
            self.past_end(where, at)
        dur = self.chk.number(opts, "for", where, default_for, low=0.02)
        ease = self.chk.choice(opts, "ease", where, EASES, "smooth")
        return at, (at or 0) + (dur or default_for), ease

    # -- static pass: comp/template first, media files
    def prepare(self):
        for where, word, arg, opts, line in self.items:
            if word in ("image", "video"):
                if not arg:
                    self.chk.add(where, f"which file? usage: {USAGE[word]}")
                    continue
                try:
                    p = resolve(arg.strip('"'), self.base, word)
                except Failed as e:
                    self.chk.add(where, str(e))
                    continue
                if p.suffix.lower() not in MEDIA[word]:
                    self.chk.add(where, f"{p.name} is not a {word} EffectCraft reads ({' '.join(MEDIA[word])})")
                self.media[str(p)] = None
                if p not in self.inputs:
                    self.inputs.append(p)
        used: set = set()
        for p in self.media:  # a project item per file, named after it; logo (2).png for a second logo.png
            f, n, k = Path(p), Path(p).name, 2
            while n.lower() in used:
                n, k = f"{f.stem} ({k}){f.suffix}", k + 1
            used.add(n.lower())
            self.item[p] = n
        if self.media:
            self.probe_media()

    def import_steps(self, where: str) -> list[dict]:
        """Each file imported on its own and its item (selected by the import) renamed at once to its unique
        name, so files that share a name stay apart (keyed by name, the second logo.png was the first)."""
        steps = []
        for p, name in self.item.items():
            steps.append({"_where": where, "command": "file.import", "params": {"paths": [p]}})
            steps.append({"_where": where, "command": "project.rename", "params": {"name": name}})
        return steps

    def probe_media(self):
        """Import every file once, in a scratch project, to learn each one's size and length."""
        tmp = STATE / "tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        proj = tmp / f"probe-{os.getpid()}.ecproj"
        steps = "".join(json.dumps({"command": s["command"], "params": s["params"]}) + "\n"
                        for s in self.import_steps("files"))
        try:
            r = json.loads(APP.cli("run", "--commands", "-", "--empty", "--json", "--save-as", str(proj), input=steps))
            info = APP.json("info", str(proj), "--json")
        except (Failed, ValueError) as e:
            self.chk.add("files", f"EffectCraft could not read the files: {e}")
            return
        finally:
            proj.unlink(missing_ok=True)
        results = r.get("result") if isinstance(r, dict) else r
        by_name = {it["name"]: it for it in info["project"]["items"] if it.get("type") != "Composition"}
        for i, p in enumerate(self.media):
            got = results[2 * i].get("result") if isinstance(results, list) and len(results) > 2 * i else None
            it = by_name.get(self.item[p])
            if isinstance(got, dict) and not got.get("items"):
                why = "; ".join(map(str, got.get("errors") or [])) or "it made no item"
                self.chk.add("files", f"EffectCraft could not read {p}: {why}")
            elif it:
                self.media[p] = {"size": it.get("size") or [100, 100], "seconds": it.get("duration") or 0,
                                 "type": it.get("type")}

    # -- the compile
    def build(self) -> list[dict]:
        cat = catalog()
        comp_lines = [i for i in self.items if i[1] in ("comp", "template")]
        self.transparent = any(i[1] == "transparent" for i in self.items)
        self.video_under = any(i[1] == "video" and i[3].get("under", True) is not False for i in self.items)
        if len(comp_lines) > 1:
            self.chk.add(comp_lines[1][0], "only one comp or template line per plan")
        if comp_lines and comp_lines[0] is not self.items[0]:
            self.chk.add(comp_lines[0][0], "put the comp or template line first")
        if comp_lines and comp_lines[0][1] == "template":
            c = comp_lines[0]
            self.template_line(c[0], c[2], c[3])
        else:
            if comp_lines:
                c = comp_lines[0]
                self.comp_line(c[0], c[2], c[3])
            else:
                self.notes.append(f"note: no comp line, so the picture is {self.comp['w']}x{self.comp['h']} at "
                                  f"{fmt(self.comp['fps'])} fps; start the plan with e.g. comp 1080x1920 seconds=5")
        self.prepare()
        ends = []
        for where, word, arg, opts, line in self.items:
            if word in ("comp", "template"):
                continue
            fn = getattr(self, "w_" + word, None)
            if word == "steps":
                fn = self.w_step
            if not fn:
                self.chk.add(where, f'"{word}" is not a plan word{did_you_mean(word, USAGE)}. '
                                    f'Words: {", ".join(USAGE)}')
                continue
            fn(where, arg, opts, line)
        for lay in self.layers.values():
            ends.append(lay["end"] or lay["start"])
        videos = [lay["clip_end"] for lay in self.layers.values() if lay["kind"] == "video" and not lay["extend"]]
        others = [lay["end"] for lay in self.layers.values() if lay["kind"] != "video" and lay["end"]]
        if not self.template:
            secs = self.comp["seconds"] or max([5.0] + [e + 0.5 for e in ends if e])
            if videos and not self.comp["seconds"] and max(videos) >= max(others + [0]):
                secs = max(videos)  # no seconds=: as long as the video, not padded out with black
            bg = self.comp["background"]
            self.steps.insert(0, {"_where": "comp", "command": "comp.new", "params": {
                "name": "Main", "width": self.comp["w"], "height": self.comp["h"], "frameRate": self.comp["fps"],
                "duration": secs, "background": bg}})
        total = self.comp["seconds"] or (self.steps[0]["params"].get("duration") if self.steps else 5)
        for name, lay in self.layers.items():
            if lay["kind"] != "video":
                continue
            if lay["extend"]:
                self.add("comp", "layer.timing", layers=[name], **{"in": lay["start"], "out": lay["end"] or total})
            elif lay["clip_end"] < (lay["end"] or total) - 0.05 or lay["clip_end"] < total - 0.05:
                self.notes.append(f"note: {name} ends at {fmt(lay['clip_end'])} s but the video lasts {fmt(total)} s"
                                  f", so the rest is {'the background' if self.transparent else 'black'}: add loop=true "
                                  f"(repeat it) or hold=true (freeze its last frame) to its line, or a shorter seconds=")
        for name, lay in self.layers.items():
            end = lay["end"]
            if lay["kind"] in ("text", "image", "shape") and end and end < total - 0.1 and not any(
                    o["start"] >= end - 0.05 for n, o in self.layers.items() if n != name):
                self.notes.append(f"note: {name} disappears at {fmt(end)} s (its for=) and nothing replaces it; "
                                  f"the video lasts {fmt(total)} s. Leave out for= to keep it to the end.")
        if self.media:
            first = 1 if self.template is None else next(
                (i + 1 for i, st in enumerate(self.steps) if st["command"] == "templates.create"), 0)
            self.steps[first:first] = self.import_steps("files")
        if self.still is not None and total:  # the comp's real length: seconds=, else what the layers need
            if self.still >= total:
                self.chk.add("still", f"still={fmt(self.still)} is past the end ({fmt(total)} s)")
        return self.steps

    def comp_line(self, where, arg, opts):
        self.chk.keys(opts, ("fps", "seconds", "background"), where, USAGE["comp"])
        wh = size_wh(arg) if arg else [1920, 1080]
        if not wh or not all(16 <= v <= 8192 for v in wh):
            self.chk.add(where, f"usage: {USAGE['comp']}  (e.g. comp 1080x1920 for a vertical video)")
            wh = [1920, 1080]
        self.comp.update(w=int(wh[0]), h=int(wh[1]))
        self.comp["fps"] = self.chk.number(opts, "fps", where, 30, low=1, high=120)
        self.comp["seconds"] = self.chk.number(opts, "seconds", where, None, low=0.1, high=3600)
        self.comp["background"] = self.chk.color(opts, "background", where, "#000000")

    def template_line(self, where, arg, opts):
        temps = catalog()["templates"]
        if arg not in temps:
            self.chk.add(where, f'no template "{arg}"{did_you_mean(arg, temps)}; list them: effectcraft-lite templates')
            return
        t = temps[arg]
        self.template = arg
        self.comp.update(w=t["width"], h=t["height"], fps=t["fps"], seconds=t["seconds"])
        self.add(where, "templates.create", id=arg)
        controls = {key_of(n): (n, c) for n, c in t["controls"].items()}
        for k, v in opts.items():
            if k == "seconds":
                s = self.chk.number(opts, "seconds", where, None, low=0.5, high=600)
                if s:
                    self.comp["seconds"] = s
                    self.add(where, "comp.settings", duration=s)
                continue
            if k in ("background", "scale"):
                continue
            if key_of(k) not in controls:
                names = ", ".join(n.lower().replace(" ", "_") for n in t["controls"])
                self.chk.add(where, f'{arg} has no control "{k}"{did_you_mean(key_of(k), list(controls))} '
                                    f"(its controls: {names})")
                continue
            name, c = controls[key_of(k)]
            if c["type"] == "color":
                if not (isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v)):
                    self.chk.add(where, f"{k} must look like #ff3366, not {json.dumps(v)}")
                    continue
            else:
                v = str(v).replace("\\n", "\n")
            self.add(where, "prop.set", layer=c["layer"], path=c["path"], value=v)
        # its own background: removed for a see-through result or a video underneath
        bg = t.get("background", [])
        if "background" in opts and opts["background"] != "none":
            self.chk.add(where, 'a template takes background=none only (it removes the template\'s backdrop)')
        clear = bool(bg) and (opts.get("background") == "none" or self.transparent or self.video_under)
        if clear:
            self.add(where, "edit.clear", layers=bg)
        elif self.transparent and not bg:
            pass
        keep = [la[0] for la in t.get("layers", []) if la[0] not in bg]
        self.stack = len(keep) + (0 if clear else len(bg))
        if "scale" in opts:
            pct = self.chk.number(opts, "scale", where, 100, low=10, high=400)
            if arg == "text-orbit-3d":
                self.chk.add(where, "text-orbit-3d can't be scaled (it is a 3D camera move); leave out scale=")
            elif pct and pct != 100:
                W, H = self.comp["w"], self.comp["h"]
                corner = TEMPLATE_ANCHOR.get(arg, "middle")
                pt = {"bottom-left": [0, H], "middle": [W / 2, H / 2]}[corner]
                self.add(where, "layer.precompose", layers=keep, name="Template")
                self.add(where, "layer.setTransform", layers=["Template"], prop="anchor", value=pt)
                self.add(where, "layer.setTransform", layers=["Template"], prop="position", value=pt)
                self.add(where, "layer.setTransform", layers=["Template"], prop="scale", value=[pct, pct])
                self.stack = 1 + (0 if clear else len(bg))

    # -- words that make layers
    def w_text(self, where, arg, opts, line):
        self.chk.keys(opts, ("at", "for", "size", "color", "font", "where", "animate", "speed", "outline", "shadow",
                             "glow", "name", "opacity", "on", "with", "blend", "bold"), where, USAGE["text"])
        words = arg.strip().strip('"').replace("\\n", "\n")
        if not words:
            self.chk.add(where, f"what text? usage: {USAGE['text']}")
            return
        name = self.name_for("text", opts, where)
        W, H = self.comp["w"], self.comp["h"]
        size = self.chk.number(opts, "size", where, round(H / 10), low=4, high=2000)
        longest = max(len(ln) for ln in words.split("\n"))
        em = 0.68 if sum(c.isupper() for c in words) > sum(c.islower() for c in words) else 0.56  # measured, Inter
        bold = "bold" in opts and self.chk.flag(opts, "bold", where)
        if bold:
            em *= 1.08
        if size and em * size * longest > 0.92 * W:
            smaller = max(4, int(0.92 * W / (em * longest)))
            if "size" in opts:
                print(f"warning: {where}: size={fmt(size)} would run off the picture; using size={smaller}")
            size = smaller
        size = size or round(H / 10)
        color = self.chk.color(opts, "color", where, "#ffffff")
        font = opts.get("font")
        if font and font not in catalog()["fonts"]:
            self.chk.add(where, f'no font "{font}"{did_you_mean(str(font), catalog()["fonts"])}; '
                                f"list them: effectcraft-lite fonts")
            font = None
        start, end = self.timing(where, opts, name)
        lines = words.count("\n") + 1
        pos, justify = self.place(where, self.on_where(where, opts), "text", em * size * longest, size * lines, size)
        params = {"text": words, "name": name, "size": size, "fill": color, "position": pos,
                  "justify": justify or "center"}
        if font:
            params["font"] = font
        if bold:
            params["style"] = "Bold"
        if "outline" in opts and (oc := self.chk.color(opts, "outline", where)):
            params.update(stroke=oc, applyStroke=True, strokeWidth=max(1, round(size / 24)))
        self.add(where, "layer.newText", **params)
        self.layers[name] = {"kind": "text", "w": em * size * longest, "h": size * lines, "start": start,
                             "end": end, "fx": 0, "size": size,
                             "pos": [pos[0], pos[1] - size * CAP_MID + (lines - 1) * size * LEADING / 2]}
        self.after_layer(where, name, opts, start, end)
        if "animate" in opts:
            a = opts["animate"]
            preset = ANIMATE.get(str(a).lower()) or (a if a in catalog()["presets"] else None)
            if not preset:
                self.chk.add(where, f'animate must be one of: {", ".join(k for k in ANIMATE if k != "fadeup")} (not "{a}")'
                                    f"{did_you_mean(str(a), ANIMATE)}")
            else:
                self.add(where, "time.set", time=start)
                self.add(where, "layer.applyTextPreset", layer=name, preset=preset)
                self.add(where, "time.set", time=0)
                speed = self.chk.number(opts, "speed", where, 1, low=0.1, high=20) or 1
                if speed != 1:
                    self.add(where, "keys.selectAll", layers=[name])
                    self.add(where, "keys.transform", timeScale=round(1 / speed, 4), timeAnchor=start)
                took = ANIMATE_SECONDS.get(preset, 0) / speed
                if end and took and start + took > end:
                    self.notes.append(f"note: {where}: animate={a} takes {fmt(took)} s but the text shows for "
                                      f"{fmt(end - start)} s; add speed= or a longer for=")
        elif "speed" in opts:
            self.chk.add(where, "speed= sets how fast animate= plays; add animate=NAME or leave out speed=")

    def on_where(self, where, opts):
        """on=LAYER: centred on that layer (and moving with it, see after_layer); else where=."""
        if "on" not in opts:
            return opts.get("where")
        if "where" in opts:
            self.chk.add(where, "give on= or where=, not both")
        other = self.layer(where, str(opts["on"]))
        return ",".join(fmt(v) for v in other["pos"]) if other and other.get("pos") else opts.get("where")

    def after_layer(self, where, name, opts, start, end):
        """Timing, opacity, shadow and glow: shared by every layer word."""
        parent = opts.get("with") or opts.get("on")
        if parent is not None and self.layer(where, str(parent)):
            # moves, scales, spins and pulses with that layer from now on
            self.add(where, "layer.setParent", layers=[name], parent=str(parent), compensate=True)
        if start or end:
            self.add(where, "layer.timing", layers=[name], start=start)
            t = {"in": start}
            if end:
                t["out"] = end
            self.add(where, "layer.timing", layers=[name], **t)
        if "opacity" in opts:
            o = self.chk.number(opts, "opacity", where, 100, low=0, high=100)
            self.add(where, "layer.setTransform", layers=[name], prop="opacity", value=o)
        if "shadow" in opts and self.chk.flag(opts, "shadow", where):
            self.add(where, "layer.style.dropShadow", layers=[name])
        if "glow" in opts:
            self.glow(where, name, opts["glow"])
        if "blend" in opts:
            mode = self.blend_mode(where, opts["blend"])
            if mode:
                self.add(where, "layer.setBlendMode", layers=[name], mode=mode)

    def glow(self, where, name, g):
        """glow=true / glow=#66ccff: a soft halo around the layer's shape, drawn behind it so the layer
        itself stays as it is (EffectCraft's Glow on top washes pictures out to white)."""
        if g is False:
            return
        colour = isinstance(g, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", g)
        if g is not True and not colour:
            self.chk.add(where, f"glow must be true or a colour like #66ccff, not {json.dumps(g)}")
            return
        lay = self.layers[name]
        lay["fx"] += 1
        path = f"effects/#{lay['fx']}"
        self.add(where, "effect.apply", effect="Glow", layers=[name])
        vals = {"based": 0, "operation": 1, "radius": max(8, round(self.comp["h"] / 12)), "intensity": 1.5}
        if colour:
            vals.update(colors=1, colorA=g, colorB=g)
        for k, v in vals.items():
            self.add(where, "prop.set", layer=name, path=f"{path}/{k}", value=v)

    def blend_mode(self, where, v):
        mode = {b.lower(): b for b in BLENDS}.get(str(v).lower().replace("-", "").replace(" ", ""))
        if not mode:
            self.chk.add(where, f'blend must be one of: {", ".join(BLENDS)} (not "{v}"){did_you_mean(str(v), BLENDS)}')
        return mode

    def w_shape(self, where, arg, opts, line):
        self.chk.keys(opts, ("size", "color", "where", "outline", "width", "opacity", "at", "for", "name", "shadow",
                             "glow", "blend", "with", "on"), where, USAGE["shape"])
        kind = arg.strip().lower() or "rect"
        kind = SHAPE_ALIASES.get(kind, kind)
        if kind not in SHAPES:
            self.chk.add(where, f'shape must be one of: {", ".join(SHAPES)} (not "{kind}"){did_you_mean(kind, SHAPES)}')
            return
        name = self.name_for("shape", opts, where)
        side = round(self.comp["h"] / 5)
        wh = size_wh(opts.get("size", side))
        if not wh or not all(v > 0 for v in wh):
            self.chk.add(where, f"size must be WxH in pixels (e.g. size=600x80) or one number, not {opts.get('size')}")
            wh = [side, side]
        start, end = self.timing(where, opts, name)
        pos, _ = self.place(where, self.on_where(where, opts), "shape", wh[0], wh[1])
        params = {"kind": kind, "name": name, "size": wh, "fill": self.chk.color(opts, "color", where, "#ffffff"),
                  "position": pos}
        if "outline" in opts and (oc := self.chk.color(opts, "outline", where)):
            params.update(stroke=oc, strokeWidth=self.chk.number(opts, "width", where, 4, low=0.5, high=500))
        self.add(where, "layer.newShape", **params)
        self.layers[name] = {"kind": "shape", "w": wh[0], "h": wh[1], "start": start, "end": end, "fx": 0,
                             "pos": pos}
        self.after_layer(where, name, opts, start, end)

    def w_solid(self, where, arg, opts, line):
        self.chk.keys(opts, ("opacity", "at", "for", "name", "blend"), where, USAGE["solid"])
        color = arg.strip()
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            self.chk.add(where, f"usage: {USAGE['solid']}")
            return
        name = self.name_for("solid", opts, where)
        start, end = self.timing(where, opts, name)
        W, H = self.comp["w"], self.comp["h"]
        self.add(where, "layer.newSolid", name=name, color=color, width=W, height=H)
        self.layers[name] = {"kind": "solid", "w": W, "h": H, "start": start, "end": end, "fx": 0}
        self.after_layer(where, name, opts, start, end)

    def media_layer(self, kind, where, arg, opts):
        self.chk.keys(opts, ("size", "where", "opacity", "at", "for", "name", "shadow", "glow", "blend", "under",
                             "with", "on") + (("loop", "hold") if kind == "video" else ()), where, USAGE[kind])
        under = self.chk.flag(opts, "under", where, kind == "video" and self.template is not None)
        try:
            p = str(resolve(arg.strip('"'), self.base, kind))
        except Failed:
            return  # already reported in prepare()
        info = self.media.get(p)
        if not info:
            return
        name = self.name_for(kind, opts, where)
        W, H = self.comp["w"], self.comp["h"]
        sw, sh = info["size"]
        size = opts.get("size", "fill" if kind == "video" else 40)
        if size == "fit":
            scale = 100 * min(W / sw, H / sh)
        elif size == "fill":
            scale = 100 * max(W / sw, H / sh)
        else:
            pct = self.chk.number({"size": size}, "size", where, 40, low=1, high=400)
            scale = 100 * min(W * (pct or 40) / 100 / sw, H / sh) if pct and pct <= 100 else \
                100 * W * (pct or 40) / 100 / sw
        w, h = sw * scale / 100, sh * scale / 100
        start, end = self.timing(where, opts, name)
        pos, _ = self.place(where, self.on_where(where, opts), kind, w, h)
        item = self.item[p]
        params = {"item": item, "time": start, "position": pos}
        if end:
            params["out"] = end
        if kind == "image":
            total = self.comp["seconds"] or 5
            params["duration"] = (end or max(total, 30)) - start
        if under:
            params["index"] = self.stack  # the bottom of the stack: under everything made so far
        self.add(where, "layer.addItem", **params)
        self.steps[-1]["_rename"] = name
        self.add(where, "layer.setTransform", layers=[name], prop="scale", value=[scale, scale])
        extend = None
        if kind == "video":
            loop, hold = (self.chk.flag(opts, k, where, False) for k in ("loop", "hold"))
            if loop and hold:
                self.chk.add(where, "loop=true or hold=true, not both")
            extend = "loop" if loop else "hold" if hold else None
            if extend:
                # time remapping: holds the last frame past the clip's end; loopOut repeats it
                self.add(where, "layer.enableTimeRemap", layers=[name], value=True)
                if extend == "loop":
                    self.add(where, "prop.setExpression", layer=name, path="timeRemap",
                             expression='loopOut("cycle")')
            elif not end:
                end = start + (info["seconds"] or 0)
        self.layers[name] = {"kind": kind, "w": w, "h": h, "start": start, "end": end, "fx": 0, "scale": scale,
                             "pos": pos, "extend": extend, "clip_end": start + (info.get("seconds") or 0)}
        self.after_layer(where, name, {k: v for k, v in opts.items() if k not in ("at", "for", "under")}, 0, None)

    def w_image(self, where, arg, opts, line):
        if arg:
            self.media_layer("image", where, arg, opts)

    def w_video(self, where, arg, opts, line):
        if arg:
            self.media_layer("video", where, arg, opts)

    # -- words that animate layers
    def target(self, where, arg, usage):
        name, _, rest = arg.strip().partition(" ")
        if not name:
            self.chk.add(where, f"which layer? usage: {usage}")
            return None, None, rest
        return name, self.layer(where, name), rest.strip()

    def w_move(self, where, arg, opts, line):
        self.chk.keys(opts, ("from", "to", "at", "for", "ease"), where, USAGE["move"])
        name, lay, _ = self.target(where, arg, USAGE["move"])
        if not lay:
            return
        if "to" not in opts:
            self.chk.add(where, f"move needs to= ; usage: {USAGE['move']}")
            return
        t0, t1, ease = self.anim_times(where, opts, lay)
        if str(opts.get("from", "")).lower() in ("left", "right", "top", "bottom"):
            side = str(opts["from"]).lower()
            self.chk.add(where, f'from={side} starts inside the picture; did you mean from=off-{side} '
                                f'(slides in from outside)? To start at that edge inside, use X,Y')
            return
        a, _ = self.place(where, opts.get("from", "middle"), lay["kind"], lay["w"], lay["h"], lay.get("size", 0))
        b, _ = self.place(where, opts["to"], lay["kind"], lay["w"], lay["h"], lay.get("size", 0))
        self.key(where, name, "transform/position", a, b, t0, t1, ease)

    def ramp_word(self, where, arg, opts, word, path, low, high, conv):
        self.chk.keys(opts, ("at", "for", "ease"), where, USAGE[word])
        name, lay, rest = self.target(where, arg, USAGE[word])
        if not lay:
            return
        m = RANGE.match(rest)
        if not m:
            self.chk.add(where, f"usage: {USAGE[word]}")
            return
        a, b = float(m.group(1)), float(m.group(2))
        if not (low <= a <= high and low <= b <= high):
            self.chk.add(where, f"{word} values must be from {fmt(low)} to {fmt(high)}")
            return
        t0, t1, ease = self.anim_times(where, opts, lay)
        self.key(where, name, path, conv(a), conv(b), t0, t1, ease)

    def w_scale(self, where, arg, opts, line):
        self.ramp_word(where, arg, opts, "scale", "transform/scale", 0, 10000,
                       lambda v: [v * self.layers.get(arg.split()[0], {}).get("scale", 100) / 100] * 2)

    def w_spin(self, where, arg, opts, line):
        self.ramp_word(where, arg, opts, "spin", "transform/rotation", -36000, 36000, lambda v: v)

    def w_fade(self, where, arg, opts, line):
        self.chk.keys(opts, ("at", "for", "ease"), where, USAGE["fade"])
        name, lay, rest = self.target(where, arg, USAGE["fade"])
        if not lay:
            return
        dur = self.chk.number(opts, "for", where, 0.5, low=0.02) or 0.5
        if rest == "in":
            a, b, t0 = 0, 100, self.chk.number(opts, "at", where, lay["start"], low=0)
        elif rest == "out":
            end = lay["end"] or self.comp["seconds"]
            if not end and "at" not in opts:
                self.chk.add(where, "fade out needs to know when the layer ends: give the layer for=, "
                                    "the comp seconds=, or this line at=")
                return
            end = end or 0
            a, b, t0 = 100, 0, self.chk.number(opts, "at", where, end - dur, low=0)
        elif (m := RANGE.match(rest)) and all(0 <= float(v) <= 100 for v in m.groups()):
            a, b, t0 = float(m.group(1)), float(m.group(2)), self.chk.number(opts, "at", where, lay["start"], low=0)
        else:
            self.chk.add(where, f"usage: {USAGE['fade']}")
            return
        ease = self.chk.choice(opts, "ease", where, EASES, "linear")
        self.key(where, name, "transform/opacity", a, b, t0 or 0, (t0 or 0) + dur, ease)

    def wiggle_expr(self, where, name, lay, opts, speed, amount, default_for=None):
        what = self.chk.choice(opts, "what", where, ("position", "rotation", "scale"), "position")
        expr = f"wiggle({fmt(speed)},{fmt(amount)})"
        if "at" in opts or "for" in opts or default_for:
            t0 = self.chk.number(opts, "at", where, lay["start"], low=0) or 0
            if "at" in opts:
                self.past_end(where, t0)
            t1 = t0 + (self.chk.number(opts, "for", where, default_for or 1, low=0.02) or 1)
            expr = f"(time >= {fmt(t0)} && time < {fmt(t1)}) ? {expr} : value"
        self.add(where, "prop.setExpression", layer=name, path=f"transform/{what}", expression=expr)

    def w_wiggle(self, where, arg, opts, line):
        self.chk.keys(opts, ("speed", "amount", "at", "for", "what"), where, USAGE["wiggle"])
        name, lay, _ = self.target(where, arg, USAGE["wiggle"])
        if not lay:
            return
        speed = self.chk.number(opts, "speed", where, 3, low=0.1, high=60) or 3
        amount = self.chk.number(opts, "amount", where, 20, low=0, high=5000) or 20
        self.wiggle_expr(where, name, lay, opts, speed, amount)

    def w_shake(self, where, arg, opts, line):
        self.chk.keys(opts, ("amount", "at", "for", "speed", "what"), where, USAGE["shake"])
        name, lay, _ = self.target(where, arg, USAGE["shake"])
        if not lay:
            return
        amount = self.chk.number(opts, "amount", where, round(self.comp["h"] / 40), low=0, high=5000) or 20
        speed = self.chk.number(opts, "speed", where, 18, low=0.1, high=60) or 18
        self.wiggle_expr(where, name, lay, opts, speed, amount, default_for=0.4)

    def w_pulse(self, where, arg, opts, line):
        """A repeating heartbeat in size: 100% up to 100+amount% and back, speed times a second."""
        self.chk.keys(opts, ("amount", "speed", "at", "for"), where, USAGE["pulse"])
        name, lay, _ = self.target(where, arg, USAGE["pulse"])
        if not lay:
            return
        amount = self.chk.number(opts, "amount", where, 10, low=1, high=200) or 10
        speed = self.chk.number(opts, "speed", where, 1, low=0.05, high=20) or 1
        t0 = self.chk.number(opts, "at", where, lay["start"], low=0) or 0
        if "at" in opts:
            self.past_end(where, t0)
        beat = f"value * (1 + {fmt(amount / 100)} * (0.5 - 0.5 * Math.cos((time - {fmt(t0)}) * {fmt(2 * speed)} * Math.PI)))"
        if "for" in opts:
            t1 = t0 + (self.chk.number(opts, "for", where, 1, low=0.05) or 1)
            expr = f"(time >= {fmt(t0)} && time < {fmt(t1)}) ? {beat} : value"
        else:
            expr = f"time >= {fmt(t0)} ? {beat} : value"
        self.add(where, "prop.setExpression", layer=name, path="transform/scale", expression=expr)

    def w_slam(self, where, arg, opts, line):
        """Big to normal size fast, a small overshoot below, then settle: an impact."""
        self.chk.keys(opts, ("at", "for", "from"), where, USAGE["slam"])
        name, lay, _ = self.target(where, arg, USAGE["slam"])
        if not lay:
            return
        t0 = self.chk.number(opts, "at", where, lay["start"], low=0) or 0
        self.past_end(where, t0)
        dur = self.chk.number(opts, "for", where, 0.35, low=0.05, high=5) or 0.35
        big = self.chk.number(opts, "from", where, 400, low=101, high=5000) or 400
        base = lay.get("scale", 100) / 100
        path = "transform/scale"
        for t, v in ((t0, big), (t0 + dur * 0.55, 88), (t0 + dur, 100)):
            self.add(where, "prop.addKey", layer=name, path=path, time=round(t, 3), timeBase="comp",
                     value=[v * base, v * base])
        self.add(where, "keys.select", timeBase="comp", keys=[
            {"layer": name, "path": path, "time": round(t0 + dur * 0.55, 3)},
            {"layer": name, "path": path, "time": round(t0 + dur, 3)}])
        self.add(where, "keys.easyEase", which="both")

    def w_blend(self, where, arg, opts, line):
        name, lay, rest = self.target(where, arg, USAGE["blend"])
        if lay and (mode := self.blend_mode(where, rest)):
            self.add(where, "layer.setBlendMode", layers=[name], mode=mode)

    def w_effect(self, where, arg, opts, line):
        fx_name = find_effect(arg)
        if not arg:
            self.chk.add(where, f"which effect? usage: {USAGE['effect']}")
            return
        if not fx_name:
            self.chk.add(where, f'no effect "{arg}"{effect_guess(arg)}; '
                                f"look it up with: effectcraft-lite effects WORD")
            return
        on = opts.get("on") or (list(self.layers)[-1] if self.layers else None)
        if not on:
            self.chk.add(where, "effect needs a layer above it, or on=LAYER")
            return
        lay = self.layer(where, str(on))
        if not lay:
            return
        lay["fx"] += 1
        path = f"effects/#{lay['fx']}"
        self.add(where, "effect.apply", effect=fx_name, layers=[str(on)])
        params = {p["id"]: p for p in catalog()["effects"][fx_name]["params"]}
        by_key = {key_of(p["id"]): p for p in params.values()} | {key_of(p["name"]): p for p in params.values()}
        t0 = self.chk.number(opts, "at", where, lay["start"], low=0) or 0
        t1 = t0 + (self.chk.number(opts, "for", where, 1, low=0.02) or 1)
        self.past_end(where, t0)
        for k, v in opts.items():
            if k in ("on", "at", "for"):
                continue
            p = by_key.get(key_of(k))
            if not p:
                self.chk.add(where, f'{fx_name} has no setting "{k}"{did_you_mean(k, list(params))} '
                                    f'(its settings: {", ".join(params)}; details: effectcraft-lite effects "{fx_name}")')
                continue
            val = self.effect_value(where, fx_name, p, v)
            if val is None:
                continue
            if isinstance(val, tuple):
                self.key(where, str(on), f"{path}/{p['id']}", val[0], val[1], t0, t1, "smooth")
            else:
                self.add(where, "prop.set", layer=str(on), path=f"{path}/{p['id']}", value=val)
        if "repeatEdge" in params and lay["kind"] in ("video", "image", "solid") and \
                not any(key_of(k) == key_of("repeatEdge") for k in opts):
            # a blurred full-frame video otherwise fades to black at its edges
            self.add(where, "prop.set", layer=str(on), path=f"{path}/repeatEdge", value=True)

    def effect_value(self, where, fx, p, v):
        t, label = p["type"], f'{fx} {p["id"]}'
        if t == "scalar":
            m = RANGE.match(str(v)) if isinstance(v, str) else None
            vals = [float(m.group(1)), float(m.group(2))] if m else [v]
            out = []
            for x in vals:
                if isinstance(x, bool) or not isinstance(x, (int, float)):
                    self.chk.add(where, f"{label} must be a number or FROM-TO, not {json.dumps(v)}")
                    return None
                lo, hi = p.get("min"), p.get("max")
                if (lo is not None and x < lo) or (hi is not None and x > hi):
                    self.chk.add(where, f"{label} must be from {fmt(lo)} to {fmt(hi)}, not {fmt(x)}")
                    return None
                ulo, uhi = USUAL.get((fx, p["id"]), (p.get("sliderMin"), p.get("sliderMax")))
                if uhi and x > uhi * (1 if (fx, p["id"]) in USUAL else 2):
                    self.notes.append(f"warning: {where}: {p['id']}={fmt(x)} is far above the usual "
                                      f"{fmt(ulo or 0)}-{fmt(uhi)} for {fx}; it may look broken")
                out.append(x)
            return tuple(out) if len(out) == 2 else out[0]
        if t == "enum":
            opts = {key_of(o["label"]): o["value"] for o in p.get("options", [])}
            if isinstance(v, int) and v in opts.values():
                return v
            if key_of(v) in opts:
                return opts[key_of(v)]
            labels = [o["label"] for o in p.get("options", [])]
            self.chk.add(where, f'{label} must be one of: {", ".join(labels)} (not "{v}"){did_you_mean(str(v), labels)}')
            return None
        if t == "bool":
            if isinstance(v, bool):
                return v
            self.chk.add(where, f"{label} must be true or false")
            return None
        if t == "color":
            if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v):
                return v
            self.chk.add(where, f"{label} must look like #ff3366, not {json.dumps(v)}")
            return None
        if t in ("vec2", "vec3"):
            xy = pair(v)
            if not xy:
                self.chk.add(where, f"{label} must be X,Y (e.g. 960,540), not {json.dumps(v)}")
                return None
            return xy
        if t == "layer":
            if str(v) not in self.layers:
                self.chk.add(where, f'{label} needs a layer name{did_you_mean(str(v), self.layers)}')
                return None
            return str(v)
        return str(v)

    def w_transparent(self, where, arg, opts, line):
        self.transparent = True

    def w_still(self, where, arg, opts, line):
        try:
            self.still = float(arg) if arg else 0.0
        except ValueError:
            self.chk.add(where, f"usage: {USAGE['still']}")
            return
        if self.still < 0:
            self.chk.add(where, "still must be 0 or more seconds")

    def w_step(self, where, arg, opts, line):
        s = parse_step(where, line.partition(" ")[2], self.chk)
        if not s:
            return
        if s["id"] not in schemas() and re.search(r"export|render|save|output|encode|write", s["id"], re.I):
            self.chk.add(where, f'leave out "{s["id"]}": OUT\'s ending decides the format (.mp4, .mov, .webm, '
                                f'.gif, .png, a folder or .ecproj), and make saves it')
            return
        # a step that writes or changes a file is refused (only OUT is saved); existing files a reading step
        # names (file.import, anim.applyPreset...) join self.inputs, which OUT may never be
        check_raw_step(s, self.chk, "OUT's ending decides how it is saved", self.inputs, self.base)
        self.steps.append({"_where": where, "command": s["id"], "params": s["params"]})


USAGE["still"] = "still SECONDS   (with a .png OUT: which frame to save)"


def fix_renames(steps: list[dict]) -> list[dict]:
    """layer.addItem names the layer after the file; rename it right after to the plan's name."""
    out = []
    for s in steps:
        name = s.pop("_rename", None)
        out.append(s)
        if name:
            out.append({"_where": s["_where"], "command": "layer.rename",
                        "params": {"layer": s["params"]["item"], "name": name}})
    return out


def load_plan(arg: str) -> Plan:
    text, base = read_plan_text(arg, words=set(USAGE))
    chk = Problems()
    plan = Plan(text, base, chk)
    plan.build()
    plan.steps = fix_renames(plan.steps)
    report(chk)
    for n in plan.notes:
        print(n)
    return plan


# ---------- building and rendering ----------

def run_build(plan: Plan, proj: Path) -> None:
    """All steps in one headless EffectCraft; a failure names the plan line."""
    data = "".join(json.dumps({"command": s["command"], "params": s["params"]}) + "\n" for s in plan.steps)
    try:
        APP.cli("run", "--commands", "-", "--empty", "--save-as", str(proj), input=data)
    except Failed as e:
        msg = str(e)
        m = re.search(r"\(step (\d+)\)", msg)
        if m and int(m.group(1)) < len(plan.steps):
            where = plan.steps[int(m.group(1))]["_where"]
            msg = re.sub(r"^effectcraft-cli run: ", "", msg)
            msg = re.sub(r"\s*\(step \d+\)", "", msg)
            print(f"FAILED at {where}: {msg}")
            print("nothing was saved; fix that line and run again.")
            sys.exit(1)
        fail(msg)


def render(proj: Path, dst: Path, transparent: bool, still: float | None, comp_w: int) -> str:
    ext = dst.suffix.lower()
    if dst.is_dir() or str(dst).endswith("/") or not ext:
        dst.mkdir(parents=True, exist_ok=True)
        for old in dst.glob("frame_*.png"):  # only with --replace (choose_out refused it otherwise)
            old.unlink()
        args = ["--out", str(dst / "frame.png"), "--format", "png"] + (["--channels", "rgba"] if transparent else [])
        APP.cli("render", *args, str(proj))
        n = len(list(dst.glob("frame_*.png")))
        return f"saved {dst}/ ({n} PNG frames, frame_00000.png ...)"
    tmp = dst.with_name(f".{dst.stem}.part{ext}")
    if ext == ".png":
        args = ["render-frame", "--time", str(still or 0), "--out", str(tmp)] + (["--transparent"] if transparent else [])
        APP.cli(*args, str(proj))
    else:
        args = ["render", "--out", str(tmp)] + VIDEO_OUT[ext]
        if ext == ".gif" and comp_w > 640:
            args += ["--resolution", fmt(round(640 / comp_w, 3))]
        if transparent and ext == ".mov":
            args = ["render", "--out", str(tmp), "--prores", "4444", "--channels", "rgba"]
        elif transparent and ext == ".webm":
            args += ["--channels", "rgba"]
        APP.cli(*args, str(proj))
    if not tmp.exists():
        fail(f"EffectCraft reported success but wrote no {ext} file")
    tmp.replace(dst)
    return f"saved {dst} ({dst.stat().st_size // 1024} KB)"


def choose_out(plan: "Plan", out: str) -> tuple[Path, bool]:
    """OUT checked before anything runs: never an input, inside home or /tmp (the Flatpak), a known ending,
    see-through only where it is kept, not an existing file unless --replace. Returns (path, is a folder of frames).
    Inputs are every file the plan reads (its media and the existing files its reading steps name), checked
    first, by path and as the same file (a hard link), --replace or not."""
    inputs = [Path(p) for p in plan.inputs]
    seq = out.endswith("/") or Path(out).expanduser().is_dir() or not Path(out).suffix  # a folder: PNG frames
    if seq:
        dst = Path(out).expanduser().resolve()
        if not in_sandbox(dst):
            fail(f"{dst} is outside your home folder and /tmp, where EffectCraft's Flatpak can't write")
        if dst.is_dir() and any(p.name[:6] != "frame_" for p in dst.iterdir()):
            fail(f"{dst} has other files in it: PNG frames go into a new or empty folder")
        # the folder and the old frames render() deletes: never an input; then the folder needs --replace
        guard_outputs([dst, *(dst.glob("frame_*.png") if dst.is_dir() else [])], inputs)
    else:
        guard_outputs([out], inputs)
        dst = out_path(out, inputs, OUT_KINDS)
    if plan.transparent and not seq and dst.suffix.lower() in (".mp4", ".gif"):
        fail(f"transparent can't be kept in {dst.suffix}: save as .mov (ProRes 4444), .webm, .png, "
             "or a folder of PNG frames (a name with no ending)")
    return dst, seq


def cmd_make(plan_arg: str, out: str, check_only=False) -> None:
    plan = load_plan(plan_arg)
    if check_only and not out:
        print(f"ok: {len(plan.steps)} step(s), nothing wrong found (add OUT to check it too)")
        return
    dst, seq = choose_out(plan, out)
    if check_only:
        print(f"ok: {len(plan.steps)} step(s), nothing wrong found; {Path(dst).name} can be saved")
        return
    if plan.still is not None and dst.suffix.lower() != ".png":
        print("note: still= only matters for a .png OUT")
    if plan.still is None and dst.suffix.lower() == ".png" and not seq:
        total = plan.steps[0]["params"].get("duration") or plan.comp["seconds"] or 5
        plan.still = round(total / 2, 2)
        print(f"note: a .png is one frame; using the one at {fmt(plan.still)} s (add a line: still SECONDS)")
    if dst.suffix.lower() == ".ecproj":
        run_build(plan, dst)
        print(f"saved {dst} (open it in EffectCraft, or: effectcraft-lite make PLAN OUT.mp4)")
        return
    tmpdir = STATE / "tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)
    proj = tmpdir / f"build-{os.getpid()}.ecproj"
    try:
        run_build(plan, proj)
        try:
            print(render(proj, dst, plan.transparent, plan.still, plan.comp["w"]))
        except Failed as e:
            fail(f"rendering failed: {e}")
    finally:
        proj.unlink(missing_ok=True)


# ---------- seeing results without vision ----------

def as_project(path: str, tmp: Path) -> tuple[Path, dict]:
    """A .ecproj as is, or a video/picture wrapped in a scratch project; plus its comp facts."""
    try:
        p = resolve(path, Path.cwd(), "FILE")
    except Failed as e:
        fail(str(e))
    kind = "project"
    if p.suffix.lower() != ".ecproj":
        kind = "file"
        proj = tmp / "look.ecproj"
        steps = json.dumps([{"command": "file.import", "params": {"paths": [str(p)]}},
                            {"command": "file.newCompFromSelection", "params": {"duration": 5}}])
        APP.cli("run", "--commands", "-", "--empty", "--save-as", str(proj), input=steps)
        p = proj
    info = APP.json("info", str(p), "--json")
    c = info.get("activeComp") or {}
    if kind == "file":
        items = [it for it in info["project"]["items"] if it.get("type") != "Composition"]
        kind = "picture" if items and items[0].get("type") in ("Image", "Still") else "video"
    return p, {"w": c.get("width"), "h": c.get("height"), "fps": c.get("frameRate"), "seconds": c.get("duration"),
               "name": c.get("name"), "layers": len(c.get("layers", [])), "kind": kind}


def see_through(png: bytes) -> str:
    """'  37% see-through' for a frame with transparent parts, else ''."""
    a = png_alpha(png)
    return f"  {round(100 * a)}% see-through (colours above are over black)" if a and a >= 0.005 else ""


def frame_png(proj: Path, t: float, out: Path, max_side: int | None = None, alpha: bool = False) -> None:
    """One frame; alpha=True keeps see-through parts (for a .mov/.webm/.png file, whose own alpha counts)."""
    args = ["render-frame", "--time", str(t), "--out", str(out)] + (["--transparent"] if alpha else [])
    if max_side:
        args += ["--max-side", str(max_side)]
    APP.cli(*args, str(proj))


def times_ok(ts: list[str], seconds: float) -> list[float]:
    out = []
    for t in ts:
        try:
            v = float(t)
        except ValueError:
            fail(f"{t} is not a time in seconds")
        if v < 0 or (seconds and v > seconds):
            fail(f"{t} s is outside the video (0 to {fmt(seconds)} s)")
        out.append(v)
    return out


def with_tmp(fn):
    STATE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(STATE)) as t:
        return fn(Path(t))


def cmd_info(path: str) -> None:
    def go(tmp):
        proj, c = as_project(path, tmp)
        if c["kind"] == "picture":
            png = tmp / "i.png"
            frame_png(proj, 0, png, 64, alpha=True)
            print(f"{Path(path).name}: {c['w']}x{c['h']} picture{see_through(png.read_bytes())}")
            return
        print(f"{Path(path).name}: {c['w']}x{c['h']}, {fmt(c['seconds'] or 0)} s, {fmt(c['fps'] or 0)} fps")
    with_tmp(go)


def cmd_look(path: str, ts: list[str]) -> None:
    def go(tmp):
        proj, c = as_project(path, tmp)
        if c["kind"] == "picture" and not ts:
            ts.append("0")
        if not ts:
            fail("look needs one or more times in seconds, e.g. look FILE 0.5 2")
        for t in times_ok(ts, c["seconds"]):
            png = tmp / "f.png"
            frame_png(proj, t, png, 480, alpha=c["kind"] != "project")
            data = png.read_bytes()
            w, h, px = decode_png(data)
            describe(f"{fmt(t)} s" if c["kind"] != "picture" else Path(path).name, w, h, px)
            if extra := see_through(data):
                print(extra)
    with_tmp(go)


def cmd_frame(path: str, t: str, out: str) -> None:
    dst = out_path(out, [Path(path).expanduser().resolve()], (".png",))

    def go(tmp):
        proj, c = as_project(path, tmp)
        frame_png(proj, times_ok([t], c["seconds"])[0], dst, alpha=c["kind"] != "project")
        print(f"saved {dst} ({c['w']}x{c['h']}){see_through(dst.read_bytes())}")
    with_tmp(go)


def cmd_sheet(path: str, out: str, count: int) -> None:
    dst = out_path(out, [Path(path).expanduser().resolve()], (".png",))

    def go(tmp):
        proj, c = as_project(path, tmp)
        secs = c["seconds"] or 1
        ts = [secs * (i + 0.5) / count for i in range(count)]
        frames = []
        for i, t in enumerate(ts):
            png = tmp / f"{i}.png"
            frame_png(proj, t, png, 320)
            frames.append(decode_png(png.read_bytes()))
        cols = 4 if count <= 12 else 6
        W, H, px = sheet(frames, cols)
        dst.write_bytes(encode_png(W, H, px))
        print(f"saved {dst} ({count} frames, {cols} per row, left to right):")
        for r in range(0, count, cols):
            print(f"  row {r // cols + 1}: " + ", ".join(f"{fmt(round(t, 2))} s" for t in ts[r:r + cols]))
    with_tmp(go)


# ---------- lookups ----------

def cmd_templates() -> None:
    for tid, t in catalog()["templates"].items():
        ctl = " ".join(f"{n.lower().replace(' ', '_')}=" for n in t["controls"])
        print(f"{tid:15} {t['width']}x{t['height']} {fmt(t['seconds'])} s  {ctl}")
        print(f"{'':15} {t['description']}")
    print('use: template ID control="new text" ...   (colours as #ff3366; later lines can add more layers)')


def cmd_effects(word: str | None) -> None:
    fx = catalog()["effects"]
    exact = find_effect(word) if word else None
    if exact:
        e = fx[exact]
        print(f"{exact} ({e['category']}): effect {exact} on=LAYER SETTING=VALUE")
        for p in e["params"]:
            t = p["type"]
            if t == "scalar":
                rng = f"number {fmt(p['min'])} to {fmt(p['max'])}" if "min" in p and "max" in p else "number"
                usual = f" (usual {fmt(p['sliderMin'])}-{fmt(p['sliderMax'])})" if "sliderMax" in p else ""
                print(f"  {p['id']:22} {rng}{usual}, default {fmt(p['default'])}; FROM-TO animates")
            elif t == "enum":
                print(f"  {p['id']:22} one of: " + ", ".join(o["label"] for o in p.get("options", [])))
            elif t == "color":
                print(f"  {p['id']:22} colour #rrggbb")
            elif t == "bool":
                print(f"  {p['id']:22} true or false, default {str(p['default']).lower()}")
            elif t in ("vec2", "vec3"):
                print(f"  {p['id']:22} X,Y in pixels")
            else:
                print(f"  {p['id']:22} {t}")
        return
    names = [n for n, e in fx.items() if not word or word.lower() in n.lower() or word.lower() in e["category"].lower()]
    if not names:
        fail(f'no effect matches "{word}"{did_you_mean(word, fx)}')
    by_cat: dict = {}
    for n in names:
        by_cat.setdefault(fx[n]["category"], []).append(n)
    for c, ns in sorted(by_cat.items()):
        print(f"{c}: {', '.join(sorted(ns))}")
    print('settings of one: effectcraft-lite effects "Gaussian Blur"')


def cmd_fonts(word: str | None) -> None:
    fonts = [f for f in catalog()["fonts"] if not word or word.lower() in f.lower()]
    print(", ".join(fonts) if fonts else f'no font matches "{word}"')


def cmd_commands(word: str | None) -> None:
    ids = [c for c in catalog()["commands"] if not word or word.lower() in c.lower()]
    if not ids:
        fail(f'no command matches "{word}"')
    print("\n".join(ids))


def cmd_params(ident: str) -> None:
    cmds = catalog()["commands"]
    if ident not in cmds:
        fail(f'no command "{ident}"{did_you_mean(ident, cmds)}')
    print(f"{ident} {cmds[ident] or '{}'}")


# ---------- the open app ----------

def state() -> dict:
    try:
        return json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("the app is not started: run effectcraft-lite start")


class Live:
    def __init__(self) -> None:
        st = state()
        try:
            self.sock = socket.create_connection(("127.0.0.1", st["port"]), timeout=600)
        except OSError:
            fail("the app is not running: run effectcraft-lite start")
        self.file, self.n = self.sock.makefile("r", encoding="utf-8"), 0

    def call(self, method: str, params: dict):
        self.n += 1
        self.sock.sendall((json.dumps({"id": self.n, "method": method, "params": params}) + "\n").encode())
        while True:
            line = self.file.readline()
            if not line:
                fail("the app closed the connection")
            if line.strip():
                break
        r = json.loads(line)
        if not r.get("ok", True) or r.get("error"):
            err = r.get("error")
            raise Failed(err.get("message", json.dumps(err)) if isinstance(err, dict) else str(err))
        return r.get("result")

    def run(self, cmd: str, params: dict):
        return self.call("engine.execute", {"command": cmd, "params": params})


def cmd_start(port: int) -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
        socket.create_connection(("127.0.0.1", st["port"]), timeout=1).close()
        print(f"already running on port {st['port']}")
        return
    except (OSError, ValueError, KeyError):
        pass
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        fail(f"port {port} is busy: pick another with --port N")
    except OSError:
        pass
    STATE.mkdir(parents=True, exist_ok=True)
    log = open(STATE / "app.log", "w")
    run = APP.launch("--control", str(port), "--empty", gui=True)  # the window: effectcraft, any install
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            **detached())
    for _ in range(120):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            (STATE / "state.json").write_text(json.dumps({"port": port, "pid": proc.pid}))
            print(f"EffectCraft is open, remote control on port {port}")
            return
        except OSError:
            if proc.poll() is not None:
                fail(f"EffectCraft stopped at once; see {STATE / 'app.log'}")
            time.sleep(0.5)
    fail(f"EffectCraft did not start in 60 s; see {STATE / 'app.log'}")


def cmd_show(plan_arg: str) -> None:
    plan = load_plan(plan_arg)
    live = Live()
    for s in plan.steps:
        try:
            live.run(s["command"], s["params"])
        except Failed as e:
            fail(f"FAILED at {s['_where']}: {e}")
    print(f"ok: {len(plan.steps)} step(s) built in the open app")


def cmd_do(ident: str, rest: list[str]) -> None:
    chk = Problems()
    s = parse_step("do", " ".join([ident, *rest]), chk)
    if s and s["id"] not in schemas() and re.search(r"export|render|save|output|encode|write", s["id"], re.I):
        chk.add("do", f'leave out "{s["id"]}": effectcraft-lite save OUT renders or saves what the open app has')
    elif s:  # as plan steps: nothing but save OUT writes a file
        check_raw_step(s, chk, "effectcraft-lite save OUT renders or saves what the open app has (quit closes it)")
    report(chk, then="run")
    print(json.dumps(Live().run(s["id"], s["params"]))[:2000])


def cmd_save(out: str) -> None:
    dst = out_path(out, [], OUT_KINDS)
    live = Live()
    if dst.suffix.lower() == ".ecproj":
        live.run("file.saveCopy", {"path": str(dst)})
        print(f"saved {dst}")
        return
    tmpdir = STATE / "tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)
    proj = tmpdir / f"live-{os.getpid()}.ecproj"
    try:
        live.run("file.saveCopy", {"path": str(proj)})
        info = APP.json("info", str(proj), "--json")
        print(render(proj, dst, False, 0, (info.get("activeComp") or {}).get("width") or 1920))
    finally:
        proj.unlink(missing_ok=True)


def cmd_quit() -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("no app was started by effectcraft-lite")
    try:
        Live().call("app.quit", {})
    except (Failed, SystemExit):
        pass
    time.sleep(1)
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
    cmd, args = argv[0], list(argv[1:])
    need = {"make": 2, "check": 1, "info": 1, "look": 1, "frame": 3, "sheet": 2, "templates": 0, "effects": 0,
            "fonts": 0, "commands": 0, "params": 1, "start": 0, "show": 1, "do": 1, "save": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run effectcraft-lite with no arguments for help')
    port = LIVE_PORT
    if "--port" in args:
        i = args.index("--port")
        if i + 1 >= len(args) or not args[i + 1].isdigit():
            fail("--port needs a number")
        port = int(args[i + 1])
        del args[i:i + 2]
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run effectcraft-lite with no arguments for help")
    if cmd == "make":
        args = plan_and_out(args, plan_first=True)  # either order works
    try:
        {"make": lambda: cmd_make(args[0], args[1]),
         "check": lambda: cmd_make(args[0], args[1] if len(args) > 1 else "", check_only=True),
         "info": lambda: cmd_info(args[0]), "look": lambda: cmd_look(args[0], args[1:]),
         "frame": lambda: cmd_frame(*args[:3]),
         "sheet": lambda: cmd_sheet(args[0], args[1], int(args[2]) if len(args) > 2 and args[2].isdigit() else 8),
         "templates": cmd_templates, "effects": lambda: cmd_effects(" ".join(args) or None),
         "fonts": lambda: cmd_fonts(args[0] if args else None),
         "commands": lambda: cmd_commands(args[0] if args else None), "params": lambda: cmd_params(args[0]),
         "start": lambda: cmd_start(port), "show": lambda: cmd_show(args[0]),
         "do": lambda: cmd_do(args[0], args[1:]), "save": lambda: cmd_save(args[0]), "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
