#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a texturecraft/
# app: TextureCraft 0.6.1 (34a196190)
"""texturecraft-lite: texture 3D models with TextureCraft (ArtCraft's Substance Painter) from plain plan lines.

A plan is lines like `mesh crate`, `material steel_painted_rust`, `wear edge_wear`, `decal text=DANGER
at=front`, `engine godot`; `make` checks every line against TextureCraft's own lists, runs them in
one headless `texturecraft-cli batch` and saves OUT (a folder of textures, a .glb, a .png preview
or a .tcraft project). Run with no arguments for help. Standard library only; lite.py sits next to
this file.
"""
from __future__ import annotations

import base64
import json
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
from lite import abs_path, detached, end_process  # noqa: E402
from lite import plan_and_out  # noqa: E402
from lite import (App, Control, Failed, Problems, decode_png, describe, did_you_mean, fail, fmt,  # noqa: E402
                  guard_outputs, parse_step, plan_lines, read_plan_text, report, resolve, settings, step_files)
from lite import in_sandbox  # noqa: E402

APP = App("ai.storyteller.texturecraft", "texturecraft-cli")
STATE = Path(os.environ.get("TEXTURECRAFT_LITE_STATE") or Path.home() / ".cache" / "texturecraft-lite")
LIVE_PORT = 7901  # TextureCraft has no control port of its own (--control PORT); this one is ours
BUILTINS = ("crate", "sphere", "cube", "rounded_cube", "cylinder", "torus", "plane", "material_ball", "udim_plane")
MESH_KINDS = (".glb", ".gltf", ".fbx", ".dae", ".usd", ".usda", ".usdc", ".usdz", ".abc", ".obj", ".ply", ".stl")
MESH_OUT = (".glb", ".obj", ".usda", ".usdc", ".usdz")
# a .obj/.usda/.usdc export writes these maps per texture set next to the model (.obj also OUT.mtl)
MESH_MAPS = ("BaseColor", "Roughness", "Metallic", "Normal")
# step lines that may not run: OUT's ending decides what is saved
REFUSE_STEPS = ("file.exportTextures", "file.exportMesh", "file.save", "file.saveAs", "file.saveCopy")
# commands whose path= is a file they write: guarded like OUT (never an input, an existing one needs --replace)
WRITE_STEPS = ("brush.preset.save", "material.save", "material.link.saveSource")
# commands whose path=/mesh=/files=[{path}] is a file they read (the shared check takes "set"/"reimport" for writers)
READ_STEPS = ("resource.import", "material.load", "brush.preset.load", "bake.highPoly.add", "bake.cage.set",
              "bake.skew.set", "file.reimportMesh", "file.importMaterialX", "file.new", "file.open",
              "textureSet.meshMap.import")
# "export" in the name, yet it only lists the names an export would write
NO_FILES = ("export.plan",)
# every other command goes through lite.step_files: one that may write a file is refused
ENGINES = {"godot": "Godot 4 (ORM)", "unity": "Unity Standard (Metallic Smoothness)",
           "unity-hdrp": "Unity HDRP (Mask Map)", "unreal": "Unreal Engine (Packed)",
           "gltf": "glTF PBR Metal Roughness", "blender": "Blender (Principled BSDF)",
           "openpbr": "OpenPBR (separate maps)", "separate": "Separate maps", "maps": "Mesh maps",  # the baked maps (empty before a bake)
           "all": "Document channels + Normal + AO"}
ENGINE_ALIASES = {"ue": "unreal", "ue4": "unreal", "ue5": "unreal", "unreal5": "unreal", "unrealengine": "unreal",
                  "godot4": "godot", "hdrp": "unity-hdrp", "urp": "unity", "gltf2": "gltf", "glb": "gltf"}
WEAR_ALIASES = {"edges": "edge_wear", "edge": "edge_wear", "wear": "edge_wear", "rust": "rust_leaks",
                "dirt": "dirt_cavities", "dust": "dust_top", "moss": "moss_top", "snow": "snow_top",
                "chips": "paint_chips", "scratch": "scratches"}
FORMATS = ("png", "jpg", "tga", "tif", "exr")
GENERATORS = ("edgeWear", "dirt", "thinAreas", "curvature", "ambientOcclusion", "position", "direction")
PROCEDURALS = ("perlin", "noise", "voronoi", "clouds", "grunge", "checker", "gradient", "bricks", "wood", "marble",
               "cells", "stripes", "scratches", "tiles", "weave", "leather")
PROJECTIONS = ("uv", "triplanar", "planar", "spherical", "cylindrical")
# where a decal goes -> camera (yaw, pitch); the decal lands where the view's centre hits the model
SIDES = {"front": (0, 0), "back": (180, 0), "right": (90, 0), "left": (-90, 0), "top": (0, 89), "bottom": (0, -89)}
# a wear mask's look when the plan gives no color: (color, roughness, metallic)
WEAR_LOOKS = [("rust", ("#7a3412", 0.9, 0.0)), ("moss", ("#4a6b2a", 0.95, 0.0)), ("snow", ("#f2f4f7", 0.6, 0.0)),
              ("dust", ("#b8ae9c", 0.95, 0.0)), ("dirt", ("#3b2f20", 1.0, 0.0)), ("grunge", ("#3b2f20", 0.95, 0.0)),
              ("water", ("#5a5246", 0.4, 0.0)), ("finger", ("#6b6258", 0.3, 0.0)), ("sun", ("#d8d2c0", 0.9, 0.0)),
              ("occluded", ("#2a241c", 1.0, 0.0)), ("ambientOcclusion", ("#2a241c", 1.0, 0.0)),
              ("", ("#b8b8b8", 0.35, 1.0))]  # edges, scratches, chips: bare metal showing through

USAGE = {
    "mesh": "mesh crate|sphere|cube|rounded_cube|cylinder|torus|plane|material_ball, or mesh FILE (.glb .obj .fbx "
            "... or a .tcraft) [resolution=1024]",
    "bake": "bake [resolution=1024]   (512-2048; needed by material and wear; added for you when missing)",
    "material": "material NAME [set=NAME]   (names: texturecraft-lite materials)",
    "fill": "fill [color=#rrggbb] [roughness=0-1] [metallic=0-1] [pattern=bricks|tiles|...] [scale=4] "
            "[projection=triplanar] [set=NAME]",
    "wear": "wear MASK [color=#rrggbb] [roughness=0-1] [metallic=0-1] [level=0-1 (generators only)] [set=NAME]   "
            "(masks: texturecraft-lite masks)",
    "decal": "decal FILE.png|text=WORDS at=front|back|left|right|top|bottom [size=0.4] [color=#rrggbb] [font=NAME] "
             "[rotation=DEG]",
    "engine": "engine " + "|".join(ENGINES),
    "size": "size 512|1024|2048|4096   (pixels of each exported texture)",
    "format": "format " + "|".join(FORMATS),
    "camera": "camera [yaw=DEG] [pitch=DEG] [samples=N]   (for a .png preview)",
    "step": "step ID key=value ...   (any TextureCraft command: texturecraft-lite commands WORD)",
}

