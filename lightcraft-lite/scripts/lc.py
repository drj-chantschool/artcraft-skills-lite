#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a lightcraft/
# app: LightCraft 0.22.0 (84fad67b6)
"""lightcraft-lite: develop photos with LightCraft (ArtCraft's Lightroom) from plain plan lines.

A plan is lines like `look teal-orange`, `exposure 0.5`, `crop 4x5`, `size 1080`; `edit` checks every
line against LightCraft's own lists, runs them in one headless LightCraft and saves OUT.
Run with no arguments for help. Standard library only; lite.py sits next to this file.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lite import detached, end_process  # noqa: E402
from lite import (App, Failed, Problems, check_steps, decode_png, describe, did_you_mean,  # noqa: E402
                  encode_png, fail, fmt, guard_outputs, in_sandbox, out_path, parse_step, plan_lines, read_plan_text,
                  report, resolve, settings, sheet)

APP = App("ai.storyteller.lightcraft", "lightcraft-cli")
STATE = Path(os.environ.get("LIGHTCRAFT_LITE_STATE") or Path.home() / ".cache" / "lightcraft-lite")
LIVE_PORT = 7981  # not LightCraft's usual 7980, so the user's own open app is never driven
KINDS = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".avif", ".jxl", ".psd", ".dng")
FORMAT = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".tif": "tiff", ".tiff": "tiff", ".webp": "webp",
          ".avif": "avif", ".jxl": "jxl", ".psd": "psd", ".dng": "dng"}
PICTURES = KINDS + (".heic", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".orf", ".rw2", ".pef", ".srw", ".gif", ".bmp")

# Short names a model reaches for -> develop control ids (any full id from `controls` works too).
CONTROL_WORDS = {
    "exposure": "light.exposure", "contrast": "light.contrast", "highlights": "light.highlights",
    "shadows": "light.shadows", "whites": "light.whites", "blacks": "light.blacks",
    "saturation": "color.saturation", "vibrance": "color.vibrance", "texture": "effects.texture",
    "clarity": "effects.clarity", "dehaze": "effects.dehaze", "vignette": "vignette.amount",
    "grain": "grain.amount", "sharpen": "detail.sharpenAmount", "noise": "detail.nrLuminance",
    "temp": "wb.temp", "temperature": "wb.temp", "tint": "wb.tint",
}
# Look names shared with photocraft-lite and filmcraft-lite's grade -> LightCraft presets.
LOOKS = {"warm": "lc.warm-glow", "cool": "lc.cool-morning", "vintage": "lc.instant-70s", "fade": "lc.faded-matte",
         "bw": "lc.bw-high-contrast", "noir": "lc.bw-high-contrast", "sepia": "lc.bw-sepia", "vivid": "lc.vivid-pop",
         "teal-orange": "lc.teal-orange", "cinematic": "lc.cinematic", "moody": "lc.moody"}
HINTS = {  # words models reach for -> what to write instead
    "brightness": "use exposure (in stops: exposure 0.5 is brighter, exposure -0.5 darker)",
    "brighten": "use exposure 0.5 (or area ... exposure=0.5 for one part)",
    "darken": "use exposure -0.5 (or area ... exposure=-0.5 for one part)",
    "warmth": "use temp (kelvin: temp 8000 is warmer, temp 5000 cooler) or look warm",
    "warm": "use look warm, or temp 8000", "cool": "use look cool, or temp 5000",
    "sat": "use saturation", "blur": "LightCraft has no blur word; try step lensBlur... (commands lensBlur)",
    "resize": "use size N (long edge) or size WxH", "scale": "use size percent=50",
    "save": "saving is the edit command's OUT, not a plan line", "export": "saving is the edit command's OUT",
    "text": "use watermark TEXT (LightCraft has no other text)", "caption": "use watermark TEXT",
    "blackandwhite": "use bw", "monochrome": "use bw", "grayscale": "use bw", "greyscale": "use bw",
    "vignette-": "use vignette -30", "sharpness": "use sharpen 40", "denoise": "use noise 30",
}
# `step` commands that write or read files at their path params: what they write is guarded like OUT (never
# an input, an existing file only with --replace), what they read counts as an input.
STEP_WRITES = {"curve.exportPresets": ("path",), "keyword.export": ("path",), "mask.exportEffects": ("path",),
               "preset.export": ("path",), "print.exportPdf": ("path",), "print.template.export": ("path",),
               "slideshow.export": ("path",), "slideshow.templates.export": ("path",), "app.export": ("path",),
               "export.contactSheet": ("path",)}
STEP_READS = {"curve.importPresets": ("path", "paths"), "keyword.import": ("path",), "mask.importEffects": ("path", "paths"),
              "preset.import": ("paths",), "profile.import": ("paths",), "print.template.import": ("path",),
              "slideshow.templates.import": ("path",), "photo.autoTagTracklog": ("path",), "library.import": ("paths",),
              "library.importLightroom": ("path",), "library.inspectLightroom": ("path",), "photo.relink": ("path",),
              "library.browse": ("path",)}
# Commands that rename, move or write beside the photo's own file (tested: photo.rename renamed IN on disk,
# photo.saveMetadataToFile wrote IN's .xmp, toggleAutoWriteXmp and xmpPreferences autoWrite=true replaced an
# existing IN.xmp): never in a plan, nothing beside IN is ever changed.
ON_DISK = ("photo.rename", "photo.renamePreview", "photo.moveToFolder", "photo.saveMetadataToFile",
           "photo.convertToDng", "photo.duplicate", "photo.editExternal", "folder.create", "folder.rename",
           "folder.move", "folder.synchronize", "library.toggleAutoWriteXmp", "library.retrySidecars",
           "library.autoImport")


def changes_disk(ident: str, params: dict) -> bool:
    """A step that renames, moves or writes files beside the photo (ON_DISK, a moving import, XMP auto-write)."""
    return ident in ON_DISK or (ident == "library.import" and params.get("mode") == "move") or \
        (ident == "library.xmpPreferences" and params.get("autoWrite") not in (None, False, "false"))
ASPECTS = ("1x1", "4x5", "5x4", "8.5x11", "5x7", "7x5", "2x3", "3x2", "4x3", "3x4", "16x9", "9x16", "16x10",
           "original", "free")
WB = ("asShot", "auto", "daylight", "cloudy", "shade", "tungsten", "fluorescent", "flash")
AREAS = ("center", "top", "bottom", "left", "right")
AREA_VALUES = ("exposure", "contrast", "highlights", "shadows", "whites", "blacks", "temp", "tint", "texture",
               "clarity", "dehaze", "hue", "saturation", "sharpness", "noise")
ANCHORS = {"top-left": "topLeft", "top": "top", "top-right": "topRight", "left": "left", "middle": "center",
           "center": "center", "right": "right", "bottom-left": "bottomLeft", "bottom": "bottom",
           "bottom-right": "bottomRight"}
CHANNELS = ("master", "red", "green", "blue")
GRADES = ("shadows", "midtones", "highlights", "global")

USAGE = {
    "look": "look NAME [strength=0-200]   (names: lightcraft-lite looks)",
    "profile": "profile NAME [amount=0-200]   (names: lightcraft-lite looks)",
    "auto": "auto   (LightCraft's automatic tone)",
    "bw": "bw   (black and white)",
    "wb": "wb " + "|".join(WB) + ", or wb temp=K [tint=N]",
    "crop": "crop 1x1|4x5|16x9|9x16|..., or crop X0,Y0,X1,Y1 (0-1 from the top left) [angle=DEG]",
    "straighten": "straighten DEGREES (-45 to 45), or straighten auto",
    "rotate": "rotate left|right",
    "flip": "flip horizontal|vertical",
    "area": "area center|top|bottom|left|right|X,Y,R [exposure=] [saturation=] ... [invert=true] [size=0-1] "
            "[feather=0-100 (circles)]",
    "heal": "heal X,Y [size=0.03]   (X,Y from 0 to 1, from the top left)",
    "dust": "dust   (find and heal sensor-dust spots)",
    "curve": "curve master|red|green|blue X,Y X,Y ...   (0-1, e.g. curve master 0,0 0.25,0.2 0.75,0.8 1,1)",
    "grade": "grade shadows|midtones|highlights|global HUE(0-360) SAT(0-100) [lum=-100..100]",
    "size": "size LONG_EDGE, or size WxH (exact; crops to that shape), or size percent=50",
    "quality": "quality 1-100",
    "watermark": "watermark TEXT [where=bottom-right] [size=0.035] [opacity=0.7]",
    "metadata": "metadata all|copyright|none",
    "step": "step ID key=value ...   (any LightCraft command: lightcraft-lite commands WORD)",
    "control": "CONTROL VALUE, e.g. exposure 0.5 or grading.shadows.hue 200   (lightcraft-lite controls)",
}

HELP = """lightcraft-lite: edit photos with LightCraft (ArtCraft's Lightroom), checked before anything runs.

  edit IN OUT PLAN       develop IN with the PLAN (a file, or the lines in quotes) and save OUT
                         (.jpg .png .tif .webp .avif .jxl .psd .dng); IN is never changed
  batch FOLDER OUTDIR PLAN [--as jpg]   the same PLAN on every picture in FOLDER (skips done ones)
  check PLAN             report every mistake in a PLAN without running it
  look FILE [FILE...]    describe pictures: size, brightness, average colour, 3x3 colour grid
  looks                  list the looks (presets) and profiles
  looks IN OUT.png [NAME...]   a contact sheet of IN in every look (or the NAMEs), names printed per row
  controls [WORD]        list develop controls with their ranges (WORD filters)
  commands [WORD]        list LightCraft's commands (for `step` lines)
  params ID              one command's parameters
  start [FILE]           open LightCraft with remote control (its own window and library)
  show PLAN              apply a PLAN to the photo open in the started app (no saving)
  do ID [key=value ...]  run one command in the started app
  save OUT               export the open photo from the started app
  quit                   close the app that start opened

Plan lines (one per line; # comments ok):
  look teal-orange            exposure 0.4          contrast 15         crop 4x5
  wb daylight                 area top exposure=-0.8                    size 1080
  grade shadows 200 30        curve master 0,0 0.25,0.2 0.75,0.85 1,1   watermark (c) Ann
  step ID key=value           (any LightCraft command; see: commands WORD)
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


# ---------- what LightCraft offers ----------

_CAT: dict = {}


def catalog() -> dict:
    """Develop controls, presets, profiles and command ids, from LightCraft itself (one process each)."""
    if not _CAT:
        lines = APP.cli("run", "develop.controls", "presets.list", "profiles.list", "export.presets")
        res = {}
        for ln in lines.splitlines():
            if ln.startswith("{"):
                d = json.loads(ln)
                res[d["command"]] = d.get("result")
        _CAT["controls"] = {c["id"]: c for c in res["develop.controls"]}
        _CAT["presets"] = {p["id"]: p for p in res["presets.list"]}
        _CAT["profiles"] = {p["id"]: p for p in res["profiles.list"]}
        _CAT["commands"] = {c["id"]: c.get("params") for c in APP.json("commands", "--json")}
    return _CAT


def preset_id(name: str, table: dict) -> str | None:
    """A preset/profile by id (lc.moody), short id (moody), shared look name (warm) or display name."""
    low = name.lower().strip()
    for cand in (low, "lc." + low, LOOKS.get(low, "")):
        if cand in table:
            return cand
    for pid, p in table.items():
        if p["name"].lower() == low or p["name"].lower().replace(" & ", "-").replace(" ", "-") == low:
            return pid
    return None


def control_id(word: str) -> str | None:
    controls = catalog()["controls"]
    if word in controls:
        return word
    if word.lower() in CONTROL_WORDS:
        return CONTROL_WORDS[word.lower()]
    tails = [c for c in controls if c.split(".")[-1].lower() == word.lower()]
    return tails[0] if len(tails) == 1 else None


def num(s, where, what, chk, low=None, high=None):
    try:
        v = float(s)
        if v != v or v in (float("inf"), float("-inf")):
            raise ValueError
    except (TypeError, ValueError):
        chk.add(where, f"{what} must be a number, not {json.dumps(s)}")
        return None
    if (low is not None and v < low) or (high is not None and v > high):
        chk.add(where, f"{what} must be from {fmt(low)} to {fmt(high)}, not {fmt(v)}")
        return None
    return v


def point(s: str, n: int):
    parts = s.split(",")
    try:
        vals = [float(p) for p in parts]
    except ValueError:
        return None
    return vals if len(vals) == n else None


# ---------- the plan ----------

def compile_plan(text: str, chk: Problems, inputs: list | None = None) -> tuple[list[dict], dict]:
    """Plan lines -> LightCraft steps [{_where, command, params}] and export options. inputs (a list):
    the existing files that reading `step` lines name are added to it, so they are guarded as inputs."""
    cat = catalog()
    steps, export, seen = [], {}, set()
    add = lambda where, cmd, **p: steps.append({"_where": where, "command": cmd, "params": p})  # noqa: E731

    for where, line in plan_lines(text):
        opts, rest = settings(" " + line)
        rest = rest.strip()
        head, _, arg = rest.partition(" ")
        word, arg = head.lower(), arg.strip()
        if not word:
            word, arg = rest.lower(), ""

        def no_opts(allowed=()):
            chk.keys({k: v for k, v in opts.items()}, allowed, where, USAGE.get(word, ""))

        if word == "look":
            no_opts(("strength",))
            pid = preset_id(arg, cat["presets"])
            if not arg:
                chk.add(where, f"which look? usage: {USAGE['look']}")
            elif not pid:
                names = [p.removeprefix("lc.") for p in cat["presets"]] + list(LOOKS)
                chk.add(where, f'no look "{arg}"{did_you_mean(arg, names)}; list them: lightcraft-lite looks')
            else:
                amount = num(opts.get("strength", 100), where, "strength", chk, 0, 200)
                if amount is not None:
                    add(where, "preset.apply", id=pid, amount=amount)
        elif word == "profile":
            no_opts(("amount",))
            pid = preset_id(arg, cat["profiles"])
            if not pid:
                names = [p.removeprefix("lc.") for p in cat["profiles"]]
                chk.add(where, f'no profile "{arg}"{did_you_mean(arg, names)}; list them: lightcraft-lite looks')
            elif (amount := num(opts.get("amount", 100), where, "amount", chk, 0, 200)) is not None:
                add(where, "develop.profile", id=pid, amount=amount)
        elif word in ("auto", "bw", "dust"):
            no_opts()
            if arg:
                chk.add(where, f'"{word}" takes nothing after it; usage: {USAGE[word]}')
            add(where, {"auto": "develop.auto", "bw": "develop.treatment", "dust": "spot.findDust"}[word],
                **({"bw": True} if word == "bw" else {}))
        elif word == "wb":
            no_opts(("temp", "tint"))
            if arg and ("temp" in opts or "tint" in opts):
                chk.add(where, f'"wb {arg}" sets the white balance itself, so temp=/tint= would be ignored: '
                               "write wb temp=K tint=N alone, or drop them")
            elif arg:
                mode = {m.lower(): m for m in WB}.get(arg.lower())
                if not mode:
                    chk.add(where, f'wb must be one of: {", ".join(WB)} (not "{arg}"){did_you_mean(arg, WB)}')
                else:
                    add(where, "develop.wb", mode=mode)
            else:
                t = num(opts.get("temp", 6500), where, "temp", chk, 2000, 50000)
                tint = num(opts.get("tint", 0), where, "tint", chk, -150, 150)
                if "temp" not in opts and "tint" not in opts:
                    chk.add(where, f"usage: {USAGE['wb']}")
                elif t is not None and tint is not None:
                    add(where, "develop.wb", mode="custom", temp=t, tint=tint)
        elif word == "crop":
            no_opts(("angle",))
            rect = point(arg, 4)
            angle = num(opts["angle"], where, "angle", chk, -45, 45) if "angle" in opts else None
            if angle is not None:
                seen.add("turn")
            if rect:
                if not (all(0 <= v <= 1 for v in rect) and rect[0] < rect[2] and rect[1] < rect[3]):
                    chk.add(where, "crop X0,Y0,X1,Y1 are fractions 0-1 of the picture, left/top first "
                                   "(e.g. crop 0.1,0.1,0.9,0.9)")
                else:
                    add(where, "crop.set", rect=rect, **({} if angle is None else {"angle": angle}))
                    seen.add("rect")
            elif re.fullmatch(r"\d+(\.\d+)?x\d+(\.\d+)?", arg) or arg in ("original", "free"):
                # as written: 4x5 is portrait, 16x9 wide
                add(where, "crop.aspect", aspect=arg if arg in ("original", "free") else
                    [float(v) for v in arg.split("x")])
                if angle is not None:  # the shape turned: LightCraft keeps the largest crop of it that fits
                    add(where, "crop.straighten", angle=angle)
            elif "," in arg and " " not in arg:
                chk.add(where, f"crop X0,Y0,X1,Y1 needs 4 numbers, not {len(arg.split(','))}: {USAGE['crop']}")
            elif " " in arg:
                chk.add(where, f'crop takes one shape or one X0,Y0,X1,Y1, not "{arg}" (drop the extra word); '
                               f"usage: {USAGE['crop']}")
            else:
                chk.add(where, f'crop "{arg}"? usage: {USAGE["crop"]}{did_you_mean(arg, ASPECTS)}')
        elif word == "straighten":
            no_opts()
            seen.add("turn")
            if arg == "auto":
                add(where, "crop.autoStraighten")
            elif (a := num(arg, where, "straighten", chk, -45, 45)) is not None:
                add(where, "crop.straighten", angle=a)
        elif word == "rotate":
            no_opts()
            seen.add("turn")
            if arg not in ("left", "right"):
                chk.add(where, f"usage: {USAGE['rotate']}  (for a small tilt: straighten DEGREES)")
            else:
                add(where, "photo.rotateLeft" if arg == "left" else "photo.rotateRight")
        elif word == "flip":
            no_opts()
            if arg not in ("horizontal", "vertical"):
                chk.add(where, f"usage: {USAGE['flip']}")
            else:
                add(where, "photo.flipHorizontal" if arg == "horizontal" else "photo.flipVertical")
        elif word == "area":
            area(where, arg, opts, chk, add)
        elif word == "heal":
            no_opts(("size",))
            pt = point(arg, 2)
            size = num(opts.get("size", 0.03), where, "size", chk, 0.002, 0.5)
            if not pt or not all(0 <= v <= 1 for v in pt):
                chk.add(where, f"usage: {USAGE['heal']}")
            elif size is not None:
                add(where, "spot.add", mode="heal", points=[pt], size=size)
        elif word == "curve":
            no_opts()
            chan, _, pts = arg.partition(" ")
            points = [point(p, 2) for p in pts.split()]
            if chan not in CHANNELS:
                chk.add(where, f'curve channel must be one of: {", ".join(CHANNELS)}; usage: {USAGE["curve"]}')
            elif len(points) < 2 or None in points or not all(0 <= v <= 1 for p in points for v in p):
                chk.add(where, f"curve needs two or more X,Y points from 0 to 1; usage: {USAGE['curve']}")
            else:
                add(where, "develop.curve", channel=chan, points=points)
        elif word == "grade":
            no_opts(("lum",))
            parts = arg.split()
            if len(parts) != 3 or parts[0] not in GRADES:
                chk.add(where, f"usage: {USAGE['grade']}")
            else:
                hue = num(parts[1], where, "hue", chk, 0, 360)
                sat = num(parts[2], where, "saturation", chk, 0, 100)
                vals = {f"grading.{parts[0]}.hue": hue, f"grading.{parts[0]}.sat": sat}
                if "lum" in opts:
                    vals[f"grading.{parts[0]}.lum"] = num(opts["lum"], where, "lum", chk, -100, 100)
                if None not in vals.values():
                    add(where, "develop.set", values=vals)
        elif word == "size":
            no_opts(("percent",))
            if "percent" in opts and arg:
                chk.add(where, f'size takes a size or percent=, not both: write size {arg} or '
                               f'size percent={opts["percent"]}')
            elif "percent" in opts:
                if (p := num(opts["percent"], where, "percent", chk, 1, 400)) is not None:
                    export.update(percent=p, dontEnlarge=False)
            elif m := re.fullmatch(r"(\d+)x(\d+)", arg):
                w, h = int(m.group(1)), int(m.group(2))
                export.update(width=w, height=h, fit="widthHeight", dontEnlarge=False)
                export["_exact"] = (w, h, where)
            elif arg.isdigit():
                export.update(longEdge=int(arg), dontEnlarge=False)
            else:
                chk.add(where, f"usage: {USAGE['size']}")
        elif word == "quality":
            no_opts()
            if (q := num(arg, where, "quality", chk, 1, 100)) is not None:
                export["quality"] = int(q)
        elif word == "watermark":
            no_opts(("where", "size", "opacity"))
            if not arg:
                chk.add(where, f"usage: {USAGE['watermark']}")
            mark = {"text": arg.strip('"')}
            if "where" in opts:
                if opts["where"] not in ANCHORS:
                    chk.add(where, f'where must be one of: {", ".join(ANCHORS)}{did_you_mean(str(opts["where"]), ANCHORS)}')
                else:
                    mark["anchor"] = ANCHORS[opts["where"]]
            if "size" in opts and (s := num(opts["size"], where, "size", chk, 0.005, 0.5)) is not None:
                mark["size"] = s
            if "opacity" in opts and (o := num(opts["opacity"], where, "opacity", chk, 0, 1)) is not None:
                mark["opacity"] = o
            export["watermark"] = mark
        elif word == "metadata":
            no_opts()
            choice = {"all": "all", "copyright": "copyright", "none": "none"}.get(arg)
            if not choice:
                chk.add(where, f"usage: {USAGE['metadata']}")
            else:
                export["metadata"] = choice
        elif word in ("step", "steps"):
            s = parse_step(where, line.partition(" ")[2], chk)
            if s:
                if s["id"] in ("app.export", "export.contactSheet"):
                    chk.add(where, f'leave out "{s["id"]}": OUT\'s ending decides the file, and size/quality lines '
                                   "set the rest")
                elif changes_disk(s["id"], s["params"]):
                    chk.add(where, f'leave out "{s["id"]}": it changes files on disk beside the photo, and '
                                   "lightcraft-lite never changes IN")
                else:
                    check_raw(s, cat["commands"], chk, inputs)
                    steps.append({"_where": where, "command": s["id"], "params": s["params"]})
        elif cid := control_id(head):
            no_opts()
            c = cat["controls"][cid]
            if (v := num(arg, where, head, chk, c["min"], c["max"])) is not None:
                add(where, "develop.set", control=cid, value=v)
        elif word in HINTS:
            chk.add(where, f'"{head}" is not a plan word: {HINTS[word]}')
        else:
            words = list(USAGE) + list(CONTROL_WORDS)
            hint = did_you_mean(head, words + list(cat["controls"]))
            chk.add(where, f'"{head}" is not a plan word{hint}. Words: {", ".join(w for w in USAGE if w != "control")}, '
                           f"or a control such as exposure/contrast/saturation (lightcraft-lite controls)")
    if "_exact" in export:  # size WxH decides the shape: a crop shape line would only round it off
        steps = [s for s in steps if s["command"] != "crop.aspect"]
        # a turn, an exact crop or a raw step can change the picture's shape in ways only LightCraft knows:
        # develop first, then crop that result to exactly WxH (see develop())
        export["_bake"] = bool(seen & {"rect", "turn"}) or any(reshapes(s) for s in steps)
    return steps, export


# Commands that never change the developed picture's size or shape (size WxH crops the source directly).
KEEPS_SIZE = {"preset.apply", "develop.profile", "develop.auto", "develop.treatment", "develop.wb", "develop.curve",
              "mask.add", "mask.invert", "mask.adjust", "spot.add", "spot.findDust", "photo.flipHorizontal",
              "photo.flipVertical"}


def reshapes(step: dict) -> bool:
    """A step that may change the picture's size or shape: a turn, a crop, geometry or lens distortion."""
    cmd, p = step["command"], step.get("params") or {}
    if cmd == "develop.set":
        ids = [p.get("control")] + list(p.get("values") or {})
        return any(isinstance(i, str) and i.startswith(("crop.", "geometry.", "optics.")) for i in ids)
    return cmd not in KEEPS_SIZE


def check_raw(s: dict, commands: dict, chk: Problems, inputs: list | None) -> None:
    """A `step` line's id and params, and what it does to files. The commands this tool knows (STEP_WRITES:
    guarded like OUT; STEP_READS: inputs) keep their own handling; any other step that lite.step_files says
    writes or changes a file is refused, and the existing files a reading step names join the inputs."""
    known = s["id"] in STEP_WRITES or s["id"] in STEP_READS
    check_steps([s], commands, chk, lookup="lightcraft-lite commands WORD", inputs=inputs,
                refuse_writes=not known)


def finish(steps: list[dict], export: dict, src: Path, dst: Path, dims: tuple[int, int] | None = None,
           name: str = "") -> list[dict]:
    """The steps for one picture: an exact-size crop worked out in whole pixels (so 1080x1350 comes
    out 1080x1350, not 1078x1350), a warning when the picture is enlarged a lot, and the export.
    dims: src's size when it is known (a developed picture), else LightCraft reads it."""
    export = dict(export)
    exact = export.pop("_exact", None)
    export.pop("_bake", None)
    sw, sh = dims or picture_dims(src)
    steps = list(steps)
    if exact:
        w, h, where = exact
        from math import gcd
        g = gcd(w, h)
        rw, rh = w // g, h // g
        k = min(sw // rw, sh // rh)
        if k >= 1:
            cw, ch = rw * k, rh * k
            x0, y0 = (sw - cw) // 2, (sh - ch) // 2
            steps.append({"_where": where, "command": "crop.set",
                          "params": {"rect": [x0 / sw, y0 / sh, (x0 + cw) / sw, (y0 + ch) / sh]}})
            sw, sh = cw, ch
        else:
            steps.append({"_where": where, "command": "crop.aspect", "params": {"aspect": [w, h]}})
    target = max(export.get("width", 0), export.get("height", 0), export.get("longEdge", 0))
    if target and target > 2 * max(sw, sh):
        print(f"warning: {name or src.name} is only {sw}x{sh}{' after cropping' if exact else ''}; making it {target} px enlarges it "
              f"{target / max(sw, sh):.1f} times, so it will look soft")
    return steps + [export_step(dst, export)]


def area(where, arg, opts, chk, add):
    """A local adjustment: a soft circle (center, or X,Y,R) or a gradient from an edge to the middle."""
    allowed = AREA_VALUES + ("invert", "size", "feather")
    chk.keys({k: v for k, v in opts.items()}, allowed, where, USAGE["area"])
    vals = {}
    for k in AREA_VALUES:
        if k in opts:
            low, high = (-5, 5) if k == "exposure" else (-100, 100)
            if (v := num(opts[k], where, k, chk, low, high)) is not None:
                vals[k] = v
    if not vals:
        chk.add(where, f"say what to change in the area, e.g. exposure=0.5; usage: {USAGE['area']}")
        return
    size = num(opts.get("size", 0.35), where, "size", chk, 0.02, 1)
    feather = num(opts.get("feather", 50), where, "feather", chk, 0, 100)
    if "invert" in opts and not isinstance(opts["invert"], bool):
        chk.add(where, f'invert must be true or false, not {json.dumps(str(opts["invert"]))}')
    xyr = point(arg, 3)
    if xyr and "size" in opts:
        chk.add(where, "area X,Y,R gives the circle's radius as R: drop size= (size= is for area center and "
                       "the edges)")
        return
    if arg in ("top", "bottom", "left", "right") and "feather" in opts:
        chk.add(where, f"feather= is only for a circle (area center or area X,Y,R); area {arg} is a gradient "
                       "whose softness is how far it reaches: size=")
        return
    if size is None or feather is None:
        return
    if arg == "center" or xyr:
        cx, cy, r = xyr if xyr else (0.5, 0.5, size)
        add(where, "mask.add", kind="radial", center=[cx, cy], rx=r, ry=r, feather=feather)
    elif arg in ("top", "bottom", "left", "right"):
        start = {"top": [0.5, 0], "bottom": [0.5, 1], "left": [0, 0.5], "right": [1, 0.5]}[arg]
        end = {"top": [0.5, size + 0.15], "bottom": [0.5, 0.85 - size], "left": [size + 0.15, 0.5],
               "right": [0.85 - size, 0.5]}[arg]
        add(where, "mask.add", kind="linear", start=start, end=end)
    else:
        chk.add(where, f'area "{arg}"? usage: {USAGE["area"]}')
        return
    if opts.get("invert") is True:
        add(where, "mask.invert")
    add(where, "mask.adjust", values=vals)


# ---------- running LightCraft ----------

class StepFailed(Failed):
    """A step LightCraft refused: the message names its plan line."""


def run_steps(args: list[str], steps: list[dict]) -> list[dict]:
    """Run steps in one headless LightCraft; raise Failed (StepFailed naming the plan line of a step that
    failed), so batch can go on with the next picture."""
    script = "".join(json.dumps({"command": s["command"], "params": s["params"]}) + "\n" for s in steps)
    out = APP.cli("run", *args, "--script", "-", input=script, ok_codes=(0, 1))
    results = [json.loads(ln) for ln in out.splitlines() if ln.startswith("{")]
    for s, r in zip(steps, results):
        if not r.get("ok"):
            raise StepFailed(f"FAILED at {s['_where']}: {r.get('error')}")
    if len(results) < len(steps):
        raise Failed("LightCraft stopped early: " + (out.strip().splitlines() or ["no message"])[-1])
    return results


def run_or_stop(args: list[str], steps: list[dict]) -> list[dict]:
    """run_steps for one job: a failed step stops it, saying which line to fix."""
    try:
        return run_steps(args, steps)
    except StepFailed as e:
        print(e)
        print("nothing was saved; fix that line and run again.")
        sys.exit(1)
    except Failed as e:
        fail(str(e))


def develop(steps: list[dict], export: dict, src: Path, dst: Path) -> dict:
    """Run the plan on src and save dst; the export's result ({width, height...}). size WxH comes out exactly
    WxH: when the plan turns, crops exactly or reshapes the picture (or one run missed the size), the plan
    is developed into a full-size 16-bit TIFF first, and that is cropped to WxH in whole pixels."""
    exact = export.get("_exact")
    if not (exact and export.get("_bake")):
        res = run_steps(["--import", str(src)], finish(steps, export, src, dst))[-1]["result"]
        if not exact or (res.get("width"), res.get("height")) == tuple(exact[:2]):
            return res
    with tempfile.TemporaryDirectory(dir=STATE_TMP()) as t:
        mid = Path(t) / "developed.tif"
        full = {"path": str(mid), "format": "tiff", "longEdge": 0, "bitDepth": 16, "metadata": "all"}
        r = run_steps(["--import", str(src)], [*steps, {"_where": "saving", "command": "app.export",
                                                         "params": full}])[-1]["result"]
        return run_steps(["--import", str(mid)], finish([], export, mid, dst, (int(r["width"]), int(r["height"])),
                                                         src.name))[-1]["result"]


def step_files(steps: list[dict]) -> tuple[list[Path], list[Path]]:
    """The files `step` lines read and write (STEP_READS, STEP_WRITES), relative names from here. Those params
    become the absolute files (LightCraft doesn't expand ~), so the app writes exactly what the guard checked."""
    reads, writes = [], []
    for s in steps:
        cmd, params = s.get("command") or s.get("id"), s.get("params") or {}
        for table, into in ((STEP_READS, reads), (STEP_WRITES, writes)):
            for key in table.get(cmd, ()):
                v = params.get(key)
                files = [Path(f).expanduser().resolve() if isinstance(f, str) and f else f
                         for f in (v if isinstance(v, list) else [v] if v else [])]
                into.extend(f for f in files if isinstance(f, Path))
                if files:
                    files = [str(f) if isinstance(f, Path) else f for f in files]
                    params[key] = files if isinstance(v, list) else files[0]
    return reads, writes


def guard(targets: list[Path], inputs: list[Path], steps: list = ()) -> None:
    """Every file this job writes (OUT and what step lines write), checked before anything is written."""
    reads, writes = step_files(list(steps))
    guard_outputs([*targets, *writes], [*inputs, *reads])


def export_step(dst: Path, export: dict) -> dict:
    p = {"path": str(dst), "format": FORMAT[dst.suffix.lower()], "longEdge": 0, **export}
    if "width" in p or "percent" in p:
        p.pop("longEdge")
    return {"_where": "saving", "command": "app.export", "params": p}


def load_plan(arg: str, inputs: list | None = None) -> tuple[list[dict], dict]:
    """The checked plan; inputs (a list) gains the existing files its reading `step` lines name."""
    text, _ = read_plan_text(arg, words=set(USAGE) | set(CONTROL_WORDS))
    chk = Problems()
    steps, export = compile_plan(text, chk, inputs)
    report(chk)
    return steps, export


def cmd_edit(src: str, out: str, plan: str) -> None:
    try:
        inp = resolve(src, Path.cwd(), "IN")
    except Failed as e:
        fail(str(e))
    inputs = [inp]
    steps, export = load_plan(plan, inputs)
    guard([Path(out)], inputs, steps)
    dst = out_path(out, inputs, KINDS)
    try:
        done = develop(steps, export, inp, dst)
    except StepFailed as e:
        print(e)
        print("nothing was saved; fix that line and run again.")
        sys.exit(1)
    if not dst.exists():
        fail(f"LightCraft reported success but {dst} is not there")
    print(f"saved {dst} ({done['width']}x{done['height']}, {dst.stat().st_size // 1024} KB)")


def cmd_batch(folder: str, outdir: str, plan: str, ext: str) -> None:
    src = Path(folder).expanduser().resolve()
    dst = Path(outdir).expanduser().resolve()
    if not src.is_dir():
        fail(f"no such folder: {src}")
    if src == dst:
        fail("OUTDIR must be a different folder from FOLDER, so no picture is overwritten")
    if not in_sandbox(dst):  # the Flatpak sees its own /var/tmp, /opt...; a native app reaches them all
        fail(f"OUTDIR {dst} is outside your home folder and /tmp, where the app can't write: "
             "pick a folder in your home folder")
    if dst.exists() and not dst.is_dir():
        fail(f"OUTDIR {dst} is a file, not a folder: pick a folder name")
    if "." + ext.lower().lstrip(".") not in KINDS:
        fail(f"--as {ext}? use one of: {' '.join(k.lstrip('.') for k in KINDS)}")
    files = sorted(p for p in src.iterdir() if p.suffix.lower() in PICTURES)
    if not files:
        fail(f"no pictures in {src}")
    inputs = list(files)
    steps, export = load_plan(plan, inputs)
    targets: dict[Path, Path] = {}  # every output, worked out before anything is written
    for f in files:
        target = dst / (f.stem + "." + ext.lower().lstrip("."))
        if target in targets:
            fail(f"{targets[target].name} and {f.name} would both be saved as {target}: rename one of them")
        targets[target] = f
    # done ones are skipped, not replaced; the rest and what step lines write are guarded like OUT
    guard([t for t in targets if not t.exists()], inputs, steps)
    try:
        dst.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dst):  # LightCraft would fail on every picture
            pass
    except OSError as e:
        fail(f"can't write in OUTDIR {dst} ({e.strerror}): pick a folder you can write to")
    made = skipped = 0
    failed = []
    for target, f in targets.items():
        if target.exists():
            skipped += 1
            continue
        try:  # one picture LightCraft can't read (or a step it refuses for it) doesn't stop the rest
            r = develop(steps, export, f, target)
            if not target.is_file():
                raise Failed(f"LightCraft reported success but {target} is not there")
        except Failed as e:
            print(f"error: {f.name}: {e}")
            failed.append(f.name)
            continue
        print(f"saved {target} ({r['width']}x{r['height']})")
        made += 1
    done = f"done: {made} saved, {skipped} already there (delete them to redo)"
    if failed:
        print(f"{done}, {len(failed)} failed: {', '.join(failed)}")
        print("fix or move the failed pictures (each error says why) and run batch again; the saved ones are skipped")
        sys.exit(1)
    print(done)


def cmd_check(plan: str) -> None:
    steps, export = load_plan(plan)
    print(f"ok: {len(steps)} step(s), nothing wrong found")


def thumb(path: Path, tmp: Path, size: int = 240) -> tuple[int, int, list]:
    out = tmp / (path.stem + "-look.png")
    APP.cli("render", str(path), "-o", str(out), "--size", str(size))
    return decode_png(out.read_bytes())


def cmd_look(files: list[str]) -> None:
    with tempfile.TemporaryDirectory(dir=STATE_TMP()) as t:
        for f in files:
            try:
                p = resolve(f, Path.cwd(), "FILE")
                info = picture_size(p)
                w, h, px = thumb(p, Path(t))
            except Failed as e:
                fail(str(e))
            describe(f"{p.name} ({info})", w, h, px)


def picture_dims(p: Path) -> tuple[int, int]:
    out = APP.cli("run", "--import", str(p), "catalog.query")
    for ln in out.splitlines():
        if ln.startswith("{"):
            ph = json.loads(ln)["result"]["photos"][0]
            return int(ph["width"]), int(ph["height"])
    raise Failed(f"LightCraft could not read {p.name}")


def picture_size(p: Path) -> str:
    out = APP.cli("run", "--import", str(p), "catalog.query")
    for ln in out.splitlines():
        if ln.startswith("{"):
            ph = json.loads(ln)["result"]["photos"][0]
            return f"{ph['width']}x{ph['height']} {ph.get('format', '')}".strip()
    return "?"


def STATE_TMP() -> str:
    d = STATE / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def cmd_looks(args: list[str]) -> None:
    cat = catalog()
    if not args:
        groups: dict = {}
        for pid, p in cat["presets"].items():
            groups.setdefault(p["group"], []).append(pid.removeprefix("lc."))
        print("looks (look NAME [strength=0-200]):")
        for g, names in groups.items():
            print(f"  {g}: {', '.join(names)}")
        print("  short names: " + ", ".join(f"{k}={v.removeprefix('lc.')}" for k, v in LOOKS.items()))
        print("profiles (profile NAME [amount=0-200]): " + ", ".join(p.removeprefix("lc.") for p in cat["profiles"]))
        print("see them on your picture: lightcraft-lite looks IN.jpg OUT.png")
        return
    if len(args) < 2:
        fail("usage: looks IN OUT.png [NAME ...]")
    try:
        inp = resolve(args[0], Path.cwd(), "IN")
    except Failed as e:
        fail(str(e))
    guard([Path(args[1])], [inp])
    dst = out_path(args[1], [inp], (".png",))
    names = args[2:] or [p.removeprefix("lc.") for p in cat["presets"]]
    ids = []
    for n in names:
        pid = preset_id(n, cat["presets"])
        if not pid:
            fail(f'no look "{n}"{did_you_mean(n, [p.removeprefix("lc.") for p in cat["presets"]])}')
        ids.append(pid)
    with tempfile.TemporaryDirectory(dir=STATE_TMP()) as t:
        steps = []
        for i, pid in enumerate(ids):
            steps += [{"_where": pid, "command": "develop.reset", "params": {}},
                      {"_where": pid, "command": "preset.apply", "params": {"id": pid}},
                      {"_where": pid, "command": "app.export",
                       "params": {"path": f"{t}/{i:03d}.png", "format": "png", "longEdge": 240}}]
        run_or_stop(["--import", str(inp)], steps)
        frames = [decode_png(Path(f"{t}/{i:03d}.png").read_bytes()) for i in range(len(ids))]
    cols = 6 if len(ids) > 12 else 4 if len(ids) > 4 else len(ids)
    W, H, px = sheet(frames, cols)
    dst.write_bytes(encode_png(W, H, px))
    print(f"saved {dst} ({len(ids)} looks, {cols} per row, left to right):")
    for r in range(0, len(ids), cols):
        print(f"  row {r // cols + 1}: " + ", ".join(p.removeprefix("lc.") for p in ids[r:r + cols]))


def cmd_controls(word: str | None) -> None:
    rows = [c for c in catalog()["controls"].values()
            if not word or word.lower() in c["id"].lower() or word.lower() in c["label"].lower()]
    if not rows:
        fail(f'no control matches "{word}"; run controls with no word to list all')
    short = {v: k for k, v in CONTROL_WORDS.items()}
    for c in rows:
        alias = f"  (or: {short[c['id']]})" if c["id"] in short else ""
        print(f"{c['id']:32} {fmt(c['min'])} to {fmt(c['max'])}, default {fmt(c['default'])}{alias}")


def cmd_commands(word: str | None) -> None:
    cmds = catalog()["commands"]
    ids = [c for c in cmds if not word or word.lower() in c.lower()]
    if not ids:
        fail(f'no command matches "{word}"')
    for c in ids:
        print(c)


def cmd_params(ident: str) -> None:
    cmds = catalog()["commands"]
    if ident not in cmds:
        fail(f'no command "{ident}"{did_you_mean(ident, cmds)}')
    print(f"{ident} {cmds[ident]}")


# ---------- the open app ----------

def live_port() -> int:
    try:
        return json.loads((STATE / "state.json").read_text())["port"]
    except (OSError, ValueError, KeyError):
        fail("the app is not started: run lightcraft-lite start")


def write_state(port: int, pid: int, opened: list[Path]) -> None:
    """The started app: its port, its PID (quit) and the files it has open (save never writes over them)."""
    (STATE / "state.json").write_text(json.dumps({"port": port, "pid": pid, "open": [str(p) for p in opened]}))


def opened() -> list[Path]:
    """The files the started app opened: the start FILE and what do/show lines imported."""
    try:
        return [Path(p) for p in json.loads((STATE / "state.json").read_text()).get("open", [])]
    except (OSError, ValueError, AttributeError):
        return []


def remember(paths: list[Path]) -> None:
    """Add files the open app now reads (a do/show line that imports) to its state."""
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        return
    st["open"] = list(dict.fromkeys([*st.get("open", []), *map(str, paths)]))
    (STATE / "state.json").write_text(json.dumps(st))


def live(args: list[str], script: str | None = None) -> str:
    port = live_port()
    try:
        out = APP.cli("run", "--connect", f"127.0.0.1:{port}", *args, input=script, ok_codes=(0, 1))
    except Failed as e:
        fail(f"{e} (is the app still open? run start)")
    if not any(ln.startswith("{") for ln in out.splitlines()):  # nothing answered: never a silent success
        fail(f"LightCraft is not answering on port {port}: run lightcraft-lite start")
    return out


def cmd_start(file: str | None, port: int) -> None:
    import socket
    import subprocess
    import time
    try:
        p = (STATE / "state.json")
        old = json.loads(p.read_text())["port"]
        socket.create_connection(("127.0.0.1", old), timeout=1).close()
        print(f"already running on port {old}")
        return
    except (OSError, ValueError, KeyError):
        pass
    try:  # something else answers there: the app couldn't listen, and lightcraft-lite would drive that
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        fail(f"port {port} is already in use by another program: pick a free one with --port N "
             f"(e.g. --port {port + 1})")
    except OSError:
        pass
    extra = []
    if file:
        try:
            extra.append(str(resolve(file, Path.cwd(), "FILE")))
        except Failed as e:
            fail(str(e))
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "config").mkdir(exist_ok=True)
    log = open(STATE / "app.log", "w")
    run = APP.launch("--memory", "--no-demo", "--control", str(port), *extra, gui=True,
                     env={"LIGHTCRAFT_CONFIG_DIR": str(STATE / "config")})
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, **detached())
    for _ in range(90):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            write_state(port, proc.pid, [Path(f) for f in extra])
            print(f"LightCraft is open, remote control on port {port}")
            return
        except OSError:
            APP.stopped(proc, STATE / "app.log")  # a native app that died at once
            time.sleep(0.5)
    fail(f"LightCraft did not start in 45 s; see {STATE / 'app.log'}")


