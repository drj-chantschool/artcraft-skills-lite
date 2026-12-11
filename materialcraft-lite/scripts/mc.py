#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a materialcraft/
# app: MaterialCraft 0.4.1 (65f7bfd3e)
"""materialcraft-lite: tileable PBR materials with MaterialCraft (ArtCraft's Substance Designer).

MaterialCraft ships no material library, so this tool holds one: each recipe (bricks, tiles, planks,
cobble, hex, metal plates, brushed metal, weave, ground, concrete, checker, stripes, sand) is built
as a MaterialCraft graph (a pixel processor for the pattern, uniform colours exposed as inputs,
normal, AO and engine packing), cooked by MaterialCraft and exported as texture maps.
Run with no arguments for help. Standard library only; lite.py sits next to this file.
"""
from __future__ import annotations

import json
import math
import os
import re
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
from lite import (App, Failed, Problems, check_steps, decode_png, describe, did_you_mean, fail, fmt,  # noqa: E402
                  guard_outputs, parse_step, plan_lines, read_plan_text, report, resolve, settings)
from lite import in_sandbox  # noqa: E402

APP = App("ai.storyteller.materialcraft", "materialcraft-cli")
STATE = Path(os.environ.get("MATERIALCRAFT_LITE_STATE") or Path.home() / ".cache" / "materialcraft-lite")
LIVE_PORT = 47631
FORMATS = ("png", "tga", "jpg", "exr", "webp")
SCENES = ("material_ball", "sphere", "cube", "rounded_cube", "plane", "cylinder", "torus")
SCENE_WORDS = {"ball": "material_ball", "rounded-cube": "rounded_cube", **{s: s for s in SCENES}}
SCENE_NAMES = ("ball", "cube", "rounded-cube", "sphere", "plane", "cylinder", "torus")
ENGINES = ("none", "godot", "unity", "unreal", "gltf")
MANIFEST = ".materialcraft-lite.json"  # in a maps folder: the files this tool saved there (for --replace)
# raw steps that write files somewhere the shared check can't tell from their wording
OWN_REFUSALS = {"file.sendToTextureCraft": "it writes into TextureCraft's library folder "
                                           "(Documents/TextureCraft/library); this tool changes no file but OUT"}


# ---------- a tiny compiler from Python expressions to MaterialCraft function graphs ----------