HELP = """texturecraft-lite: texture 3D models with TextureCraft (ArtCraft's Substance Painter), checked first.

  make PLAN OUT          run the PLAN (a file, or the lines in quotes) and save OUT:
                         a folder (textures for the plan's engine), .glb/.obj/.usdz (textured model),
                         .png (a preview picture) or .tcraft (a project to open in TextureCraft)
  check PLAN             report every mistake in a PLAN without running it
  info FILE              texture sets, size, baked maps, layers, UV problems of a model or project
  look FILE [YAW]        describe a picture (.png texture) or a render of a model: colours, 3x3 grid
  render FILE OUT.png [yaw=] [pitch=] [size=WxH] [samples=N]   a picture of a model or project
  materials [WORD]       material names (smart = already worn and layered)
  masks                  wear masks (smart masks and generators)
  engines                export presets per game engine, and the files each writes
  fonts                  fonts for decal text=
  commands [WORD]        TextureCraft's commands (for `step` lines)
  params ID              one command's parameters
  start [FILE]           open TextureCraft with remote control (its own window)
  show PLAN              apply a PLAN to the project open in the started app
  do ID [key=value ...]  run one command in the started app
  shot OUT.png           a picture of the started app's 3D view
  quit                   close the app that start opened

Plan lines (one per line; # comments ok):
  mesh crate                    material steel_painted_rust       wear edge_wear
  fill color=#2050c0 roughness=0.4 pattern=bricks                 decal text=DANGER at=front color=#ff0000
  engine godot                  size 1024                         step ID key=value
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


# ---------- what TextureCraft offers ----------

_CAT: dict = {}


def tc_json(*args):
    out = APP.cli(*args)
    i = out.find("{") if out.lstrip().startswith("{") else out.find("[")
    try:
        return json.loads(out[i:] if i >= 0 else out)
    except json.JSONDecodeError:
        raise Failed(f"texturecraft-cli did not answer in JSON: {out.strip()[:200]}")


def query(cmd: str):
    return tc_json("run", "builtin:cube", cmd)


def signature_names(sig: str) -> set[str] | None:
    """Parameter names in a signature such as `{layer?, index?} | {layer?, above?: id|null}`: every
    top-level name of every {...} group; None when open-ended (`...any`)."""
    if not sig.startswith("{"):
        return None
    head = re.split(r"\s(?:→|—)\s", sig)[0]
    names: set[str] = set()
    depth, piece = 0, ""
    for ch in head:
        if ch == "{" and depth == 0:
            depth, piece = 1, ""
            continue
        if ch in "{[(":
            depth += 1
        elif ch in "}])":
            depth -= 1
            if depth == 0:
                names |= _piece_names(piece)
                piece = ""
                continue
        if depth == 1 and ch in ",;":
            names |= _piece_names(piece)
            piece = ""
        elif depth >= 1:
            piece += ch if depth == 1 else " "
    if "..." in head or "…" in head:
        return None
    return names


def _piece_names(piece: str) -> set[str]:
    out = set(re.findall(r"\b([A-Za-z_]\w*)\?", piece))
    if m := re.match(r"\s*([A-Za-z_]\w*)\s*(?:$|:|\|)", piece):
        out.add(m.group(1))
    return out


def catalog() -> dict:
    if not _CAT:
        cmds, docs = {}, {}
        for ln in APP.cli("commands").splitlines():
            ident = ln.split(" ")[0]
            if "." in ident:
                cmds.setdefault(ident, ln[ln.index("{"):].strip() if "{" in ln else "")
                docs.setdefault(ident, " ".join(ln[len(ident):].split()))  # title, signature, description
        _CAT["commands"], _CAT["docs"] = cmds, docs
        _CAT["materials"] = {m["id"]: m for m in query("material.list")}
        _CAT["masks"] = {m["id"]: m for m in query("mask.smart.list")}
        _CAT["presets"] = [p["name"] for p in query("export.presets")]
        fonts = query("text.fonts")
        _CAT["fonts"] = {f["family"]: f["styles"] for f in fonts.get("installed", [])}
        for f in fonts.get("builtIn", []):
            _CAT["fonts"].setdefault(f, ["Regular"])
    return _CAT


def by_name(word: str, table: dict) -> str | None:
    """An id from a list of {id, label}: by id, label, or label with _ for spaces."""
    low = word.lower().replace(" ", "_")
    for ident, item in table.items():
        if low in (ident.lower(), item.get("label", "").lower().replace(" ", "_")):
            return ident
    return None


def model_info(src: str) -> dict:
    """{kind, sets: [names], baked: bool} of a builtin, a mesh file or a project."""
    d = tc_json("info", src)
    sets = d.get("textureSets") or []
    if sets and isinstance(sets[0], dict):
        return {"kind": "project", "sets": [s["name"] for s in sets],
                "baked": all(s.get("baked") for s in sets), "res": [s.get("resolution") for s in sets], "raw": d}
    return {"kind": "mesh", "sets": list(sets), "baked": False, "res": [], "raw": d}


# ---------- checks ----------

def num(v, where, what, chk, low, high):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        chk.add(where, f"{what} must be a number from {fmt(low)} to {fmt(high)}, not {json.dumps(v)}")
        return None
    if not low <= v <= high:
        chk.add(where, f"{what} must be from {fmt(low)} to {fmt(high)}, not {fmt(v)}")
        return None
    return v


def color(v, where, what, chk):
    if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        return v
    chk.add(where, f"{what} must look like #ff8800, not {json.dumps(v)}")
    return None


def check_step(where, ident, params, chk, plan) -> bool:
    """A `step`/`do` line: its id and parameter names, and the files it touches. The files it reads go
    into plan.reads (guarded as inputs), the files WRITE_STEPS save into plan.writes (guarded like OUT);
    any other command that may write a file (lite.step_files) is refused."""
    cat = catalog()
    cmds = cat["commands"]
    if ident in REFUSE_STEPS:
        chk.add(where, f'leave out "{ident}": OUT\'s ending decides what is saved (a folder, .glb, .png, .tcraft)')
        return False
    if ident not in cmds:
        chk.add(where, f'no command "{ident}"{did_you_mean(ident, cmds) or "; look it up: texturecraft-lite commands WORD"}')
        return False
    if ident not in WRITE_STEPS + READ_STEPS + NO_FILES:
        files = step_files(ident, params, cat["docs"].get(ident), plan.reads, Path.cwd())
        if files.writes:
            chk.add(where, f'leave out "{ident}": {files.writes}; only OUT is saved, and no other file is changed')
            return False
        plan.reads += [f for f in files.reads if f not in plan.reads]
    names = signature_names(cmds[ident])
    if names and isinstance(params, dict):
        bad = sorted(set(params) - names)
        for k in bad:  # TextureCraft ignores unknown names silently, so they must be caught here
            chk.add(where, f'{ident} has no parameter "{k}"{did_you_mean(k, names)} '
                           f'(its parameters: {", ".join(sorted(names))})')
        if bad:
            return False
    if ident in WRITE_STEPS + READ_STEPS:
        known_files(where, ident, params, plan, chk)
    return True


# ---------- the plan ----------

class Plan:
    def __init__(self) -> None:
        self.mesh = None          # "builtin:crate", a mesh path or a .tcraft path
        self.where_mesh = None
        self.resolution = None
        self.items: list[tuple] = []   # (where, word, arg, opts)
        self.engine = "godot"
        self.size = None
        self.format = "png"
        self.camera = {}
        self.base = Path.cwd()
        self.reads: list[Path] = []    # every file the job reads: mesh, decals, step paths
        self.writes: list[Path] = []   # files step lines save (material.save path=...)


def parse(text: str, base: Path, chk: Problems) -> Plan:
    plan = Plan()
    plan.base = base
    for where, line in plan_lines(text):
        opts, rest = settings(" " + line)
        rest = rest.strip()
        word, _, arg = rest.partition(" ")
        word, arg = word.lower(), arg.strip()
        if word in ("step", "steps"):
            plan.items.append((where, "step", line.partition(" ")[2], {}))
            continue
        if word not in USAGE:
            chk.add(where, f'"{word}" is not a plan word{did_you_mean(word, USAGE)}. Words: {", ".join(USAGE)}')
            continue
        usage = USAGE[word]
        allowed = {"mesh": ("resolution",), "bake": ("resolution",), "material": ("set",),
                   "fill": ("color", "roughness", "metallic", "pattern", "scale", "projection", "set"),
                   "wear": ("color", "roughness", "metallic", "level", "set"),
                   "decal": ("text", "at", "size", "color", "font", "rotation"),
                   "engine": (), "size": (), "format": (), "camera": ("yaw", "pitch", "samples")}[word]
        chk.keys(opts, allowed, where, usage)
        if word == "mesh":
            if plan.mesh:
                chk.add(where, f"only one mesh line (the first is at {plan.where_mesh})")
                continue
            plan.where_mesh = where
            if arg.startswith("builtin:"):
                arg = arg.removeprefix("builtin:")
            if arg in BUILTINS:
                plan.mesh = "builtin:" + arg
            elif not arg:
                chk.add(where, f"which model? usage: {usage}")
            else:
                try:
                    p = find(arg.strip('"'), base, "mesh")
                except Failed as e:
                    near = did_you_mean(arg, BUILTINS)
                    chk.add(where, str(e) + (near if not Path(arg).suffix else "")
                            + ("" if Path(arg).suffix else f"; built-in models: {', '.join(BUILTINS)}"))
                    continue
                if p.suffix.lower() not in MESH_KINDS + (".tcraft",):
                    chk.add(where, f"can't open {p.suffix or 'that'}: use a model ({' '.join(MESH_KINDS)}) or a .tcraft")
                    continue
                plan.mesh = str(p)
                plan.reads.append(p)
            if "resolution" in opts:
                plan.resolution = res_value(opts["resolution"], where, chk, 4096, "resolution")
        elif word == "engine":
            arg = ENGINE_ALIASES.get(arg.lower(), arg)
            if arg not in ENGINES:
                chk.add(where, f'engine must be one of: {", ".join(ENGINES)} (not "{arg}"){did_you_mean(arg, ENGINES)}')
            else:
                plan.engine = arg
        elif word == "size":
            plan.size = res_value(int(arg) if arg.isdigit() else arg, where, chk, 8192)
        elif word == "format":
            if arg not in FORMATS:
                chk.add(where, f'format must be one of: {", ".join(FORMATS)}{did_you_mean(arg, FORMATS)}')
            else:
                plan.format = arg
        elif word == "camera":
            for k, (low, high) in {"yaw": (-360, 360), "pitch": (-89, 89), "samples": (1, 4096)}.items():
                if k in opts and num(opts[k], where, k, chk, low, high) is not None:
                    plan.camera[k] = opts[k]
        else:
            plan.items.append((where, word, arg, opts))
    if not plan.mesh and not plan.where_mesh:
        chk.add("line 1", f"the plan needs a mesh line first: {USAGE['mesh']}")
    return plan


def res_value(v, where, chk, high, what="size"):
    if v not in (128, 256, 512, 1024, 2048, 4096, 8192) or v > high:
        chk.add(where, f"{what} must be a power of two from 128 to {high} (512, 1024, 2048), not {json.dumps(v)}")
        return None
    return v


def compile_plan(plan: Plan, info: dict, chk: Problems) -> list[dict]:
    """The plan's items -> batch steps [{_where, id, params}], every name and value checked."""
    cat = catalog()
    sets = info["sets"]
    steps: list[dict] = []
    add = lambda where, ident, **p: steps.append({"_where": where, "id": ident, "params": p})  # noqa: E731
    res = plan.resolution or (None if info["kind"] == "project" else 1024)
    if res:
        for i in range(len(sets)):
            add(plan.where_mesh, "textureSet.resolution", ts=i, resolution=res)
    needs_bake = any(w in ("material", "wear") for _, w, _, _ in plan.items)
    has_bake = any(w == "bake" for _, w, _, _ in plan.items)
    if needs_bake and not has_bake and not info["baked"]:
        add(plan.where_mesh, "bake.run", ts="all", resolution=min(res or 1024, 1024))

    def targets(where, opts):
        if "set" not in opts:
            return list(range(len(sets)))
        if not sets:  # the model could not be read; its own problem is reported
            return []
        name = str(opts["set"])
        hits = [i for i, s in enumerate(sets) if s.lower() == name.lower()]
        if not hits:
            chk.add(where, f'no texture set "{name}"{did_you_mean(name, sets)} (this model has: {", ".join(sets)})')
        return hits

    for where, word, arg, opts in plan.items:
        if word == "bake":
            want = opts.get("resolution", min(res or 1024, 1024))
            if isinstance(want, int) and want > 2048:
                chk.add(where, "bakes above 2048 make projects of 700 MB and more: bake at 2048 at most "
                               "(textures can still be exported bigger with size)")
                continue
            r = res_value(want, where, chk, 2048, "bake resolution")
            if arg:
                chk.add(where, f'"bake" takes only resolution=; usage: {USAGE["bake"]}')
            if r:
                add(where, "bake.run", ts="all", resolution=r)
        elif word == "material":
            mid = by_name(arg, cat["materials"])
            if not mid:
                chk.add(where, f'no material "{arg}"{did_you_mean(arg, cat["materials"])}; '
                               "list them: texturecraft-lite materials")
                continue
            for i in targets(where, opts):
                add(where, "textureSet.select", ts=i)
                add(where, "material.apply", material=mid, index=10000)
        elif word in ("fill", "wear"):
            fill_layer(where, word, arg, opts, targets(where, opts), add, chk)
        elif word == "decal":
            if p := decal(where, arg, opts, plan.base, add, chk):
                plan.reads.append(p)
        elif word == "step":
            s = parse_step(where, arg, chk)
            if s and check_step(where, s["id"], s["params"], chk, plan):
                steps.append({"_where": where, "id": s["id"], "params": s["params"]})
    return steps