def cmd_show(plan: str) -> None:
    inputs = opened()
    steps, export = load_plan(plan, inputs)
    if export:
        print("note: size/quality/watermark/metadata lines only matter when saving (save OUT)")
    guard([], inputs, steps)
    remember([*step_files(steps)[0], *inputs])
    if not steps:
        live_port()
        print("ok: 0 step(s) applied to the open photo")
        return
    script = "".join(json.dumps({"command": s["command"], "params": s["params"]}) + "\n" for s in steps)
    out = live(["--script", "-"], script)
    answers = [ln for ln in out.splitlines() if ln.startswith("{")]
    for s, ln in zip(steps, answers):
        r = json.loads(ln)
        if not r.get("ok"):
            fail(f"FAILED at {s['_where']}: {r.get('error')}")
    if len(answers) < len(steps):
        fail(f"LightCraft stopped answering after {len(answers)} of {len(steps)} step(s): run lightcraft-lite start")
    print(f"ok: {len(steps)} step(s) applied to the open photo")


def cmd_do(ident: str, rest: list[str]) -> None:
    chk = Problems()
    s = parse_step("do", " ".join([ident, *rest]), chk)
    inputs = opened()
    if s and changes_disk(s["id"], s["params"]):
        chk.add("do", f'leave out "{s["id"]}": it changes files on disk beside the photo, and lightcraft-lite '
                      "never changes the files it opened")
    elif s:
        check_raw(s, catalog()["commands"], chk, inputs)
    report(chk, then="run")
    guard([], inputs, [s])
    remember([*step_files([s])[0], *inputs])
    out = live(["--script", "-"], json.dumps({"command": s["id"], "params": s["params"]}) + "\n")
    for ln in out.splitlines():
        if ln.startswith("{"):
            r = json.loads(ln)
            if not r.get("ok"):
                fail(r.get("error"))
            print(json.dumps(r.get("result"))[:2000])