class Fn:
    """Builds a pixel-processor function graph; identical sub-expressions share one node."""

    def __init__(self) -> None:
        self.nodes: list[dict] = []
        self.cache: dict = {}

    def node(self, op: str, inputs=(), value=None) -> "E":
        ids = [self.lit(e).id for e in inputs]
        key = (op, tuple(ids), json.dumps(value, sort_keys=True))
        if key not in self.cache:
            i = len(self.nodes) + 1
            d = {"id": i, "inputs": ids, "op": op, "pos": [140.0 * (i % 40), 120.0 * (i // 40)], "type_code": 0}
            if value is not None:
                d["value"] = value
            self.nodes.append(d)
            self.cache[key] = E(self, i)
        return self.cache[key]

    def lit(self, x) -> "E":
        return x if isinstance(x, E) else self.node("const_float1", value={"t": "float", "v": float(x)})

    def pos(self) -> tuple["E", "E"]:
        p = self.node("get_float2", value={"t": "text", "v": "$pos"})
        return self.node("swizzle1", [p], {"t": "int", "v": 0}), self.node("swizzle1", [p], {"t": "int", "v": 1})

    def vec4(self, a, b, c, d) -> "E":
        return self.node("vector4", [self.node("vector2", [a, b]), self.node("vector2", [c, d])])

    def graph(self, out: "E") -> dict:
        """The function graph. MaterialCraft evaluates it as a tree (a node used twice is computed twice,
        so shared work grows exponentially): every shared node is stored once in a variable (set), read
        back with get, and the sets run first, in order, through a chain of sequence nodes."""
        uses: dict[int, int] = {}
        keep = {out.id}
        stack = [out.id]
        while stack:  # only nodes the output needs
            n = self.nodes[stack.pop() - 1]
            for i in n["inputs"]:
                uses[i] = uses.get(i, 0) + 1
                if i not in keep:
                    keep.add(i)
                    stack.append(i)
        cheap = {"const_float1", "get_float2", "get_float1", "get_bool", "vector2", "vector4"}
        bools = {"gt", "gteq", "lr", "lreq", "eq", "noteq", "and", "or", "not"}
        nodes = [dict(n, inputs=list(n["inputs"])) for n in self.nodes if n["id"] in keep]
        shared = {n["id"] for n in nodes if uses.get(n["id"], 0) > 1 and n["op"] not in cheap}
        next_id = len(self.nodes) + 1
        getter, sets = {}, []
        for n in nodes:  # ids grow with creation, so inputs are always seen before their users
            n["inputs"] = [getter.get(i, i) for i in n["inputs"]]
            if n["id"] in shared:
                name = f"v{n['id']}"
                sets.append({"id": next_id, "inputs": [n["id"]], "op": "set", "value": {"t": "text", "v": name}})
                getter[n["id"]] = next_id + 1
                sets.append({"id": next_id + 1, "inputs": [], "op": "get_bool" if n["op"] in bools else "get_float1",
                             "value": {"t": "text", "v": name}})
                next_id += 2
        result = getter.get(out.id, out.id)
        chain = []
        for s in reversed([s for s in sets if s["op"] == "set"]):
            chain.append({"id": next_id, "inputs": [s["id"], result], "op": "sequence"})
            result = next_id
            next_id += 1
        allnodes = nodes + sets + chain
        for k, n in enumerate(allnodes):
            n["pos"], n["type_code"] = [140.0 * (k % 40), 120.0 * (k // 40)], 0
        return {"nodes": allnodes, "output": result}


class E:
    def __init__(self, f: Fn, i: int) -> None:
        self.f, self.id = f, i

    def _op(self, name, *args):
        return self.f.node(name, args)

    __add__ = lambda s, o: s._op("add", s, o)  # noqa: E731
    __radd__ = lambda s, o: s._op("add", o, s)  # noqa: E731
    __sub__ = lambda s, o: s._op("sub", s, o)  # noqa: E731
    __rsub__ = lambda s, o: s._op("sub", o, s)  # noqa: E731
    __mul__ = lambda s, o: s._op("mul", s, o)  # noqa: E731
    __rmul__ = lambda s, o: s._op("mul", o, s)  # noqa: E731
    __truediv__ = lambda s, o: s._op("div", s, o)  # noqa: E731
    __rtruediv__ = lambda s, o: s._op("div", o, s)  # noqa: E731
    __mod__ = lambda s, o: s._op("mod", s, o)  # noqa: E731
    __gt__ = lambda s, o: s._op("gt", s, o)  # noqa: E731


def _f(*xs) -> Fn:
    return next(x.f for x in xs if isinstance(x, E))


def floor(x): return x.f.node("floor", [x])
def sin(x): return x.f.node("sin", [x])
def sqrt(x): return x.f.node("sqrt", [x])
def absf(x): return x.f.node("abs", [x])
def fract(x): return x - floor(x)
def mn(a, b): return _f(a, b).node("min", [a, b])
def mx(a, b): return _f(a, b).node("max", [a, b])
def lerp(a, b, t): return _f(a, b, t).node("lerp", [a, b, t])
def clamp(x, lo=0.0, hi=1.0): return mn(mx(x, lo), hi)
def wrap(a, n): return (a % n + n) % n  # floored modulo, also for negative cells
def select(cond, a, b): return _f(cond, a, b).node("ifelse", [cond, a, b])


def smoothstep(a, b, x):
    t = clamp((x - a) * (1.0 / (b - a)))
    return t * t * (3 - 2 * t)


def hash2(x, y, seed):
    """0-1 per integer cell: fract(sin(dot)*43758). Cells are wrapped before hashing so it tiles."""
    return fract(sin((x + seed * 17.13 + 3.7) * 127.1 + (y + seed * 7.31 + 11.3) * 311.7) * 43758.5453)


def vnoise(x, y, fx: int, fy: int, seed):
    """Smooth value noise with fx by fy cells across the texture (whole numbers, so it tiles)."""
    px, py = x * fx, y * fy
    ix, iy = floor(px), floor(py)
    ux, uy = px - ix, py - iy
    ux, uy = ux * ux * (3 - 2 * ux), uy * uy * (3 - 2 * uy)
    x0, y0, x1, y1 = wrap(ix, fx), wrap(iy, fy), wrap(ix + 1, fx), wrap(iy + 1, fy)
    a, b, c, d = hash2(x0, y0, seed), hash2(x1, y0, seed), hash2(x0, y1, seed), hash2(x1, y1, seed)
    return lerp(lerp(a, b, ux), lerp(c, d, ux), uy)


def fbm(x, y, freq: int, octaves: int, seed, stretch: int = 1):
    """Octaves of value noise, 0-1; stretch > 1 makes streaks along x (wood grain, brushed metal)."""
    total, amp, norm = None, 0.5, 0.0
    for o in range(octaves):
        n = vnoise(x, y, max(1, freq * 2 ** o // stretch), freq * 2 ** o, seed + o * 3) * amp
        total = n if total is None else total + n
        norm += amp
        amp *= 0.5
    return total * (1.0 / norm)


def edge_distance(u, v, cw: float, ch: float):
    """Distance (in texture units) from a point at u,v (0-1 inside a cell of cw by ch) to the cell's edge."""
    return mn(mn(u, 1 - u) * cw, mn(v, 1 - v) * ch)


# ---------- the recipes ----------
# Each pattern returns (height, tone, gap, wear), all 0-1:
#   height: the bump map; tone: mixes color (0) and color2 (1); gap: where the gap colour shows
#   (mortar, grout, seams); wear: where the dirt colour shows (scaled by `dirt`).

def grid_cells(x, y, s, rows: int, cols: int, offset: float, stagger_random: bool = False):
    py = y * rows
    row = floor(py)
    v = py - row
    if stagger_random:
        off = hash2(wrap(row, rows), 0, s["seed"] + 91)
    else:
        off = wrap(row, 2) * offset
    px = x * cols + off
    col = floor(px)
    u = px - col
    return row, wrap(col, cols), u, v


def pat_grid(f, x, y, s, rows, cols, offset=0.0, stagger_random=False, noise_freq=8):
    row, col, u, v = grid_cells(x, y, s, rows, cols, offset, stagger_random)
    ch, cw = 1.0 / rows, 1.0 / cols
    d = edge_distance(u, v, cw, ch)
    half = s["width"] * min(cw, ch) / 2
    aa = 1.2 / s["_size"]
    bevel = max(s["bevel"] * min(cw, ch) / 2, aa * 2)
    solid = smoothstep(half - aa, half + aa, d)
    edge = smoothstep(half, half + bevel, d)
    cell = hash2(col, wrap(row, rows), s["seed"])
    cell2 = hash2(col, wrap(row, rows), s["seed"] + 5)
    n = fbm(x, y, noise_freq, 3, s["seed"] + 1)
    height = edge * (0.78 + 0.12 * cell2 + 0.1 * n)
    tone = clamp(cell * s["variation"] + (n - 0.5) * 0.35 * s["variation"] + 0.1 * (1 - s["variation"]))
    wear = clamp((1 - edge) * 0.7 + (n - 0.55) * 1.6)
    return height, tone, 1 - solid, wear


def pat_bricks(f, x, y, s):
    return pat_grid(f, x, y, s, s["rows"], s["columns"], offset=s["offset"])


def pat_tiles(f, x, y, s):
    return pat_grid(f, x, y, s, s["rows"], s["columns"] or s["rows"], noise_freq=4)


def pat_planks(f, x, y, s):
    rows, cols = s["rows"], s["columns"]
    row, col, u, v = grid_cells(x, y, s, rows, cols, 0.0, stagger_random=True)
    ch, cw = 1.0 / rows, 1.0 / cols
    aa = 1.2 / s["_size"]
    half = s["width"] * ch / 2
    d = edge_distance(u, v, cw, ch)
    solid = smoothstep(half - aa, half + aa, d)
    edge = smoothstep(half, half + max(s["bevel"] * ch / 2, 2 * aa), d)
    cell = hash2(col, wrap(row, rows), s["seed"])
    warp = fbm(x, y, 2, 3, s["seed"] + 2, stretch=2)
    rings = absf(sin((y * rows * s["grain"] + warp * 3 + cell * 7) * math.pi))  # whole rings per board
    fibre = fbm(x, y, 16, 2, s["seed"] + 4, stretch=8)
    lines = smoothstep(0.55, 0.95, rings)  # thin dark late-wood lines between wide light bands
    grain = clamp(lines * 0.8 + (fibre - 0.5) * 0.6)
    height = edge * (0.85 + 0.1 * (1 - grain))
    tone = clamp(cell * s["variation"] * 0.45 + grain * 0.75)
    wear = clamp((1 - edge) * 0.6 + (fibre - 0.6) * 1.5)
    return height, tone, 1 - solid, wear


def voronoi(x, y, n: int, seed, jitter: float = 0.7):
    """Nearest and second-nearest distances (cell units) and the nearest cell's random 0-1 value."""
    px, py = x * n, y * n
    ix, iy = floor(px), floor(py)
    fx, fy = px - ix, py - iy
    f1 = f2 = ident = None
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            cx, cy = wrap(ix + dx, n), wrap(iy + dy, n)
            ox = dx + (1 - jitter) / 2 + jitter * hash2(cx, cy, seed) - fx
            oy = dy + (1 - jitter) / 2 + jitter * hash2(cx, cy, seed + 1) - fy
            d = sqrt(ox * ox + oy * oy)
            h = hash2(cx, cy, seed + 2)
            if f1 is None:
                f1, f2, ident = d, d + 9, h
            else:
                f2 = mn(f2, mx(f1, d))
                ident = select(f1 > d, h, ident)
                f1 = mn(f1, d)
    return f1, f2, ident


def pat_cobble(f, x, y, s):
    n = s["cells"]
    f1, f2, ident = voronoi(x, y, n, s["seed"])
    e = f2 - f1  # about twice the distance to the stone's border
    aa = 1.5 * n / s["_size"]
    solid = smoothstep(s["width"] - aa, s["width"] + aa, e)
    dome = smoothstep(s["width"], s["width"] + max(s["bevel"], 0.02) * 2, e)
    noise = fbm(x, y, 8, 3, s["seed"] + 3)
    height = dome * (0.7 + 0.2 * ident + 0.1 * noise)
    tone = clamp(ident * s["variation"] + (noise - 0.5) * 0.4)
    wear = clamp((1 - dome) * 0.8 + (noise - 0.6) * 1.5)
    return height, tone, 1 - solid, wear


def pat_hex(f, x, y, s):
    cols = s["columns"]
    rows = max(1, round(cols / math.sqrt(3)))  # whole hex rows, so it tiles (hexes squashed a little)
    r3 = math.sqrt(3)
    px, py = x * cols, y * rows * r3
    ax, ay = wrap(px, 1.0) - 0.5, wrap(py, r3) - r3 / 2
    bx, by = wrap(px - 0.5, 1.0) - 0.5, wrap(py - r3 / 2, r3) - r3 / 2
    use_a = (bx * bx + by * by) > (ax * ax + ay * ay)
    qx, qy = select(use_a, ax, bx), select(use_a, ay, by)
    ia = hash2(wrap(floor(px), cols), wrap(floor(py * (1 / r3)), rows), s["seed"])
    ib = hash2(wrap(floor(px - 0.5), cols), wrap(floor((py - r3 / 2) * (1 / r3)), rows), s["seed"] + 7)
    ident = select(use_a, ia, ib)
    d = 0.5 - mx(absf(qx), absf(qx) * 0.5 + absf(qy) * (r3 / 2))  # to the hex edge, in hex widths
    aa = 1.2 * cols / s["_size"]
    half = s["width"] / 2
    solid = smoothstep(half - aa, half + aa, d)
    edge = smoothstep(half, half + max(s["bevel"] / 2, 2 * aa), d)
    noise = fbm(x, y, 6, 3, s["seed"] + 1)
    height = edge * (0.8 + 0.1 * ident + 0.1 * noise)
    tone = clamp(ident * s["variation"] + (noise - 0.5) * 0.3 * s["variation"])
    wear = clamp((1 - edge) * 0.7 + (noise - 0.55) * 1.6)
    return height, tone, 1 - solid, wear


def pat_plates(f, x, y, s):
    rows, cols = s["rows"], s["columns"]
    row, col, u, v = grid_cells(x, y, s, rows, cols, 0.0)
    ch, cw = 1.0 / rows, 1.0 / cols
    aa = 1.2 / s["_size"]
    half = s["width"] * min(cw, ch) / 2
    d = edge_distance(u, v, cw, ch)
    solid = smoothstep(half - aa, half + aa, d)
    edge = smoothstep(half, half + max(s["bevel"] * min(cw, ch) / 2, 2 * aa), d)
    height = edge * 0.8
    if s["rivets"]:  # a row of rivets along every edge of each plate
        side = min(cw, ch)
        inset, r, sp = 0.07 * side, 0.025 * side, side / 6
        eu, ev = mn(u, 1 - u) * cw - inset, mn(v, 1 - v) * ch - inset  # from the rivet lines
        au = wrap(u * cw - sp / 2, sp) - sp / 2  # along the edges, to the nearest rivet
        av = wrap(v * ch - sp / 2, sp) - sp / 2
        dist = mn(sqrt(eu * eu + av * av), sqrt(ev * ev + au * au))
        rivet = 1 - smoothstep(r * 0.7, r, dist)
        height = mx(height, rivet * (0.85 + 0.15 * sqrt(clamp(1 - dist * (1 / r)))))
        ring = smoothstep(r * 0.6, r, dist) * (1 - smoothstep(r, r * 1.8, dist))
    cell = hash2(col, wrap(row, rows), s["seed"])
    brush = fbm(x, y, 64, 3, s["seed"] + 2, stretch=32)
    tone = clamp(cell * s["variation"] + (brush - 0.5) * 0.6)
    wear = clamp((1 - edge) * 0.8 + (fbm(x, y, 6, 3, s["seed"] + 5) - 0.62) * 2.2)
    if s["rivets"]:  # so they show in the colour too: dark (dirt) ring, heads in color2
        tone = mx(tone, rivet)
        wear = mx(wear, ring * 2.5)
    return height, tone, 1 - solid, wear


def pat_brushed(f, x, y, s):
    brush = fbm(x, y, 128, 3, s["seed"], stretch=64)
    blotch = fbm(x, y, 4, 3, s["seed"] + 3)
    height = brush * 0.15 + 0.5
    tone = clamp(brush * 0.7 + (blotch - 0.5) * s["variation"])
    wear = clamp((blotch - 0.65) * 2.5)
    return height, tone, f.lit(0.0), wear


def pat_weave(f, x, y, s):
    t = s["threads"]
    px, py = x * t, y * t
    cx, cy = floor(px), floor(py)
    u, v = px - cx, py - cy
    over = wrap(cx + cy, 2) > 0.5  # alternate which thread is on top: plain weave
    w = s["width"]  # the gap between threads, as a fraction of a thread
    across_h = smoothstep(w / 2, w / 2 + 0.15, mn(v, 1 - v))  # a horizontal thread's body
    across_v = smoothstep(w / 2, w / 2 + 0.15, mn(u, 1 - u))
    bow_h = sin(u * math.pi)  # higher in the middle where it passes over
    bow_v = sin(v * math.pi)
    strand_h = 0.9 + 0.1 * sin(v * math.pi * 8)  # twisted strands along each thread
    strand_v = 0.9 + 0.1 * sin(u * math.pi * 8)
    hh = across_h * strand_h * (0.5 + 0.5 * select(over, bow_h, 1 - bow_h))
    vv = across_v * strand_v * (0.5 + 0.5 * select(over, 1 - bow_v, bow_v))
    top_h = hh > vv
    height = mx(hh, vv)
    fibre = fbm(x, y, t * 4, 2, s["seed"], stretch=1)
    tone = clamp(select(top_h, f.lit(0.0), f.lit(1.0)) * s["variation"] + (fibre - 0.5) * 0.3)
    gap = 1 - smoothstep(0.02, 0.12, height)
    wear = clamp((fbm(x, y, 4, 3, s["seed"] + 4) - 0.6) * 2)
    return height * (0.85 + 0.15 * fibre), tone, gap, wear


def pat_ground(f, x, y, s):
    big = fbm(x, y, s["scale"], 5, s["seed"])
    patches = fbm(x, y, max(2, s["scale"] // 2), 4, s["seed"] + 9)
    f1, f2, ident = voronoi(x, y, s["pebbles"], s["seed"] + 4, jitter=0.8) if s["pebbles"] else (None,) * 3
    height = big
    gap = f.lit(0.0)
    if f1 is not None:  # irregular pebbles of different sizes and shades; about a third of the cells have none
        rough_edge = (fbm(x, y, s["pebbles"] * 3, 2, s["seed"] + 6) - 0.5) * 0.25
        radius = select(ident > 0.3, 0.08 + 0.2 * ident, f.lit(-1.0))
        dd = f1 + rough_edge
        pebble = 1 - smoothstep(radius - 0.05, radius, dd)
        height = mx(big * 0.8, pebble * (0.65 + 0.35 * sqrt(clamp(1 - dd * (1 / 0.3)))))
        gap = pebble * (0.45 + 0.55 * fract(ident * 7.31))
    tone = clamp((patches - 0.5) * 2 * s["variation"] + 0.5)
    wear = clamp((0.45 - big) * 3)
    return height, tone, gap, wear


def pat_concrete(f, x, y, s):
    big = fbm(x, y, s["scale"], 4, s["seed"])
    fine = fbm(x, y, s["scale"] * 8, 2, s["seed"] + 2)
    pitn = fbm(x, y, s["scale"] * 24, 2, s["seed"] + 6)
    pits = smoothstep(0.7, 0.76, pitn) * s["pits"]
    height = clamp(0.6 + (fine - 0.5) * 0.2 - pits * 0.5)
    tone = clamp((big - 0.5) * 2 * s["variation"] + 0.5)
    wear = clamp((big - 0.6) * 2.5)
    return height, tone, pits, wear


def pat_checker(f, x, y, s):
    r = s["rows"]
    par = wrap(floor(x * r) + floor(y * r), 2)
    noise = fbm(x, y, 8, 3, s["seed"])
    height = f.lit(0.5) + (noise - 0.5) * 0.05
    tone = clamp(par + (noise - 0.5) * s["variation"])
    return height, tone, f.lit(0.0), clamp((noise - 0.65) * 2.5)


def pat_stripes(f, x, y, s):
    n = s["count"]
    t = y if s["direction"] == "horizontal" else x
    ph = fract(t * n)
    aa = 1.2 * n / s["_size"]
    band = smoothstep(s["ratio"] - aa, s["ratio"] + aa, ph)  # 0 in the first part of each stripe
    noise = fbm(x, y, 8, 3, s["seed"])
    height = f.lit(0.5) + (noise - 0.5) * 0.05
    tone = clamp(band + (noise - 0.5) * s["variation"])
    return height, tone, f.lit(0.0), clamp((noise - 0.65) * 2.5)


def pat_sand(f, x, y, s):
    warp = fbm(x, y, 3, 3, s["seed"])
    ripple = sin((y * s["ripples"] + warp * 2.0) * (2 * math.pi)) * 0.5 + 0.5
    grains = fbm(x, y, 64, 2, s["seed"] + 4)
    height = 0.3 + ripple * 0.45 + grains * 0.2
    tone = clamp((warp - 0.5) * 2 * s["variation"] + 0.5 + (grains - 0.5) * 0.4)
    return height, tone, f.lit(0.0), clamp((0.35 - ripple) * 2)


I = lambda d, lo, hi, help_: ("int", d, lo, hi, help_)  # noqa: E731
N = lambda d, lo, hi, help_: ("num", d, lo, hi, help_)  # noqa: E731
COMMON = {
    "color": ("color", None, None, None, "main colour"),
    "color2": ("color", None, None, None, "second colour, mixed in by variation"),
    "dirt": ("color", "#2a2420", None, None, "colour of dirt and wear"),
    "dirt_amount": N(0.25, 0, 1, "how much dirt shows (0 = clean)"),
    "roughness": N(0.7, 0, 1, "0 glossy, 1 matte"),
    "metallic": N(0.0, 0, 1, "0 non-metal, 1 metal"),
    "bump": N(4.0, 0, 30, "normal map strength"),
    "variation": N(0.5, 0, 1, "how much each piece differs"),
    "seed": I(1, 0, 9999, "another random layout"),
}
RECIPES = {
    "bricks": {"fn": pat_bricks, "gap": "mortar", "about": "running-bond brick wall",
               "colors": ("#9c4a32", "#6e3020", "#b8b0a0"), "rough": (0.8, 0.95),
               "settings": {"rows": I(8, 1, 64, "brick rows"), "columns": I(4, 1, 32, "bricks per row"),
                            "width": N(0.12, 0, 0.6, "mortar thickness, part of a brick's height"),
                            "offset": N(0.5, 0, 1, "how far odd rows shift (0.5 = half a brick)"),
                            "bevel": N(0.15, 0, 1, "rounded brick edges")}},
    "tiles": {"fn": pat_tiles, "gap": "grout", "about": "square ceramic tiles",
              "colors": ("#e8e4dc", "#d0ccc4", "#8a8680"), "rough": (0.25, 0.9),
              "settings": {"rows": I(4, 1, 64, "tile rows"), "columns": I(0, 0, 64, "tiles per row (0 = same as rows)"),
                           "width": N(0.06, 0, 0.6, "grout thickness, part of a tile"),
                           "bevel": N(0.1, 0, 1, "rounded tile edges")},
              "defaults": {"variation": 0.15, "bump": 3.0, "dirt_amount": 0.1}},
    "planks": {"fn": pat_planks, "gap": "seam", "about": "wooden floor boards with grain",
               "colors": ("#a87444", "#6a4024", "#2a1a10"), "rough": (0.6, 0.9),
               "settings": {"rows": I(6, 1, 32, "boards"), "columns": I(2, 1, 16, "board pieces per row"),
                            "width": N(0.04, 0, 0.5, "gap between boards, part of a board's width"),
                            "grain": I(4, 1, 16, "dark grain lines across a board (more = finer)"),
                            "bevel": N(0.08, 0, 1, "rounded board edges")},
               "defaults": {"bump": 3.0, "variation": 0.6}},
    "cobble": {"fn": pat_cobble, "gap": "mortar", "about": "rounded cobblestones / stone paving",
               "colors": ("#8a8478", "#5e5a52", "#3a342c"), "rough": (0.85, 1.0),
               "settings": {"cells": I(6, 2, 32, "stones across"),
                            "width": N(0.08, 0, 0.5, "gap between stones"),
                            "bevel": N(0.25, 0, 1, "roundness (small = flat flagstones)")},
               "defaults": {"bump": 6.0, "variation": 0.6}},
    "hex": {"fn": pat_hex, "gap": "grout", "about": "hexagon tiles",
            "colors": ("#3c6e8c", "#2a5068", "#d8d4cc"), "rough": (0.3, 0.9),
            "settings": {"columns": I(7, 1, 40, "hexagons across"),
                         "width": N(0.08, 0, 0.5, "grout thickness"),
                         "bevel": N(0.1, 0, 1, "rounded edges")},
            "defaults": {"variation": 0.3, "bump": 3.0}},
    "plates": {"fn": pat_plates, "gap": "seam", "about": "riveted metal plates (floors, hulls)",
               "colors": ("#8c9096", "#6c7076", "#202224"), "rough": (0.35, 0.8),
               "settings": {"rows": I(2, 1, 16, "plate rows"), "columns": I(2, 1, 16, "plates per row"),
                            "width": N(0.02, 0, 0.3, "seam between plates"),
                            "bevel": N(0.06, 0, 1, "rounded plate edges"),
                            "rivets": ("flag", True, None, None, "rivets along the plate edges")},
               "defaults": {"metallic": 1.0, "variation": 0.2, "bump": 5.0, "dirt_amount": 0.3}},
    "brushed": {"fn": pat_brushed, "gap": "gap", "about": "brushed metal (steel, aluminium)",
                "colors": ("#b4b8bc", "#8c9094", "#000000"), "rough": (0.3, 0.3),
                "settings": {}, "defaults": {"metallic": 1.0, "variation": 0.3, "bump": 0.6, "dirt_amount": 0.1}},
    "weave": {"fn": pat_weave, "gap": "gap", "about": "woven fabric (canvas, burlap, cloth)",
              "colors": ("#c8b48c", "#a8946c", "#2a241c"), "rough": (0.9, 1.0),
              "settings": {"threads": I(16, 2, 128, "threads across"),
                           "width": N(0.15, 0, 0.6, "space between threads")},
              "defaults": {"variation": 0.5, "bump": 3.0, "dirt_amount": 0.1}},
    "ground": {"fn": pat_ground, "gap": "pebble", "about": "dirt ground, optionally with pebbles",
               "colors": ("#6c5038", "#4a3624", "#857460"), "rough": (0.95, 0.7),
               "settings": {"scale": I(4, 1, 32, "size of the lumps (bigger = smaller lumps)"),
                            "pebbles": I(12, 0, 40, "pebbles across (0 = none)")},
               "defaults": {"bump": 5.0, "variation": 0.6, "dirt_amount": 0.35}},
    "concrete": {"fn": pat_concrete, "gap": "pit", "about": "concrete or plaster with small pits",
                 "colors": ("#a4a29c", "#8c8a84", "#4a4844"), "rough": (0.9, 1.0),
                 "settings": {"scale": I(4, 1, 32, "size of the stains"),
                              "pits": N(1.0, 0, 1, "how many pits show")},
                 "defaults": {"bump": 2.0, "variation": 0.4}},
    "checker": {"fn": pat_checker, "gap": "gap", "about": "checkerboard (floors, test texture)",
                "colors": ("#f0f0f0", "#202020", "#000000"), "rough": (0.4, 0.4),
                "settings": {"rows": I(8, 1, 64, "squares across")},
                "defaults": {"variation": 0.05, "bump": 1.0, "dirt_amount": 0.1}},
    "stripes": {"fn": pat_stripes, "gap": "gap", "about": "stripes (awnings, warning paint, cloth)",
                "colors": ("#e8c020", "#202020", "#000000"), "rough": (0.6, 0.6),
                "settings": {"count": I(8, 1, 64, "stripes across"),
                             "ratio": N(0.5, 0.05, 0.95, "part of each stripe in color"),
                             "direction": ("choice", "horizontal", ("horizontal", "vertical"), None,
                                           "horizontal or vertical")},
                "defaults": {"variation": 0.05, "bump": 1.0, "dirt_amount": 0.15}},
    "sand": {"fn": pat_sand, "gap": "gap", "about": "rippled sand (beach, desert)",
             "colors": ("#d8c090", "#b89c68", "#000000"), "rough": (0.95, 0.95),
             "settings": {"ripples": I(10, 1, 64, "ripples across")},
             "defaults": {"bump": 3.0, "variation": 0.4, "dirt_amount": 0.15}},
}
ALIASES = {"brick": "bricks", "tile": "tiles", "wood": "planks", "floorboards": "planks", "plank": "planks",
           "stone": "cobble", "stones": "cobble", "cobblestone": "cobble", "paving": "cobble",
           "flagstones": "cobble", "hexagon": "hex", "hexagons": "hex", "metal": "plates", "steel": "brushed",
           "fabric": "weave", "cloth": "weave", "canvas": "weave", "dirt": "ground", "soil": "ground",
           "mud": "ground", "plaster": "concrete", "cement": "concrete", "checkerboard": "checker",
           "stripe": "stripes", "beach": "sand", "desert": "sand"}


MOSSY = ("bricks", "cobble", "ground")
MOSS = {"moss": N(0.0, 0, 1, "green growth in the gaps and low places (0 = none, 0.5 = gaps, 1 = most of it)"),
        "moss_color": ("color", "#4a6326", None, None, "moss colour")}
# words a model reaches for, mapped to the setting that does it (for did-you-mean)
SYNONYMS = {"shininess": "roughness", "shiny": "roughness", "shine": "roughness", "gloss": "roughness", "glossiness": "roughness",
            "smoothness": "roughness", "rough": "roughness", "matte": "roughness", "metal": "metallic",
            "metalness": "metallic", "normal": "bump", "normal_strength": "bump", "strength": "bump",
            "depth": "bump", "bumpiness": "bump", "height": "bump", "colour": "color", "colour2": "color2",
            "base_color": "color", "basecolor": "color", "albedo": "color", "secondary": "color2",
            "accent": "color2", "grime": "dirt_amount", "dirtiness": "dirt_amount", "wear": "dirt_amount",
            "randomness": "variation", "random": "seed", "mossy": "moss", "moss_amount": "moss",
            "moss_colour": "moss_color", "gap": "width", "gap_width": "width", "spacing": "width"}


def recipe_keys(name: str) -> dict:
    r = RECIPES[name]
    keys = dict(r["settings"])
    keys["color"] = COMMON["color"]
    keys[r["gap"]] = ("color", None, None, None, f"{r['gap']} colour")
    keys.update({k: v for k, v in COMMON.items() if k != "color"})
    keys[f"{r['gap']}_roughness"] = N(r["rough"][1], 0, 1, f"{r['gap']} roughness")
    if name in MOSSY:
        keys.update(MOSS)
    return keys


def usage(name: str) -> str:
    keys = recipe_keys(name)
    return f"material {name} " + " ".join(f"[{k}=]" for k in keys)


# ---------- the plan ----------

WORDS = ("material", "size", "format", "depth", "engine", "preview", "name", "step")
WORD_USAGE = {
    "material": "material NAME [setting=value ...]   (names and settings: materialcraft-lite materials)",
    "size": "size 1024   (pixels, a power of two from 128 to 4096)",
    "format": "format " + "|".join(FORMATS),
    "depth": "depth 8|16   (16 for smoother height maps)",
    "engine": "engine " + "|".join(ENGINES) + "   (map names and packing for that engine)",
    "preview": "preview ball|cube|rounded-cube|sphere|plane|cylinder|torus [tiling=2] [yaw=30] [pitch=20] [displace=0.02]",
    "name": "name WORD   (file names start with it; default: the material's name)",
    "step": "step ID key=value   (any MaterialCraft command: materialcraft-lite commands WORD)",
}


def number(chk, v, where, key, kind, lo, hi):
    if kind == "int":
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v):
            chk.add(where, f"{key} must be a whole number, not {json.dumps(v)}")
            return None
        v = int(v)
    elif isinstance(v, bool) or not isinstance(v, (int, float)):
        chk.add(where, f"{key} must be a number, not {json.dumps(v)}")
        return None
    if v < lo or v > hi:
        chk.add(where, f"{key} must be from {fmt(lo)} to {fmt(hi)}, not {fmt(v)}")
        return None
    return v


def parse_material(where, arg, opts, chk) -> dict | None:
    word = arg.strip().lower()
    name = ALIASES.get(word, word)
    if name not in RECIPES:
        chk.add(where, f'no material "{arg}"{did_you_mean(arg, list(RECIPES) + list(ALIASES))}; '
                       f"list them: materialcraft-lite materials")
        return None
    r, keys = RECIPES[name], recipe_keys(name)
    if "gap_color" in opts:
        opts[r["gap"]] = opts.pop("gap_color")
    for k in sorted(set(opts) - set(keys)):
        hint = did_you_mean(SYNONYMS[k], keys) if SYNONYMS.get(k) in keys else did_you_mean(k, keys)
        if not hint and k in ("moss", "moss_color", "mossy"):
            hint = f"; moss is for {', '.join(MOSSY)}"
        chk.add(where, f'{name} has no setting "{k}"{hint}; it is: {usage(name)}')
    s = {"_name": name}
    c1, c2, cg = r["colors"]
    defaults = {"color": c1, "color2": c2, r["gap"]: cg, "roughness": r["rough"][0], **r.get("defaults", {})}
    for k, (kind, d, lo, hi, _) in keys.items():
        v = opts.get(k, defaults.get(k, d))
        if kind == "color":
            if not (isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v)):
                chk.add(where, f"{k} must look like #a04a30, not {json.dumps(v)}")
                v = d or "#808080"
        elif kind == "flag":
            if not isinstance(v, bool):
                chk.add(where, f"{k} must be true or false")
                v = d
        elif kind == "choice":
            if v not in lo:
                chk.add(where, f'{k} must be one of: {", ".join(lo)} (not {json.dumps(v)}){did_you_mean(str(v), lo)}')
                v = d
        else:
            v = number(chk, v, where, k, kind, lo, hi)
            v = d if v is None else v
        s[k] = v
    s["gap_name"] = r["gap"]
    return s


def check_raw_steps(steps: list[dict], chk: Problems, inputs: list | None = None, plan: bool = True) -> None:
    """Every raw step (plan `step` lines, live `do`): ids, params, and none may write a file (OUT decides
    what is saved). The existing files reading steps name are added to inputs, for guard_outputs."""
    rest = []
    for st in steps:
        if st["id"] in OWN_REFUSALS:
            chk.add(st["_where"], f'leave out "{st["id"]}": {OWN_REFUSALS[st["id"]]}')
        else:
            rest.append(st)
    refuse = ("file.export", "file.save", "file.saveAs", "file.exportMaterial", "file.saveCopyAs") if plan else ()
    check_steps(rest, commands(), chk, refuse=refuse, refuse_msg="OUT decides what is saved",
                lookup="materialcraft-lite commands WORD", inputs=inputs)


def compile_plan(text: str, chk: Problems, inputs: list | None = None) -> dict:
    """The plan as a spec. inputs (a list): the plan's input files; the existing files its reading steps
    name are added to it."""
    spec = {"material": None, "size": 1024, "format": "png", "depth": 8, "engine": "none", "preview": None,
            "name": None, "steps": []}
    seen = set()
    for where, line in plan_lines(text):
        opts, rest = settings(" " + line)
        rest = rest.strip()
        word, _, arg = rest.partition(" ")
        word, arg = word.lower(), arg.strip()
        if word in seen and word not in ("step", "steps"):
            chk.add(where, f'a second "{word}" line: a plan has one of each (except step)')
            continue
        seen.add(word)
        if word == "material":
            if not arg:
                chk.add(where, f"which material? usage: {WORD_USAGE['material']}")
            else:
                spec["material"] = parse_material(where, arg, opts, chk)
                spec["_where"] = where
            continue
        if word in ("step", "steps"):
            s = parse_step(where, line.partition(" ")[2], chk)
            if s:
                spec["steps"].append(s)
            continue
        extra = {k: v for k, v in opts.items() if not (word == "preview" and k in ("tiling", "yaw", "pitch", "displace"))}
        if extra:
            chk.add(where, f'"{word}" takes no setting "{next(iter(extra))}"; usage: {WORD_USAGE.get(word, "")}')
        if word == "size":
            if not arg.isdigit() or int(arg) not in [2 ** k for k in range(7, 13)]:
                chk.add(where, f"size must be 128, 256, 512, 1024, 2048 or 4096 (MaterialCraft rounds other sizes "
                               f"down to a power of two), not {json.dumps(arg)}")
            else:
                spec["size"] = int(arg)
        elif word == "format":
            if arg.lower().lstrip(".") not in FORMATS:
                chk.add(where, f'format must be one of: {", ".join(FORMATS)} (not "{arg}"){did_you_mean(arg, FORMATS)}')
            else:
                spec["format"] = arg.lower().lstrip(".").replace("jpeg", "jpg")
        elif word == "depth":
            if arg not in ("8", "16"):
                chk.add(where, f"usage: {WORD_USAGE['depth']}")
            else:
                spec["depth"] = int(arg)
        elif word == "engine":
            if arg.lower() not in ENGINES:
                chk.add(where, f'engine must be one of: {", ".join(ENGINES)} (not "{arg}"){did_you_mean(arg, ENGINES)}')
            else:
                spec["engine"] = arg.lower()
        elif word == "preview":
            scene = SCENE_WORDS.get(arg.lower() or "ball")
            if not scene:
                chk.add(where, f'preview scene must be one of: {", ".join(SCENE_NAMES)} (not "{arg}")'
                               f"{did_you_mean(arg, SCENE_NAMES)}")
                continue
            p = {"scene": scene, "tiling": 1, "yaw": None, "pitch": None, "displace": 0.02}
            for k, lo, hi in (("tiling", 1, 16), ("yaw", -360, 360), ("pitch", -89, 89), ("displace", 0, 0.3)):
                if k in opts:
                    p[k] = number(chk, opts[k], where, k, "int" if k == "tiling" else "num", lo, hi)
            spec["preview"] = p
        elif word == "name":
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", arg):
                chk.add(where, "name must be one word of letters, digits, - or _")
            else:
                spec["name"] = arg
        else:
            chk.add(where, f'"{word}" is not a plan word{did_you_mean(word, WORDS)}. '
                           f'Words: {", ".join(WORDS)}')
    if spec["steps"]:
        check_raw_steps(spec["steps"], chk, inputs)
    if spec["material"] is None and not any("material" in p for p in chk.items):
        chk.add("plan", f"no material line; start with: {WORD_USAGE['material']}")
    return spec


# ---------- the graph ----------

ENGINE_MAPS = {  # identifier per map, and how AO/roughness/metallic are packed
    "none": {"basecolor": "basecolor", "normal": "normal", "roughness": "roughness", "metallic": "metallic",
             "height": "height", "ao": "ambientocclusion"},
    "godot": {"basecolor": "albedo", "normal": "normal", "orm": "orm", "height": "height"},
    "unreal": {"basecolor": "BaseColor", "normal": "Normal", "orm": "ORM", "height": "Height"},
    "gltf": {"basecolor": "baseColor", "normal": "normal", "orm": "occlusionRoughnessMetallic",
             "height": "height"},
    "unity": {"basecolor": "Albedo", "normal": "Normal", "metalsmooth": "MetallicSmoothness",
              "ao": "Occlusion", "height": "Height"},
}
USAGES = {"basecolor": 0, "normal": 1, "roughness": 2, "metallic": 3, "height": 4, "ao": 5, "orm": 9,
          "metalsmooth": 9}


def grey(v: float) -> list:
    return [v, v, v, 1.0]


def build_steps(spec: dict) -> tuple[list[dict], list[str]]:
    """The batch steps that build the whole material graph, and the exposed input names."""
    s = dict(spec["material"])
    s["_size"] = spec["size"]
    f = Fn()
    x, y = f.pos()
    h, tone, gap, wear = RECIPES[s["_name"]]["fn"](f, x, y, s)
    pattern = f.vec4(clamp(h), clamp(tone), clamp(f.lit(gap)), clamp(f.lit(wear)))
    steps: list[dict] = []
    ids = {}

    def add(key, def_, params=None, src=None):
        p = {"def": def_, "params": params or {}}
        if src is not None:
            p["connectFrom"] = {"node": ids[src]}
        steps.append({"id": "graph.node.add", "params": p})
        ids[key] = len(ids) + 1
        return ids[key]

    def link(a, b, port=None):
        p = {"from": ids[a], "to": ids[b]}
        if port:
            p["toPort"] = port
        steps.append({"id": "graph.connect", "params": p})

    add("pattern", "pixel_processor", {"color_mode": True, "function": {"t": "function", "v": f.graph(pattern)}})
    for key, ch in (("height", "red"), ("tone", "green"), ("gap", "blue"), ("wear", "alpha")):
        add(key, "grayscale_conversion", {**{c: 0.0 for c in ("red", "green", "blue", "alpha")}, ch: 1.0},
            src="pattern")
    g = s["gap_name"]
    add("c1", "uniform", {"color": s["color"], "color_mode": True})
    add("c2", "uniform", {"color": s["color2"], "color_mode": True})
    add("cg", "uniform", {"color": s[g], "color_mode": True})
    add("cd", "uniform", {"color": s["dirt"], "color_mode": True})
    add("mix1", "blend", {"mode": 0})
    link("c2", "mix1", "foreground"), link("c1", "mix1", "background"), link("tone", "mix1", "mask")
    add("mix2", "blend", {"mode": 0})
    link("cg", "mix2", "foreground"), link("mix1", "mix2", "background"), link("gap", "mix2", "mask")
    add("base", "blend", {"mode": 0, "opacity": s["dirt_amount"]})
    link("cd", "base", "foreground"), link("mix2", "base", "background"), link("wear", "base", "mask")
    color_out = "base"
    if s.get("moss", 0) > 0:  # a second processor reads the height map: moss fills low places first
        fm = Fn()
        mx_, my_ = fm.pos()
        h = fm.node("samplelum", [fm.node("get_float2", value={"t": "text", "v": "$pos"})], {"t": "int", "v": 0})
        patch = fbm(mx_, my_, 6, 4, s["seed"] + 11)
        fine = fbm(mx_, my_, 32, 3, s["seed"] + 12)
        t = (1 - h) * 0.9 + (patch - 0.5) * 1.6 + (fine - 0.5) * 0.5 + s["moss"] * 1.4 - 1.25
        mask = smoothstep(0.0, 0.2, t)
        add("mossfn", "pixel_processor", {"color_mode": True, "function": {"t": "function", "v": fm.graph(
            fm.vec4(clamp(mask), clamp(fine * 1.4 - 0.2), 0.0, 1.0))}}, src="height")
        add("mossmask", "grayscale_conversion", {"red": 1.0, "green": 0.0, "blue": 0.0, "alpha": 0.0}, src="mossfn")
        add("mossshade", "grayscale_conversion", {"red": 0.0, "green": 1.0, "blue": 0.0, "alpha": 0.0},
            src="mossfn")
        mc = s["moss_color"]
        dark = "#" + "".join(f"{int(int(mc[i:i + 2], 16) * 0.55):02x}" for i in (1, 3, 5))
        add("cm", "uniform", {"color": mc, "color_mode": True})
        add("cm2", "uniform", {"color": dark, "color_mode": True})
        add("mosscol", "blend", {"mode": 0})
        link("cm", "mosscol", "foreground"), link("cm2", "mosscol", "background"), link("mossshade", "mosscol", "mask")
        add("mossy", "blend", {"mode": 0})
        link("mosscol", "mossy", "foreground"), link("base", "mossy", "background"), link("mossmask", "mossy", "mask")
        color_out = "mossy"
    add("r1", "uniform", {"color": grey(s["roughness"]), "color_mode": False})
    add("rg", "uniform", {"color": grey(s[f"{g}_roughness"]), "color_mode": False})
    add("rmix", "blend", {"mode": 0})
    link("rg", "rmix", "foreground"), link("r1", "rmix", "background"), link("gap", "rmix", "mask")
    add("rough", "blend", {"mode": 9, "opacity": 0.35})  # Overlay: the pattern's tone varies roughness a little
    link("tone", "rough", "foreground"), link("rmix", "rough", "background")
    if color_out == "mossy":  # moss is matte
        add("rm", "uniform", {"color": grey(0.95), "color_mode": False})
        add("roughm", "blend", {"mode": 0})
        link("rm", "roughm", "foreground"), link("rough", "roughm", "background"), link("mossmask", "roughm", "mask")
        rough_out = "roughm"
    else:
        rough_out = "rough"
    add("metal", "uniform", {"color": grey(s["metallic"]), "color_mode": False})
    add("normal", "normal", {"intensity": s["bump"], "opengl": spec["engine"] != "unreal"}, src="height")
    add("ao", "levels", {"out_low": grey(0.35)}, src="height")
    maps = ENGINE_MAPS[spec["engine"]]
    sources = {"basecolor": color_out, "normal": "normal", "roughness": rough_out, "metallic": "metal",
               "height": "height", "ao": "ao"}
    if "orm" in maps:  # R = AO, G = roughness, B = metallic
        add("orm1", "channels_shuffle", {"red": 0, "green": 4, "blue": 8, "alpha": 9})
        link("ao", "orm1", "input1"), link(rough_out, "orm1", "input2")
        add("orm", "channels_shuffle", {"red": 0, "green": 1, "blue": 4, "alpha": 9})
        link("orm1", "orm", "input1"), link("metal", "orm", "input2")
        sources["orm"] = "orm"
    if "metalsmooth" in maps:  # Unity: metallic in RGB, smoothness (1 - roughness) in alpha
        add("smooth", "levels", {"out_low": grey(1.0), "out_high": grey(0.0)}, src=rough_out)
        add("ms", "channels_shuffle", {"red": 0, "green": 0, "blue": 0, "alpha": 4})
        link("metal", "ms", "input1"), link("smooth", "ms", "input2")
        sources["metalsmooth"] = "ms"
    for key, ident in maps.items():
        add("out_" + key, "output", {"identifier": ident, "usage": USAGES[key]})
        link(sources[key], "out_" + key)
    # The 3D preview reads maps by usage and can't unpack ORM: without these it rendered packed
    # materials glossy and washed out. Exports leave preview_* outputs out.
    for key in ("roughness", "metallic", "ao"):
        if key not in maps:
            add("prev_" + key, "output", {"identifier": "preview_" + key, "usage": USAGES[key]})
            link(sources[key], "prev_" + key)
    exposed = [("color", "c1", "color"), ("color2", "c2", "color"), (g, "cg", "color"), ("dirt", "cd", "color"),
               ("dirt_amount", "base", "opacity"), ("roughness", "r1", "color"), (f"{g}_roughness", "rg", "color"),
               ("metallic", "metal", "color"), ("bump", "normal", "intensity")]
    if color_out == "mossy":
        exposed.append(("moss_color", "cm", "color"))
    for name, node, param in exposed:
        steps.append({"id": "graph.exposed.add", "params": {"id": name, "bind": {"node": ids[node], "param": param}}})
    steps += [{"id": st["id"], "params": st["params"]} for st in spec["steps"]]
    return steps, [e[0] for e in exposed]


# ---------- MaterialCraft ----------

_CACHE: dict = {}


def commands() -> dict:
    if "commands" not in _CACHE:
        _CACHE["commands"] = {c["id"]: c.get("params") for c in APP.json("commands")}
    return _CACHE["commands"]


def node_library() -> list:
    if "nodes" not in _CACHE:
        _CACHE["nodes"] = APP.json("nodes")
    return _CACHE["nodes"]


def tmpdir() -> Path:
    d = STATE / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(dir=d))


def build_package(spec: dict, work: Path) -> Path:
    """Write the material as a package (.sbs) in work/, built and cooked by MaterialCraft."""
    name = spec["name"] or spec["material"]["_name"]
    base, pkg = work / "base.sbs", work / f"{name}.sbs"
    APP.cli("new", "empty", str(base), "--size", str(spec["size"]), "--name", name)
    steps, _ = build_steps(spec)
    job = work / "job.json"
    job.write_text(json.dumps({"open": str(base), "steps": steps, "save": str(pkg)}))
    try:
        out = APP.cli("batch", str(job), ok_codes=(0, 1))
    except Failed as e:
        fail(f"MaterialCraft refused the material: {e}")
    try:
        res = json.loads(out[:out.rindex("}") + 1])
    except ValueError:
        fail("MaterialCraft gave no result: " + out.strip()[-300:])
    if res.get("failed"):
        bad = res["failed"]
        idx = bad.get("index", 0)
        user = [st for st in spec["steps"]]
        first_user = len(steps) - len(user)
        if user and first_user <= idx < first_user + len(user):
            print(f"FAILED at {user[idx - first_user]['_where']}: {bad.get('error')}")
            print("nothing was saved; fix that line and run again.")
            sys.exit(1)
        fail(f"MaterialCraft could not build the material ({bad.get('error')}); nothing was saved")
    errors = [n for n in (res.get("results") or [{}])[-1].get("nodes", []) if n.get("error")] \
        if isinstance((res.get("results") or [None])[-1], dict) else []
    if errors:
        fail(f"MaterialCraft could not cook node {errors[0].get('id')}: {errors[0].get('error')}")
    if not pkg.exists():
        fail("MaterialCraft reported success but wrote no package")
    return pkg


def export_maps(pkg: Path, dst: Path, spec: dict, sets: dict | None = None, outputs: list | None = None) -> list[Path]:
    """Cook and write the maps named in outputs (default: every output but the preview_* ones)."""
    if outputs is None:
        outputs = [o for o in output_names(pkg) if not o.startswith("preview_")]
    # MaterialCraft won't write over a file, so export into a fresh folder beside dst and move the maps in
    # (an existing dst got past guard_outputs only with --replace).
    stage = Path(tempfile.mkdtemp(prefix=".mc-export-", dir=dst.parent))
    p = {"dir": str(stage), "format": spec["format"], "size": spec["size"], "pattern": "$(graph)_$(identifier)",
         "outputs": outputs}
    if spec["format"] in ("png", "tga", "exr"):
        p["depth"] = 32 if spec["format"] == "exr" else spec["depth"]
    steps = [{"id": "graph.exposed.set", "params": {"id": k, "value": v}} for k, v in (sets or {}).items()]
    steps.append({"id": "file.export", "params": p})
    try:
        job = stage / "export.json"
        job.write_text(json.dumps({"open": str(pkg), "steps": steps}))
        out = APP.cli("batch", str(job), ok_codes=(0, 1))
        job.unlink()
        try:
            res = json.loads(out[:out.rindex("}") + 1])
        except ValueError:
            fail("MaterialCraft gave no result: " + out.strip()[-300:])
        if res.get("failed"):
            fail(f"MaterialCraft could not export: {res['failed'].get('error')}")
        files = []
        for f_ in (res["results"][-1] or {}).get("files", []):
            os.replace(f_, dst / Path(f_).name)
            files.append(dst / Path(f_).name)
        return files
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def output_names(pkg: Path, nodes: list | None = None) -> list[str]:
    nodes = package_info(pkg)[0] if nodes is None else nodes
    names = []
    for n in nodes:
        ident = n.get("params", {}).get("identifier")
        ident = ident.get("v") if isinstance(ident, dict) else ident
        if n.get("def") == "output" and ident:
            names.append(ident)
    return names


def render(pkg: Path, out: Path, preview: dict, sets: list[str] = ()) -> None:
    args = ["render", str(pkg), str(out), "--size", "768x768", "--view", "3d", "--scene", preview["scene"], "--hq",
            "--displacement", str(preview.get("displace", 0.02))]
    if preview.get("tiling", 1) and preview["tiling"] > 1:
        args += ["--tiling", str(preview["tiling"])]
    for k in ("yaw", "pitch"):
        if preview.get(k) is not None:
            args += [f"--{k}", str(preview[k])]
    for kv in sets:
        args += ["--set", kv]
    APP.cli(*args)
    if not out.exists():
        fail(f"MaterialCraft reported success but {out} is not there")


def inside_sandbox(p: Path) -> bool:
    """Only the Flatpak is held to home and /tmp; a native install writes wherever the user can (lite)."""
    return in_sandbox(p)


def own_files(dst: Path, names: list[str], extra: tuple[str, ...] = ()) -> list[Path]:
    """This tool's earlier outputs in the maps folder dst, which --replace clears: the files its manifest
    lists, and the names this run could write (NAME_<map>.<format> for each graph NAME, and extra).
    Nothing else in the folder is ever touched."""
    if not dst.is_dir():
        return []
    try:
        listed = json.loads((dst / MANIFEST).read_text()).get("files", [])
        listed = [n for n in listed if isinstance(n, str)] if isinstance(listed, list) else []
    except (OSError, ValueError, AttributeError):
        listed = []
    idents = sorted({i for m in ENGINE_MAPS.values() for i in m.values()})
    listed += [f"{n}_{i}.{e}" for n in names for i in idents for e in FORMATS] + list(extra)
    found = []
    for n in listed:
        if not n or n != Path(n).name or n.startswith("."):
            continue  # only plain names in this folder
        p = dst / n
        if p.is_file() and not p.is_symlink() and p not in found:
            found.append(p)
    return found


def finish_folder(dst: Path, files: list[Path], old: list[Path]) -> list[Path]:
    """After a successful save into dst: remove this tool's earlier files the new ones didn't replace,
    and record the new ones in the manifest. Returns what was removed."""
    stale = [p for p in old if p not in files and p.is_file()]
    for p in stale:
        p.unlink()
    (dst / MANIFEST).write_text(json.dumps({"tool": "materialcraft-lite", "files": [p.name for p in files]}))
    return stale


def print_saved(dst: Path, files: list[Path], stale: list[Path]) -> None:
    print(f"saved {len(files)} files in {dst}:")
    for p in files:
        print(f"  {p.name}  ({p.stat().st_size // 1024} KB)")
    if stale:
        names = ", ".join(p.name for p in stale[:6]) + (", ..." if len(stale) > 6 else "")
        print(f"removed {len(stale)} older file(s) this tool had saved there: {names}")


# ---------- commands ----------

HELP = """materialcraft-lite: tileable PBR materials for games with MaterialCraft (ArtCraft's Substance Designer).

  make PLAN OUT        build the PLAN (a file, or the lines in quotes):
                         OUT a folder -> texture maps (+ the .sbs package, + preview.png with a preview line)
                         OUT.png      -> a 3D preview render;   OUT.sbs -> the package only
  check PLAN           report every mistake in a PLAN without running it
  materials [NAME]     list the materials (recipes), or one material's settings
  look FILE            describe a map or render: size, brightness, average colour, 3x3 colour grid
  tiles FOLDER|FILE    check that every map in FOLDER (or one map) repeats without a visible seam
  export PKG.sbs NEWFOLDER [name=value ...]   re-export a saved package with new inputs (color, color2...);
                         NEWFOLDER.png -> a preview with those inputs
  info PKG.sbs         the package's nodes (ids for step lines) and its inputs
  nodes [WORD]         MaterialCraft's node library     commands [WORD]   its commands     params ID
  start [PKG.sbs]      open MaterialCraft with remote control (its own window)
  show PLAN            build the PLAN and open it in the started app
  do ID [key=value ...]  run one command in the started app
  snap OUT.png         a screenshot of the started app
  quit                 close the app that start opened

Plan lines (one per line; # comments ok):
  material bricks rows=8 color=#a04a30 mortar=#c8c0b0 roughness=0.8
  size 1024          format png        engine godot        preview ball tiling=2
  step ID key=value  (any MaterialCraft command, after the material is built)
An OUT that already exists is refused; add --replace to remake your own output.
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


def load_plan(arg: str) -> dict:
    """The checked spec; spec["_inputs"] is every file the plan reads (the plan file, files that reading
    steps name), which no output may be."""
    text, _ = read_plan_text(arg, words=set(WORDS))
    p = Path(arg).expanduser()
    inputs = [p.resolve()] if "\n" not in arg and os.path.isfile(p) else []
    chk = Problems()
    spec = compile_plan(text, chk, inputs)
    report(chk)
    spec["_inputs"] = inputs
    return spec


def cmd_make(plan: str, out: str) -> None:
    spec = load_plan(plan)
    dst = Path(out).expanduser().resolve()
    if os.path.isfile(Path(plan).expanduser()) and dst == Path(plan).expanduser().resolve():
        fail("OUT is the plan file: pick a new name, inputs are never overwritten")
    name = spec["name"] or spec["material"]["_name"]
    old: list[Path] = []
    if dst.suffix:
        guard_outputs([dst], spec["_inputs"])
    else:  # every map, the package and the preview, and this tool's earlier files that --replace removes
        new = [dst / f"{name}_{i}.{spec['format']}" for i in ENGINE_MAPS[spec["engine"]].values()]
        new += [dst / f"{name}.sbs"] + ([dst / "preview.png"] if spec["preview"] else [])
        old = own_files(dst, [name], (f"{name}.sbs", "preview.png"))
        guard_outputs([dst, *new, *old], spec["_inputs"])
    if not inside_sandbox(dst.parent if dst.suffix else dst):
        fail(f"{dst} is outside your home folder and /tmp, where the MaterialCraft Flatpak can't write")
    work = tmpdir()
    try:
        if dst.suffix.lower() == ".png":
            if not dst.parent.is_dir():
                fail(f"no such folder: {dst.parent}")
            pkg = build_package(spec, work)
            render(pkg, dst, spec["preview"] or {"scene": "material_ball", "tiling": 1})
            print(f"saved {dst} (preview on {(spec['preview'] or {}).get('scene', 'material_ball')})")
        elif dst.suffix.lower() == ".sbs":
            if not dst.parent.is_dir():
                fail(f"no such folder: {dst.parent}")
            pkg = build_package(spec, work)
            shutil.copy(pkg, dst)
            print(f"saved {dst} (open it in MaterialCraft, or: materialcraft-lite export {dst.name} FOLDER)")
        elif dst.suffix:
            fail(f"can't save {dst.suffix}: OUT is a folder (texture maps), a .png (preview) or a .sbs (package)")
        else:
            if dst.exists() and not dst.is_dir():
                fail(f"{dst} is a file: give a folder name for the texture maps")
            pkg = build_package(spec, work)
            dst.mkdir(parents=True, exist_ok=True)
            files = export_maps(pkg, dst, spec, outputs=list(ENGINE_MAPS[spec["engine"]].values()))
            shutil.copy(pkg, dst / pkg.name)
            files.append(dst / pkg.name)
            if spec["preview"]:
                render(pkg, dst / "preview.png", spec["preview"])
                files.append(dst / "preview.png")
            missing = [p for p in files if not p.exists()]
            if missing:
                fail(f"MaterialCraft reported success but {missing[0]} is not there")
            print_saved(dst, files, finish_folder(dst, files, old))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def cmd_check(plan: str) -> None:
    spec = load_plan(plan)
    m = spec["material"]
    print(f"ok: {m['_name']} at {spec['size']} px, {spec['format']}, engine {spec['engine']}"
          f"{', ' + str(len(spec['steps'])) + ' step(s)' if spec['steps'] else ''}; nothing wrong found")


def cmd_materials(name: str | None) -> None:
    if not name:
        print("materials (material NAME [setting=value ...]):")
        for n, r in RECIPES.items():
            print(f"  {n:9} {r['about']}")
        print("other names: " + ", ".join(f"{a}={n}" for a, n in ALIASES.items()))
        print("settings of one: materialcraft-lite materials NAME")
        return
    n = ALIASES.get(name.lower(), name.lower())
    if n not in RECIPES:
        fail(f'no material "{name}"{did_you_mean(name, list(RECIPES) + list(ALIASES))}')
    r = RECIPES[n]
    c1, c2, cg = r["colors"]
    defaults = {"color": c1, "color2": c2, r["gap"]: cg, "roughness": r["rough"][0], **r.get("defaults", {})}
    print(f"{n}: {r['about']}")
    for k, (kind, d, lo, hi, help_) in recipe_keys(n).items():
        d = defaults.get(k, d)
        rng = f"{fmt(lo)}-{fmt(hi)}" if kind in ("int", "num") else "/".join(lo) if kind == "choice" else \
            "true/false" if kind == "flag" else "#rrggbb"
        shown = ("true" if d else "false") if isinstance(d, bool) else fmt(d) if isinstance(d, float) else d
        print(f"  {k}={shown}  ({rng}) {help_}")


def picture(path: str):
    try:
        p = resolve(path, Path.cwd(), "FILE")
    except Failed as e:
        fail(str(e))
    data = p.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        fail(f"{p.name} is not a PNG: export maps as png to check them")
    try:
        return p, decode_png(data)  # 8- or 16-bit
    except Failed as e:
        fail(f"{p.name}: {e}")


def cmd_look(path: str) -> None:
    p, (w, h, px) = picture(path)
    describe(f"{p.name} ({w}x{h})", w, h, px)


def seam(w: int, h: int, px: list) -> tuple[float, float, float, float]:
    """Mean colour step across the wrap edges (left|right, top|bottom), and the biggest such step
    between neighbouring columns/rows inside. A seam is a jump bigger than any edge inside the picture
    (a pattern's own edge may fall exactly on the border: a checker square does)."""
    d = lambda a, b: sum(abs(a[i] - b[i]) for i in range(3)) / 3  # noqa: E731
    col = lambda a, b: sum(d(px[yy * w + a], px[yy * w + b]) for yy in range(h)) / h  # noqa: E731
    row = lambda a, b: sum(d(px[a * w + xx], px[b * w + xx]) for xx in range(w)) / w  # noqa: E731
    inside_x = max(col(k, k - 1) for k in range(1, w))
    inside_y = max(row(k, k - 1) for k in range(1, h))
    return col(0, w - 1), row(0, h - 1), inside_x, inside_y


def tiles_one(p: Path, w: int, h: int, px: list) -> bool:
    lr, tb, mx_, my_ = seam(w, h, px)
    ok = lr <= mx_ * 1.05 + 3 and tb <= my_ * 1.05 + 3
    print(f"{p.name}: {'tiles' if ok else 'SEAM'} (left/right edge step {lr:.1f}, biggest inside {mx_:.1f}; "
          f"top/bottom {tb:.1f}, biggest inside {my_:.1f})")
    return ok


def cmd_tiles(path: str) -> None:
    """One map, or every PNG map in a folder (the preview render is skipped)."""
    target = Path(path).expanduser().resolve()
    if target.is_dir():
        maps = sorted(p for p in target.glob("*.png") if p.name != "preview.png")
        if not maps:
            fail(f"no PNG maps in {target}: make them with format png, or name one map")
        results = [tiles_one(p, *picture(str(p))[1]) for p in maps]
        bad = results.count(False)
    else:
        p, (w, h, px) = picture(path)
        bad = 0 if tiles_one(p, w, h, px) else 1
    if bad:
        print(f"tiles: NO, a seam shows where it repeats ({bad} map(s))")
        sys.exit(1)
    print("tiles: yes, no visible seam")


def cmd_export(pkg_arg: str, out: str, args: list[str]) -> None:
    try:
        pkg = resolve(pkg_arg, Path.cwd(), "PKG")
    except Failed as e:
        fail(str(e))
    sets = {}
    for kv in args:
        if not re.fullmatch(r"[A-Za-z_]\w*=\S+", kv):
            fail(f'"{kv}" is not name=value (e.g. color=#a04a30 roughness=0.4)')
        k, v = kv.split("=", 1)
        try:
            sets[k] = json.loads(v)
        except json.JSONDecodeError:
            sets[k] = v
    nodes, exposed, size, gname = package_info(pkg)
    names = [i.get("id") for i in exposed]
    for k in sets:
        if names and k not in names:
            fail(f'{pkg.name} has no input "{k}"{did_you_mean(SYNONYMS.get(k, k), names)} '
                 f'(its inputs: {", ".join(names)})')
    dst = Path(out).expanduser().resolve()
    if dst == pkg:
        fail("OUT is the package itself: pick a new name, inputs are never overwritten")
    if dst == pkg.parent:
        fail("OUT is the package's own folder: pick a new folder, inputs are never overwritten")
    old: list[Path] = []
    outputs = [o for o in output_names(pkg, nodes) if not o.startswith("preview_")]
    if dst.suffix:
        guard_outputs([dst], [pkg])
    else:  # the maps, and this tool's earlier files that --replace removes
        old = own_files(dst, [gname] if gname else [])
        guard_outputs([dst, *[dst / f"{gname}_{o}.png" for o in outputs], *old], [pkg])
    spec = {"format": "png", "depth": 8, "size": size}
    if dst.suffix.lower() == ".png":
        if sets:  # render a recoloured copy
            work = tmpdir()
            try:
                job = work / "set.json"
                tmp_pkg = work / pkg.name
                job.write_text(json.dumps({"open": str(pkg), "steps": [
                    {"id": "graph.exposed.set", "params": {"id": k, "value": v}} for k, v in sets.items()],
                    "save": str(tmp_pkg)}))
                APP.cli("batch", str(job))
                render(tmp_pkg, dst, {"scene": "material_ball", "tiling": 1})
            finally:
                shutil.rmtree(work, ignore_errors=True)
        else:
            render(pkg, dst, {"scene": "material_ball", "tiling": 1})
        print(f"saved {dst} ({dst.stat().st_size // 1024} KB)")
        return
    if dst.suffix:
        fail("OUT is a folder (maps) or a .png (preview)")
    dst.mkdir(parents=True, exist_ok=True)
    files = export_maps(pkg, dst, spec, sets, outputs)
    missing = [p for p in files if not p.exists()]
    if missing or not files:
        fail(f"MaterialCraft reported success but {missing[0] if missing else 'no map'} is not there")
    print_saved(dst, files, finish_folder(dst, files, old))


def package_info(pkg: Path) -> tuple[list, list, int, str]:
    """Its first graph's nodes, exposed inputs, size and name (map files are named NAME_<output>)."""
    d = APP.json("info", str(pkg))
    g = d.get("graph") or (d.get("graphs") or [{}])[0]
    name = g.get("name") if isinstance(g.get("name"), str) else ""
    return g.get("nodes", []), g.get("exposed", []), max(g.get("size") or [1024]), name


def cmd_info(pkg_arg: str) -> None:
    try:
        pkg = resolve(pkg_arg, Path.cwd(), "PKG")
    except Failed as e:
        fail(str(e))
    nodes, exposed, size, _ = package_info(pkg)
    print(f"{pkg.name}: {len(nodes)} nodes, {size} px")
    for n in nodes:
        extra = n.get("params", {}).get("identifier", {})
        ident = f" -> {extra.get('v')}" if isinstance(extra, dict) and extra.get("v") else ""
        print(f"  node {n.get('id')}: {n.get('def')}{ident}")
    if exposed:
        print("inputs (export PKG OUT name=value): " + ", ".join(str(e.get("id")) for e in exposed))


def cmd_nodes(word: str | None) -> None:
    rows = [n for n in node_library() if not word or word.lower() in n["id"].lower()
            or word.lower() in n.get("description", "").lower()]
    if not rows:
        fail(f'no node matches "{word}"')
    for n in rows:
        params = ", ".join(p["id"] for p in n.get("params", []))
        ins = ", ".join(i["id"] for i in n.get("inputs", []))
        print(f"{n['id']}: inputs [{ins}] params [{params}]")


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


# ---------- the open app ----------

def live_state() -> dict:
    try:
        return json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("the app is not started: run materialcraft-lite start")


def live_call(method: str, params: dict | None = None):
    st = live_state()
    try:
        sock = socket.create_connection(("127.0.0.1", st["port"]), timeout=300)
    except OSError:
        fail("the app is not running: run materialcraft-lite start")
    f = sock.makefile("r", encoding="utf-8")
    token = (STATE / "control.token").read_text().strip()
    reply = None
    for i, (m, p) in enumerate((("auth", {"token": token}), (method, params or {})), 1):
        sock.sendall((json.dumps({"id": i, "method": m, "params": p}) + "\n").encode())
        line = f.readline()
        if not line:
            fail("the app closed the connection")
        reply = json.loads(line)
        if reply.get("ok") is False or reply.get("error"):
            err = reply.get("error")
            raise Failed(err.get("message", json.dumps(err)) if isinstance(err, dict) else str(err))
    sock.close()
    return reply.get("result")


def cmd_start(pkg: str | None, port: int) -> None:
    import secrets
    try:
        st = json.loads((STATE / "state.json").read_text())
        socket.create_connection(("127.0.0.1", st["port"]), timeout=1).close()
        print(f"already running on port {st['port']}")
        return
    except (OSError, ValueError, KeyError):
        pass
    extra = []
    if pkg:
        try:
            extra.append(str(resolve(pkg, Path.cwd(), "PKG")))
        except Failed as e:
            fail(str(e))
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        fail(f"port {port} is busy: pick another with --port N")
    except OSError:
        pass
    STATE.mkdir(parents=True, exist_ok=True)
    old = os.umask(0o077)
    (STATE / "control.token").write_text(secrets.token_hex(32))
    os.umask(old)
    # any install (2026-12-03): the found one's window; the token only in the environment, never argv
    run = APP.launch(*extra, "--control", str(port), gui=True, env={"MATERIALCRAFT_NO_PREFS": "1"},
                     secret_env={"MATERIALCRAFT_CONTROL_TOKEN": (STATE / "control.token").read_text()})
    log = open(STATE / "app.log", "w")
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, **detached())
    for _ in range(120):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            (STATE / "state.json").write_text(json.dumps({"port": port, "pid": proc.pid}))
            print(f"MaterialCraft is open, remote control on port {port}")
            return
        except OSError:
            APP.stopped(proc, STATE / "app.log")  # a native app that died at once
            time.sleep(0.5)
    fail(f"MaterialCraft did not start in 60 s; see {STATE / 'app.log'}")


def cmd_show(plan: str) -> None:
    spec = load_plan(plan)
    live_state()
    d = STATE / "live"
    d.mkdir(parents=True, exist_ok=True)
    work = tmpdir()
    try:
        pkg = build_package(spec, work)
        target = d / pkg.name
        shutil.copy(pkg, target)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    try:
        live_call("command.run", {"id": "file.open", "params": {"path": str(target)}})
        live_call("command.run", {"id": "view.3d.outputs", "params": {}})
        if spec["preview"]:
            live_call("command.run", {"id": "view.3d", "params": {"scene": spec["preview"]["scene"],
                                                                  "tiling": spec["preview"]["tiling"]}})
    except Failed as e:
        fail(f"the app refused it: {e}")
    print(f"ok: {spec['material']['_name']} is open in MaterialCraft ({target})")


def cmd_do(ident: str, rest: list[str]) -> None:
    chk = Problems()
    s = parse_step("do", " ".join([ident, *rest]), chk)
    if s:
        check_raw_steps([s], chk, plan=False)
    report(chk, then="run")
    try:
        res = live_call("command.run", {"id": s["id"], "params": s["params"]})
    except Failed as e:
        fail(str(e))
    print(json.dumps(res)[:2000])


def cmd_snap(out: str) -> None:
    dst = Path(out).expanduser().resolve()
    if dst.suffix.lower() != ".png" or not dst.parent.is_dir():
        fail("snap needs OUT.png in an existing folder")
    import base64
    try:
        res = live_call("view.screenshot", {})
    except Failed as e:
        fail(str(e))
    data = base64.b64decode((res or {}).get("png", ""))
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        fail("the app sent no picture")
    dst.write_bytes(data)
    print(f"saved {dst} ({res.get('width')}x{res.get('height')}, the app's 3D view)")


def cmd_quit() -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("no app was started by materialcraft-lite")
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
    need = {"make": 2, "check": 1, "materials": 0, "look": 1, "tiles": 1, "export": 2, "info": 1, "nodes": 0,
            "commands": 0, "params": 1, "start": 0, "show": 1, "do": 1, "snap": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run materialcraft-lite with no arguments for help')
    port = LIVE_PORT
    if "--port" in args:
        i = args.index("--port")
        if i + 1 >= len(args) or not args[i + 1].isdigit():
            fail("--port needs a number")
        port = int(args[i + 1])
        del args[i:i + 2]
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run materialcraft-lite with no arguments for help")
    first = args[0] if args else None
    if cmd == "make":
        args = plan_and_out(args, plan_first=True)  # either order works
    try:
        {"make": lambda: cmd_make(args[0], args[1]), "check": lambda: cmd_check(first),
         "materials": lambda: cmd_materials(first), "look": lambda: cmd_look(first),
         "tiles": lambda: cmd_tiles(first), "export": lambda: cmd_export(args[0], args[1], args[2:]),
         "info": lambda: cmd_info(first), "nodes": lambda: cmd_nodes(first), "commands": lambda: cmd_commands(first),
         "params": lambda: cmd_params(first), "start": lambda: cmd_start(first, port),
         "show": lambda: cmd_show(first), "do": lambda: cmd_do(args[0], args[1:]), "snap": lambda: cmd_snap(first), "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