def find(name: str, base: Path, what: str) -> Path:
    """An input file of the plan (lite.resolve), with a plain error for a name the OS can't take."""
    if "\0" in name:
        raise Failed(f"{what}: can't use the file name {json.dumps(name)}: it has a NUL character in it")
    return resolve(name, base, what)


def known_files(where, ident: str, params, plan: Plan, chk: Problems) -> None:
    """The files a READ_STEPS/WRITE_STEPS line reads or writes (path=, mesh=, files=[{path}]), as the app
    sees them: relative to the folder the tool runs in. Other shapes are left for the app to refuse."""
    if not isinstance(params, dict):
        return
    names = [params.get("path"), params.get("mesh")]
    files = params.get("files")
    if isinstance(files, list):
        names += [f.get("path") for f in files if isinstance(f, dict)]
    for n in names:
        if not isinstance(n, str) or not n.strip():
            continue
        try:
            p = (Path.cwd() / Path(n).expanduser()).resolve()
        except (ValueError, OSError, RuntimeError) as e:
            what = "a NUL character" if "\0" in n else str(e)
            chk.add(where, f"can't use the file name {json.dumps(n)}: it has {what} in it")
            continue
        (plan.writes if ident in WRITE_STEPS else plan.reads).append(p)


def fill_layer(where, word, arg, opts, sets, add, chk):
    cat = catalog()
    p, mask = {}, None
    if word == "wear":
        if not arg:
            chk.add(where, f"which wear? usage: {USAGE['wear']}")
            return
        # level= asks for a generator: `wear dirt level=0.3` is the dirt generator, though `wear dirt`
        # alone is short for the smart mask dirt_cavities (WEAR_ALIASES)
        gen = next((g for g in GENERATORS if g.lower() == arg.lower()), None) if "level" in opts else None
        arg = gen or WEAR_ALIASES.get(arg.lower(), arg)
        if arg in GENERATORS:
            mask = ("generator", arg)
        elif mid := by_name(arg, cat["masks"]):
            mask = ("smart", mid)
        else:
            chk.add(where, f'no wear mask "{arg}"{did_you_mean(arg, list(cat["masks"]) + list(GENERATORS))}; '
                           "list them: texturecraft-lite masks")
            return
        look = next(v for k, v in WEAR_LOOKS if k.lower() in mask[1].lower())
        p = {"color": look[0], "roughness": look[1], "metallic": look[2]}
    elif arg:
        chk.add(where, f'"fill" takes only key=value settings; usage: {USAGE["fill"]}')
    if "color" in opts and (c := color(opts["color"], where, "color", chk)):
        p["color"] = c
    for k in ("roughness", "metallic"):
        if k in opts and num(opts[k], where, k, chk, 0, 1) is not None:
            p[k] = opts[k]
    if word == "fill" and not any(k in opts for k in ("color", "roughness", "metallic")):
        chk.add(where, f"say what to fill with, e.g. color=#2050c0; usage: {USAGE['fill']}")
    pattern = opts.get("pattern")
    if pattern is not None and pattern not in PROCEDURALS:
        chk.add(where, f'pattern must be one of: {", ".join(PROCEDURALS)}{did_you_mean(str(pattern), PROCEDURALS)}')
        return
    scale = opts.get("scale", 4)
    if pattern and num(scale, where, "scale", chk, 0.01, 1000) is None:
        return
    proj = opts.get("projection")
    if proj is not None and proj not in PROJECTIONS:
        chk.add(where, f'projection must be one of: {", ".join(PROJECTIONS)}{did_you_mean(str(proj), PROJECTIONS)}')
        return
    level = opts.get("level")
    if level is not None and num(level, where, "level", chk, 0, 1) is None:
        return
    if level is not None and mask and mask[0] == "smart":  # mask.smart.apply takes no level: it would be dropped
        chk.add(where, f'level= works with the generators ({", ".join(GENERATORS)}), not with the smart mask '
                       f'"{mask[1]}", which has its own amount: leave level= out, or use e.g. wear edgeWear level=0.3')
        return
    name = (mask[1] if mask else pattern or "Fill").replace("_", " ").title()
    for i in sets:
        add(where, "textureSet.select", ts=i)
        add(where, "layer.add.fill", name=name, **p)
        add(where, "layer.move", above=None)  # out of a material's folder, to the top
        if proj:
            add(where, "layer.fill.projection", projection=proj)
        if mask and mask[0] == "smart":
            add(where, "mask.add.black")
            add(where, "mask.smart.apply", name=mask[1])
        elif mask:
            add(where, "mask.add.black")
            add(where, "effect.add.generator", generator=mask[1], **({"level": level} if level is not None else {}))
        if pattern:
            add(where, "mask.add.black")
            add(where, "effect.add.fill", target="mask", procedural=pattern, scale=scale)


