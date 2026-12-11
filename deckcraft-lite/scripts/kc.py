#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a deckcraft/
# app: DeckCraft 0.20.0 (99f845c69)
"""deckcraft-lite: slide decks with DeckCraft (ArtCraft's PowerPoint) from plain plan lines.

A plan is lines like `theme Ember`, `title Acme sub=Series A`, `slide The problem`, `- a bullet`,
`chart column Revenue`, `notes ...`; `make` checks every line against DeckCraft's own lists, builds the
deck in one headless DeckCraft (its MCP server) and saves OUT by its ending (.pptx .pdf .png .gif ...).
Run with no arguments for help. Standard library only; lite.py sits next to this file.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lite import detached, end_process  # noqa: E402
from lite import plan_and_out  # noqa: E402
from lite import (App, Failed, Mcp, Problems, check_steps, decode_png, describe, did_you_mean,  # noqa: E402
                  encode_png, fail, fmt, guard_outputs, out_path, parse_step, prose_params, read_plan_text,
                  report, resolve, settings, sheet)

APP = App("ai.storyteller.deckcraft", "deckcraft-cli")
STATE = Path(os.environ.get("DECKCRAFT_LITE_STATE") or Path.home() / ".cache" / "deckcraft-lite")
LIVE_PORT = 7965  # not DeckCraft's default 7979, so the user's own open app is never driven
DECKS = (".pptx", ".deckcraft", ".ppsx", ".potx")
OUTS = DECKS + (".pdf", ".png", ".jpg", ".gif", ".md", ".txt", ".rtf")
INS = DECKS
PICS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff")
# DeckCraft accepts any chart type name and silently draws a clustered column for one it doesn't know,
# so the tool checks against this list (the app's own type names, read from deckcraft-cli 0.20.0).
CHARTS = ("column", "stackedColumn", "percentColumn", "bar", "stackedBar", "percentBar", "line", "lineMarkers",
          "stackedLine", "area", "stackedArea", "pie", "doughnut", "scatter", "bubble", "radar", "filledRadar",
          "stock", "surface", "histogram", "pareto", "boxWhisker", "waterfall", "funnel", "treemap", "sunburst",
          "combo")
# Table styles: DeckCraft stores any name; these are the ones that draw.
TABLE_STYLES = ("none", "grid") + tuple(f"{k}-{c}" for k in ("light1", "light2", "light3", "medium1", "medium2",
                                                              "medium3", "medium4", "dark1", "dark2")
                                        for c in ("accent1", "accent2", "accent3", "accent4", "accent5", "accent6",
                                                  "tx1"))
CHART_NAMES = {"Clustered Column": "column", "Stacked Column": "stackedColumn", "100% Stacked Column": "percentColumn",
               "Clustered Bar": "bar", "Stacked Bar": "stackedBar", "100% Stacked Bar": "percentBar", "Line": "line",
               "Line with Markers": "lineMarkers", "Stacked Line": "stackedLine", "Area": "area",
               "Stacked Area": "stackedArea", "Pie": "pie", "Doughnut": "doughnut", "Scatter": "scatter",
               "Bubble": "bubble", "Radar": "radar", "Filled Radar": "filledRadar", "Stock": "stock",
               "Surface": "surface", "Histogram": "histogram", "Pareto": "pareto", "Box and Whisker": "boxWhisker",
               "Waterfall": "waterfall", "Funnel": "funnel", "Treemap": "treemap", "Sunburst": "sunburst",
               "Combo": "combo"}
DIAGRAM_BASE = ("list", "process", "cycle", "hierarchy", "pyramid", "matrix")
DIAGRAM_ALIASES = {"loop": "cycle", "circle": "cycle", "steps": "process", "flow": "process",
                   "flowchart": "process", "org": "orgChart", "tree": "hierarchy", "grid": "matrix",
                   "bullets": "list", "chevrons": "chevron", "arrows": "process"}
SIZES = {"16x9": {"preset": "widescreen"}, "4x3": {"preset": "standard"}, "16x10": {"preset": "16:10"},
         "a4": {"preset": "a4"}, "letter": {"preset": "letter"}, "9x16": {"w": 540, "h": 960},
         "1x1": {"w": 540, "h": 540}, "4x5": {"w": 540, "h": 675}}
PLACES = ("left", "right", "top", "bottom", "center", "full", "top-left", "top-right", "bottom-left",
          "bottom-right")
TARGETS = ("title", "bullets", "body", "left", "right", "image", "chart", "table", "diagram", "text", "shape",
           "icon", "quote", "number", "caption", "everything")
STARTS = {"click": "onClick", "with": "withPrevious", "after": "afterPrevious"}
REFUSE = ("file.save", "file.saveAs", "file.saveTemplate", "file.saveBytes", "file.export", "file.close",
          "file.new", "file.open", "app.quit")
# Raw steps that change a file the shared check (lite.step_files) can't tell from their names and docs.
OWN_WRITES = {"review.addToDictionary": "it adds the word to your spelling dictionary file"}
# Raw steps that read the file at path= (their docs don't say so): an existing one is an input, never OUT.
STEP_READS = ("insert.picture", "insert.audio", "insert.video", "insert.photoAlbum", "picture.change",
              "smartArt.picture", "transition.sound")

SLIDE_WORDS = ("title", "section", "slide", "columns", "image", "meme", "quote", "big", "chart", "table",
               "diagram", "blank")
DECK_WORDS = ("theme", "size", "footer", "numbers", "pdf", "gif", "png", "replace", "delete", "on")
SLIDE_LINES = ("notes", "transition", "animate", "background", "add", "labels", "series", "row", "left", "right",
               "step", "hide")
WORDS = SLIDE_WORDS + DECK_WORDS + SLIDE_LINES

USAGE = {
    "theme": "theme NAME [colors=SCHEME] [fonts=SCHEME] [variant=1-4]   (names: deckcraft-lite list themes)",
    "size": "size 16x9|4x3|16x10|a4|letter|9x16|1x1|4x5, or size WxH in points (16x9 is 960x540)",
    "footer": "footer TEXT   (on every slide but the title slide)",
    "numbers": "numbers   (slide numbers on every slide but the title slide)",
    "pdf": "pdf slides|notes|handouts [per=1|2|3|4|6|9] [paper=letter|a4|legal|a3] [orientation=portrait|landscape]",
    "gif": "gif [seconds=5] [width=960] [loop=true]   (one frame per slide)",
    "png": "png [scale=2]   (pixels per point: 2 makes 1920x1080)",
    "replace": "replace OLD TEXT with=NEW TEXT   (everywhere in the deck)",
    "delete": "delete N   (slide N of the deck you are editing, 1 = first)",
    "on": "on N [title=NEW TITLE]   (the lines below change slide N of the deck you are editing)",
    "title": "title TEXT [sub=SUBTITLE]   (a title slide)",
    "section": "section TEXT [sub=TEXT]   (a section divider slide)",
    "slide": "slide TITLE [numbered=true]   (then - bullet lines)",
    "columns": "columns TITLE   (then left [HEADING], - bullets, right [HEADING], - bullets)",
    "image": "image FILE [title=TEXT] [caption=TEXT] [fit=contain|cover]",
    "meme": "meme FILE [top=TEXT] [bottom=TEXT]",
    "quote": "quote TEXT [by=NAME]",
    "big": "big TEXT [label=TEXT] [title=TEXT]   (one big number or word)",
    "chart": "chart TYPE [TITLE] [legend=bottom|right|top|left|none] [values=true]   (then labels and series lines)",
    "table": "table [TITLE] [style=medium2-accent1]   (then row A | B | C lines; the first row is the header)",
    "diagram": "diagram KIND [TITLE] [style=] [colors=]   (then - item lines; deckcraft-lite list diagrams)",
    "blank": "blank   (an empty slide, for add lines)",
    "notes": "notes TEXT   (speaker notes; several notes lines make several paragraphs)",
    "transition": "transition KIND [option=] [duration=SECONDS] [after=SECONDS]   (deckcraft-lite list transitions)",
    "animate": "animate TARGET EFFECT [option=] [start=click|with|after] [duration=SECONDS] [delay=SECONDS]",
    "background": "background #RRGGBB, or background FILE   (before the first slide: every slide)",
    "add": "add image FILE | add text WORDS | add shape PRESET | add icon NAME, with [at=PLACE] and settings",
    "labels": "labels A, B, C   (the chart's categories)",
    "series": "series NAME 1, 2, 3   (one line per data series; as many numbers as labels)",
    "row": "row A | B | C   (one table row; the first row is the header)",
    "left": "left [HEADING]   (the - bullets below go in the left column)",
    "right": "right [HEADING]   (the - bullets below go in the right column)",
    "step": "step ID key=value ...   (any DeckCraft command: deckcraft-lite commands WORD)",
    "hide": "hide   (hide this slide in the show)",
}
ADD_USAGE = {
    "image": "add image FILE [at=PLACE] [fit=contain|cover]",
    "text": "add text WORDS [at=PLACE] [size=PT] [color=#RRGGBB] [bold=true] [align=left|center|right]",
    "shape": "add shape PRESET [at=PLACE] [text=WORDS] [fill=#RRGGBB] [color=#RRGGBB] [size=PT]",
    "icon": "add icon NAME [at=PLACE] [color=#RRGGBB]",
}
HINTS = {  # words models reach for -> what to write instead
    "bullet": "write bullets as lines starting with - (indent two spaces for a sub-point)",
    "bullets": "write bullets as lines starting with - (indent two spaces for a sub-point)",
    "subtitle": "use title TEXT sub=SUBTITLE", "heading": "use slide TITLE (or section TEXT)",
    "picture": "use image FILE (a picture slide) or add image FILE at=right (on the slide above)",
    "photo": "use image FILE, or add image FILE at=right", "logo": "use add image FILE at=top-right",
    "text": "use add text WORDS at=PLACE (on the slide above)",
    "shape": "use add shape PRESET at=PLACE", "icon": "use add icon NAME at=PLACE",
    "note": "use notes TEXT", "speaker": "use notes TEXT", "animation": "use animate TARGET EFFECT",
    "anim": "use animate TARGET EFFECT", "transitions": "use transition KIND",
    "layout": "the slide word picks the layout: title, section, slide, columns, image, quote, big, chart, table, diagram, blank",
    "export": "saving is make's OUT: its ending (.pptx .pdf .png .gif ...) decides the file",
    "save": "saving is make's OUT: its ending decides the file", "font": "use theme NAME fonts=SCHEME (list themes)",
    "fonts": "use theme NAME fonts=SCHEME (list themes)", "colors": "use theme NAME colors=SCHEME (list themes)",
    "color": "use theme NAME colors=SCHEME, or background #RRGGBB", "two": "use columns TITLE",
    "comparison": "use columns TITLE with left HEADING / right HEADING lines", "number": "use big TEXT label=...",
    "stat": "use big TEXT label=...", "smartart": "use diagram KIND", "timeline": "use diagram timeline",
    "agenda": "use slide Agenda, then - bullet lines", "video": "DeckCraft can't make video: save OUT.gif instead",
}

HELP = """deckcraft-lite: slide decks with DeckCraft (ArtCraft's PowerPoint), checked before anything runs.

  make OUT PLAN          build a new deck from the PLAN (a file, or the lines in quotes) and save OUT:
                         .pptx .deckcraft .pdf .png/.jpg (one per slide) .gif .md/.txt/.rtf (outline)
  edit IN OUT PLAN       open the deck IN (.pptx .deckcraft), apply the PLAN, save OUT; IN is never changed
  check PLAN [IN]        report every mistake in a PLAN without building anything (IN: the deck
                         an edit plan is for)
  outline FILE           a deck read back as plan lines: slides, bullets, notes, charts, tables, pictures
  look FILE [N...]       each slide (or slide N): brightness, average colour, 3x3 colour grid
  sheet FILE OUT.png     every slide small on one picture, numbers printed per row
  list WHAT              names a plan can use: themes transitions animations shapes icons charts
                         diagrams tables places targets
  commands [WORD]        list DeckCraft's commands (for step lines)
  params ID              one command's parameters
  start [FILE]           open DeckCraft with remote control (its own window), a new deck or FILE
  show PLAN              apply a PLAN to the deck open in the started app (no saving)
  do ID [key=value ...]  run one command in the started app
  save OUT               save or export the deck open in the started app
  quit                   close the app that start opened

Plan lines (one per line; # comments ok; settings key=value at the end):
  theme Ember                 title Acme Rockets sub=Series A, 2026      slide The problem
  - a bullet                    - a sub-point (indent two spaces)        notes Say this aloud
  columns Before and after    image photo.jpg caption=Our rocket         quote Ship it by=Ann
  big 10x label=cheaper       chart column Revenue / labels 2024, 2025 / series Sales 1, 3
  table Plan / row Q1 | Build diagram cycle Game loop                    transition fade
  animate bullets fly         add image logo.png at=top-right            step ID key=value
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


# ---------- DeckCraft: one MCP process does the whole job ----------

class Engine:
    """DeckCraft's MCP server: headless (its own presentation), or connected to the started app."""

    def __init__(self, port: int | None = None) -> None:
        args = ["mcp"] + (["--connect", f"127.0.0.1:{port}"] if port else [])
        self.m = Mcp(APP.launch(*args), APP)

    def run(self, cid: str, params: dict | None = None):
        return self.m.tool_json("run_command", {"command": cid, "params": params or {}})

    def tool(self, name: str, args: dict | None = None):
        return self.m.tool_json(name, args or {})

    def close(self) -> None:
        try:
            self.m.proc.stdin.close()
            self.m.proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            self.m.proc.kill()


def step_params(doc: str) -> set[str] | None:
    """Parameter names of a command's one-line signature (an enum's trailing `|…` is not open-ended)."""
    return prose_params(re.sub(r"\|?\s*…", "", doc)) if isinstance(doc, str) else None


def step_catalog(commands: dict) -> dict:
    """{id: prose signature} -> what check_steps reads: the parameter names (none known: unchecked) and the
    doc, which the shared check uses to refuse a step that writes a file."""
    out = {}
    for cid, doc in commands.items():
        doc = doc if isinstance(doc, str) else ""
        if cid in STEP_READS:
            doc += " (reads the file at path)"
        out[cid] = {"properties": dict.fromkeys(step_params(doc) or ()), "description": doc}
    return out


def check_step(s: dict, steps: dict, chk: Problems, refuse_msg: str, inputs=None) -> None:
    """One raw step: refused when it saves the deck (refuse_msg) or writes any other file; else its id and
    params are checked, and an existing file it reads is added to inputs (guarded like the plan's pictures)."""
    if s["id"] in OWN_WRITES:
        chk.add(s["_where"], f'leave out "{s["id"]}": {OWN_WRITES[s["id"]]}; only OUT is saved, and no other '
                             "file is changed")
        return
    check_steps([s], steps, chk, refuse=REFUSE, refuse_msg=refuse_msg, lookup="deckcraft-lite commands WORD",
                inputs=inputs)
    if isinstance(inputs, list):
        for f in nested_files(s["params"]):  # the shared check reads top-level params only
            if f not in inputs:
                inputs.append(f)


def nested_files(params, top: bool = True) -> list[Path]:
    """Existing files named by a path= key below the top level of a step's params (insert.photoAlbum's
    pictures=[{path}]): DeckCraft reads them, so OUT must never replace one."""
    found: list[Path] = []
    items = params.items() if isinstance(params, dict) else enumerate(params) if isinstance(params, list) else ()
    for key, v in items:
        if isinstance(v, (dict, list)):
            found += nested_files(v, False)
        elif not top and isinstance(key, str) and key.lower() in ("path", "file", "src") and isinstance(v, str):
            try:
                f = Path(os.path.expanduser(v)).resolve()
                if f.is_file():
                    found.append(f)
            except (OSError, RuntimeError, ValueError):
                pass
    return found


def enum_after(doc: str, key: str) -> list[str]:
    """`kind: a|b|c` in a signature -> [a, b, c]."""
    m = re.search(rf"\b{key}\??:\s*([\w|…-]+)", doc or "")
    return [x for x in m.group(1).split("|") if x and x != "…"] if m else []


class Catalog:
    """What DeckCraft offers, from DeckCraft itself (needs an open presentation)."""

    def __init__(self, eng: Engine) -> None:
        self.commands = {c["id"]: c.get("params") or "" for c in eng.run("commands.list")}
        t = eng.run("design.themes")
        self.themes = [x["name"] for x in t["themes"]]
        self.color_schemes = t["colorSchemes"]
        self.font_schemes = [f["name"] for f in t["fontSchemes"]]
        self.fonts = {f["name"]: f for f in t["fontSchemes"]}
        self.transitions = {x["id"]: x for x in eng.run("transition.list")}
        self.animations = {x["id"]: x for x in eng.run("animation.list")}
        self.shapes = [x["name"] for x in eng.run("shape.presets")]
        self.icons = [x["name"] for x in eng.run("insert.icons")]
        self.diagrams = enum_after(self.commands.get("smartArt.layout", ""), "kind") or list(DIAGRAM_BASE)
        self.diagram_styles = enum_after(self.commands.get("smartArt.style", ""), "style")
        self.diagram_colors = ["colorful"] + [f"range{x}" for x in ("23", "34", "45", "56")] + \
            [f"accent{i}" for i in range(1, 7)] + [f"accent{i}Grad" for i in range(1, 7)]
        self.steps = step_catalog(self.commands)


def pick(name: str, options, chk: Problems, where: str, what: str, lookup: str) -> str | None:
    """A name from DeckCraft's list, any case; else a problem with did-you-mean."""
    low = {o.lower().replace(" ", "").replace("-", ""): o for o in options}
    key = str(name).lower().replace(" ", "").replace("-", "")
    if key in low:
        return low[key]
    options = list(options)
    there = f'one of: {", ".join(options)}' if len(options) <= 16 else f"list them: deckcraft-lite list {lookup}"
    chk.add(where, f'no {what} "{name}"{did_you_mean(str(name), options)}; {there}')
    return None


def colour(v, chk: Problems, where: str, key: str) -> str | None:
    if v is None:
        return None
    s = str(v)
    if re.fullmatch(r"#?[0-9a-fA-F]{6}", s):
        return "#" + s.lstrip("#").upper()
    if re.fullmatch(r"accent[1-6]|tx1|tx2|bg1|bg2", s):
        return s
    chk.add(where, f"{key} must look like #FFCC00 (or accent1..accent6, a theme colour), not {json.dumps(v)}")
    return None


def seconds(v, chk: Problems, where: str, key: str, high: float = 60) -> int | None:
    """A time in seconds -> ms (DeckCraft's unit). 700 is caught: that is milliseconds."""
    try:
        s = float(v)
    except (TypeError, ValueError):
        chk.add(where, f"{key} must be a number of seconds, not {json.dumps(v)}")
        return None
    if not 0 <= s <= high:
        chk.add(where, f"{key} is in seconds, from 0 to {fmt(high)} (not {fmt(s)}; 0.7 is 700 ms)")
        return None
    return int(round(s * 1000))


# ---------- the plan ----------

BULLET = re.compile(r"^(\s*)([-*•+]+|\d+[.)])\s+(.*)$")


def plan_items(text: str):
    """(where, kind, level, text): kind 'bullet' for `- text` lines, else 'line'. When every line is
    bulleted (a model's habit), bullets that start with a plan word are read as plan lines."""
    rows = [(n, ln.rstrip()) for n, ln in enumerate(text.splitlines(), 1)]
    rows = [(n, ln) for n, ln in rows if ln.strip() and not ln.strip().startswith("#")]
    all_bul = rows and all(BULLET.match(ln) for _, ln in rows)
    for n, ln in rows:
        m = BULLET.match(ln)
        if m and not (all_bul and m.group(3).split(" ")[0].lower() in WORDS):
            indent = m.group(1).replace("\t", "  ")
            level = len(indent) // 2 + (len(m.group(2)) - 1 if m.group(2)[0] in "-*+" else 0)
            yield f"line {n}", "bullet", min(level, 4), m.group(3).strip(), m.group(2)[0].isdigit()
        else:
            yield f"line {n}", "line", 0, (m.group(3) if m else ln).strip(), False


def new_slide(kind: str, where: str, text: str, opts: dict) -> dict:
    return {"kind": kind, "where": where, "text": text, "opts": opts, "bullets": [], "left": [], "right": [],
            "heads": {}, "side": "left", "numbered": False, "notes": [], "transition": None, "animate": [],
            "adds": [], "labels": None, "series": [], "rows": [], "steps": [], "background": None, "hide": False}


def compile_plan(text: str, chk: Problems, cat: Catalog, base: Path, existing: int | None = None, inputs=()):
    """Plan lines -> (deck settings, slides). existing = slide count of the deck being edited (else None).
    deck["inputs"]: every file the job reads (inputs, the plan's pictures, existing files steps read)."""
    deck = {"transition": None, "background": None, "footer": None, "numbers": False, "pdf": {}, "gif": {},
            "png": {}, "replace": [], "delete": [], "steps": [], "inputs": [Path(p) for p in inputs]}
    slides: list[dict] = []
    cur = None

    def need_slide(where, word):
        if cur is None:
            chk.add(where, f'"{word}" belongs to a slide: put it under a slide line (title, slide, chart...)')
            return False
        return True

    def keys(opts, allowed, where, word, usage=None):
        chk.keys(opts, allowed, where, usage or USAGE.get(word, ""))

    def file_arg(name, where, what):
        try:
            p = resolve(name, base, what)
        except Failed as e:
            chk.add(where, str(e))
            return None
        if p.suffix.lower() in (".svg", ".heic", ".heif", ".emf", ".wmf"):
            chk.add(where, f"{p.name}: DeckCraft can't draw {p.suffix} pictures; convert it to .png first")
            return None
        if p.suffix.lower() not in PICS:
            chk.add(where, f"{p.name}: not a picture DeckCraft reads (use {' '.join(PICS)})")
            return None
        deck["inputs"].append(p)
        return str(p)

    for where, kind, level, line, numbered in plan_items(text):
        if kind == "bullet":
            if cur is None or cur["kind"] not in ("slide", "columns", "diagram", "on"):
                chk.add(where, "a - bullet line belongs under a slide, columns or diagram line "
                               f'(not {"the start of the plan" if cur is None else cur["kind"]})')
                continue
            if cur["kind"] == "columns":
                cur[cur["side"]].append((level, line))
            else:
                cur["bullets"].append((level, line))
                cur["numbered"] = cur["numbered"] or numbered
            if len(line) > 110:
                chk.add(where, f"this bullet is {len(line)} characters: keep a bullet under 110 (split it, or move "
                               "the detail to notes)")
            continue
        head, _, rest = line.partition(" ")
        word = head.lower()
        raw = rest.strip()
        if word in ("notes", "note"):  # notes are text as typed: no settings
            if need_slide(where, word):
                cur["notes"].append(raw)
            continue
        if word in ("step", "steps"):
            s = parse_step(where, raw, chk)
            if s:
                check_step(s, cat.steps, chk, "OUT's ending decides how the deck is saved", deck["inputs"])
                (cur["steps"] if cur else deck["steps"]).append(s)
            continue
        opts, rest = settings(" " + raw)
        arg = rest.strip()

        if word in SLIDE_WORDS and cur and cur["kind"] == "on" and word == "title" and not any(
                cur[k] for k in ("bullets", "notes", "adds", "animate", "steps")) and not cur["transition"]:
            chk.add(where, f'"title" starts a new title slide; to change the title of slide {cur["index"] + 1} '
                           f'write: on {cur["index"] + 1} title={arg or "NEW TITLE"}')
            continue
        if word in SLIDE_WORDS:
            usage = USAGE[word]
            if word in ("title", "section"):
                keys(opts, ("sub",), where, word)
                if not arg:
                    chk.add(where, f"what does the slide say? usage: {usage}")
            elif word == "slide":
                keys(opts, ("numbered",), where, word)
                if not arg:
                    chk.add(where, f"a slide needs a title (for a slide with no title use blank); usage: {usage}")
            elif word == "columns":
                keys(opts, (), where, word)
            elif word in ("image", "meme"):
                keys(opts, ("title", "caption", "fit") if word == "image" else ("top", "bottom"), where, word)
                if not arg:
                    chk.add(where, f"which picture? usage: {usage}")
                else:
                    opts["file"] = file_arg(arg, where, word)
                if word == "image" and "fit" in opts:
                    chk.choice(opts, "fit", where, ("contain", "cover"))
            elif word == "quote":
                keys(opts, ("by",), where, word)
                if not arg:
                    chk.add(where, f"usage: {usage}")
            elif word == "big":
                keys(opts, ("label", "title"), where, word)
                if not arg:
                    chk.add(where, f"usage: {usage}")
            elif word == "chart":
                keys(opts, ("legend", "values", "title"), where, word)
                ctype, _, title = arg.partition(" ")
                if not ctype:
                    chk.add(where, f"which kind of chart? usage: {usage}")
                else:
                    c = pick(ctype, CHARTS, chk, where, "chart type", "charts")
                    opts["type"] = c
                arg = (title or opts.pop("title", "") or "").strip()
                if "legend" in opts:
                    chk.choice(opts, "legend", where, ("bottom", "right", "top", "left", "none"))
                if "values" in opts:
                    chk.flag(opts, "values", where)
            elif word == "table":
                keys(opts, ("style",), where, word)
                if "style" in opts:
                    opts["style"] = pick(opts["style"], TABLE_STYLES, chk, where, "table style", "tables")
            elif word == "diagram":
                keys(opts, ("style", "colors"), where, word)
                dkind, _, title = arg.partition(" ")
                if not dkind:
                    chk.add(where, f"which kind of diagram? usage: {usage}")
                elif dkind.lower() in DIAGRAM_ALIASES and dkind not in cat.diagrams:
                    chk.add(where, f'no diagram kind "{dkind}": write diagram {DIAGRAM_ALIASES[dkind.lower()]} '
                                   "(list them: deckcraft-lite list diagrams)")
                else:
                    opts["kind"] = pick(dkind, cat.diagrams, chk, where, "diagram kind", "diagrams")
                arg = title.strip()
                if "style" in opts:
                    opts["style"] = pick(opts["style"], cat.diagram_styles, chk, where, "diagram style", "diagrams")
                if "colors" in opts:
                    opts["colors"] = pick(opts["colors"], cat.diagram_colors, chk, where, "diagram colors",
                                          "diagrams")
            elif word == "blank":
                keys(opts, (), where, word)
                if arg:
                    chk.add(where, f'"blank" takes nothing after it (for a titled slide use slide TITLE); {usage}')
            if word in ("slide", "title", "section", "chart", "table", "diagram", "columns") and len(arg) > 70:
                chk.add(where, f"this title is {len(arg)} characters: keep titles under 70 (put the rest in bullets)")
            cur = new_slide(word, where, arg, opts)
            if word == "slide" and opts.get("numbered") is True:
                cur["numbered"] = True
            slides.append(cur)
        elif word == "on":
            keys(opts, ("title",), where, word)
            if existing is None:
                chk.add(where, '"on N" changes a slide of a deck you are editing: use it with edit IN OUT PLAN '
                               "(check such a plan with check PLAN IN)")
            elif not arg.isdigit() or not 1 <= int(arg) <= existing:
                chk.add(where, f"on N needs a slide number from 1 to {existing} (not {json.dumps(arg)})")
            cur = new_slide("on", where, opts.get("title", ""), opts)  # the lines below belong to it either way
            cur["index"] = int(arg) - 1 if arg.isdigit() else 0
            slides.append(cur)
        elif word == "delete":
            keys(opts, (), where, word)
            if existing is None:
                chk.add(where, '"delete N" removes a slide of a deck you are editing: use it with edit IN OUT PLAN '
                               "(check such a plan with check PLAN IN)")
            elif not arg.isdigit() or not 1 <= int(arg) <= existing:
                chk.add(where, f"delete N needs a slide number from 1 to {existing} (not {json.dumps(arg)})")
            else:
                deck["delete"].append(int(arg) - 1)
        elif word == "replace":
            keys(opts, ("with",), where, word)
            if not arg or "with" not in opts:
                chk.add(where, f"usage: {USAGE['replace']}")
            else:
                deck["replace"].append((arg, str(opts["with"])))
        elif word == "theme":
            keys(opts, ("colors", "fonts", "variant"), where, word)
            if not arg:
                chk.add(where, f"which theme? usage: {USAGE['theme']}")
            else:
                deck["theme"] = pick(arg, cat.themes, chk, where, "theme", "themes")
            if "colors" in opts:
                deck["colors"] = pick(opts["colors"], cat.color_schemes, chk, where, "colour scheme", "themes")
            if "fonts" in opts:
                deck["fonts"] = pick(opts["fonts"], cat.font_schemes, chk, where, "font scheme", "themes")
            if "variant" in opts:
                v = chk.number(opts, "variant", where, low=1, high=4)
                if v is not None:
                    deck["variant"] = int(v) - 1
        elif word == "size":
            keys(opts, (), where, word)
            low = arg.lower().replace(":", "x")
            if low in SIZES:
                deck["size"] = SIZES[low]
            elif m := re.fullmatch(r"(\d+)x(\d+)", low):
                w, h = int(m.group(1)), int(m.group(2))
                if not (100 <= w <= 4000 and 100 <= h <= 4000):
                    chk.add(where, f"size WxH is in points, each from 100 to 4000 (16x9 is 960x540); {USAGE['size']}")
                else:
                    deck["size"] = {"w": w, "h": h}
            else:
                chk.add(where, f'size "{arg}"? {USAGE["size"]}{did_you_mean(low, SIZES)}')
        elif word == "footer":
            keys(opts, (), where, word)
            if not arg:
                chk.add(where, f"usage: {USAGE['footer']}")
            deck["footer"] = arg
        elif word == "numbers":
            keys(opts, (), where, word)
            deck["numbers"] = True
        elif word == "pdf":
            keys(opts, ("per", "paper", "orientation"), where, word)
            layout = arg or "slides"
            if layout not in ("slides", "notes", "handouts"):
                chk.add(where, f"usage: {USAGE['pdf']}")
            deck["pdf"]["layout"] = layout
            if "per" in opts:
                if opts["per"] not in (1, 2, 3, 4, 6, 9):
                    chk.add(where, "per must be 1, 2, 3, 4, 6 or 9 (handout slides per page)")
                else:
                    deck["pdf"]["perPage"] = opts["per"]
                    if layout != "handouts":
                        chk.add(where, "per= is for handouts: write pdf handouts per=6")
            for k, opt in (("paper", ("letter", "a4", "legal", "a3")), ("orientation", ("portrait", "landscape"))):
                if k in opts and chk.choice(opts, k, where, opt):
                    deck["pdf"][k] = opts[k]
        elif word == "gif":
            keys(opts, ("seconds", "width", "loop"), where, word)
            if arg:
                chk.add(where, f"usage: {USAGE['gif']}")
            if "seconds" in opts and (s := chk.number(opts, "seconds", where, low=0.1, high=600)) is not None:
                deck["gif"]["secondsPerSlide"] = s
            if "width" in opts and (w := chk.number(opts, "width", where, low=16, high=3840)) is not None:
                deck["gif"]["width"] = int(w)
            if "loop" in opts:
                deck["gif"]["loop"] = chk.flag(opts, "loop", where, True)
        elif word == "png":
            keys(opts, ("scale",), where, word)
            if "scale" in opts and (s := chk.number(opts, "scale", where, low=0.1, high=8)) is not None:
                deck["png"]["scale"] = s
        elif word == "transition":
            keys(opts, ("option", "duration", "after"), where, word)
            t = None
            kind = pick(arg, cat.transitions, chk, where, "transition", "transitions") if arg else None
            if not arg:
                chk.add(where, f"which transition? usage: {USAGE['transition']}")
            if kind:
                t = {"kind": kind}
                if "option" in opts:
                    options = cat.transitions[kind].get("options") or []
                    if not options:
                        chk.add(where, f'the {kind} transition has no options; drop option=')
                    elif o := pick(opts["option"], options, chk, where, f"{kind} option", "transitions"):
                        t["option"] = o
                if "duration" in opts and (ms := seconds(opts["duration"], chk, where, "duration", 20)) is not None:
                    t["duration"] = ms
                if "after" in opts and (ms := seconds(opts["after"], chk, where, "after", 3600)) is not None:
                    t["after"] = ms
            if cur is None:
                deck["transition"] = t
            else:
                cur["transition"] = t
        elif word == "background":
            keys(opts, (), where, word)
            if not arg:
                chk.add(where, f"usage: {USAGE['background']}")
                continue
            if re.fullmatch(r"#?[0-9a-fA-F]{6}", arg):
                bg = {"color": "#" + arg.lstrip("#").upper()}
            else:
                f = file_arg(arg, where, "background")
                bg = {"picture": f} if f else None
            if cur is None:
                deck["background"] = bg
            else:
                cur["background"] = bg
        elif word == "hide":
            if need_slide(where, word):
                cur["hide"] = True
        elif word == "animate":
            if not need_slide(where, word):
                continue
            keys(opts, ("option", "start", "duration", "delay"), where, word)
            parts = arg.split()
            if len(parts) != 2:
                chk.add(where, f"usage: {USAGE['animate']}  (e.g. animate bullets fly)")
                continue
            target, eff = parts
            if target.lower() not in TARGETS:
                if target in cat.animations and parts[1].lower() in TARGETS:
                    chk.add(where, f"write the target first: animate {parts[1]} {target}")
                else:
                    chk.add(where, f'animate TARGET EFFECT: no target "{target}"{did_you_mean(target, TARGETS)}; '
                                   f'targets: {", ".join(TARGETS)}')
                continue
            effect = pick(eff, cat.animations, chk, where, "animation", "animations")
            if not effect:
                continue
            a = {"where": where, "target": target.lower(), "effect": effect,
                 "class": {"entr": "entrance", "emph": "emphasis", "exit": "exit", "path": "path"}.get(
                     cat.animations[effect].get("class"), None)}
            if "option" in opts:
                options = cat.animations[effect].get("options") or []
                if not options:
                    chk.add(where, f"the {effect} animation has no options; drop option=")
                elif o := pick(opts["option"], options, chk, where, f"{effect} option", "animations"):
                    a["option"] = o
            if "start" in opts and chk.choice(opts, "start", where, tuple(STARTS)):
                a["start"] = STARTS[opts["start"]]
            for k in ("duration", "delay"):
                if k in opts and (ms := seconds(opts[k], chk, where, k, 60)) is not None:
                    a[k] = ms
            cur["animate"].append(a)
        elif word == "add":
            if not need_slide(where, word):
                continue
            what, _, thing = arg.partition(" ")
            what, thing = what.lower(), thing.strip()
            if what not in ADD_USAGE:
                chk.add(where, f'add image|text|shape|icon, not "{what}"{did_you_mean(what, ADD_USAGE)}; '
                               f"usage: {USAGE['add']}")
                continue
            allowed = {"image": ("at", "fit"), "text": ("at", "size", "color", "bold", "align"),
                       "shape": ("at", "text", "fill", "color", "size"), "icon": ("at", "color")}[what]
            keys(opts, allowed, where, "add", ADD_USAGE[what])
            item = {"where": where, "what": what, "opts": opts}
            if not thing:
                chk.add(where, f"usage: {ADD_USAGE[what]}")
                continue
            if what == "image":
                item["file"] = file_arg(thing, where, "add image")
                if "fit" in opts:
                    chk.choice(opts, "fit", where, ("contain", "cover"))
            elif what == "shape":
                item["preset"] = pick(thing, cat.shapes, chk, where, "shape", "shapes")
            elif what == "icon":
                item["name"] = pick(thing, cat.icons, chk, where, "icon", "icons")
            else:
                item["text"] = thing.replace("\\n", "\n")
            if opts.get("at") in ("middle", "centre"):
                opts["at"] = "center"
            at = opts.get("at")
            if at is not None:
                s = str(at)
                if s not in PLACES and not re.fullmatch(r"-?\d+(\.\d+)?(,-?\d+(\.\d+)?){3}", s):
                    chk.add(where, f'at= is a place ({", ".join(PLACES)}) or X,Y,W,H in points (the slide is '
                                   f'960x540), not "{s}"{did_you_mean(s, PLACES)}')
            for k in ("fill", "color"):
                if k in opts:
                    opts[k] = colour(opts[k], chk, where, k)
            if "size" in opts:
                chk.number(opts, "size", where, low=6, high=400)
            if "bold" in opts:
                chk.flag(opts, "bold", where)
            if "align" in opts:
                chk.choice(opts, "align", where, ("left", "center", "right"))
            cur["adds"].append(item)
        elif word == "labels":
            if need_slide(where, word):
                if cur["kind"] != "chart":
                    chk.add(where, "labels belong under a chart line")
                cur["labels"] = [x.strip() for x in raw.split(",") if x.strip()]
        elif word == "series":
            if not need_slide(where, word):
                continue
            if cur["kind"] != "chart":
                chk.add(where, "series belong under a chart line")
                continue
            m = re.fullmatch(r"(.*?)\s*(-?\d+(?:\.\d+)?(?:\s*,\s*-?\d+(?:\.\d+)?)*)", raw)
            if not m:
                chk.add(where, f"usage: {USAGE['series']}  (numbers only, comma-separated, no units)")
                continue
            cur["series"].append({"where": where, "name": m.group(1).strip() or f"Series {len(cur['series']) + 1}",
                                  "values": [float(x) for x in m.group(2).split(",")]})
        elif word == "row" or line.startswith("|"):
            if not need_slide(where, "row"):
                continue
            if cur["kind"] != "table":
                chk.add(where, "row lines belong under a table line")
                continue
            body = raw if word == "row" else line
            cells = [c.strip() for c in body.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):  # a Markdown |---|---| rule
                continue
            cur["rows"].append({"where": where, "cells": cells})
        elif word in ("left", "right"):
            if not need_slide(where, word):
                continue
            if cur["kind"] != "columns":
                chk.add(where, f'"{word}" belongs under a columns line')
                continue
            cur["side"] = word
            if raw:
                cur["heads"][word] = raw
        elif "=" in head:
            chk.add(where, f'"{head}" is a setting, not a line: put it at the end of the line it belongs to '
                           f'(e.g. {cur["kind"] if cur else "chart"} ... {head})')
        elif word in HINTS:
            chk.add(where, f'"{head}" is not a plan word: {HINTS[word]}')
        else:
            chk.add(where, f'"{head}" is not a plan word{did_you_mean(head, WORDS)}. Words: '
                           f'{", ".join(SLIDE_WORDS)} (each starts a slide); {", ".join(SLIDE_LINES)} (add to '
                           f'the slide above); {", ".join(DECK_WORDS)}; and - bullets')
    # a slide's content must match its kind
    for s in slides:
        w = s["where"]
        if s["kind"] == "chart":
            if not s["series"]:
                chk.add(w, "the chart has no data: add a series NAME 1, 2, 3 line (and a labels line)")
            n = len(s["labels"] or [])
            for ser in s["series"]:
                if s["labels"] is not None and len(ser["values"]) != n:
                    chk.add(ser["where"], f'series "{ser["name"]}" has {len(ser["values"])} numbers but labels has {n}')
            if s["labels"] is None and s["series"]:
                s["labels"] = [str(i + 1) for i in range(len(s["series"][0]["values"]))]
        if s["kind"] == "table":
            if not s["rows"]:
                chk.add(w, "the table has no rows: add row A | B | C lines (the first row is the header)")
            elif len({len(r["cells"]) for r in s["rows"]}) > 1:
                n = len(s["rows"][0]["cells"])
                for r in s["rows"][1:]:
                    if len(r["cells"]) != n:
                        chk.add(r["where"], f"this row has {len(r['cells'])} cells but the first row has {n}")
        if s["kind"] == "diagram" and not s["bullets"]:
            chk.add(w, "the diagram has no items: add - item lines under it")
        if s["kind"] == "columns" and not (s["left"] or s["right"]):
            chk.add(w, "the columns slide has no bullets: write left, - bullets, right, - bullets")
        if s["kind"] in ("slide", "columns") and len(s["bullets"]) + max(len(s["left"]), len(s["right"])) > 8:
            chk.add(w, f"{len(s['bullets']) or max(len(s['left']), len(s['right']))} bullets is too many for one "
                       "slide: keep it to 8 or fewer (split the slide in two)")
        for a in s["animate"]:
            ok = {"slide": ("title", "bullets", "body"), "columns": ("title", "left", "right"),
                  "title": ("title", "caption"), "section": ("title", "caption"), "image": ("title", "image", "caption"),
                  "meme": ("image", "text"), "quote": ("quote", "caption"), "big": ("number", "caption", "title"),
                  "chart": ("title", "chart"), "table": ("title", "table"), "diagram": ("title", "diagram"),
                  "blank": (), "on": TARGETS}[s["kind"]]
            ok = ok + tuple({"image": "image", "text": "text", "shape": "shape", "icon": "icon"}[x["what"]]
                            for x in s["adds"]) + ("everything",)
            if a["target"] not in ok:
                chk.add(a["where"], f'this {s["kind"]} slide has no {a["target"]} to animate; it has: {", ".join(dict.fromkeys(ok))}')
    if not slides and existing is None:
        chk.add("plan", "the plan makes no slides: start one with title, slide, chart... (deckcraft-lite list)")
    return deck, slides


# ---------- building the deck ----------

def placeholders(info: dict) -> dict:
    """Placeholders of an inspected slide by role: title, sub, body (list, left to right)."""
    out = {"title": None, "sub": None, "body": [], "heads": [], "pic": None, "other": []}
    for s in info.get("shapes", []):
        ph = s.get("placeholder")
        if ph in ("title", "ctrTitle"):
            out["title"] = s
        elif ph == "subTitle":
            out["sub"] = s
        elif ph in ("obj", "body"):
            (out["heads"] if ph == "body" and s["box"][3] < 80 else out["body"]).append(s)
        elif ph == "pic":
            out["pic"] = s
    for k in ("body", "heads"):
        out[k].sort(key=lambda s: (s["box"][0], s["box"][1]))
    return out


class Builder:
    """Plays a compiled plan into DeckCraft through Engine.run (headless or the started app)."""

    def __init__(self, eng: Engine, cat: Catalog, deck: dict, fresh: bool) -> None:
        self.eng, self.cat, self.deck = eng, cat, deck
        self.first_free = fresh  # a new deck starts with one title slide the plan can reuse
        self.editing = not fresh
        self.own_transition: set[int] = set()  # slides whose plan lines set their own transition
        self.own_background: set[int] = set()  # slides whose plan lines set their own background
        self.aspects: dict[str, float] = {}  # background picture -> its width / height
        self.where = "plan"
        self.notes = 0

    def run(self, cid, params=None):
        try:
            return self.eng.run(cid, params)
        except Failed as e:
            print(f"FAILED at {self.where}: {cid}: {e}")
            print("nothing was saved; fix that line and run again.")
            sys.exit(1)

    def size(self) -> tuple[float, float]:
        w, h = self.eng.tool("inspect_document")["slideSize"]
        return w, h

    # -- the deck --
    def start(self) -> None:
        d = self.deck
        self.where = "theme line"
        if d.get("size"):
            self.run("design.slideSize", {**d["size"], "scale": "ensureFit"})
        if d.get("theme"):
            self.run("design.theme", {"name": d["theme"]})
        if d.get("colors"):
            self.run("design.colors", {"name": d["colors"]})
        if d.get("fonts"):
            self.run("design.fonts", {"name": d["fonts"]})
        if "variant" in d:
            self.run("design.variant", {"index": d["variant"]})
        self.W, self.H = self.size()
        for s in d["steps"]:
            self.where = s["_where"]
            self.run(s["id"], s["params"])

    def finish(self, slides: list[dict]) -> None:
        d = self.deck
        n = len(self.eng.tool("inspect_document")["slides"])
        if d["background"]:
            self.where = "background line"
            for i in range(n):
                if i not in self.own_background:  # a slide's own background line wins
                    self.background(d["background"], i)
        if self.editing and d["transition"]:  # editing: a transition line above the slides is for every slide
            self.where = "transition line"
            t = d["transition"]
            for i in range(n):
                if i not in self.own_transition:
                    self.run("transition.set", {"index": i, **{k: t[k] for k in ("kind", "option", "duration") if k in t}})
                    if "after" in t:
                        self.run("transition.timing", {"after": t["after"], "index": i})
        if d["footer"] or d["numbers"]:
            self.where = "footer/numbers line"
            p = {"slideNumber": bool(d["numbers"]), "footer": bool(d["footer"]), "hideOnTitle": True, "all": True}
            if d["footer"]:
                p["footerText"] = d["footer"]
            self.run("design.headerFooter", p)
        for old, new in d["replace"]:
            self.where = "replace line"
            self.run("text.replace", {"text": old, "with": new})
        for i in sorted(set(d["delete"]), reverse=True):
            self.where = "delete line"
            self.run("slide.delete", {"index": i})

    # -- slides --
    def make(self, layout: str) -> dict:
        if self.first_free:
            self.run("slide.layout", {"layout": layout, "index": 0})
            self.run("slide.go", {"index": 0})
            self.first_free = False
        else:
            self.run("slide.new", {"layout": layout})
        return self.run("slide.inspect")

    def set_text(self, shape: dict | None, text: str) -> int | None:
        if shape is None:
            return None
        self.run("text.set", {"id": shape["id"], "text": text})
        return shape["id"]

    def drop(self, *shapes) -> None:
        ids = [s["id"] for s in shapes if s]
        if ids:
            self.run("edit.delete", {"ids": ids})

    def text_box(self, rect, text, size=None, bold=False, italic=False, color=None, align=None, anchor=None):
        r = self.run("insert.textBox", {"rect": [round(v, 1) for v in rect], "text": text})
        if size:
            self.run("format.size", {"size": size})
        if bold:
            self.run("format.bold", {"on": True})
        if italic:
            self.run("format.italic", {"on": True})
        if color:
            self.run("format.color", {"color": color})
        if align:
            self.run("format.align", {"align": align})
        if anchor:  # a text box shrinks to its text, so place the shrunk box at the rect's top/middle/bottom
            b = self.run("shape.inspect", {"id": r["id"]})["box"]
            y = rect[1] + {"top": 0, "middle": (rect[3] - b["h"]) / 2, "bottom": rect[3] - b["h"]}[anchor]
            self.run("shape.setBounds", {"x": b["x"], "y": round(y, 1), "w": b["w"], "h": b["h"], "ids": [r["id"]]})
        return r["id"]

    def picture(self, path: str, rect, fit: str = "contain") -> int:
        """A picture fitted into rect: whole (contain) or filling it, cropped (cover)."""
        pid = self.run("insert.picture", {"path": path})["id"]
        box = self.run("shape.inspect", {"id": pid})["box"]
        pw, ph = box["w"], box["h"]
        x, y, w, h = rect
        if fit == "cover":
            self.run("shape.setBounds", {"x": x, "y": y, "w": w, "h": h, "ids": [pid]})
            if pw / ph > w / h:  # wider than the box: crop the sides
                cut = (1 - (w / h) / (pw / ph)) / 2
                self.run("picture.crop", {"left": cut, "right": cut, "ids": [pid]})
            elif pw / ph < w / h:
                cut = (1 - (pw / ph) / (w / h)) / 2
                self.run("picture.crop", {"top": cut, "bottom": cut, "ids": [pid]})
        else:
            k = min(w / pw, h / ph)
            nw, nh = pw * k, ph * k
            self.run("shape.setBounds", {"x": round(x + (w - nw) / 2, 1), "y": round(y + (h - nh) / 2, 1),
                                         "w": round(nw, 1), "h": round(nh, 1), "ids": [pid]})
        return pid

    def background(self, bg: dict, index: int) -> None:
        if "color" in bg:
            self.run("design.background", {"color": bg["color"], "index": index})
            return
        data = Path(bg["picture"]).read_bytes()
        if bg["picture"] not in self.aspects:
            pid = self.run("insert.picture", {"path": bg["picture"]})["id"]
            box = self.run("shape.inspect", {"id": pid})["box"]
            self.run("edit.delete", {"ids": [pid]})
            self.aspects[bg["picture"]] = box["w"] / box["h"]
        a, s = self.aspects[bg["picture"]], self.W / self.H
        stretch = [0, 0, 0, 0]
        if a > s:  # crop the sides (negative stretch insets reach past the slide)
            over = (a / s - 1) / 2
            stretch = [-over, 0, -over, 0]
        elif a < s:
            over = (s / a - 1) / 2
            stretch = [0, -over, 0, -over]
        self.run("design.background", {"picture": base64.b64encode(data).decode(), "index": index,
                                       "pictureProps": {"stretch": [round(v, 4) for v in stretch]}})

    def place(self, at, area, slide_full) -> list[float]:
        if at is None or at == "center":
            x, y, w, h = area
            return [x + w * 0.2, y + h * 0.15, w * 0.6, h * 0.7] if at == "center" else area
        if isinstance(at, str) and "," in at:
            return [float(v) for v in at.split(",")]
        x, y, w, h = area
        gap = 16
        half_w, half_h = (w - gap) / 2, (h - gap) / 2
        return {"left": [x, y, half_w, h], "right": [x + half_w + gap, y, half_w, h],
                "top": [x, y, w, half_h], "bottom": [x, y + half_h + gap, w, half_h], "full": slide_full,
                "top-left": [x, y, half_w * 0.6, half_h * 0.6],
                "top-right": [x + w - half_w * 0.6, y, half_w * 0.6, half_h * 0.6],
                "bottom-left": [x, y + h - half_h * 0.6, half_w * 0.6, half_h * 0.6],
                "bottom-right": [x + w - half_w * 0.6, y + h - half_h * 0.6, half_w * 0.6, half_h * 0.6]}[at]

    def slide(self, s: dict) -> None:
        self.where = s["where"]
        k, o, t = s["kind"], s["opts"], s["text"]
        W, H = self.W, self.H
        full = [0, 0, W, H]
        margin = [W * 0.0625, H * 0.08, W * 0.875, H * 0.84]
        roles: dict = {}
        body = None
        if k == "on":
            self.run("slide.go", {"index": s["index"]})
            info = self.run("slide.inspect")
            ph = placeholders(info)
            area = ph["body"][0]["box"] if ph["body"] else margin
            if t:
                roles["title"] = self.set_text(ph["title"], t)
            elif ph["title"]:
                roles["title"] = ph["title"]["id"]
            if ph["body"]:
                body = ph["body"][0]
                roles["bullets"] = roles["body"] = body["id"]
                if len(ph["body"]) > 1:
                    roles["left"], roles["right"] = ph["body"][0]["id"], ph["body"][1]["id"]
            if s["bullets"]:
                if not body:
                    fail(f"{s['where']}: slide {s['index'] + 1} has no body text box for bullets; use add text")
                self.set_text(body, bullets(s["bullets"]))
            for sh in info.get("shapes", []):
                kind = sh.get("kind")
                if kind in ("picture", "chart", "table"):
                    roles.setdefault({"picture": "image"}.get(kind, kind), sh["id"])
        elif k in ("title", "section"):
            info = self.make("title" if k == "title" else "sectionHeader")
            ph = placeholders(info)
            roles["title"] = self.set_text(ph["title"], t)
            sub = ph["sub"] or (ph["body"][0] if ph["body"] else None)
            if o.get("sub"):
                roles["caption"] = self.set_text(sub, str(o["sub"]))
            else:
                self.drop(sub)
            area = margin
        elif k == "slide":
            info = self.make("titleAndContent")
            ph = placeholders(info)
            roles["title"] = self.set_text(ph["title"], t)
            body = ph["body"][0] if ph["body"] else None
            area = body["box"] if body else margin
            if s["bullets"]:
                roles["bullets"] = roles["body"] = self.set_text(body, bullets(s["bullets"]))
                if s["numbered"]:
                    self.run("edit.select", {"ids": [body["id"]]})
                    self.run("format.numbering", {"on": True})
            else:
                self.drop(body)
                body = None
        elif k == "columns":
            heads = s["heads"]
            info = self.make("comparison" if heads else "twoContent")
            ph = placeholders(info)
            roles["title"] = self.set_text(ph["title"], t)
            area = [ph["body"][0]["box"][0], ph["body"][0]["box"][1],
                    ph["body"][-1]["box"][0] + ph["body"][-1]["box"][2] - ph["body"][0]["box"][0],
                    ph["body"][0]["box"][3]] if ph["body"] else margin
            for i, side in enumerate(("left", "right")):
                if heads and i < len(ph["heads"]):
                    if heads.get(side):
                        self.set_text(ph["heads"][i], heads[side])
                    else:
                        self.drop(ph["heads"][i])
                if i < len(ph["body"]):
                    if s[side]:
                        roles[side] = self.set_text(ph["body"][i], bullets(s[side]))
                    else:
                        self.drop(ph["body"][i])
        elif k in ("image", "chart", "table", "diagram", "big") and \
                ((t if k in ("chart", "table", "diagram") else o.get("title")) or o.get("caption")):
            title = t if k in ("chart", "table", "diagram") else o.get("title", "")
            if k == "image" and o.get("caption"):
                info = self.make("pictureWithCaption")
                ph = placeholders(info)
                if title:
                    roles["title"] = self.set_text(ph["title"], str(title))
                else:
                    self.drop(ph["title"])
                cap = ph["body"][0] if ph["body"] else None
                roles["caption"] = self.set_text(cap, str(o["caption"]))
                area = ph["pic"]["box"] if ph["pic"] else margin
                self.drop(ph["pic"])
            else:
                info = self.make("titleAndContent")
                ph = placeholders(info)
                roles["title"] = self.set_text(ph["title"], str(title))
                area = ph["body"][0]["box"] if ph["body"] else margin
                self.drop(*ph["body"])
            self.content(s, area, roles)
        else:  # no title: a blank slide, the content uses the slide
            self.make("blank")
            area = margin
            if k in ("image", "chart", "table", "diagram", "big"):
                self.content(s, area if not (k == "image" and o.get("fit", "cover") == "cover") else full, roles)
            elif k == "meme":
                roles["image"] = self.picture(o["file"], full, "cover")
                for pos in ("top", "bottom"):
                    if o.get(pos):
                        rect = [W * 0.03, H * 0.03, W * 0.94, H * 0.22] if pos == "top" else \
                            [W * 0.03, H * 0.75, W * 0.94, H * 0.22]
                        tid = self.text_box(rect, str(o[pos]), size=round(H / 10), bold=True, color="#FFFFFF",
                                            align="center", anchor="top" if pos == "top" else "bottom")
                        self.run("format.textOutline", {"color": "#000000", "width": 1.5})
                        roles.setdefault("text", tid)
            elif k == "quote":
                roles["quote"] = self.text_box([W * 0.1, H * 0.12, W * 0.8, H * 0.5], f"“{t}”",
                                               size=round(H / 13.5), italic=True, align="center", anchor="bottom")
                if o.get("by"):
                    roles["caption"] = self.text_box([W * 0.1, H * 0.66, W * 0.8, H * 0.1], f"— {o['by']}",
                                                     size=round(H / 22), color="accent1", align="center")
        # what every slide can have
        self.extras(s, roles, area, full, body)

    def content(self, s: dict, area, roles: dict) -> None:
        k, o = s["kind"], s["opts"]
        x, y, w, h = area
        if k == "image":
            fit = o.get("fit", "contain" if (o.get("title") or o.get("caption")) else "cover")
            roles["image"] = self.picture(o["file"], area, fit)
        elif k == "big":
            label = o.get("label")
            roles["number"] = self.text_box([x, y + h * 0.05, w, h * (0.6 if label else 0.9)], s["text"],
                                            size=round(min(h * 0.45, 160)), bold=True, color="accent1",
                                            align="center", anchor="bottom" if label else "middle")
            if label:
                roles["caption"] = self.text_box([x, y + h * 0.68, w, h * 0.2], str(label),
                                                 size=round(min(h * 0.09, 32)), align="center", anchor="top")
        elif k == "chart":
            p = {"type": o["type"], "rect": [round(v, 1) for v in area], "categories": s["labels"],
                 "series": [{"name": ser["name"], "values": ser["values"]} for ser in s["series"]]}
            cid = self.run("insert.chart", p)["id"]
            pie = o["type"] in ("pie", "doughnut", "funnel", "treemap", "sunburst")
            legend = o.get("legend") or ("right" if o["type"] in ("pie", "doughnut") else
                                         "bottom" if len(s["series"]) > 1 else "none")
            opts = {"title": None, "legend": None if legend == "none" else legend[0], "id": cid}
            if "values" in o or pie:
                opts["dataLabels"] = bool(o.get("values", pie))
            self.run("chart.options", opts)
            roles["chart"] = cid
        elif k == "table":
            rows = s["rows"]
            R, C = len(rows), len(rows[0]["cells"])
            th = min(h, 40 * R)
            tid = self.run("insert.table", {"rows": R, "cols": C, "rect": [x, y, w, round(th, 1)]})["id"]
            if o.get("style"):
                self.run("table.style", {"style": o["style"], "id": tid})
            for r, row in enumerate(rows):
                self.where = row["where"]
                for c, cell in enumerate(row["cells"]):
                    if cell:
                        self.run("text.set", {"id": tid, "cell": [r, c], "text": cell})
            self.where = s["where"]
            roles["table"] = tid
        elif k == "diagram":
            kind = o["kind"]
            items = ["\t" * lvl + txt for lvl, txt in s["bullets"]]
            base = kind if kind in DIAGRAM_BASE else "list"
            did = self.run("insert.smartArt", {"kind": base, "items": items})["id"]
            if kind != base:
                self.run("smartArt.layout", {"kind": kind, "id": did})
            self.run("shape.setBounds", {"x": x, "y": y, "w": w, "h": h, "ids": [did]})
            if o.get("style"):
                self.run("smartArt.style", {"style": o["style"], "id": did})
            self.run("smartArt.colors", {"colors": o.get("colors") or "colorful", "id": did})
            roles["diagram"] = did

    def extras(self, s: dict, roles: dict, area, full, body) -> None:
        idx = self.eng.tool("inspect_document")["selection"]["slide"]
        for a in s["adds"]:
            self.where = a["where"]
            o = a["opts"]
            at = o.get("at")
            rect = self.place(at, area, full)
            if at in ("left", "right") and body and roles.get("bullets") == body["id"]:
                other = self.place("right" if at == "left" else "left", area, full)
                self.run("shape.setBounds", {"x": other[0], "y": other[1], "w": other[2], "h": other[3],
                                             "ids": [body["id"]]})
                body = None
            if a["what"] == "image":
                sid = self.picture(a["file"], rect, o.get("fit", "contain"))
            elif a["what"] == "text":
                align = o.get("align") or ("center" if at in ("center", "top", "bottom", "full") else None)
                sid = self.text_box(rect, a["text"], size=o.get("size"), bold=o.get("bold", False),
                                    color=o.get("color"), align=align,
                                    anchor="middle" if at in ("center", "full") else None)
            elif a["what"] == "shape":
                p = {"preset": a["preset"], "rect": [round(v, 1) for v in rect]}
                if o.get("text"):
                    p["text"] = str(o["text"])
                sid = self.run("shape.insert", p)["id"]
                if o.get("fill"):
                    self.run("shape.fill", {"color": o["fill"], "ids": [sid]})
                if o.get("color") and o.get("text"):
                    self.run("format.color", {"color": o["color"]})
                if o.get("size") and o.get("text"):
                    self.run("format.size", {"size": o["size"]})
            else:
                side = min(rect[2], rect[3]) * (0.5 if at in ("left", "right", "top", "bottom", None) else 1)
                sq = [rect[0] + (rect[2] - side) / 2, rect[1] + (rect[3] - side) / 2, side, side]
                sid = self.run("insert.icon", {"name": a["name"], "rect": [round(v, 1) for v in sq]})["id"]
                if o.get("color"):
                    self.run("shape.line", {"color": o["color"], "ids": [sid]})
            roles.setdefault(a["what"], sid)
            roles.setdefault("_adds", []).append(sid)
        self.where = s["where"]
        if s["notes"]:
            self.run("slide.notes", {"text": "\n".join(s["notes"]), "index": idx})
            self.notes += 1
        t = s["transition"] or (self.deck["transition"] if not self.editing else None)
        if s["transition"]:
            self.own_transition.add(idx)
        if t:
            p = {"kind": t["kind"], "index": idx}
            for k in ("option", "duration"):
                if k in t:
                    p[k] = t[k]
            self.run("transition.set", p)
            if "after" in t:
                self.run("transition.timing", {"after": t["after"], "index": idx})
        if s["background"]:
            self.background(s["background"], idx)
            self.own_background.add(idx)
        if s["hide"]:
            self.run("slide.hide", {"index": idx, "hidden": True})
        count = len(self.run("animation.get", {"slide": idx}) or [])
        for a in s["animate"]:
            self.where = a["where"]
            if a["target"] == "everything":
                ids = [roles[r] for r in ("title", "bullets", "left", "right", "image", "chart", "table", "diagram",
                                          "number", "quote", "caption") if roles.get(r)] + roles.get("_adds", [])
                ids = list(dict.fromkeys(ids))
            else:
                ids = [roles[a["target"]]] if roles.get(a["target"]) else []
            if not ids:
                fail(f"{a['where']}: this slide has no {a['target']} to animate")
            for n, sid in enumerate(ids):
                p = {"effect": a["effect"], "ids": [sid]}
                if a.get("class"):
                    p["class"] = a["class"]
                for k in ("option", "duration", "delay"):
                    if k in a:
                        p[k] = a[k]
                p["start"] = a.get("start", "afterPrevious" if a["target"] == "everything" and n else "onClick")
                self.run("animation.add", p)
                if a["target"] in ("bullets", "left", "right"):
                    self.run("animation.options", {"textBuild": "byParagraph", "index": count})
                count += 1
        for st in s["steps"]:
            self.where = st["_where"]
            self.run(st["id"], swap_roles(st["params"], roles, st["_where"]))


def bullets(items) -> str:
    return "\n".join("\t" * lvl + txt for lvl, txt in items)


def swap_roles(params, roles: dict, where: str):
    """$title, $bullets, $image... in a step's values become the shape ids the tool made on that slide."""
    def sw(v):
        if isinstance(v, str):
            names = re.fullmatch(r"\[?\s*(\$\w+(?:\s*,\s*\$\w+)*)\s*\]?", v)
            if names:
                ids = []
                for n in re.findall(r"\$(\w+)", names.group(1)):
                    if not roles.get(n):
                        fail(f"{where}: ${n} is not on this slide; it has: "
                             f"{', '.join('$' + k for k in roles if not k.startswith('_') and roles[k])}")
                    ids.append(roles[n])
                return ids if v.strip().startswith("[") else ids[0]
            return v
        if isinstance(v, list):
            return [sw(x) for x in v]
        if isinstance(v, dict):
            return {k: sw(x) for k, x in v.items()}
        return v
    return sw(params)


# ---------- saving ----------

def png_names(dst: Path, n: int) -> list[Path]:
    return [dst.with_name(f"{dst.stem}-{i:02d}{dst.suffix}") for i in range(1, n + 1)]


def save(eng: Engine, dst: Path, deck: dict) -> str:
    """Save the open deck as dst's ending says; return the facts for the `saved` line."""
    ext = dst.suffix.lower()
    doc = eng.tool("inspect_document")
    n = len(doc["slides"])
    theme = doc.get("theme", "")
    try:
        if ext in (".png", ".jpg"):
            names = png_names(dst, n)
            # counted again now: a raw step may have added slides (slide.duplicate, insert.photoAlbum)
            guard_outputs(names, deck.get("inputs", ()))
            tmp = dst.parent / f".kc-{os.getpid()}"
            tmp.mkdir(exist_ok=True)
            try:
                p = {"path": str(tmp / ("s" + ext)), "all": True, "scale": deck["png"].get("scale", 2)}
                res = eng.tool("export", p)
                # s1.png, s2.png ... (one slide: s.png)
                files = sorted(res.get("files", []), key=lambda f: int(re.search(r"(\d*)\.\w+$", f).group(1) or 0))
                for f, target in zip(files, names):
                    os.replace(f, target)
            finally:
                shutil.rmtree(tmp, True)
            if not names[-1].exists():
                fail(f"DeckCraft reported success but {names[-1]} is not there")
            dims = ""
            if ext == ".png":
                w, h, _ = decode_png(names[0].read_bytes())
                dims = f", {w}x{h}"
            which = names[0].name if n == 1 else f"{names[0].name} to {names[-1].name}"
            return f"saved {n} picture{'s' if n != 1 else ''}, {which} in {dst.parent} ({theme}{dims})"
        part = dst.with_name(f".{dst.stem}.kc{os.getpid()}{ext}")
        p = {"path": str(part)}
        if ext == ".pdf":
            p.update(deck["pdf"])
        elif ext == ".gif":
            p.update(deck["gif"])
        elif ext in (".md", ".txt"):
            p["format"] = "outline"
        elif ext == ".rtf":
            p["format"] = "rtf"
        res = eng.tool("export", p)
        if not part.exists():
            fail(f"DeckCraft reported success but wrote nothing for {dst}")
        os.replace(part, dst)
    except Failed as e:
        fail(f"DeckCraft could not save {dst.name}: {e}")
    size = dst.stat().st_size
    kb = f"{size / 1048576:.1f} MB" if size > 1048576 else f"{max(1, size // 1024)} KB"
    extra = ""
    if ext == ".gif":
        extra = f", {res.get('frames')} frames {res.get('width')}x{res.get('height')}, {fmt(res.get('secondsPerSlide', 5))} s each"
    elif ext == ".pdf":
        extra = f", {deck['pdf'].get('layout', 'slides')}"
    notes = sum(1 for s in doc["slides"] if s.get("notes"))
    return f"saved {dst} ({n} slides, theme {theme}, {notes} with notes{extra}, {kb})"


# ---------- commands ----------

def open_input(eng: Engine, path: Path) -> dict:
    try:
        r = eng.tool("open_presentation", {"path": str(path)})
    except Failed as e:
        fail(f"DeckCraft could not open {path.name}: {e}")
    if r.get("lostSlides"):
        print(f"warning: DeckCraft could not read {len(r['lostSlides'])} slide(s) of {path.name}")
    return r


def load(eng: Engine, plan: str, existing: int | None, then: str = "saved", inputs=()):
    text, base = read_plan_text(plan, words=set(WORDS) | {"-"})
    cat = Catalog(eng)
    chk = Problems()
    deck, slides = compile_plan(text, chk, cat, base, existing, inputs)
    report(chk, then=then)
    return cat, deck, slides


def build(eng: Engine, cat: Catalog, deck: dict, slides: list[dict], fresh: bool) -> Builder:
    b = Builder(eng, cat, deck, fresh)
    b.start()
    for s in slides:
        if s["kind"] != "on" and not fresh:
            n = len(eng.tool("inspect_document")["slides"])
            b.run("slide.go", {"index": n - 1})
        b.slide(s)
    b.finish(slides)
    return b


def check_out(out: str, inputs: list[Path]) -> Path:
    if Path(out).suffix.lower() in (".mp4", ".mov", ".webm", ".mkv", ".avi"):
        fail("DeckCraft can't export video; save OUT.gif (an animated GIF, one frame per slide) instead")
    if Path(out).suffix.lower() == ".ppt":
        fail("DeckCraft can't write the old .ppt format; save .pptx (PowerPoint opens it)")
    return out_path(out, inputs, OUTS)


def cmd_make(out: str, plan: str) -> None:
    dst = check_out(out, [])
    eng = Engine()
    eng.tool("new_presentation", {})
    cat, deck, slides = load(eng, plan, None)
    guard_outputs(targets(dst, len(slides)), deck["inputs"])
    build(eng, cat, deck, slides, fresh=True)
    print(save(eng, dst, deck))
    eng.close()


def targets(dst: Path, n: int) -> list[Path]:
    """Every file saving dst writes: one picture per slide for .png/.jpg."""
    return png_names(dst, n) if dst.suffix.lower() in (".png", ".jpg") else [dst]


def cmd_edit(src: str, out: str, plan: str) -> None:
    try:
        inp = resolve(src, Path.cwd(), "IN")
    except Failed as e:
        fail(str(e))
    if inp.suffix.lower() not in INS:
        fail(f"IN must be a deck ({' '.join(INS)}), not {inp.suffix or 'a file without an ending'}")
    dst = check_out(out, [inp])
    eng = Engine()
    open_input(eng, inp)
    n = len(eng.tool("inspect_document")["slides"])
    cat, deck, slides = load(eng, plan, n, inputs=[inp])
    guard_outputs(targets(dst, n + sum(1 for s in slides if s["kind"] != "on") - len(set(deck["delete"]))),
                  deck["inputs"])
    build(eng, cat, deck, slides, fresh=False)
    print(save(eng, dst, deck))
    eng.close()


def cmd_check(plan: str, deck_file: str | None) -> None:
    if deck_file:
        eng, _ = open_deck(deck_file)
        existing = len(eng.tool("inspect_document")["slides"])
    else:
        eng, existing = Engine(), None
        eng.tool("new_presentation", {})
    _, deck, slides = load(eng, plan, existing, then="built")
    eng.close()
    n = sum(1 for s in slides if s["kind"] != "on")
    changed = sum(1 for s in slides if s["kind"] == "on")
    print(f"ok: {n} new slide(s){f', {changed} changed' if changed else ''}, nothing wrong found")


def open_deck(path: str) -> tuple[Engine, Path]:
    try:
        p = resolve(path, Path.cwd(), "FILE")
    except Failed as e:
        fail(str(e))
    if p.suffix.lower() not in INS:
        fail(f"{p.name} is not a deck ({' '.join(INS)}): outline, look and sheet read decks, so run them on "
             "the .pptx (or .deckcraft) made from the same plan (make one: make OUT.pptx PLAN)")
    eng = Engine()
    open_input(eng, p)
    return eng, p


def short(text: str, n: int = 90) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 3] + "..."


def cmd_outline(path: str) -> None:
    eng, p = open_deck(path)
    doc = eng.tool("inspect_document")
    w, h = doc["slideSize"]
    print(f"# {p.name}: {len(doc['slides'])} slides, theme {doc.get('theme')}, {fmt(w)}x{fmt(h)} points")
    words = {"Title Slide": "title", "Section Header": "section", "Two Content": "columns", "Comparison": "columns",
             "Blank": "blank", "Picture with Caption": "image"}
    footer = numbers = None
    out = []
    for s in doc["slides"]:
        i = s["index"]
        eng.run("slide.go", {"index": i})
        info = eng.tool("inspect_slide", {"index": i})
        out += outline_slide(eng, info, words, w, h)
        for sh in info.get("shapes", []):
            if sh.get("placeholder") == "ftr" and sh.get("text"):
                footer = sh["text"]
            if sh.get("placeholder") == "sldNum":
                numbers = True
    if footer:
        print(f"footer {footer}")
    if numbers:
        print("numbers")
    print("\n".join(out))
    eng.close()


def outline_slide(eng: Engine, info: dict, words: dict, w: float, h: float) -> list[str]:
    """One slide as plan lines (close to what made it), with warnings for parts off the slide."""
    i = info["index"]
    out = []
    ph = placeholders(info)
    title = ph["title"].get("text", "") if ph["title"] else ""
    word = words.get(info.get("layout"), "slide" if title else "blank")
    pics = [x for x in info.get("shapes", []) if x.get("kind") == "picture"]
    if word == "image" and not pics:
        word = "slide"
    sub = ph["sub"] or (ph["body"][0] if word in ("section", "image") and ph["body"] else None)
    names = {}  # shape id -> its plan name, for animate lines
    if ph["title"]:
        names[ph["title"]["id"]] = "title"
    if word == "image":
        line = f"image {pics[0].get('altText') or pics[0].get('name')}"
        names[pics[0]["id"]] = "image"
        if title:
            line += f" title={short(title, 60)}"
        if sub and sub.get("text"):
            line += f" caption={short(sub['text'], 80)}"
            names[sub["id"]] = "caption"
    else:
        line = f"{word} {short(title, 70)}".rstrip()
        if word in ("title", "section") and sub and sub.get("text"):
            line += f" sub={short(sub['text'], 60)}"
            names[sub["id"]] = "caption"
    out.append(f"\n{line}    # slide {i + 1}{', hidden' if info.get('hidden') else ''}")
    used = {x["id"] for x in (ph["title"], sub) if x} | ({pics[0]["id"]} if word == "image" else set())
    heads = list(ph["heads"])
    for j, b in enumerate(ph["body"]):
        if b["id"] in used or not b.get("text"):
            continue
        used.add(b["id"])
        if word == "columns":
            hd = heads[j]["text"] if j < len(heads) and heads[j].get("text") else ""
            out.append(("left" if j == 0 else "right") + (f" {hd}" if hd else ""))
            names[b["id"]] = "left" if j == 0 else "right"
        else:
            names[b["id"]] = "bullets"
        for para in eng.run("text.get", {"id": b["id"]}).get("paragraphs", []):
            if para["text"].strip():
                out.append("  " * para.get("level", 0) + "- " + short(para["text"]))
    used |= {x["id"] for x in heads}
    for sh in info.get("shapes", []):
        if sh["id"] in used or sh.get("placeholder") in ("dt", "ftr", "sldNum"):
            continue
        box = ",".join(fmt(round(v)) for v in sh["box"])
        kind = sh.get("kind")
        if kind == "picture":
            out.append(f"add image {sh.get('altText') or sh.get('name')} at={box}")
            names[sh["id"]] = "image"
        elif kind == "chart":
            c = sh["chart"]
            out.append(f"chart {CHART_NAMES.get(c.get('type'), c.get('type'))} at={box}"
                       + (f" title={c['title']}" if c.get("title") else ""))
            out.append("labels " + ", ".join(map(str, c.get("categories", []))))
            for ser in c.get("series", []):
                out.append(f"series {ser.get('name', '')} " + ", ".join(fmt(v) for v in ser.get("values", [])))
            names[sh["id"]] = "chart"
        elif kind == "table":
            tb = sh["table"]
            out.append(f"table at={box} style={tb.get('style')}")
            for row in tb.get("cells", []):
                out.append("row " + " | ".join(short(c, 30) for c in row))
            names[sh["id"]] = "table"
        elif kind == "group" and (nodes := diagram_nodes(eng, sh["id"])):
            out.append(f"diagram {nodes['kind']} at={box}")
            out += ["  " * n.get("level", 0) + "- " + short(n.get("text", "")) for n in nodes["nodes"]]
            names[sh["id"]] = "diagram"
        elif sh.get("text"):
            what = "text" if kind in ("textBox", "placeholder") else f"shape {sh.get('preset') or sh.get('name')}"
            out.append(f"add {what} {short(sh['text'], 70)} at={box}")
            names[sh["id"]] = "text" if kind in ("textBox", "placeholder") else "shape"
        else:
            out.append(f"add shape {sh.get('preset') or sh.get('name') or kind} at={box}")
            names[sh["id"]] = "shape"
        x, y, bw, bh = sh["box"]
        if x < -1 or y < -1 or x + bw > w + 1 or y + bh > h + 1:
            out.append(f"warning: that {kind} reaches past the slide edge")
    for para in (info.get("notes") or "").splitlines():
        if para.strip():
            out.append(f"notes {short(para, 200)}")
    tr = info.get("transition")
    if tr and tr.get("kind") not in (None, "none"):
        extra = f" option={tr['option']}" if tr.get("option") else ""
        if tr.get("advanceAfterMs"):
            extra += f" after={fmt(tr['advanceAfterMs'] / 1000)}"
        out.append(f"transition {tr['kind']}{extra}")
    for a in info.get("animations", []):
        what = names.get(a.get("shape"), "shape")
        start = {v: k for k, v in STARTS.items()}.get(a.get("start"), a.get("start"))
        by = "" if a.get("textBuild") == "byParagraph" or what not in ("bullets", "left", "right") else "  # as one block"
        out.append(f"animate {what} {a.get('effect')}" + (f" option={a['option']}" if a.get("option") else "")
                   + (f" start={start}" if start != "click" else "") + by)
    return out


def diagram_nodes(eng: Engine, gid: int) -> dict | None:
    try:
        return eng.run("smartArt.nodes", {"id": gid})
    except Failed:
        return None


def renders(eng: Engine, indices: list[int], scale: float):
    for i in indices:
        res = eng.m.image("render_slide", {"slide": i, "scale": scale})
        yield i, decode_png(res)


def cmd_look(path: str, which: list[str]) -> None:
    eng, p = open_deck(path)
    doc = eng.tool("inspect_document")
    n = len(doc["slides"])
    try:
        idx = [int(x) - 1 for x in which] or list(range(n))
    except ValueError:
        fail("look FILE [N...]: N are slide numbers, 1 = first")
    for i in idx:
        if not 0 <= i < n:
            fail(f"no slide {i + 1}: {p.name} has {n} slides")
    for i, (w, h, px) in renders(eng, idx, 0.25):
        s = doc["slides"][i]
        title = f' "{short(s["title"], 40)}"' if s.get("title") else ""
        describe(f"slide {i + 1}{title} ({s.get('layout')}, {s.get('shapes')} shapes)", w, h, px)
    eng.close()


def cmd_sheet(path: str, out: str) -> None:
    eng, p = open_deck(path)
    dst = out_path(out, [p], (".png",))
    doc = eng.tool("inspect_document")
    n = len(doc["slides"])
    frames = [f for _, f in renders(eng, list(range(n)), 0.3)]
    cols = 4 if n > 6 else 3 if n > 2 else n
    W, H, px = sheet(frames, cols)
    dst.write_bytes(encode_png(W, H, px))
    print(f"saved {dst} ({n} slides, {cols} per row, left to right):")
    for r in range(0, n, cols):
        names = [f"{i + 1} {short(doc['slides'][i].get('title') or '(no title)', 24)}" for i in range(r, min(n, r + cols))]
        print(f"  row {r // cols + 1}: " + "; ".join(names))
    eng.close()


def cmd_list(what: str | None) -> None:
    kinds = ("themes", "transitions", "animations", "shapes", "icons", "charts", "diagrams", "tables", "places",
             "targets")
    if what not in kinds:
        fail(f'list what? one of: {", ".join(kinds)}' + (did_you_mean(what, kinds) if what else ""))
    if what == "places":
        print("at= places (inside the area under the title): " + ", ".join(PLACES))
        print("or at=X,Y,W,H in points from the top left (a 16x9 slide is 960x540)")
        return
    if what == "targets":
        print("animate TARGET EFFECT, targets: " + ", ".join(TARGETS))
        print("bullets come in one paragraph per click; everything animates the slide's parts one after another")
        return
    if what == "charts":
        print("chart types: " + ", ".join(CHARTS))
        return
    if what == "tables":
        print("table styles (style=): none, grid, and lightN/mediumN/darkN-accentK or -tx1, e.g. medium2-accent1 "
              "(the default), light1-accent2, dark1-tx1")
        return
    eng = Engine()
    eng.tool("new_presentation", {})
    cat = Catalog(eng)
    eng.close()
    if what == "themes":
        print("themes: " + ", ".join(cat.themes))
        print("colors= schemes: " + ", ".join(cat.color_schemes))
        print("fonts= schemes: " + ", ".join(f"{n} ({f['major']} / {f['minor']})" for n, f in cat.fonts.items()))
        print("variant=1-4 (colour variants of the theme)")
    elif what == "transitions":
        for t in cat.transitions.values():
            opts = f"  options: {', '.join(t['options'])}" if t.get("options") else ""
            print(f"{t['id']:16} {t.get('category', '')}{opts}")
    elif what == "animations":
        names = {"entr": "entrance (appear)", "emph": "emphasis", "exit": "exit (leave)", "path": "motion path"}
        groups: dict = {}
        for a in cat.animations.values():
            groups.setdefault(a.get("class"), []).append(a["id"] + (f" [{'/'.join(a['options'])}]" if a.get("options") else ""))
        for c, ids in groups.items():
            print(f"{names.get(c, c)}: {', '.join(ids)}")
    elif what == "shapes":
        print("shapes: " + ", ".join(cat.shapes))
    elif what == "icons":
        print("icons: " + ", ".join(cat.icons))
    elif what == "diagrams":
        print("diagram kinds: " + ", ".join(cat.diagrams))
        print("style=: " + ", ".join(cat.diagram_styles))
        print("colors=: " + ", ".join(cat.diagram_colors))


def commands() -> dict:
    eng = Engine()
    eng.tool("new_presentation", {})
    cmds = {c["id"]: c for c in eng.run("commands.list")}
    eng.close()
    return cmds


def cmd_commands(word: str | None) -> None:
    rows = [c for c in commands().values() if not word or word.lower() in c["id"].lower() or
            word.lower() in c.get("label", "").lower()]
    if not rows:
        fail(f'no command matches "{word}"')
    for c in rows:
        print(f"{c['id']:28} {c.get('label', '')}")


def cmd_params(ident: str) -> None:
    cmds = commands()
    if ident not in cmds:
        fail(f'no command "{ident}"{did_you_mean(ident, cmds)}; look it up with: deckcraft-lite commands WORD')
    print(f"{ident}: {cmds[ident].get('params') or '(no parameters)'}")


# ---------- the open app ----------

def live_state() -> dict:
    try:
        return json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("the app is not started: run deckcraft-lite start")


def port_open(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return True
    except OSError:
        return False


def live_engine() -> Engine:
    st = live_state()
    if not port_open(st["port"]):
        fail("the started app is not running any more: run deckcraft-lite start")
    return Engine(st["port"])


def cmd_start(file: str | None, port: int) -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
        if port_open(st["port"]):
            print(f"already running on port {st['port']}")
            return
    except (OSError, ValueError, KeyError):
        pass
    if port_open(port):
        fail(f"port {port} is busy: pick another with --port N")
    inp = None
    if file:
        try:
            inp = resolve(file, Path.cwd(), "FILE")
        except Failed as e:
            fail(str(e))
    STATE.mkdir(parents=True, exist_ok=True)
    log = open(STATE / "app.log", "w")
    run = APP.launch("--control", str(port), gui=True, env={"DECKCRAFT_NO_RECOVERY": 1, "DECKCRAFT_NO_PREFS": 1})
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, **detached())
    for _ in range(90):
        if port_open(port):
            break
        APP.stopped(proc, STATE / "app.log")  # a native app that died at once
        time.sleep(0.5)
    else:
        fail(f"DeckCraft did not start in 45 s; see {STATE / 'app.log'}")
    (STATE / "state.json").write_text(json.dumps({"port": port, "pid": proc.pid}))
    eng = Engine(port)
    if inp:
        open_input(eng, inp)
    else:
        eng.tool("new_presentation", {})
    eng.close()
    print(f"DeckCraft is open with {'a new deck' if not inp else inp.name}, remote control on port {port}")


def cmd_show(plan: str) -> None:
    eng = live_engine()
    doc = eng.tool("inspect_document")
    n = len(doc["slides"])
    # the untouched deck start made (one empty title slide): the plan's first slide reuses it
    fresh = n == 1 and not doc["slides"][0].get("title") and not doc.get("path") and doc["slides"][0]["shapes"] <= 2
    cat, deck, slides = load(eng, plan, None if fresh else n, then="changed")
    b = build(eng, cat, deck, slides, fresh=fresh)
    n = 0 if fresh else n
    m = len(eng.tool("inspect_document")["slides"])
    print(f"ok: the open deck now has {m} slide(s) ({m - n:+d}){', ' + str(b.notes) + ' with new notes' if b.notes else ''}")
    eng.close()


def cmd_do(ident: str, rest: list[str]) -> None:
    eng = live_engine()
    chk = Problems()
    s = parse_step("do", " ".join([ident, *rest]), chk)
    if s:
        check_step(s, step_catalog({c["id"]: c.get("params") for c in eng.run("commands.list")}), chk,
                   "use deckcraft-lite save OUT")
    report(chk, then="run")
    try:
        print(json.dumps(eng.run(s["id"], s["params"]))[:2000])
    except Failed as e:
        fail(str(e))
    eng.close()


def cmd_save(out: str) -> None:
    dst = check_out(out, [])
    eng = live_engine()
    print(save(eng, dst, {"pdf": {}, "gif": {}, "png": {}}))
    eng.close()


def cmd_quit() -> None:
    st = live_state()
    try:
        end_process(st["pid"])
    except (ProcessLookupError, KeyError, PermissionError):
        pass
    for _ in range(20):
        if not port_open(st["port"]):
            break
        time.sleep(0.25)
    (STATE / "state.json").unlink(missing_ok=True)
    print("closed")


def main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return
    cmd, args = argv[0], argv[1:]
    need = {"make": 2, "edit": 3, "check": 1, "outline": 1, "look": 1, "sheet": 2, "list": 0, "commands": 0,
            "params": 1, "start": 0, "show": 1, "do": 1, "save": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run deckcraft-lite with no arguments for help')
    port = LIVE_PORT
    if "--port" in args:
        i = args.index("--port")
        port = int(args[i + 1]) if i + 1 < len(args) and args[i + 1].isdigit() else fail("--port needs a number")
        del args[i:i + 2]
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run deckcraft-lite with no arguments for help")
    if cmd == "make":
        args = plan_and_out(args, plan_first=False)  # either order works
    try:
        {"make": lambda: cmd_make(*args[:2]), "edit": lambda: cmd_edit(*args[:3]), "check": lambda: cmd_check(args[0], args[1] if len(args) > 1 else None),
         "outline": lambda: cmd_outline(args[0]), "look": lambda: cmd_look(args[0], args[1:]),
         "sheet": lambda: cmd_sheet(*args[:2]), "list": lambda: cmd_list(args[0] if args else None),
         "commands": lambda: cmd_commands(args[0] if args else None), "params": lambda: cmd_params(args[0]),
         "start": lambda: cmd_start(args[0] if args else None, port), "show": lambda: cmd_show(args[0]),
         "do": lambda: cmd_do(args[0], args[1:]), "save": lambda: cmd_save(args[0]), "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