def cmd_save(out: str) -> None:
    # never the file start opened (or one a do/show line imported); LightCraft also refuses its originals
    guard([Path(out)], opened())
    dst = out_path(out, opened(), KINDS)
    script = json.dumps({"command": "app.export", "params": export_step(dst, {})["params"]}) + "\n"
    out_ = live(["--script", "-"], script)
    for ln in out_.splitlines():
        if ln.startswith("{"):
            r = json.loads(ln)
            if not r.get("ok"):
                fail(r.get("error"))
            res = r.get("result") or {}
            if not dst.exists():
                fail(f"LightCraft reported success but {dst} is not there")
            dims = f"{res['width']}x{res['height']}, " if "width" in res else ""
            print(f"saved {dst} ({dims}{dst.stat().st_size // 1024} KB)")


def cmd_quit() -> None:
    import signal
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("no app was started by lightcraft-lite")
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
    need = {"edit": 3, "batch": 3, "check": 1, "look": 1, "looks": 0, "controls": 0, "commands": 0, "params": 1,
            "start": 0, "show": 1, "do": 1, "save": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run lightcraft-lite with no arguments for help')
    port = LIVE_PORT
    if "--port" in args:
        i = args.index("--port")
        port = int(args[i + 1]) if i + 1 < len(args) and args[i + 1].isdigit() else fail("--port needs a number")
        del args[i:i + 2]
    ext = "jpg"
    if "--as" in args:
        i = args.index("--as")
        ext = args[i + 1] if i + 1 < len(args) else fail("--as needs an ending, e.g. --as jpg")
        del args[i:i + 2]
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run lightcraft-lite with no arguments for help")
    try:
        {"edit": lambda: cmd_edit(*args[:3]), "batch": lambda: cmd_batch(*args[:3], ext),
         "check": lambda: cmd_check(args[0]), "look": lambda: cmd_look(args), "looks": lambda: cmd_looks(args),
         "controls": lambda: cmd_controls(args[0] if args else None),
         "commands": lambda: cmd_commands(args[0] if args else None), "params": lambda: cmd_params(args[0]),
         "start": lambda: cmd_start(args[0] if args else None, port), "show": lambda: cmd_show(args[0]),
         "do": lambda: cmd_do(args[0], args[1:]), "save": lambda: cmd_save(args[0]), "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