def decal(where, arg, opts, base, add, chk):
    cat = catalog()
    at = opts.get("at", "front")
    if at not in SIDES:
        chk.add(where, f'at must be one of: {", ".join(SIDES)}{did_you_mean(str(at), SIDES)}')
        return
    size = opts.get("size", 0.4)
    if num(size, where, "size", chk, 0.01, 100) is None:
        return
    if "text" in opts:
        if arg:
            chk.add(where, f'give a picture or text=, not both; usage: {USAGE["decal"]}')
            return
        tp = {"text": str(opts["text"]).replace("\\n", "\n"), "size": 256, "name": f"d{abs(hash(where)) % 10000}"}
        if "color" in opts and (c := color(opts["color"], where, "color", chk)):
            tp["color"] = c
        if "font" in opts:
            if opts["font"] not in cat["fonts"]:
                chk.add(where, f'no font "{opts["font"]}"{did_you_mean(str(opts["font"]), cat["fonts"])}; '
                               "list them: texturecraft-lite fonts")
                return
            tp["font"] = opts["font"]
        add(where, "resource.text", **tp)
        image = f"Text_{tp['name']}.png"
    elif arg:
        if "color" in opts or "font" in opts:
            chk.add(where, "color= and font= are for text= decals; a picture keeps its own colours")
        try:
            p = find(arg.strip('"'), base, "decal")
        except Failed as e:
            chk.add(where, str(e))
            return
        if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff", ".bmp", ".webp", ".exr"):
            chk.add(where, f"a decal must be a picture (.png .jpg ...), not {p.suffix}")
            return
        add(where, "resource.import", path=str(p))
        image = p.name
    else:
        chk.add(where, f"what decal? usage: {USAGE['decal']}")
        return
    yaw, pitch = SIDES[at]
    add(where, "camera.set", yaw=yaw, pitch=pitch)
    dp = {"image": image, "size": size, "viewport": [1280, 800]}
    if "rotation" in opts and num(opts["rotation"], where, "rotation", chk, -360, 360) is not None:
        dp["rotation"] = opts["rotation"]
    add(where, "layer.add.decal", **dp)
    return p if arg else None


# ---------- running ----------

def tmpdir() -> Path:
    d = STATE / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    return d


def run_batch(src: str, steps: list[dict], save: str | None) -> list:
    job = {"open": src, "steps": [{"id": s["id"], "params": s["params"]} for s in steps]}
    if save:
        job["save"] = save
    with tempfile.NamedTemporaryFile("w", suffix=".json", dir=tmpdir(), delete=False) as f:
        json.dump(job, f)
    try:
        out = APP.cli("batch", f.name, ok_codes=(0, 1))
    except Failed as e:
        fail(str(e))
    finally:
        os.unlink(f.name)
    i = out.find("{")
    try:
        res = json.loads(out[i:out.rfind("}") + 1])
    except (json.JSONDecodeError, ValueError):
        fail("TextureCraft did not finish: " + (out.strip().splitlines() or ["no message"])[-1])
    if res.get("failed"):
        bad = res["failed"]
        s = steps[bad["index"]] if bad["index"] < len(steps) else {"_where": "saving", "id": bad.get("id")}
        hint = ""
        if "nothing under that point" in str(bad.get("error")):
            hint = " (the middle of that side of the model is empty, e.g. a ring's hole: use another at= side)"
        print(f"FAILED at {s['_where']} ({s['id']}): {bad.get('error')}{hint}")
        print("nothing was saved; fix that line and run again.")
        sys.exit(1)
    return res.get("results", [])


def load(plan_arg: str) -> tuple[Plan, dict, list[dict]]:
    text, base = read_plan_text(plan_arg, words=set(USAGE) | {"step"})
    chk = Problems()
    plan = parse(text, base, chk)
    info = {"kind": "mesh", "sets": [], "baked": False}
    if plan.mesh:
        try:
            info = model_info(plan.mesh)
        except Failed as e:
            chk.add(plan.where_mesh, f"TextureCraft can't read {plan.mesh}: {e}")
    steps = compile_plan(plan, info, chk)
    report(chk)
    return plan, info, steps


def out_kind(out: str, plan: Plan) -> tuple[Path, str]:
    dst = Path(out).expanduser().resolve()
    if not in_sandbox(dst.parent):
        fail(f"{dst.parent} is outside your home folder and /tmp, where the TextureCraft Flatpak can't write")
    suf = dst.suffix.lower()
    if suf == ".tcraft":
        kind = "project"
    elif suf == ".png":
        kind = "preview"
    elif suf in MESH_OUT:
        kind = "mesh"
    elif not suf:
        kind = "textures"
    else:
        fail(f"can't save {suf}: use a folder (textures), .glb/.obj/.usdz (model), .png (preview) or .tcraft")
    parent = dst if kind == "textures" else dst.parent
    if kind != "textures" and not parent.is_dir():
        fail(f"no such folder: {parent}")
    return dst, kind


def set_prefixes(src: str, planned: list | None = None) -> list[str]:
    """How every texture file of each set starts, as TextureCraft names them: `crate_Lid_`, from the
    export plan's names (`crate_Lid_Normal.png`, or a UV-tiled set's `udim_plane_Plane_Normal.1001.png`;
    map names have no `_`)."""
    if planned is None:
        planned = tc_json("run", src, "export.plan", json.dumps({"preset": ENGINES["unreal"], "ts": "all"}))
    starts = []
    for x in planned:
        name = str(x.get("file", "")) if isinstance(x, dict) else ""
        if name.count("_") >= 2 and (pre := name[:name.rindex("_") + 1]) not in starts:
            starts.append(pre)
    return starts


def safe_name(name: str) -> str:
    """A name as TextureCraft spells it in the files it writes: every character but A-Z a-z 0-9 . - _ becomes _
    (`my box.v2` -> `my_box.v2`, set `red paint#1` -> `red_paint_1`)."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", name)


def project_name(src: str, info: dict) -> str:
    """The project's name, which a .usda/.usdc export starts its textures with (`box_Default_BaseColor.png`
    for box.obj; a .tcraft keeps the name of the model it was made from); a textures folder uses
    another name (export.plan's)."""
    if src.startswith("builtin:"):
        return src.removeprefix("builtin:")
    return str((info.get("raw") or {}).get("project") or Path(src).stem)


def planned_files(plan: Plan, info: dict, dst: Path, kind: str) -> tuple[list[Path], Path | None, list[str]]:
    """Every file `make` will write, as far as it can be known before it runs: (files, folder, name starts).
    The maps a preset writes depend on what the layers fill in (an empty emission map is left out, the
    baked "maps" are not known before the bake), so besides the planned files, anything in `folder` whose
    name has one of the starts is the export's. The export itself goes to a scratch folder and every file
    it really wrote is checked again before it is moved into place (move_outputs)."""
    files, folder, starts = [dst, *plan.writes], None, []
    try:
        if kind == "textures":
            p = {"preset": ENGINES[plan.engine], "ts": "all", "format": plan.format}
            if plan.size:
                p["size"] = plan.size
            planned = tc_json("run", plan.mesh, "export.plan", json.dumps(p))
            files += [dst / x["file"] for x in planned]
            folder, starts = dst, set_prefixes(plan.mesh, planned) or set_prefixes(plan.mesh)
        elif dst.suffix.lower() == ".obj":
            folder = dst.parent
            if safe_name(dst.stem) == dst.stem:
                starts = [f"{dst.stem}_{safe_name(s)}_" for s in info["sets"]]
                files += [dst.with_suffix(".mtl")] + [folder / f"{pre}{m}.png" for pre in starts for m in MESH_MAPS]
            else:  # TextureCraft adds a hash to an OUT name it has to change (`my_out__fed4eda0.mtl`)
                starts = [safe_name(dst.stem) + "_"]
        elif dst.suffix.lower() in (".usda", ".usdc"):
            folder, name = dst.parent, safe_name(project_name(plan.mesh, info))
            starts = [f"{name}_{safe_name(s)}_" for s in info["sets"]]
            files += [folder / f"{pre}{m}.png" for pre in starts for m in MESH_MAPS]
    except Failed as e:
        fail(f"can't tell which files the export writes: {e}")
    return files, folder, starts


def guard(plan: Plan, info: dict, dst: Path, kind: str) -> None:
    """Before anything is written: no file the job writes is one it reads (even with --replace),
    and an existing one needs --replace."""
    files, folder, starts = planned_files(plan, info, dst, kind)
    reads = all_reads(plan, info)
    for i in reads:
        if folder and i.parent == folder and i not in files and (pre := next(
                (s for s in starts if i.name.startswith(s)), None)):
            fail(f"{i} is one of the input files, and OUT writes {pre}* files beside it: "
                 "pick a new name or folder, inputs are never overwritten")
    guard_outputs(files, reads)


def all_reads(plan: Plan, info: dict) -> list[Path]:
    return plan.reads + inputs_of_project(info)


def move_outputs(scratch: Path, final: Path, reads: list[Path]) -> dict[Path, Path]:
    """Every file the export really wrote in `scratch` -> the same name in `final`, checked first: none is
    a file the plan reads (even with --replace), an existing one needs --replace. Nothing is moved when
    one fails. Returns {scratch file: where it went}."""
    made = {f: final / f.relative_to(scratch) for f in sorted(scratch.rglob("*")) if f.is_file()}
    try:
        guard_outputs(list(made.values()), reads)
    except SystemExit:
        print("nothing was saved; pick a new OUT name or folder and run again.")
        raise
    for src, to in made.items():
        to.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, to)
    return made


def inputs_of_project(info: dict) -> list[Path]:
    """Files a .tcraft project points at outside itself (bake high-poly meshes, cage, skew image)."""
    found: list[Path] = []

    def walk(v):
        if isinstance(v, str) and abs_path(v, tilde=False) and "\0" not in v:
            found.append(Path(v).resolve())
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk((info.get("raw") or {}).get("bakeMeshes"))
    return found


def cmd_make(plan_arg: str, out: str) -> None:
    plan, info, steps = load(plan_arg)
    dst, kind = out_kind(out, plan)
    guard(plan, info, dst, kind)
    extra, scratch = [], None
    if kind in ("textures", "mesh"):
        # the export goes to a hidden folder beside OUT, and its files are checked before they are moved:
        # names TextureCraft picks (baked maps, a project's name, a hashed .obj name) can't all be foreseen
        scratch = dst.parent / f".{dst.name}.part-{os.getpid()}"
        scratch.mkdir(parents=True, exist_ok=True)
    try:
        if kind == "textures":
            p = {"dir": str(scratch), "preset": ENGINES[plan.engine], "ts": "all", "format": plan.format}
            if plan.size:
                p["size"] = plan.size
            extra.append({"_where": "saving", "id": "file.exportTextures", "params": p})
        elif kind == "mesh":
            extra.append({"_where": "saving", "id": "file.exportMesh", "params": {"path": str(scratch / dst.name)}})
        save = str(dst) if kind == "project" else None
        tmp_proj = None
        if kind == "preview":
            tmp_proj = tmpdir() / f"preview-{os.getpid()}.tcraft"
            save = str(tmp_proj)
        t0 = time.time()
        res = run_batch(plan.mesh, steps + extra, save)
        took = time.time() - t0
        if kind == "textures":
            files = res[-1].get("files", []) if res else []
            missing = [f for f in files if not Path(f).exists()]
            if not files or missing:
                fail(f"TextureCraft reported success but these files are missing: {missing or 'all'}")
            moved = move_outputs(scratch, dst, all_reads(plan, info))
            files = [moved.get(Path(f).resolve(), Path(f)) for f in files]
            print(f"saved {len(files)} textures in {dst} ({ENGINES[plan.engine]}, {took:.1f} s):")
            for f in files:
                print(f"  {f.name} ({f.stat().st_size // 1024} KB)")
            for w in res[-1].get("warnings", []):
                print(f"warning: {w}")
        elif kind == "mesh":
            if not (scratch / dst.name).exists():
                fail(f"TextureCraft reported success but {dst} is not there")
            move_outputs(scratch, dst.parent, all_reads(plan, info))
            print(f"saved {dst} ({dst.stat().st_size // 1024} KB, textures inside or next to it)")
    finally:
        if scratch:
            shutil.rmtree(scratch, ignore_errors=True)
    if kind == "project":
        if not dst.exists():
            fail(f"TextureCraft reported success but {dst} is not there")
        print(f"saved {dst} ({dst.stat().st_size // (1024 * 1024)} MB; open it in TextureCraft)")
    elif kind == "preview":
        try:
            render_to(str(tmp_proj), dst, plan.camera)
        finally:
            tmp_proj.unlink(missing_ok=True)
    print(f"texture sets: {', '.join(info['sets'])}")


def render_to(src: str, dst: Path, cam: dict, size: str = "960x720") -> None:
    if Path(src).suffix.lower() in MESH_KINDS:
        print("note: a model file renders without its own textures (TextureCraft opens it fresh); "
              "to see the texturing, render the .tcraft project or make a .png from the plan")
    args = ["render", src, str(dst), "--size", size]
    for k in ("yaw", "pitch", "samples"):
        if k in cam:
            args += [f"--{k}", str(cam[k])]
    out = APP.cli(*args)
    if not dst.exists():
        fail(f"TextureCraft did not write {dst}: {out.strip()[:200]}")
    print(f"saved {dst} ({size} preview)")


def cmd_check(plan_arg: str) -> None:
    plan, info, steps = load(plan_arg)
    print(f"ok: {len(steps)} step(s) for {len(info['sets'])} texture set(s) ({', '.join(info['sets'])}); "
          "nothing wrong found")


def model_arg(f: str) -> str:
    if f in BUILTINS:
        return "builtin:" + f
    if f.startswith("builtin:"):
        return f
    try:
        return str(resolve(f, Path.cwd(), "FILE"))
    except Failed as e:
        fail(str(e) + did_you_mean(f, BUILTINS))


def cmd_info(f: str) -> None:
    src = model_arg(f)
    try:
        info = model_info(src)
    except Failed as e:
        fail(str(e))
    d = info["raw"]
    uv = d.get("uv") or {}
    if info["kind"] == "project":
        print(f"project {Path(src).name}: {len(info['sets'])} texture set(s)")
        for s in d["textureSets"]:
            baked = f"baked at {s['baked']['resolution']}" if s.get("baked") else "not baked"
            print(f"  {s['name']}: {s['resolution']} px, {baked}, {s.get('layers', '?')} layer(s)")
    else:
        print(f"model {src.removeprefix('builtin:')}: {d.get('triangles')} triangles, "
              f"{len(info['sets'])} texture set(s): {', '.join(info['sets'])}")
    if uv:
        notes = []
        if uv.get("uvsGenerated"):
            notes.append("it had no UVs, so TextureCraft made some")
        if uv.get("overlapRatio", 0) >= 0.01:
            notes.append(f"{uv['overlapRatio'] * 100:.0f}% of the UVs overlap (paint shows twice there)")
        if uv.get("uvOutOfRange"):
            notes.append(f"{uv['uvOutOfRange']} triangle(s) outside the 0-1 UV square")
        print("UVs: " + ("; ".join(notes + uv.get("warnings", [])) or "fine"))


def cmd_look(f: str, yaw: str | None) -> None:
    p = Path(f).expanduser()
    if p.suffix.lower() == ".png" and p.exists():
        try:
            w, h, px = decode_png(p.read_bytes())
        except Failed as e:
            fail(f"{p.name}: {e}")
        describe(f"{p.name} ({w}x{h})", w, h, px)
        return
    src = model_arg(f)
    out = tmpdir() / f"look-{os.getpid()}.png"
    if Path(src).suffix.lower() in MESH_KINDS:
        print("note: a model file renders without its own textures; look at the .tcraft project or a .png")
    args = ["render", src, str(out), "--size", "480x360"] + (["--yaw", yaw] if yaw else [])
    try:
        APP.cli(*args)
        w, h, px = decode_png(out.read_bytes())
    except Failed as e:
        fail(str(e))
    finally:
        out.unlink(missing_ok=True)
    describe(f"{Path(src).name} rendered" + (f" from yaw {yaw}" if yaw else ""), w, h, px)


def cmd_render(f: str, out: str, rest: list[str]) -> None:
    src = model_arg(f)
    dst = Path(out).expanduser().resolve()
    if dst.suffix.lower() != ".png":
        fail("render writes a .png")
    if not dst.parent.is_dir():
        fail(f"no such folder: {dst.parent}")
    guard_outputs([dst], [] if src.startswith("builtin:") else [src])
    opts, left = settings(" " + " ".join(rest))
    chk = Problems()
    chk.keys(opts, ("yaw", "pitch", "size", "samples"), "render", "render FILE OUT.png [yaw=] [pitch=] [size=WxH] [samples=N]")
    if left.strip():
        chk.add("render", f'"{left.strip()}" is not key=value')
    size = str(opts.pop("size", "960x720"))
    if not re.fullmatch(r"\d{2,5}x\d{2,5}", size):
        chk.add("render", f"size must look like 960x720, not {size}")
    report(chk, then="rendered")
    try:
        render_to(src, dst, opts, size)
    except Failed as e:
        fail(str(e))


def cmd_materials(word: str | None) -> None:
    mats = catalog()["materials"]
    rows = [m for m in mats.values() if not word or word.lower() in m["id"] or word.lower() in m["label"].lower()]
    if not rows:
        fail(f'no material matches "{word}"; run materials with no word to list all')
    smart = [m["id"] for m in rows if m.get("smart")]
    plain = [m["id"] for m in rows if not m.get("smart")]
    if smart:
        print("smart (already layered and worn): " + ", ".join(smart))
    if plain:
        print("plain: " + ", ".join(plain))


def cmd_masks() -> None:
    print("smart masks: " + ", ".join(catalog()["masks"]))
    print("generators (level=0-1): " + ", ".join(GENERATORS))
    print("fill patterns (pattern=): " + ", ".join(PROCEDURALS))


def cmd_engines() -> None:
    for word, preset in ENGINES.items():
        try:
            names = [Path(x["file"]).name for x in query_plan(preset)]
        except Failed:
            names = []
        print(f"{word:11} {preset}: " + ", ".join(names[:8]) + (" ..." if len(names) > 8 else ""))


def query_plan(preset: str):
    return tc_json("run", "builtin:cube", "export.plan", json.dumps({"preset": preset, "ts": 0}))


def cmd_fonts() -> None:
    print(", ".join(sorted(catalog()["fonts"])))


def cmd_commands(word: str | None) -> None:
    ids = [c for c in catalog()["commands"] if not word or word.lower() in c.lower()]
    if not ids:
        fail(f'no command matches "{word}"')
    print("\n".join(ids))


def cmd_params(ident: str) -> None:
    cmds = catalog()["commands"]
    if ident not in cmds:
        fail(f'no command "{ident}"{did_you_mean(ident, cmds)}')
    print(f"{ident} {cmds[ident]}")


# ---------- the open app ----------

class LiveApp:
    """TextureCraft's control channel: JSON lines on 127.0.0.1, `auth` with the token first."""

    def __init__(self) -> None:
        try:
            st = json.loads((STATE / "state.json").read_text())
            token = (STATE / "control.token").read_text().strip()
        except (OSError, ValueError):
            fail("the app is not started: run texturecraft-lite start")
        try:
            self.sock = socket.create_connection(("127.0.0.1", st["port"]), timeout=600)
        except OSError:
            fail("the app is not running: run texturecraft-lite start")
        self.file, self.n = self.sock.makefile("r", encoding="utf-8"), 0
        self.call("auth", {"token": token})

    def call(self, method: str, params: dict):
        self.n += 1
        self.sock.sendall((json.dumps({"id": self.n, "method": method, "params": params}) + "\n").encode())
        line = self.file.readline()
        if not line:
            fail("the app closed the connection")
        reply = json.loads(line)
        if not reply.get("ok", True) or reply.get("error"):
            err = reply.get("error")
            raise Failed(err.get("message", json.dumps(err)) if isinstance(err, dict) else str(err))
        return reply.get("result")

    def run(self, ident: str, params: dict):
        return self.call("command.run", {"id": ident, "params": params})


def cmd_start(f: str | None, port: int) -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
        socket.create_connection(("127.0.0.1", st["port"]), timeout=1).close()
        print(f"already running on port {st['port']}")
        return
    except (OSError, ValueError, KeyError):
        pass
    if Control.port_open(port):  # another program (or another TextureCraft) answers there: never drive it
        fail(f"port {port} is busy: pick another with --port N")
    extra = [model_arg(f).removeprefix("builtin:")] if f and not f.startswith("builtin:") and f not in BUILTINS \
        else []
    STATE.mkdir(parents=True, exist_ok=True)
    old = os.umask(0o077)
    token = secrets.token_hex(32)
    (STATE / "control.token").write_text(token)
    os.umask(old)
    # any install (2026-12-03): the found one's window; the token only in the environment, never argv
    run = APP.launch(*extra, "--control", str(port), gui=True, env={"TEXTURECRAFT_NO_PREFS": "1"},
                     secret_env={"TEXTURECRAFT_CONTROL_TOKEN": token})
    log = open(STATE / "app.log", "w")
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, **detached())
    for _ in range(90):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            (STATE / "state.json").write_text(json.dumps({"port": port, "pid": proc.pid}))
            if f and (f in BUILTINS or f.startswith("builtin:")):
                LiveApp().run("project.new", {"mesh": f.removeprefix("builtin:")})
            print(f"TextureCraft is open, remote control on port {port}")
            return
        except OSError:
            APP.stopped(proc, STATE / "app.log")  # a native app that died at once
            time.sleep(0.5)
    fail(f"TextureCraft did not start in 45 s; see {STATE / 'app.log'}")


def cmd_show(plan_arg: str) -> None:
    text, base = read_plan_text(plan_arg, words=set(USAGE) | {"step"})
    chk = Problems()
    if not any(line.split(" ")[0].lower() == "mesh" for _, line in plan_lines(text)):
        text = "mesh cube\n" + text  # placeholder: show works on the open project's own texture sets
    plan = parse(text, base, chk)
    report(chk)
    app = LiveApp()
    listed = app.run("textureSet.list", {})
    sets = [s["name"] for s in listed]
    info = {"kind": "project", "sets": sets, "baked": all(s.get("baked") for s in listed)}
    plan.resolution = None
    steps = compile_plan(plan, info, chk)
    report(chk)
    guard_outputs(plan.writes, plan.reads)
    for s in steps:
        try:
            app.run(s["id"], s["params"])
        except Failed as e:
            fail(f"FAILED at {s['_where']} ({s['id']}): {e}")
    print(f"ok: {len(steps)} step(s) applied to the open project ({', '.join(sets)})")


def cmd_do(ident: str, rest: list[str]) -> None:
    chk, plan = Problems(), Plan()
    s = parse_step("do", " ".join([ident, *rest]), chk)
    if s:
        check_step("do", s["id"], s["params"], chk, plan)
    report(chk, then="run")
    guard_outputs(plan.writes, plan.reads)  # a file it saves (material.save path=): an existing one needs --replace
    try:
        print(json.dumps(LiveApp().run(s["id"], s["params"]))[:2000])
    except Failed as e:
        fail(str(e))


def cmd_shot(out: str) -> None:
    dst = Path(out).expanduser().resolve()
    guard_outputs([dst])
    if dst.suffix.lower() != ".png" or not dst.parent.is_dir():
        fail("shot needs OUT.png in an existing folder")
    try:
        r = LiveApp().call("viewport.screenshot", {"view": "3d"})
    except Failed as e:
        fail(str(e))
    dst.write_bytes(base64.b64decode(r["png"]))
    print(f"saved {dst} ({r['width']}x{r['height']})")


def cmd_quit() -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("no app was started by texturecraft-lite")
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
    need = {"make": 2, "check": 1, "info": 1, "look": 1, "render": 2, "materials": 0, "masks": 0, "engines": 0,
            "fonts": 0, "commands": 0, "params": 1, "start": 0, "show": 1, "do": 1, "shot": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run texturecraft-lite with no arguments for help')
    port = LIVE_PORT
    if "--port" in args:
        i = args.index("--port")
        if i + 1 >= len(args) or not args[i + 1].isdigit():
            fail("--port needs a number")
        port = int(args[i + 1])
        del args[i:i + 2]
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run texturecraft-lite with no arguments for help")
    first = args[0] if args else None
    if cmd == "make":
        args = plan_and_out(args, plan_first=True)  # either order works
    try:
        {"make": lambda: cmd_make(args[0], args[1]), "check": lambda: cmd_check(args[0]),
         "info": lambda: cmd_info(args[0]), "look": lambda: cmd_look(args[0], args[1] if len(args) > 1 else None),
         "render": lambda: cmd_render(args[0], args[1], args[2:]), "materials": lambda: cmd_materials(first),
         "masks": cmd_masks, "engines": cmd_engines, "fonts": cmd_fonts, "commands": lambda: cmd_commands(first),
         "params": lambda: cmd_params(args[0]), "start": lambda: cmd_start(first, port),
         "show": lambda: cmd_show(args[0]), "do": lambda: cmd_do(args[0], args[1:]),
         "shot": lambda: cmd_shot(args[0]), "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
