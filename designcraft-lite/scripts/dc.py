#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a designcraft/
# app: DesignCraft 0.22.0 (d1cedf098)
"""designcraft-lite: lay out flyers, posters, menus, cards, brochures and magazines with DesignCraft
(ArtCraft's InDesign) from plain plan lines.

A plan is lines like `page A5 bleed=3mm`, `image photo.jpg at=top h=45%`, `text Summer Fair style=title`;
`make` checks every line (against DesignCraft's own command, font and parameter lists), builds the pages
in one headless DesignCraft (its MCP server on stdio) and saves OUT by its ending (.pdf .png .jpg
.designcraft .idml .pptx .html .epub). Run with no arguments for help. Standard library only; lite.py
sits next to this file.
"""
from __future__ import annotations

import json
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
from lite import (PATH_KEYS, App, Failed, Mcp, Problems, decode_png, describe, did_you_mean,  # noqa: E402
                  encode_png, fail, fmt, guard_outputs, out_path, parse_step, plan_lines, read_plan_text, report,
                  resolve, settings, sheet, step_files, warn)

APP = App("ai.storyteller.designcraft", "designcraft-cli")
STATE = Path(os.environ.get("DESIGNCRAFT_LITE_STATE") or Path.home() / ".cache" / "designcraft-lite")
LIVE_PORT = 7962  # not DesignCraft's usual 7979, so the user's own open app is never driven
OUTS = (".pdf", ".png", ".jpg", ".jpeg", ".designcraft", ".idml", ".pptx", ".html", ".epub")
OPENS = (".designcraft", ".idml", ".indd", ".indt")
IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".tif", ".tiff", ".bmp", ".psd", ".svg", ".pdf", ".eps", ".ai")
TEXTS = (".txt", ".md", ".docx", ".rtf")
MM, IN = 72 / 25.4, 72.0
UNITS = {"mm": MM, "cm": 10 * MM, "in": IN, "pt": 1.0, "px": 1.0}
PAGE_NUMBER = ""  # DesignCraft's current-page-number marker

# name -> (width, height, unit, extra page settings)
SIZES = {
    "a0": (841, 1189, "mm"), "a1": (594, 841, "mm"), "a2": (420, 594, "mm"), "a3": (297, 420, "mm"),
    "a4": (210, 297, "mm"), "a5": (148, 210, "mm"), "a6": (105, 148, "mm"), "b5": (176, 250, "mm"),
    "letter": (8.5, 11, "in"), "legal": (8.5, 14, "in"), "tabloid": (11, 17, "in"), "half-letter": (5.5, 8.5, "in"),
    "business-card": (85, 55, "mm"), "business-card-us": (3.5, 2, "in"), "postcard": (148, 105, "mm"),
    "postcard-us": (6, 4, "in"), "dl": (99, 210, "mm"), "square": (210, 210, "mm"),
    "trifold": (297, 210, "mm", {"columns": 3}), "trifold-letter": (11, 8.5, "in", {"columns": 3}),
    "instagram": (1080, 1080, "px"), "instagram-portrait": (1080, 1350, "px"), "story": (1080, 1920, "px"),
    "facebook-post": (1200, 630, "px"), "facebook-cover": (1640, 624, "px"), "x-post": (1600, 900, "px"),
    "linkedin-post": (1200, 627, "px"), "youtube-thumbnail": (1280, 720, "px"), "pinterest": (1000, 1500, "px"),
    "banner": (1500, 500, "px"), "slide": (1920, 1080, "px"),
}
SIZE_ALIASES = {"instagram-square": "instagram", "instagram-story": "story", "reel": "story", "tiktok": "story",
                "twitter-post": "x-post", "card": "business-card", "businesscard": "business-card",
                "us-letter": "letter", "presentation": "slide", "half-letter": "half-letter"}

# Ready-made paragraph styles: (font, weight, size at A4, leading factor, extra). Sizes scale with the page.
STYLES = {
    "title":    ("Inter", "SemiBold", 54, 1.05, {}),
    "headline": ("Inter", "SemiBold", 30, 1.1, {}),
    "subhead":  ("Inter", "SemiBold", 16, 1.2, {}),
    "kicker":   ("Inter", "SemiBold", 9, 1.3, {"caps": True, "tracking": 120}),
    "body":     ("Source Serif 4", "Regular", 10.5, 1.4, {"after": 0.5}),
    "quote":    ("Source Serif 4", "Italic", 17, 1.3, {}),
    "caption":  ("Source Sans 3", "Italic", 8.5, 1.3, {}),
    "small":    ("Source Sans 3", "Regular", 8.5, 1.3, {}),
    "folio":    ("Source Sans 3", "Regular", 8.5, 1.2, {}),
    "menu":     ("Source Sans 3", "Regular", 11, 1.5, {"tab": "right", "leader": ". "}),
    "button":   ("Inter", "SemiBold", 14, 1.2, {"align": "center"}),
}
BIG = {"title", "headline", "subhead", "quote"}  # these shrink on small pages; the rest stay readable
ALIGN = {"left": "left", "center": "center", "centre": "center", "right": "right", "justify": "leftJustified",
         "justified": "leftJustified", "justify-all": "fullyJustified"}
VALIGN = {"top": "top", "middle": "center", "center": "center", "bottom": "bottom", "justify": "justify"}
FIT = {"fill": "fillProportionally", "fit": "fitProportionally", "stretch": "fitContentToFrame",
       "center": "centerContent", "frame": "fitFrameToContent"}
FOCUS = {"top-left": 0, "top": 1, "top-right": 2, "left": 3, "center": 4, "middle": 4, "right": 5,
         "bottom-left": 6, "bottom": 7, "bottom-right": 8}
AT = ("top-left", "top", "top-right", "left", "center", "middle", "right", "bottom-left", "bottom", "bottom-right",
      "top-outside", "bottom-outside", "top-inside", "bottom-inside", "full", "page", "margins")
COLOR_NAMES = {"black": "[Black]", "white": "[Paper]", "paper": "[Paper]", "none": "[None]",
               "transparent": "[None]", "registration": "[Registration]"}
WEIGHTS = ("regular", "medium", "semibold", "bold", "black", "light", "thin", "extrabold", "italic",
           "bold-italic", "semibold-italic", "medium-italic", "light-italic")
STANDARDS = ("none", "x4", "x1a", "a2b")

CONTENT = ("text", "story", "more", "image", "box", "background", "rule", "qr", "gap")
PLACE = ("at", "x", "y", "w", "h", "width", "height", "col", "bleed", "gap", "name")
FRAME = ("fill", "stroke", "weight", "corner", "opacity", "rotate", "shadow")
TYPE = ("style", "font", "weight", "size", "leading", "color", "align", "caps", "tracking", "before", "after",
        "indent")
TEXT_FRAME = ("columns", "inset", "valign", "tab", "leader")
SETTINGS = {
    "page": ("bleed", "margins", "columns", "gutter", "facing", "pages", "parent"),
    "parent": (),
    "color": ("spot",),
    "style": ("font", "weight", "size", "leading", "color", "align", "caps", "tracking", "before", "after",
              "indent", "tab", "leader", "based"),
    "text": PLACE + FRAME + TYPE + TEXT_FRAME,
    "story": PLACE + FRAME + TYPE + TEXT_FRAME + ("flow",),
    "more": PLACE + FRAME + ("columns", "inset", "valign"),
    "image": PLACE + FRAME + ("fit", "focus"),
    "box": PLACE + FRAME + ("shape",),
    "background": (),
    "rule": PLACE + ("color", "weight"),
    "qr": PLACE + ("color", "size"),
    "gap": (),
    "replace": (),
    "output": ("dpi", "quality", "marks", "bleed", "standard", "pages", "spreads"),
    "step": (),
}
USAGE = {
    "page": "page A4|A5|letter|business-card|instagram|...|WxHmm [landscape] [bleed=3mm] [margins=12mm] [columns=2] "
            "[gutter=5mm] [facing=true]   (first line: the document; later: page [N] [parent=B|none] starts a page)",
    "parent": "parent [A|B|...]   (the lines after it go on that parent page, shown on every page that uses it)",
    "color": "color NAME #rrggbb | C,M,Y,K [spot=true]",
    "style": "style NAME [font=Inter] [weight=bold] [size=24] [leading=28] [color=NAME] [align=center] "
             "[caps=true] [tracking=50] [before=6] [after=6] [indent=12] [tab=right leader=.] [based=NAME]",
    "text": "text WORDS [style=body] [at=top|bottom|center|...] [x= y= w= h=] [col=1-2] [size=fit] [color=] "
            "[fill=] [align=]   (\\n new paragraph, {page} page number, **bold**, *italic*)",
    "story": "story FILE.txt|.md|.docx|.rtf [style=body] [columns=2] [flow=true] [name=NAME] [at=] [x= y= w= h=]",
    "more": "more NAME [at=] [x= y= w= h=] [col=]   (the text of `name=NAME` goes on in this frame)",
    "image": "image FILE [at=top|full|...] [x= y= w= h=] [col=] [fit=fill|fit|stretch] [focus=top|center|...] "
             "[bleed=true]",
    "box": "box [at=] [x= y= w= h=] [fill=COLOR] [stroke=COLOR] [weight=1] [corner=3mm] [shape=ellipse] "
           "[opacity=0.8]",
    "background": "background COLOR | FILE   (fills the whole page, to the bleed, behind everything)",
    "rule": "rule [color=black] [weight=1] [w=] [at=] [y=]   (a line across the column)",
    "qr": "qr TEXT_OR_URL [size=25mm] [at=bottom-right] [x= y=] [color=]",
    "gap": "gap 10mm   (space before the next line in the column)",
    "replace": 'replace OLD with NEW   (every match in the document)',
    "output": "output [dpi=300] [quality=90] [marks=true] [bleed=true] [standard=x4|x1a] [pages=1-2] [spreads=true]",
    "step": "step ID key=value ...   (any DesignCraft command: designcraft-lite commands WORD)",
}
HINTS = {
    "export": "saving is make's OUT: its ending decides the file; dpi/quality/marks go on an `output` line",
    "save": "saving is make's OUT: its ending decides the file", "pdf": "OUT.pdf decides it; settings: output",
    "heading": "use text WORDS style=headline (or: headline WORDS)", "paragraph": "use text WORDS style=body",
    "photo": "use image FILE", "picture": "use image FILE", "img": "use image FILE", "logo": "use image FILE",
    "graphic": "use image FILE", "font": "a font goes on a style or text line: font=Inter (list: fonts)",
    "rect": "use box", "rectangle": "use box", "shape": "use box", "circle": "use box shape=ellipse",
    "ellipse": "use box shape=ellipse", "line": "use rule", "hr": "use rule", "divider": "use rule",
    "pagenumber": "write {page} in a text line after `parent`", "folio": "use text {page} style=folio",
    "page-number": "write {page} in a text line after `parent`", "master": "use parent",
    "bleed": "it is a setting of the page line: page A4 bleed=3mm", "margins": "a page setting: page A4 margins=15mm",
    "margin": "a page setting: page A4 margins=15mm", "columns": "a page setting: page A4 columns=2",
    "size": "the page size is the page line: page A5 (or page 85x55mm)", "document": "use page A4 ...",
    "thread": "use more NAME (after a text or story with name=NAME)", "continue": "use more NAME",
    "swatch": "use color NAME #rrggbb", "colour": "use color NAME #rrggbb", "spacer": "use gap 5mm",
    "space": "use gap 5mm", "qrcode": "use qr TEXT", "barcode": "use qr TEXT", "newpage": "use page",
    "new-page": "use page", "pagebreak": "use page", "find": "use replace OLD with NEW", "table": "DesignCraft "
    "tables go through step table.insert (commands table); for a price list use style=menu with a tab: Pizza\\t9.50",
    "bullet": "start each paragraph with • in a text line", "frame": "use text, image or box",
    "textbox": "use text WORDS", "label": "use text WORDS", "header": "use text WORDS at=top (on a parent for "
    "every page)", "footer": "use text WORDS at=bottom (after `parent` for every page)",
}

HELP = """designcraft-lite: page layout with DesignCraft (ArtCraft's InDesign), checked before anything runs.

  make OUT PLAN          build a new document from the PLAN (a file, or lines in quotes) and save OUT:
                         .pdf (print) .png .jpg (one file per page) .designcraft .idml .pptx .html .epub
  edit IN OUT PLAN       open IN (.designcraft .idml .indd), apply the PLAN, save OUT (IN is never changed);
                         an empty PLAN "" just converts IN
  check PLAN             report every mistake in a PLAN without building it
  look FILE              pages, sizes, colours (3x3 grid), and for .designcraft/.idml every frame, its text,
                         text that doesn't fit, missing fonts and pictures (.pdf .png .jpg too)
  sheet FILE OUT.png     all pages of FILE side by side in one picture
  sizes                  page size names
  fonts                  fonts DesignCraft can use, with their weights
  styles                 ready-made text styles (title, headline, body, caption, menu...)
  commands [WORD]        list DesignCraft's commands (for `step` lines)
  params ID              one command's parameters
  start [FILE]           open DesignCraft with remote control (its own window and settings)
  show PLAN              build the PLAN as a new document in the started app
  do ID [key=value ...]  run one command in the started app
  save OUT               save the started app's document by OUT's ending
  quit                   close the app that start opened

Plan lines (one per line; # comments ok):
  page A5 bleed=3mm margins=12mm       color brand #e4572e        style title color=brand align=center
  image photo.jpg at=top h=45% bleed=true                         text Summer Fair style=title
  text Saturday 14 June\\n10am - 4pm style=subhead                 text Village green at=bottom
  parent  /  text {page} style=folio at=bottom-outside            story article.docx columns=2 flow=true
  box at=bottom h=20mm fill=brand bleed=true    rule    qr https://example.com size=25mm at=bottom-right
  output dpi=300 marks=true            step ID key=value   (any DesignCraft command; see: commands WORD)
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


# ---------- lengths ----------

LEN = re.compile(r"^(-?\d+(?:\.\d+)?)\s*(mm|cm|in|pt|px|%)?$")


def length(v, where: str, key: str, chk: Problems, percent=True):
    """A length as written: (number, unit or None) -> converted later against the page. None if wrong."""
    if isinstance(v, bool) or v is None:
        chk.add(where, f"{key} must be a length such as 12mm, 1in, 30% or 40, not {json.dumps(v)}")
        return None
    m = LEN.match(str(v).strip().lower())
    if not m or (m.group(2) == "%" and not percent):
        chk.add(where, f"{key} must be a length such as 12mm, 1in{', 30%' if percent else ''} or 40 (in the "
                       f"page's unit), not {json.dumps(v)}")
        return None
    return float(m.group(1)), m.group(2)


def to_pt(ln, unit: str, ref: float = 0.0) -> float:
    n, u = ln
    if u == "%":
        return n / 100 * ref
    return n * UNITS[u or unit]


def to_mm(pt: float) -> str:
    return fmt(round(pt / MM, 1))


# ---------- the plan (static checks) ----------

class Item(dict):
    pass


def parse_page_size(arg: str, where: str, chk: Problems):
    """`A4 landscape`, `85x55mm`, `1080x1080px`, `8.5x11in` -> (w, h, unit, extra) or None."""
    words = arg.lower().split()
    orient = None
    for o in ("landscape", "portrait"):
        if o in words:
            orient = o
            words.remove(o)
    name = " ".join(words)
    if not name:
        chk.add(where, f"which size? usage: {USAGE['page']}")
        return None
    name = SIZE_ALIASES.get(name, name)
    if name in SIZES:
        w, h, unit, *extra = SIZES[name]
        extra = dict(extra[0]) if extra else {}
    elif m := re.fullmatch(r"(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)\s*(mm|cm|in|pt|px)?", name):
        w, h, unit, extra = float(m.group(1)), float(m.group(2)), m.group(3) or "mm", {}
        if unit == "cm":
            w, h, unit = w * 10, h * 10, "mm"
    else:
        chk.add(where, f'no page size "{arg}"{did_you_mean(name, list(SIZES))}; write a name (designcraft-lite '
                       "sizes) or WxH with a unit: 85x55mm, 1080x1080px, 8.5x11in")
        return None
    if (orient == "landscape" and h > w) or (orient == "portrait" and w > h):
        w, h = h, w
    pw, ph = w * UNITS[unit], h * UNITS[unit]
    if not (36 <= pw <= 15552 and 36 <= ph <= 15552):
        chk.add(where, "a page must be between 0.5 in (13 mm) and 216 in (5486 mm) on each side")
        return None
    return w, h, unit, extra


def check_color(v, where, key, chk, colors) -> None:
    s = str(v)
    if s.lower() in COLOR_NAMES or s in colors or re.fullmatch(r"#[0-9a-fA-F]{6}", s):
        return
    names = list(colors) + list(COLOR_NAMES)
    chk.add(where, f'{key}={s}: no colour "{s}"{did_you_mean(s, names)}; use #rrggbb, black, white, none, or '
                   "a name from a `color NAME #rrggbb` line above")


# Raw steps and files. lite.step_files() judges a step by its id, its description and its path params; these
# are the DesignCraft commands it can't judge right from those (each met in a headless run).
STEP_PLAN = {"file.new", "file.open", "file.openIdml", "file.revert", "file.close", "book.close", "library.close"}
STEP_WRITES = {
    "links.copyTo": "it writes copies of the placed files into dir",       # its doc says "relink": read as reading
    "links.unembed": "it writes the embedded picture out as a file",
    "library.add": "it rewrites the library's .dclib file", "library.remove": "it rewrites the library's .dclib file",
    "library.new": "it makes a library file",
    "file.savePreset": "it is kept with DesignCraft's preferences, outside OUT",
    "file.deletePreset": "it deletes a preset kept with DesignCraft's preferences",
}
BOOK_READS = {"book.open", "book.list"}  # every other book.* step changes the .dcbook or its chapter files
STEP_READS = {"place.styles", "place.load", "data.source.select", "data.merge", "data.fields"}  # path: read only
IN_DOCUMENT = {"style.exportTag"}  # a style's Export Tagging (h1, p...), kept in the document: no file
OUT_DECIDES = "only OUT is saved (its ending decides the file; an `output` line sets dpi, quality, marks, bleed)"


def step_refusal(ident: str, params, doc: str | None, base: Path) -> str | None:
    """Why a raw plan step is refused (the text after `leave out "ID": `), or None. doc is the command's
    signature from DesignCraft's list (None before the app is asked: then the id alone decides)."""
    if ident in STEP_PLAN:
        return "the plan builds one document (make starts it, edit IN opens it) and OUT's ending decides the file"
    if ident == "script.run":
        return "it runs other commands unchecked: write each of them as a step line of its own"
    why = STEP_WRITES.get(ident)
    if not why and ident not in STEP_READS | IN_DOCUMENT:
        why = step_files(ident, params, doc, base=base).writes
    if not why and ident.startswith("book.") and ident not in BOOK_READS:
        why = "it changes the book's files on disk (the .dcbook or its chapters)"
    return f"{why}; {OUT_DECIDES}" if why else None


def step_reads(params, base: Path) -> list[Path]:
    """The existing files a step's path params name, nested ones too (place.load files=[{path}])."""
    found: list[Path] = []

    def walk(v, key=""):
        if isinstance(v, dict):
            for k, x in v.items():
                walk(x, k)
        elif isinstance(v, list):
            for x in v:
                walk(x, key)
        elif isinstance(v, str) and v and PATH_KEYS.search(key):
            try:
                f = Path(os.path.expanduser(v))
                f = (f if f.is_absolute() else base / f).resolve()
                if f.is_file() and f not in found:
                    found.append(f)
            except (OSError, RuntimeError, ValueError):
                pass
    walk(params)
    return found


class Plan:
    """Plan lines -> items, with every static mistake collected."""

    def __init__(self, text: str, base: Path, chk: Problems, edit: bool = False):
        self.chk, self.base, self.edit = chk, base, edit
        self.items: list[Item] = []
        self.doc = None          # (w, h, unit, page settings) from the first page line
        self.output: dict = {}
        self.colors: dict = {}
        self.styles: dict = {}   # name -> settings (defined or ready-made)
        self.fonts: set = set()  # (family, style)
        self.files: list[Path] = []
        self.names: dict = {}
        self.pages = 1
        self.steps: list[dict] = []
        self.step_files: list[Path] = []  # existing files the raw steps read (inputs: never OUT)
        self.size_tried = False
        self.parse(text)

    # -- helpers --
    def opts_ok(self, it: Item, word: str) -> None:
        self.chk.keys(it["opts"], SETTINGS[word], it["where"], USAGE[word])

    def unit(self) -> str:
        return self.doc[2] if self.doc else "mm"

    def parse(self, text: str) -> None:
        chk = self.chk
        first_page = True
        page_no = 1
        content, on_parent = False, False
        style_words = set(STYLES)
        for where, line in plan_lines(text):
            head, _, rest = line.partition(" ")
            word = head.lower()
            if word in ("step", "steps"):
                s = parse_step(where, rest, chk)
                if s:
                    why = step_refusal(s["id"], s["params"], None, self.base)  # by its id; its doc: app_checks
                    if why:
                        chk.add(where, f'leave out "{s["id"]}": {why}')
                    else:
                        it = Item(where=where, word="step", step=s)
                        self.items.append(it)
                        self.steps.append(s)
                        content = content or not on_parent
                continue
            opts, rest = settings(" " + rest)
            arg = rest.strip()
            if word in style_words | set(self.styles) and word not in SETTINGS:
                opts.setdefault("style", word)  # `headline Summer Fair` = text Summer Fair style=headline
                word = "text"
            it = Item(where=where, word=word, arg=arg, opts=opts)
            if word not in SETTINGS:
                if word in HINTS:
                    chk.add(where, f'"{head}" is not a plan word: {HINTS[word]}')
                else:
                    chk.add(where, f'"{head}" is not a plan word{did_you_mean(word, list(SETTINGS) + list(STYLES))}'
                                   f' (words: {", ".join(w for w in SETTINGS if w != "step")}, step; or a style '
                                   "name such as title, headline, body as a text line)")
                continue
            self.opts_ok(it, word)
            getattr(self, "w_" + word)(it)
            if word == "page":
                if first_page and not self.edit and it.get("size"):
                    first_page = False
                    it["first"] = True
                else:
                    first_page = False
                    if it.get("number"):
                        page_no = it["number"]
                    elif content:  # a bare `page` before anything is on page 1 just goes (back) to page 1
                        page_no += 1
                    it["page_no"] = page_no
                    self.pages = max(self.pages, page_no)
                content, on_parent = False, False
            elif word == "parent":
                on_parent = True
            elif word in CONTENT and not on_parent:
                content = True
            self.items.append(it)
        if not self.edit and not self.doc and not self.size_tried:
            chk.add("plan", "the first line must say the page size, e.g. page A4 (or page A5 bleed=3mm, "
                            "page business-card, page instagram); list sizes: designcraft-lite sizes")
        if self.doc and "pages" in self.doc[3]:
            self.pages = max(self.pages, int(self.doc[3]["pages"]))
        for name, st in self.styles.items():
            fam = st.get("font") or STYLES.get(name, STYLES["body"])[0]
            self.fonts.add((fam, weight_style(st.get("weight")) or STYLES.get(name, STYLES["body"])[1]))

    # -- words --
    def w_page(self, it: Item) -> None:
        chk, where, o = self.chk, it["where"], it["opts"]
        arg = it["arg"]
        if arg.isdigit():
            it["number"] = int(arg)
            if it["number"] < 1:
                chk.add(where, "page numbers start at 1")
            extra = set(o) - {"parent"}
            if extra:
                chk.add(where, f'{", ".join(sorted(extra))}: only the first page line sets the document; a later '
                               "page line takes only parent=")
            self.check_parent(o, where)
            return
        if not arg:
            if not self.doc and not self.edit:
                chk.add(where, f"the first page line needs a size: {USAGE['page']}")
            extra = set(o) - {"parent"}
            if extra and (self.doc or self.edit):
                chk.add(where, f'{", ".join(sorted(extra))}: only the first page line sets the document; a later '
                               "page line takes only parent=")
            self.check_parent(o, where)
            return
        self.size_tried = True
        if self.doc or self.edit:
            chk.add(where, "only the first page line has a size; a later `page` (or `page 3`) starts the next page"
                    + ("; this document already has its size (step layout.documentSetup changes it)" if self.edit else ""))
            return
        size = parse_page_size(arg, where, chk)
        if not size:
            return
        w, h, unit, extra = size
        st = dict(extra)
        for key in ("bleed", "gutter"):
            if key in o and (ln := length(o[key], where, key, chk, percent=False)):
                st[key] = ln
        if "margins" in o:
            parts = str(o["margins"]).split(",")
            if len(parts) not in (1, 4):
                chk.add(where, "margins is one length (12mm) or four: top,bottom,inside,outside")
            else:
                lens = [length(p, where, "margins", chk, percent=False) for p in parts]
                if None not in lens:
                    st["margins"] = lens
        if "columns" in o:
            st["columns"] = chk.number(o, "columns", where, 1, 1, 20)
        if "facing" in o:
            st["facing"] = chk.flag(o, "facing", where)
        if "pages" in o:
            st["pages"] = chk.number(o, "pages", where, 1, 1, 999)
        self.check_parent(o, where)
        self.doc = (w, h, unit, st)
        it["size"] = True

    def check_parent(self, o, where) -> None:
        if "parent" in o and not (str(o["parent"]).lower() == "none" or re.fullmatch(r"[A-Za-z]{1,4}", str(o["parent"]))):
            self.chk.add(where, "parent= is a parent's letter (A, B...) or none")

    def w_parent(self, it: Item) -> None:
        arg = it["arg"] or "A"
        if not re.fullmatch(r"[A-Za-z]{1,4}", arg):
            self.chk.add(it["where"], f"usage: {USAGE['parent']}")
        it["prefix"] = arg.upper()

    def w_color(self, it: Item) -> None:
        chk, where = self.chk, it["where"]
        parts = it["arg"].split()
        if len(parts) != 2:
            chk.add(where, f"usage: {USAGE['color']}")
            return
        name, val = parts
        if name.lower() in COLOR_NAMES:
            chk.add(where, f'"{name}" is a built-in colour; pick another name')
            return
        if re.fullmatch(r"#[0-9a-fA-F]{6}", val):
            it["color"] = val.lower()
        elif re.fullmatch(r"\d+(\.\d+)?(,\d+(\.\d+)?){3}", val) and all(0 <= float(x) <= 100 for x in val.split(",")):
            c, m, y, k = (float(x) for x in val.split(","))
            it["color"] = {"c": c, "m": m, "y": y, "k": k}
        else:
            chk.add(where, f'color {name}: "{val}" is not #rrggbb or C,M,Y,K (0-100 each, e.g. 0,60,100,0)')
            return
        it["name"] = name
        if "spot" in it["opts"]:
            chk.flag(it["opts"], "spot", where)
        self.colors[name] = it["color"]

    def w_style(self, it: Item) -> None:
        chk, where, o = self.chk, it["where"], it["opts"]
        name = it["arg"]
        if not name or " " in name:
            chk.add(where, f"a style needs a one-word name: {USAGE['style']}")
            return
        if name.lower() in SETTINGS:
            chk.add(where, f'"{name}" is a plan word; name the style something else')
            return
        if "based" in o and o["based"] not in self.styles and o["based"] not in STYLES:
            chk.add(where, f'based={o["based"]}: no style "{o["based"]}" above{did_you_mean(str(o["based"]), list(self.styles) + list(STYLES))}')
        self.type_settings(it, o)
        st = dict(self.styles.get(o.get("based"), {})) if o.get("based") in self.styles else {}
        st.update(o)
        self.styles[name] = st
        it["name"] = name

    def type_settings(self, it: Item, o: dict) -> None:
        chk, where = self.chk, it["where"]
        if "size" in o and o["size"] != "fit":
            chk.number(o, "size", where, None, 1, 1296)
        for k in ("leading", "before", "after", "indent"):
            if k in o:
                chk.number(o, k, where, None, -1000 if k == "indent" else 0, 1296)
        if "tracking" in o:
            chk.number(o, "tracking", where, None, -1000, 10000)
        if "align" in o:
            chk.choice(o, "align", where, list(ALIGN))
        if "weight" in o:
            chk.choice(o, "weight", where, WEIGHTS)
        if "caps" in o:
            chk.flag(o, "caps", where)
        if "color" in o:
            check_color(o["color"], where, "color", chk, self.colors)
        if "tab" in o:
            chk.choice(o, "tab", where, ("right", "center", "left"))
        if "font" in o or "weight" in o:
            fam = o.get("font")
            if fam is None and o.get("style"):
                fam = self.styles.get(o["style"], {}).get("font") or STYLES.get(o["style"], STYLES["body"])[0]
            self.fonts.add((fam or "Source Serif 4", weight_style(o.get("weight")) or "Regular"))
        if "style" in o and o["style"] not in self.styles and o["style"] not in STYLES:
            chk.add(where, f'style={o["style"]}: no style "{o["style"]}"{did_you_mean(str(o["style"]), list(self.styles) + list(STYLES))}'
                           "; define it with a `style NAME ...` line above, or use a ready-made one (designcraft-lite styles)")

    def place_settings(self, it: Item, o: dict, need_h: bool = False) -> None:
        chk, where = self.chk, it["where"]
        if "at" in o:
            chk.choice(o, "at", where, AT)
        for k in ("x", "y", "w", "h", "width", "height", "gap"):
            if k in o:
                it[k] = length(o[k], where, k, chk)
        if "width" in o:
            it["w"] = it.pop("width")
        if "height" in o:
            it["h"] = it.pop("height")
        if "col" in o:
            m = re.fullmatch(r"(\d+)(?:-(\d+))?", str(o["col"]))
            cols = (self.doc[3].get("columns") or 1) if self.doc else None
            if not m:
                chk.add(where, "col= is a column number (col=2) or a range (col=1-2)")
            else:
                a, b = int(m.group(1)), int(m.group(2) or m.group(1))
                if a < 1 or b < a or (cols and b > cols):
                    chk.add(where, f"col={o['col']}: the page has {cols or '?'} column(s) (set them on the page line: "
                                   "columns=3)")
                else:
                    it["col"] = (a, b)
        if "bleed" in o:
            chk.flag(o, "bleed", where)
        for k in ("fill", "stroke"):
            if k in o:
                check_color(o[k], where, k, chk, self.colors)
        if "weight" in o and it["word"] != "text":
            chk.number(o, "weight", where, None, 0, 1000)
        if "corner" in o:
            it["corner"] = length(o["corner"], where, "corner", chk, percent=False)
        if "opacity" in o:
            v = chk.number(o, "opacity", where, None, 0, 100)
            if isinstance(v, (int, float)) and v > 1:
                o["opacity"] = v / 100  # 80 means 80%
        if "rotate" in o:
            chk.number(o, "rotate", where, None, -360, 360)
        if "shadow" in o:
            chk.flag(o, "shadow", where)
        if "name" in o:
            self.names[str(o["name"])] = it
        if need_h and "h" not in it and o.get("at") not in ("full", "page", "margins"):
            chk.add(where, f"{it['word']} needs a height: h=30mm (or h=20%, or at=full); usage: {USAGE[it['word']]}")

    def w_text(self, it: Item) -> None:
        o = it["opts"]
        if not it["arg"]:
            self.chk.add(it["where"], f"text needs words: {USAGE['text']}")
        self.type_settings(it, o)
        self.place_settings(it, o)
        self.text_frame(it, o)

    def text_frame(self, it, o) -> None:
        chk, where = self.chk, it["where"]
        if "columns" in o:
            chk.number(o, "columns", where, None, 1, 40)
        if "inset" in o:
            it["inset"] = length(o["inset"], where, "inset", chk, percent=False)
        if "valign" in o:
            chk.choice(o, "valign", where, list(VALIGN))

    def w_story(self, it: Item) -> None:
        o = it["opts"]
        self.type_settings(it, o)
        self.place_settings(it, o)
        self.text_frame(it, o)
        if "flow" in o:
            self.chk.flag(o, "flow", it["where"])
        self.file(it, TEXTS, "story")

    def w_more(self, it: Item) -> None:
        o = it["opts"]
        self.place_settings(it, o)
        self.text_frame(it, o)
        if it["arg"] not in self.names:
            self.chk.add(it["where"], f'more {it["arg"]}: no text or story with name={it["arg"]} above'
                                      f'{did_you_mean(it["arg"], list(self.names))}; usage: {USAGE["more"]}')
        elif self.names[it["arg"]]["word"] not in ("text", "story", "more"):
            self.chk.add(it["where"], f'more {it["arg"]}: name={it["arg"]} is not a text or story')

    def file(self, it: Item, kinds, what: str) -> None:
        if not it["arg"]:
            self.chk.add(it["where"], f"which file? usage: {USAGE[it['word']]}")
            return
        try:
            p = resolve(it["arg"], self.base, what)
        except Failed as e:
            self.chk.add(it["where"], str(e))
            return
        if p.suffix.lower() not in kinds:
            self.chk.add(it["where"], f"{p.name}: DesignCraft can't place a {p.suffix or 'file without an ending'} "
                                      f"here; use {' '.join(kinds)}")
            return
        it["path"] = p
        self.files.append(p)

    def w_image(self, it: Item) -> None:
        o = it["opts"]
        self.place_settings(it, o)
        if "fit" in o:
            self.chk.choice(o, "fit", it["where"], list(FIT))
        if "focus" in o:
            self.chk.choice(o, "focus", it["where"], list(FOCUS))
        self.file(it, IMAGES, "image")

    def w_box(self, it: Item) -> None:
        o = it["opts"]
        self.place_settings(it, o, need_h=True)
        if "shape" in o:
            self.chk.choice(o, "shape", it["where"], ("rectangle", "rect", "ellipse", "circle"))
        if it["arg"]:
            self.chk.add(it["where"], f'"{it["arg"]}" is not a setting; usage: {USAGE["box"]} (text on a coloured '
                                      "box: text WORDS fill=COLOR)")

    def w_background(self, it: Item) -> None:
        arg = it["arg"]
        if not arg:
            self.chk.add(it["where"], f"usage: {USAGE['background']}")
        elif Path(os.path.expanduser(arg)).suffix.lower() in IMAGES:
            self.file(it, IMAGES, "background")
        else:
            check_color(arg, it["where"], "background", self.chk, self.colors)

    def w_rule(self, it: Item) -> None:
        o = it["opts"]
        self.place_settings(it, o)
        if "color" in o:
            check_color(o["color"], it["where"], "color", self.chk, self.colors)
        if it["arg"]:
            self.chk.add(it["where"], f'"{it["arg"]}" is not a setting; usage: {USAGE["rule"]}')

    def w_qr(self, it: Item) -> None:
        o = it["opts"]
        self.place_settings(it, o)
        if "size" in o:
            it["size"] = length(o["size"], it["where"], "size", self.chk)
        if "color" in o:
            check_color(o["color"], it["where"], "color", self.chk, self.colors)
        if not it["arg"]:
            self.chk.add(it["where"], f"usage: {USAGE['qr']}")

    def w_gap(self, it: Item) -> None:
        it["len"] = length(it["arg"], it["where"], "gap", self.chk)

    def w_replace(self, it: Item) -> None:
        m = re.fullmatch(r"(.+?)\s+with\s+(.*)", it["arg"])
        if not m:
            self.chk.add(it["where"], f"usage: {USAGE['replace']}")
            return
        it["find"], it["change"] = unq(m.group(1)), unq(m.group(2))

    def w_output(self, it: Item) -> None:
        chk, where, o = self.chk, it["where"], it["opts"]
        if "dpi" in o:
            chk.number(o, "dpi", where, None, 18, 1200)
        if "quality" in o:
            chk.number(o, "quality", where, None, 1, 100)
        for k in ("marks", "bleed", "spreads"):
            if k in o:
                chk.flag(o, k, where)
        if "standard" in o:
            chk.choice(o, "standard", where, STANDARDS)
        if "pages" in o and not re.fullmatch(r"\d+(-\d+)?(,\d+(-\d+)?)*", str(o["pages"])):
            chk.add(where, "pages= is like 1, 1-3 or 1,3-4")
        if it["arg"]:
            chk.add(where, f'"{it["arg"]}" is not a setting; usage: {USAGE["output"]} (the file type is OUT\'s ending)')
        self.output.update(o)


def unq(s: str) -> str:
    s = s.strip()
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'" else s


def weight_style(w) -> str | None:
    """bold -> Bold, semibold -> SemiBold, bold-italic -> Bold Italic."""
    if not w:
        return None
    names = {"semibold": "SemiBold", "extrabold": "ExtraBold"}
    return " ".join(names.get(p, p.capitalize()) for p in str(w).lower().split("-"))


def page_numbers(spec: str) -> list[int]:
    out = []
    for part in str(spec).split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


# ---------- DesignCraft (its MCP server: headless, or the started app) ----------

class Engine:
    def __init__(self, port: int | None = None):
        extra = ["mcp"] + (["--connect", str(port)] if port else [])
        self.m = Mcp(APP.launch(*extra), APP)
        self.live = bool(port)

    def run(self, cmd: str, **params):
        try:
            return self.m.tool_json("execute", {"command": cmd, "params": params})
        except Failed as e:
            raise Failed(clean(str(e)))

    def inspect(self) -> dict:
        return self.m.tool_json("inspect_document", {})

    def render(self, page: int, path: Path, scale: float, bleed: bool = False) -> None:
        self.m.tool("render_page", {"page": page, "path": str(path), "scale": scale, "bleed": bleed})

    def close(self) -> None:
        try:
            self.m.proc.stdin.close()
            self.m.proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            self.m.proc.kill()


def clean(msg: str) -> str:
    msg = msg.removeprefix("execute: ")
    return re.sub(r"^invalid parameters for `([\w.]+)`: ", r"\1: ", msg)


_CAT: dict = {}


def catalog(eng: Engine) -> dict:
    """{command id: set of parameter names (None when unknown)}, asked from DesignCraft itself: each command
    is called with a parameter it doesn't take, and its error lists the ones it does (nothing runs)."""
    if _CAT:
        return _CAT
    for c in eng.m.tool_json("list_commands", {})["commands"]:
        try:
            eng.m.tool_json("execute", {"command": c["id"], "params": {"zzprobe": 1}})
            names = None
        except Failed as e:
            s = str(e)
            if "the command takes:" in s:
                names = {x.strip() for x in s.split("the command takes:")[1].split(",")}
            elif "takes no parameters" in s:
                names = set()
            else:
                from lite import param_names
                names = param_names(c.get("params"))
        _CAT[c["id"]] = {"params": names, "doc": c.get("params") or "{}", "label": c.get("label", "")}
    return _CAT


def check_steps_app(plan: Plan, cat: dict, chk: Problems) -> None:
    for s in plan.steps:
        where, ident = s["_where"], s["id"]
        if ident not in cat:
            chk.add(where, f'no command "{ident}"{did_you_mean(ident, cat) or "; look it up with: designcraft-lite commands WORD"}')
            continue
        why = step_refusal(ident, s["params"], cat[ident]["doc"], plan.base)  # now with its description
        if why:
            chk.add(where, f'leave out "{ident}": {why}')
            continue
        plan.step_files += [f for f in step_reads(s["params"], plan.base) if f not in plan.step_files]
        allowed = cat[ident]["params"]
        if allowed is not None and isinstance(s["params"], dict):
            for k in sorted(set(s["params"]) - allowed):
                chk.add(where, f'{ident} has no parameter "{k}"{did_you_mean(k, allowed)} '
                               f'(its parameters: {", ".join(sorted(allowed)) or "none"})')


def sandbox_families() -> list[str]:
    """The font families DesignCraft can use: the Flatpak runtime's fc-list (the sandbox sees no host
    fonts), or with any other install your system's fc-list (it uses the host's fonts), plus the fonts the
    app carries itself. No fc-list natively: only those (2026-12-03, any install)."""
    try:
        run = APP.launch(":", "family", tool="fc-list")
        out = subprocess.run(run.argv, env=run.env, capture_output=True, text=True, timeout=60,
                             stdin=subprocess.DEVNULL).stdout
    except (Failed, OSError, subprocess.TimeoutExpired):
        out = ""
    fams = {ln.split(",")[0].strip() for ln in out.splitlines() if ln.strip()}
    return sorted(fams | {"Inter", "Source Sans 3", "Source Serif 4", "Noto Sans Hebrew", "Noto Sans Devanagari"})


def probe_fonts(eng: Engine, pairs) -> dict:
    """{(family, style): (resolved family, resolved style, status)} from DesignCraft, in a scratch document."""
    pairs = sorted(set(pairs))
    if not pairs:
        return {}
    eng.run("file.new", width=2000, height=2000, pages=1, facingPages=False)
    out = {}
    try:
        for fam, sty in pairs:
            f = eng.run("frame.create", rect=[0, 0, 1900, 100], content="text", text="Hamburgefonstiv")
            eng.run("selection.set", ids=[f["id"]])
            eng.run("type.char", attrs={"fontFamily": fam, "fontStyle": sty})
            res = eng.run("font.list")
            for r in res:
                if r["family"] == fam and (r["style"] or "").lower() == sty.lower():
                    out[(fam, sty)] = (r["resolvedFamily"], r["resolvedStyle"], r["matchStatus"])
            eng.run("edit.clear", ids=[f["id"]])
    finally:
        eng.run("file.close")
    return out


# ---------- building the document ----------

class Build:
    def __init__(self, eng: Engine, plan: Plan, edit_doc: bool = False):
        self.e, self.plan = eng, plan
        self.swatches: dict = {}
        self.made_styles: set = set()
        self.names: dict = {}          # name -> {"id", "story"}
        self.story_line: dict = {}     # story id -> where (for text that doesn't fit)
        self.frame_line: dict = {}
        self.cursor: dict = {}
        self.page = 1                  # current page number, or a parent prefix
        self.on_parent = None
        self.parents: dict = {}        # prefix -> index in document.inspect parents
        self.warnings: list[str] = []
        self.edit_doc = edit_doc

    # -- document --
    def new_document(self) -> None:
        w, h, unit, st = self.plan.doc
        pw, ph = w * UNITS[unit], h * UNITS[unit]
        short = min(pw, ph)
        self.unit = unit
        self.k_px = unit == "px"
        margins = st.get("margins")
        if margins:
            mpt = [to_pt(m, unit) for m in margins]
            margins_p = mpt[0] if len(mpt) == 1 else dict(zip(("top", "bottom", "inside", "outside"), mpt))
        else:
            margins_p = round(min(max(short * 0.07, 5 * MM), 20 * MM), 2) if not self.k_px else round(short * 0.06)
        p = {"width": pw, "height": ph, "pages": self.plan.pages, "facingPages": bool(st.get("facing", False)),
             "margins": margins_p, "columns": int(st.get("columns", 1)),
             "intent": "web" if self.k_px else "print"}
        p["gutter"] = to_pt(st["gutter"], unit) if "gutter" in st else (round(short * 0.02) if self.k_px else 5 * MM)
        if "bleed" in st:
            p["bleed"] = to_pt(st["bleed"], unit)
        self.bleed = p.get("bleed", 0)
        before = self.e.run("document.list")
        self.e.run("file.new", **p)
        if not self.e.live:
            for d in before:
                self.e.run("file.close", index=d["index"])  # the empty start-up document
        self.read_doc()

    def open_document(self) -> None:
        self.read_doc()
        s = self.doc["settings"]
        self.unit = "px" if s.get("intent") in ("web", "mobile") else "mm"
        self.k_px = self.unit == "px"
        self.bleed = 0

    def read_doc(self) -> None:
        self.doc = self.e.inspect()
        s = self.doc["settings"]
        self.pw, self.ph = s["pageWidth"], s["pageHeight"]
        self.short = min(self.pw, self.ph)
        self.facing = s.get("facingPages", False)
        self.parents = {p["label"].split("-")[0]: i for i, p in enumerate(self.doc["parents"])}

    def scale(self, style: str) -> float:
        """Ready-made style sizes are for A4; they grow on big pages and (titles) shrink on small ones."""
        if self.k_px:
            return self.short / 595.0 * 1.5
        k = self.short / (210 * MM)
        return max(k, 0.35) if style in BIG else max(k, 0.85)

    def gap(self) -> float:
        return max(self.short * 0.02, 1.5 * MM)

    # -- page geometry: spread coordinates of each page --
    def geometries(self) -> list[dict]:
        if self.on_parent:
            return self.parent_geos(self.on_parent)
        return [self.page_geo(self.page)]

    def page_geo(self, n: int) -> dict:
        for s in self.doc["spreads"]:
            for p in s["pages"]:
                if p["index"] == n - 1:
                    b = p["bounds"]
                    cols = [(r[0], r[2]) for r in p["columnRects"]]
                    r0 = p["columnRects"][0]
                    return {"spread": s["index"], "trim": b, "margin": [cols[0][0], r0[1], cols[-1][1], r0[3]],
                            "cols": cols, "side": p.get("side", "single"), "key": ("page", n)}
        raise Failed(f"there is no page {n}")

    def parent_geos(self, prefix: str) -> list[dict]:
        idx = self.parents[prefix]
        p1 = self.doc["spreads"][0]["pages"][0]
        m = p1["margins"]
        cols_n, gutter = p1["columns"], p1["gutter"]
        sides = [("left", 0.0), ("right", self.pw)] if self.facing else [("single", 0.0)]
        out = []
        for side, x in sides:
            left, right = (m["outside"], m["inside"]) if side == "left" else (m["inside"], m["outside"])
            mx0, mx1 = x + left, x + self.pw - right
            cw = (mx1 - mx0 - gutter * (cols_n - 1)) / cols_n
            cols = [(mx0 + i * (cw + gutter), mx0 + i * (cw + gutter) + cw) for i in range(cols_n)]
            out.append({"spread": {"kind": "parent", "index": idx}, "trim": [x, 0, x + self.pw, self.ph],
                        "margin": [mx0, m["top"], mx1, self.ph - m["bottom"]], "cols": cols, "side": side,
                        "key": ("parent", prefix, side)})
        return out

    # -- placing frames --
    def area(self, g: dict, it: Item) -> list:
        """The rectangle a frame is placed in: the margins, columns (col=), the page (at=page) or the page
        with its bleed (at=full, bleed=true; never across the spine of facing pages)."""
        o = it["opts"]
        at = o.get("at")
        t = g["trim"]
        if at in ("full", "page") or o.get("bleed") is True:
            b = self.bleed if at != "page" else 0
            x0 = t[0] - (b if g["side"] in ("left", "single") else 0)
            x1 = t[2] + (b if g["side"] in ("right", "single") else 0)
            if "col" in it:  # a panel: its columns out to the middle of the gutters, or to the page's edge
                a, z = it["col"]
                cols = g["cols"]
                if z > len(cols):
                    raise Failed(f"col={a}-{z}: the page has {len(cols)} column(s)")
                if a > 1:
                    x0 = (cols[a - 2][1] + cols[a - 1][0]) / 2
                if z < len(cols):
                    x1 = (cols[z - 1][1] + cols[z][0]) / 2
            return [x0, t[1] - b, x1, t[3] + b]
        if "col" in it:
            a, z = it["col"]
            cols = g["cols"]
            if z > len(cols):
                raise Failed(f"col={a}-{z}: the page has {len(cols)} column(s)")
            return [cols[a - 1][0], g["margin"][1], cols[z - 1][1], g["margin"][3]]
        return list(g["margin"])

    def box(self, g: dict, it: Item, kind: str, natural=None):
        """(x0, y, x1, h, mode) for a frame; mode: flow/top/middle/bottom/fixed; h None = measure it."""
        o = it["opts"]
        a = self.area(g, it)
        t = g["trim"]
        aw, ah = a[2] - a[0], a[3] - a[1]
        w = to_pt(it["w"], self.unit, aw) if it.get("w") else aw
        h = to_pt(it["h"], self.unit, ah) if it.get("h") else None
        at = o.get("at") or ""
        if "outside" in at:
            at = at.replace("outside", "left" if g["side"] == "left" else "right")
        if "inside" in at:
            at = at.replace("inside", "right" if g["side"] == "left" else "left")
        if at in ("full", "page", "margins") and h is None and kind != "text":
            h = ah
        if "x" in it:
            x0 = t[0] + to_pt(it["x"], self.unit, self.pw)
        elif at.endswith("left"):
            x0 = a[0]
        elif at.endswith("right"):
            x0 = a[2] - w
        else:
            x0 = (a[0] + a[2] - w) / 2
        if natural and h is None:
            h = w * natural
        if "y" in it:
            return x0, t[1] + to_pt(it["y"], self.unit, self.ph), x0 + w, h, "fixed"
        if at in ("full", "page", "margins"):
            return x0, a[1], x0 + w, h, "fixed"
        if isinstance(g["spread"], dict) and (at.startswith("top") or at.startswith("bottom")) and \
                o.get("bleed") is not True and "col" not in it:
            # a header or footer on a parent page: in the middle of the top or bottom margin
            m = g["margin"]
            mid = (t[1] + m[1]) / 2 if at.startswith("top") else (m[3] + t[3]) / 2
            return x0, mid, x0 + w, h, "middle"
        if at.startswith("top"):
            return x0, a[1], x0 + w, h, "top"
        if at.startswith("bottom"):
            return x0, a[3], x0 + w, h, "bottom"
        if at in ("center", "middle", "left", "right"):
            return x0, (a[1] + a[3]) / 2, x0 + w, h, "middle"
        # the column flow: below the last thing in these columns
        cur = self.cursor.setdefault(g["key"], {})
        span = [i for i, (c0, c1) in enumerate(g["cols"]) if c1 > x0 + 0.5 and c0 < x0 + w - 0.5] or [0]
        y = max(cur.get(i, a[1] if o.get("bleed") is True else g["margin"][1]) for i in span)
        if any(i in cur for i in span):
            y += to_pt(it["gap"], self.unit, ah) if it.get("gap") else self.gap()
        return x0, y, x0 + w, h, "flow"

    def settle(self, g: dict, it: Item, ids: list, x0, y, x1, h, mode) -> tuple:
        """Move a frame of height h to its place by mode; update the column flow; return its bounds."""
        if mode == "bottom":
            y0 = y - h
        elif mode == "middle":
            y0 = y - h / 2
        else:
            y0 = y
        if mode in ("flow", "top"):
            cur = self.cursor.setdefault(g["key"], {})
            for i, (c0, c1) in enumerate(g["cols"]):
                if c1 > x0 + 0.5 and c0 < x1 - 0.5:
                    cur[i] = max(cur.get(i, 0), y0 + h)
            if mode == "flow" and y0 + h > g["margin"][3] + 0.5 and not self.on_parent:
                over = y0 + h - g["margin"][3]
                self.warnings.append(f"{it['where']}: this runs {to_mm(over)} mm below the bottom margin of page "
                                     f"{self.page}: make things smaller (size=, h=), or put it on the next page")
        return x0, y0, x1, y0 + h

    def frame_settings(self, it: Item, fid: int) -> None:
        o = it["opts"]
        if "fill" in o:
            self.e.run("object.fill", swatch=self.color(o["fill"]), ids=[fid])
        if "stroke" in o or ("weight" in o and it["word"] != "text"):
            p = {"swatch": self.color(o.get("stroke", "black")), "ids": [fid]}
            if "weight" in o and it["word"] != "text":
                p["weight"] = float(o["weight"])
            self.e.run("object.stroke", **p)
        if it.get("corner"):
            self.e.run("object.cornerOptions", shape="rounded", size=to_pt(it["corner"], self.unit), ids=[fid])
        if "opacity" in o:
            self.e.run("object.opacity", opacity=float(o["opacity"]), ids=[fid])
        if o.get("shadow") is True:
            self.e.run("object.dropShadow", on=True, ids=[fid])
        if "rotate" in o:
            self.e.run("transform.rotate", angle=float(o["rotate"]), ids=[fid])
        if "name" in o:
            self.e.run("object.label", label=str(o["name"]), ids=[fid])

    def color(self, v) -> str:
        s = str(v)
        if s.lower() in COLOR_NAMES:
            return COLOR_NAMES[s.lower()]
        if s in self.swatches:
            return self.swatches[s]
        if re.fullmatch(r"#[0-9a-fA-F]{6}", s):
            name = s.lower()
            if name not in self.swatches:
                self.e.run("swatch.create", name=name, color=name)
                self.swatches[name] = name
            return name
        raise Failed(f'no colour "{s}"')

    # -- styles --
    def style_attrs(self, st: dict, base: str | None) -> tuple[dict, dict]:
        """Plan type settings -> DesignCraft (chars, para)."""
        chars, para = {}, {}
        if base in STYLES:
            fam, sty, size, lead, extra = STYLES[base]
            k = self.scale(base)
            chars.update(fontFamily=fam, fontStyle=sty, size=round(size * k, 1),
                         leading={"kind": "points", "value": round(size * k * lead, 1)})
            merged = dict(extra)
            merged.update({x: y for x, y in st.items()})
            st = merged
        if "font" in st:
            chars["fontFamily"] = str(st["font"])
        if "weight" in st:
            chars["fontStyle"] = weight_style(st["weight"])
        if "size" in st and st["size"] != "fit":
            chars["size"] = float(st["size"])
            if "leading" not in st:
                lead = STYLES.get(base, STYLES["body"])[3] if base in STYLES else 1.25
                chars["leading"] = {"kind": "points", "value": round(float(st["size"]) * lead, 1)}
        if "leading" in st:
            chars["leading"] = {"kind": "points", "value": float(st["leading"])}
        if "color" in st:
            chars["fill"] = self.color(st["color"])
        if "caps" in st:
            chars["capitalization"] = "allCaps" if st["caps"] else "normal"
        if "tracking" in st:
            chars["tracking"] = float(st["tracking"])
        if "align" in st:
            para["align"] = ALIGN[st["align"]]
        if "before" in st:
            para["spaceBefore"] = float(st["before"])
        if "after" in st:
            para["spaceAfter"] = float(st["after"]) * (chars.get("size", 10) if float(st["after"]) < 2 and base in STYLES and "after" in STYLES[base][4] else 1)
        if "indent" in st:
            para["firstLineIndent"] = float(st["indent"])
        return chars, para

    def ensure_style(self, name: str) -> str:
        if name in self.made_styles:
            return name
        defined = self.plan.styles.get(name)
        base = name if name in STYLES else None
        st = dict(defined or {})
        if st.get("based"):
            based = st["based"]
            self.ensure_style(based)
            if based in STYLES and base is None:
                base = based
        chars, para = self.style_attrs(st, base)
        p = {"name": name, "chars": chars, "para": para}
        if st.get("based"):
            p["basedOn"] = st["based"]
        existing = self.doc.get("paragraphStyles", [])
        self.e.run("style.paragraph.edit" if name in existing else "style.paragraph.create", **p)
        self.made_styles.add(name)
        return name

    def tab_of(self, it: Item) -> tuple | None:
        o = it["opts"]
        name = o.get("style", "body")
        st = dict(STYLES.get(name, STYLES["body"])[4]) if name in STYLES else {}
        st.update(self.plan.styles.get(name, {}))
        based = self.plan.styles.get(name, {}).get("based")
        if based in STYLES and "tab" not in st:
            st.update({k: v for k, v in STYLES[based][4].items() if k in ("tab", "leader")})
        st.update({k: o[k] for k in ("tab", "leader") if k in o})
        return (st["tab"], str(st.get("leader", ""))) if st.get("tab") else None

    # -- the words --
    def do(self, it: Item) -> None:
        getattr(self, "b_" + it["word"])(it)

    def b_page(self, it: Item) -> None:
        if it.get("first"):
            return
        self.on_parent = None
        n = it["page_no"]
        count = len([p for s in self.doc["spreads"] for p in s["pages"]])
        if n > count:
            self.e.run("layout.pages.insert", count=n - count)
            self.read_doc()
        self.page = n
        if "parent" in it["opts"]:
            par = str(it["opts"]["parent"])
            if par.lower() == "none":
                self.e.run("layout.pages.applyParent", pages=[n - 1], parent=None)
            else:
                self.ensure_parent(par.upper())
                self.e.run("layout.pages.applyParent", pages=[n - 1], parent=par.upper())
            self.read_doc()

    def ensure_parent(self, prefix: str) -> None:
        if prefix not in self.parents:
            self.e.run("layout.parents.new", prefix=prefix)
            self.read_doc()

    def b_parent(self, it: Item) -> None:
        self.ensure_parent(it["prefix"])
        self.on_parent = it["prefix"]

    def b_color(self, it: Item) -> None:
        p = {"name": it["name"], "color": it["color"]}
        if it["opts"].get("spot") is True:
            p["spot"] = True
        self.e.run("swatch.create", **p)
        self.swatches[it["name"]] = it["name"]

    def b_style(self, it: Item) -> None:
        self.made_styles.discard(it["name"])
        self.ensure_style(it["name"])

    def text_content(self, s: str) -> str:
        s = s.replace("\\n", "\n").replace("\\t", "\t").replace("{page}", PAGE_NUMBER)
        return s.replace("{pages}", str(len([p for sp in self.doc["spreads"] for p in sp["pages"]])))

    def style_text(self, it: Item, fid: int, story: int) -> None:
        o = it["opts"]
        style = self.ensure_style(o.get("style", "body"))
        self.e.run("selection.set", ids=[fid])
        self.e.run("style.paragraph.apply", name=style, clearOverrides=True)
        own = {k: o[k] for k in TYPE if k in o and k != "style"}
        if own:
            chars, para = self.style_attrs(own, None)
            if "size" in own and own["size"] != "fit" and "leading" not in own:
                base = o.get("style", "body")
                lead = STYLES[base][3] if base in STYLES else 1.25
                chars["leading"] = {"kind": "points", "value": round(float(own["size"]) * lead, 1)}
            if chars:
                self.e.run("type.char", attrs=chars)
            if para:
                self.e.run("type.para", attrs=para)
        for pat, sty in ((r"\*\*(.+?)\*\*", "Bold"), (r"(?<![\*\w])\*([^*\n]+?)\*(?![\*\w])", "Italic")):
            self.e.run("find.change", find=pat, change="$1", grep=True, scope="story", story=story,
                       attrs={"fontStyle": sty})
        self.e.run("edit.deselectAll")

    def text_frame_opts(self, it: Item, fid: int, cols_default: int | None = None) -> None:
        o = it["opts"]
        p = {}
        if "columns" in o or cols_default:
            p["columns"] = int(o.get("columns", cols_default))
            p["gutter"] = self.doc["spreads"][0]["pages"][0]["gutter"]
        base = to_pt(it["inset"], self.unit) if it.get("inset") else \
            (round(self.short * 0.015, 1) if "fill" in o and it["word"] == "text" else 0)
        bleed_sides = self.bleed_sides(it, fid)
        if base or any(bleed_sides):
            p["inset"] = [round(base + b, 2) for b in bleed_sides]  # t, l, b, r: words stay out of the bleed
        if "valign" in o:
            p["verticalJustification"] = VALIGN[o["valign"]]
        if p:
            self.e.run("object.textFrameOptions", ids=[fid], **p)

    def bleed_sides(self, it: Item, fid: int) -> list:
        """How far a frame reaches into the bleed on each side [top, left, bottom, right]."""
        if not self.bleed or not (it["opts"].get("bleed") is True or it["opts"].get("at") == "full"):
            return [0, 0, 0, 0]
        g = self.geometries()[0]
        x0, y, x1, h, mode = self.box(g, it, "text")
        t = g["trim"]
        top = mode in ("top", "fixed") and y < t[1] - 0.01
        bottom = mode == "bottom" or (h is not None and mode in ("top", "fixed") and y + h > t[3] + 0.01)
        return [self.bleed if top else 0, self.bleed if x0 < t[0] - 0.01 else 0,
                self.bleed if bottom else 0, self.bleed if x1 > t[2] + 0.01 else 0]

    def bounds(self, fid: int) -> list:
        """A frame's bounds on a document page (parent pages' items are not listed: measure on a page)."""
        for s in self.e.inspect()["spreads"]:
            for i in s["items"]:
                if i["id"] == fid:
                    return i["bounds"]
        raise Failed(f"frame {fid} went missing")

    def make_text(self, it: Item, spread, rect: list, story_file: Path | None, cols_default) -> tuple[int, int]:
        """A styled text frame at rect: its (frame id, story id)."""
        o = it["opts"]
        if story_file:
            f = self.e.run("frame.create", spread=spread, rect=rect, content="text")
            self.e.run("edit.deselectAll")
            res = self.e.run("file.place", path=str(story_file), frame=f["id"])
            f["story"] = res.get("story", f.get("story"))
        else:
            f = self.e.run("frame.create", spread=spread, rect=rect, content="text",
                           text=self.text_content(it["arg"]))
        fid, story = f["id"], f["story"]
        self.style_text(it, fid, story)
        if tab := self.tab_of(it):
            inner = rect[2] - rect[0] - 2 * (to_pt(it["inset"], self.unit) if it.get("inset") else 0)
            ncols = int(o.get("columns") or cols_default or 1)
            gutter = self.doc["spreads"][0]["pages"][0]["gutter"]
            inner = (inner - (ncols - 1) * gutter) / ncols
            self.e.run("selection.set", ids=[fid])
            self.e.run("type.tabs.add", position=round(inner - 0.5, 2) if tab[0] == "right" else round(inner / 2, 2),
                       align=tab[0], leader=tab[1][:8])
            self.e.run("edit.deselectAll")
        self.text_frame_opts(it, fid, cols_default=cols_default)
        return fid, story

    def b_text(self, it: Item, story_file: Path | None = None) -> None:
        o = it["opts"]
        fit_size = None
        for g in self.geometries():
            x0, y, x1, h, mode = self.box(g, it, "text")
            ystart = y if mode in ("flow", "top", "fixed") else g["margin"][1]
            cols_default = len(g["cols"]) if story_file and "col" not in it and "w" not in it and \
                len(g["cols"]) > 1 else None
            if story_file and h is None:
                h = g["margin"][3] - ystart if mode in ("flow", "top", "fixed") else g["margin"][3] - g["margin"][1]
            on_parent = isinstance(g["spread"], dict)
            if (h is None or o.get("size") == "fit") and on_parent and fit_size is None:
                # parent pages don't report frame sizes: measure a copy on a page, off to the side
                tid, _ = self.make_text(it, 0, [-20000, 0, -20000 + x1 - x0, (h or self.ph * 2)], story_file,
                                        cols_default)
                if o.get("size") == "fit":
                    fit_size = self.fit_size(it, tid, x1 - x0, h)
                if h is None:
                    h = self.measure(tid)
                self.e.run("edit.clear", ids=[tid])
            elif on_parent and h is None:
                tid, _ = self.make_text(it, 0, [-20000, 0, -20000 + x1 - x0, self.ph * 2], story_file, cols_default)
                if fit_size:
                    self.set_size(tid, fit_size)
                h = self.measure(tid)
                self.e.run("edit.clear", ids=[tid])
            fid, story = self.make_text(it, g["spread"], [x0, ystart, x1, ystart + (h or self.ph * 2)], story_file,
                                        cols_default)
            self.story_line[story] = it["where"]
            self.frame_line[fid] = it["where"]
            if o.get("size") == "fit":
                if on_parent:
                    self.set_size(fid, fit_size)
                else:
                    fit_size = self.fit_size(it, fid, x1 - x0, h)
            if h is None:
                h = self.measure(fid)
            elif not story_file and not on_parent and mode != "fixed" and "h" not in it:
                pass
            bx = self.settle(g, it, [fid], x0, y, x1, h, mode)
            if abs(bx[1] - ystart) > 0.01:
                self.e.run("transform.move", ids=[fid], dx=0, dy=bx[1] - ystart)
            self.frame_settings(it, fid)
            if "name" in o:
                self.names.setdefault(str(o["name"]), {"id": fid, "story": story})
            if o.get("flow") is True:
                self.flow(it, fid, g)

    def measure(self, fid: int) -> float:
        """The height a text frame needs (it then keeps growing with its text)."""
        self.e.run("object.textFrameOptions", ids=[fid], autoSize="heightOnly", autoSizeReference="topLeft")
        b = self.bounds(fid)
        return b[3] - b[1]

    def set_size(self, fid: int, size: float) -> None:
        self.e.run("selection.set", ids=[fid])
        self.e.run("type.char", attrs={"size": round(size, 1), "leading": {"kind": "points", "value": round(size * 1.05, 1)}})
        self.e.run("edit.deselectAll")

    def fit_size(self, it: Item, fid: int, width: float, height: float | None) -> float:
        """size=fit: the biggest size at which the longest line fills the frame's width (and its height)."""
        inset = to_pt(it["inset"], self.unit) if it.get("inset") else \
            (round(self.short * 0.015, 1) if "fill" in it["opts"] else 0)
        avail = width - 2 * inset
        self.set_size(fid, 100)
        self.e.run("object.textFrameOptions", ids=[fid], noLineBreaks=True, autoSize="widthOnly",
                   autoSizeReference="topLeft")
        b = self.bounds(fid)
        natural = b[2] - b[0] - 2 * inset
        size = max(1.0, min(1296.0, 100 * avail / max(natural, 1) * 0.97))
        self.e.run("object.textFrameOptions", ids=[fid], noLineBreaks=False, autoSize="off")
        self.e.run("transform.set", ids=[fid], width=width, ref=0)
        self.set_size(fid, size)
        if height:
            need = self.measure(fid)
            if need > height:
                size = size * height / need * 0.98
                self.set_size(fid, size)
            self.e.run("object.textFrameOptions", ids=[fid], autoSize="off")
            self.e.run("transform.set", ids=[fid], height=height, ref=0)
        return size

    def flow(self, it: Item, fid: int, g: dict) -> None:
        """flow=true: the story goes on, a frame per column, on new pages until it fits."""
        st = self.e.run("story.get", frame=fid)
        if not st.get("overset"):
            return
        last = len([p for s in self.doc["spreads"] for p in s["pages"]])
        res = self.e.run("layout.pages.insert", count=1, after=last - 1)
        _ = res
        self.read_doc()
        ng = self.page_geo(last + 1)
        c0 = ng["cols"][0]
        r = self.e.run("text.thread", **{"from": fid, "rect": [c0[0], ng["margin"][1], c0[1], ng["margin"][3]],
                                         "spread": ng["spread"], "autoflow": True})
        self.read_doc()
        added = 1 + int(r.get("pagesAdded") or 0)
        self.page = len([p for s in self.doc["spreads"] for p in s["pages"]])
        print(f"note: {it['where']}: the story flowed onto {added} new page(s); the document now has {self.page}")

    def b_story(self, it: Item) -> None:
        self.b_text(it, story_file=it["path"])

    def b_more(self, it: Item) -> None:
        src = self.names.get(it["arg"])
        if not src:
            raise Failed(f"more {it['arg']}: its text comes later in the plan; put `more` after it")
        for g in self.geometries():
            x0, y, x1, h, mode = self.box(g, it, "text")
            if h is None:
                h = g["margin"][3] - (y if mode in ("flow", "top", "fixed") else g["margin"][1])
            ystart = y if mode in ("flow", "top", "fixed") else g["margin"][1]
            last = self.e.run("story.get", story=src["story"])["frames"][-1]
            r = self.e.run("text.thread", **{"from": last, "rect": [x0, ystart, x1, ystart + h], "spread": g["spread"]})
            fid = r["to"]
            self.frame_line[fid] = it["where"]
            self.story_line[src["story"]] = it["where"]
            self.text_frame_opts(it, fid)
            bx = self.settle(g, it, [fid], x0, y, x1, h, mode)
            if abs(bx[1] - ystart) > 0.01:
                self.e.run("transform.move", ids=[fid], dx=0, dy=bx[1] - ystart)
            self.frame_settings(it, fid)

    def b_image(self, it: Item, path: Path | None = None, back: bool = False) -> None:
        o = it["opts"]
        path = path or it["path"]
        for g in self.geometries():
            nat = None
            if not it.get("h") and o.get("at") not in ("full", "page", "margins"):
                nat = self.aspect(path)
            x0, y, x1, h, mode = self.box(g, it, "image", natural=nat)
            if h is None:
                h = (x1 - x0) * 0.75
            x0, y0, x1, y1 = self.settle(g, it, [], x0, y, x1, h, mode)
            f = self.e.run("frame.create", spread=g["spread"], rect=[x0, y0, x1, y1], content="graphic")
            fid = f["id"]
            self.frame_line[fid] = it["where"]
            self.e.run("file.place", path=str(path), frame=fid)
            fit = FIT[o.get("fit", "fill")]
            fo = {"ids": [fid], "autoFit": True, "align": FOCUS[o.get("focus", "center")]}
            if fit in ("fillProportionally", "fitProportionally", "fitContentToFrame", "centerContent"):
                fo["fitting"] = fit
            self.e.run("object.fittingOptions", **fo)
            self.e.run("object.fit", mode=fit, ids=[fid])
            self.frame_settings(it, fid)
            if back:
                self.e.run("object.arrange", to="back", ids=[fid])

    _ASPECT: dict = {}

    def aspect(self, path: Path) -> float:
        """Height / width of a picture, from DesignCraft (placed once, off the page, then removed)."""
        if path not in self._ASPECT:
            f = self.e.run("file.place", path=str(path), spread=0, x=-10000, y=0, width=1000)
            b = self.bounds(f["id"])
            self.e.run("edit.clear", ids=[f["id"]])
            self._ASPECT[path] = (b[3] - b[1]) / max(b[2] - b[0], 1)
        return self._ASPECT[path]

    def b_box(self, it: Item) -> None:
        o = it["opts"]
        shape = "ellipse" if o.get("shape") in ("ellipse", "circle") else "rectangle"
        for g in self.geometries():
            x0, y, x1, h, mode = self.box(g, it, "box")
            x0, y0, x1, y1 = self.settle(g, it, [], x0, y, x1, h, mode)
            f = self.e.run("frame.create", spread=g["spread"], rect=[x0, y0, x1, y1], shape=shape, content="unassigned")
            self.frame_line[f["id"]] = it["where"]
            if "fill" not in o and "stroke" not in o:
                self.e.run("object.fill", swatch="[Black]", ids=[f["id"]])
            if "stroke" not in o:
                self.e.run("object.stroke", swatch="[None]", ids=[f["id"]])
            self.frame_settings(it, f["id"])

    def b_background(self, it: Item) -> None:
        bg = Item(where=it["where"], word="box", arg="", opts={"at": "full"})
        if it.get("path"):
            bg["word"] = "image"
            self.b_image(bg, path=it["path"], back=True)
            return
        for g in self.geometries():
            x0, y, x1, h, mode = self.box(g, bg, "box")
            f = self.e.run("frame.create", spread=g["spread"], rect=[x0, y, x1, y + h], shape="rectangle",
                           content="unassigned")
            self.e.run("object.fill", swatch=self.color(it["arg"]), ids=[f["id"]])
            self.e.run("object.stroke", swatch="[None]", ids=[f["id"]])
            self.e.run("object.arrange", to="back", ids=[f["id"]])

    def b_rule(self, it: Item) -> None:
        o = it["opts"]
        weight = float(o.get("weight", 1 if not self.k_px else 3))
        for g in self.geometries():
            x0, y, x1, h, mode = self.box(g, it, "rule")
            x0, y0, x1, y1 = self.settle(g, it, [], x0, y, x1, weight, mode)
            f = self.e.run("line.create", spread=g["spread"], a=[x0, y0 + weight / 2], b=[x1, y0 + weight / 2])
            self.e.run("object.stroke", swatch=self.color(o.get("color", "black")), weight=weight, ids=[f["id"]])

    def b_qr(self, it: Item) -> None:
        o = it["opts"]
        for g in self.geometries():
            side = to_pt(it["size"], self.unit, g["margin"][2] - g["margin"][0]) if it.get("size") else \
                (g["margin"][2] - g["margin"][0]) * 0.25
            it2 = Item(it)
            it2["w"], it2["h"] = (side, "pt"), (side, "pt")
            x0, y, x1, h, mode = self.box(g, it2, "qr")
            x0, y0, x1, y1 = self.settle(g, it2, [], x0, y, x1, h, mode)
            p = {"content": it["arg"], "rect": [x0, y0, x1, y1], "spread": g["spread"]}
            if not re.match(r"https?://|www\.", it["arg"]):
                p["type"] = "text"
            if "color" in o:
                p["color"] = self.color(o["color"])
            self.e.run("object.qrCode", **p)

    def b_gap(self, it: Item) -> None:
        for g in self.geometries():
            cur = self.cursor.setdefault(g["key"], {})
            add = to_pt(it["len"], self.unit, g["margin"][3] - g["margin"][1])
            for i in range(len(g["cols"])):
                cur[i] = cur.get(i, g["margin"][1]) + add

    def b_replace(self, it: Item) -> None:
        r = self.e.run("find.change", find=it["find"], change=self.text_content(it["change"]), scope="document")
        n = (r or {}).get("count", 0)
        if not n:
            self.warnings.append(f'{it["where"]}: "{it["find"]}" was not found, nothing replaced')
        else:
            print(f'note: {it["where"]}: replaced {n} time(s)')

    def b_output(self, it: Item) -> None:
        pass

    def b_step(self, it: Item) -> None:
        s = it["step"]
        params = json.loads(json.dumps(s["params"]))

        def sub(v):
            if isinstance(v, str) and v.startswith("$"):
                name, _, part = v[1:].partition(".")
                if name in self.names:
                    return self.names[name]["story" if part == "story" else "id"]
            if isinstance(v, list):
                return [sub(x) for x in v]
            if isinstance(v, dict):
                return {k: sub(x) for k, x in v.items()}
            return v
        res = self.e.run(s["id"], **sub(params))
        if res is not None:
            print(f"{it['where']}: {s['id']} -> {json.dumps(res)[:300]}")

    def build(self) -> None:
        for it in self.plan.items:
            try:
                self.do(it)
            except Failed as e:
                print(f"FAILED at {it['where']}: {e}")
                print("nothing was saved; fix that line and run again.")
                sys.exit(1)

    def report(self, dst: Path | None = None, output: dict | None = None) -> list[str]:
        """Warnings after the build: text that doesn't fit, missing fonts and pictures (preflight)."""
        out = list(self.warnings)
        doc = self.e.inspect()
        for s in doc["stories"]:
            if s.get("overset"):
                st = self.e.run("story.get", story=s["id"])
                where = self.story_line.get(s["id"], "a text")
                out.append(f"{where}: the text doesn't fit its frame ({st.get('oversetChars') or 'some'} characters "
                           "cut off): give it more room (h=, a bigger area), a smaller size=, `more NAME` on a "
                           "next page, or flow=true on a story")
        try:
            pf = self.e.run("preflight.run")
        except Failed:
            pf = {}
        for i in (pf or {}).get("issues", []):
            kind = i.get("kind")
            if kind in ("overset", "emptyFrame", "missingFontStyle") or (kind == "rgbColor" and (output or {}).get("standard", "none") == "none"):
                continue
            if kind == "lowResolution" and (dst is None or dst.suffix.lower() != ".pdf"):
                continue
            where = self.frame_line.get(i.get("item"), f"page {i['page'] + 1}" if isinstance(i.get("page"), int) else "the document")
            hint = {"lowResolution": ": the picture is small for print at this size (a bigger picture, or a smaller frame)",
                    "rgbColor": ": PDF/X-1a turns it into CMYK; for exact print colours use color NAME C,M,Y,K"}.get(kind, "")
            out.append(f"{where}: {i.get('message')}{hint}")
        return out


# ---------- saving ----------

def page_count(doc: dict) -> int:
    return sum(len(s["pages"]) for s in doc["spreads"])


def outputs_for(dst: Path, n: int, pages: list[int] | None) -> list[Path]:
    """The files a save writes: one per page for .png/.jpg when the document has several pages."""
    ext = dst.suffix.lower()
    if ext in (".png", ".jpg", ".jpeg"):
        nums = pages or list(range(1, n + 1))
        if len(nums) == 1:
            return [dst]
        return [dst.with_name(f"{dst.stem}-{p}{dst.suffix}") for p in nums]
    return [dst]


def plan_inputs(plan: Plan) -> list[Path]:
    """Every file the plan reads: its pictures, stories, any path= given to a raw step, and the files its
    reading steps name (place.load files=[{path}])."""
    found = list(plan.files) + plan.step_files
    for s in plan.steps:
        for k, v in (s["params"].items() if isinstance(s["params"], dict) else ()):
            if k.lower() in ("path", "file", "src", "source") and isinstance(v, str) and v:
                p = Path(os.path.expanduser(v))
                found.append(p if p.is_absolute() else plan.base / p)
    return found


def linked_files(eng: Engine) -> list[Path]:
    """The pictures and stories the open document links to: it reads them, so they are inputs too."""
    found = []
    for cmd in ("links.list", "story.links"):
        try:
            r = eng.run(cmd)
        except Failed:
            continue
        for ln in r if isinstance(r, list) else []:
            if isinstance(ln, dict) and isinstance(ln.get("path"), str) and ln["path"]:
                found.append(Path(ln["path"]))
    return found


def guard(dst: Path, targets: list[Path], inputs) -> None:
    """Before anything is written: no file the save makes may be an input (even with --replace), and an
    existing one needs --replace. A page file (OUT-1.png...) that is an input says why it is written."""
    ins = [Path(p).expanduser().resolve() for p in inputs]
    for t in targets:
        t = t.resolve()
        if t != dst and (t in ins or (t.exists() and any(i.exists() and os.path.samefile(t, i) for i in ins))):
            fail(f"{t} is one of the input files: pick a new name for OUT, inputs are never overwritten "
                 f"({dst.name} has several pages, so it is saved one file per page: "
                 f"{', '.join(x.name for x in targets)})")
    guard_outputs(targets, ins)


def save(eng: Engine, dst: Path, out: dict, unit: str, bleed: float, inputs=()) -> str:
    """Write OUT by its ending; return the facts for `saved OUT (...)`."""
    doc = eng.inspect()
    n = page_count(doc)
    ext = dst.suffix.lower()
    pages = page_numbers(out["pages"]) if out.get("pages") else None
    if pages and max(pages) > n:
        fail(f"output pages={out['pages']}: the document has {n} page(s)")
    targets = outputs_for(dst, n, pages)  # the pages may have grown (flow=true): checked again on the real ones
    guard(dst, targets, list(inputs) + linked_files(eng))
    s = doc["settings"]
    size = f"{fmt(round(s['pageWidth']))}x{fmt(round(s['pageHeight']))} px" if unit == "px" else \
        f"{to_mm(s['pageWidth'])}x{to_mm(s['pageHeight'])} mm"
    tmp = dst.with_name(f".{dst.stem}.part{dst.suffix}")
    if ext == ".pdf":
        p = {"path": str(tmp)}
        if pages:
            p["pages"] = out["pages"]
        use_bleed = out.get("bleed", bleed > 0)
        if use_bleed:
            p["bleed"] = True
        if out.get("marks"):
            p["marks"] = True
        if out.get("standard", "none") != "none":
            p["standard"] = out["standard"]
        if out.get("spreads"):
            p["spreads"] = True
        r = eng.run("file.exportPdf", **p)
        os.replace(tmp, dst)
        extra = []
        if use_bleed and bleed:
            extra.append(f"bleed {to_mm(bleed)} mm")
        if out.get("marks"):
            extra.append("crop marks")
        if out.get("standard", "none") != "none":
            extra.append("PDF/" + out["standard"].upper().replace("A2B", "A-2b"))
        for w in r.get("warnings") or []:
            warn(w)
        return f"{r.get('pages', n)} page(s), {size}{', ' + ', '.join(extra) if extra else ''}, {dst.stat().st_size // 1024} KB"
    if ext in (".png", ".jpg", ".jpeg"):
        dpi = float(out.get("dpi", 72 if unit == "px" else 150))
        nums = pages or list(range(1, n + 1))
        STATE.mkdir(parents=True, exist_ok=True)
        if ext == ".png":
            for num, t in zip(nums, targets):
                part = t.with_name(f".{t.stem}.part.png")
                eng.render(num - 1, part, dpi / 72, bleed=bool(out.get("bleed", False)))
                os.replace(part, t)
        else:
            with tempfile.TemporaryDirectory(dir=STATE) as td:
                r = eng.run("file.exportBatch", dir=td, job={"versions": [{"name": "jpg", "format": "jpeg",
                            "ppi": dpi, "quality": int(out.get("quality", 90)), "bleed": bool(out.get("bleed", False))}],
                            "folders": False, "fileName": "page"})
                made = {f["pages"][0]: Path(f["path"]) for f in r["files"]}
                for num, t in zip(nums, targets):
                    shutil.move(str(made[num]), t)
        w, h, _ = decode_png(open(targets[0], "rb").read()) if ext == ".png" else (*jpeg_size(targets[0]), None)
        if len(targets) > 1:
            return f"one file per page: {', '.join(t.name for t in targets)} ({w}x{h} px, {fmt(dpi)} dpi)"
        return f"{w}x{h} px, {fmt(dpi)} dpi, page {nums[0]} of {n}" if n > 1 else f"{w}x{h} px, {fmt(dpi)} dpi"
    cmd = {".designcraft": "file.saveACopy", ".idml": "file.exportIdml", ".pptx": "file.exportPptx",
           ".html": "file.exportHtml", ".epub": "file.exportEpub"}[ext]
    p = {"path": str(tmp)}
    if ext == ".idml":
        p["embedImages"] = True
    r = eng.run(cmd, **p)
    written = Path(r.get("path", tmp)) if isinstance(r, dict) else tmp
    os.replace(written, dst)
    for w in (r or {}).get("warnings") or []:
        warn(w)
    return f"{n} page(s), {size}, {dst.stat().st_size // 1024} KB"


def saved_line(dst: Path, facts: str) -> str:
    if facts.startswith("one file per page: "):
        names, _, rest = facts.removeprefix("one file per page: ").partition(" (")
        files = [dst.with_name(n) for n in names.split(", ")]
        return f"saved {', '.join(map(str, files))} (one file per page, {rest}"
    return f"saved {dst} ({facts})"


def jpeg_size(p: Path) -> tuple[int, int]:
    data = p.read_bytes()
    i = 2
    while i < len(data) - 9:
        if data[i] != 0xFF:
            i += 1
            continue
        mark = data[i + 1]
        if mark in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    return 0, 0


# ---------- commands ----------

def load_plan(arg: str, eng: Engine | None, edit: bool = False) -> Plan:
    text, base = read_plan_text(arg, words=set(SETTINGS) | set(STYLES)) if arg.strip() else ("", Path.cwd())
    chk = Problems()
    plan = Plan(text, base, chk, edit=edit)
    if eng:
        app_checks(plan, eng, chk)
    report(chk)
    return plan


def app_checks(plan: Plan, eng: Engine, chk: Problems) -> None:
    """The checks that need DesignCraft's own lists: command ids and parameters, fonts."""
    if plan.steps:
        check_steps_app(plan, catalog(eng), chk)
    if plan.fonts:
        found = probe_fonts(eng, plan.fonts)
        fams = None
        for (fam, sty) in sorted(plan.fonts):
            r = found.get((fam, sty))
            if not r or r[2] == "missing":
                fams = fams or sandbox_families()
                lines = [it["where"] for it in plan.items if it.get("opts", {}).get("font") == fam] or ["plan"]
                chk.add(lines[0], f'font "{fam}" is not installed{did_you_mean(fam, fams)}; list them: '
                                  "designcraft-lite fonts")
            elif r[2] == "styleSubstitute" and r[1].lower() != sty.lower():
                plan.output.setdefault("_notes", []).append(f'{fam} has no "{sty}"; DesignCraft uses {r[1]}')


def cmd_make(out: str, plan_arg: str) -> None:
    eng = Engine()
    plan = load_plan(plan_arg, eng)
    ins = [p.resolve() for p in plan_inputs(plan)]
    dst = out_path(out, ins, OUTS)  # an input is refused before "already exists"
    guard(dst, outputs_for(dst, plan.pages, page_numbers(plan.output["pages"]) if plan.output.get("pages") else None),
          ins)  # every page file, before the build
    for n in plan.output.get("_notes", []):
        print("note: " + n)
    b = Build(eng, plan)
    b.new_document()
    b.build()
    for w in b.report(dst, plan.output):
        warn(w)
    facts = save(eng, dst, plan.output, b.unit, b.bleed, ins)
    eng.close()
    print(saved_line(dst, facts))


def cmd_edit(src: str, out: str, plan_arg: str) -> None:
    try:
        inp = resolve(src, Path.cwd(), "IN")
    except Failed as e:
        fail(str(e))
    if inp.suffix.lower() not in OPENS:
        fail(f"IN must be {' '.join(OPENS)}; a picture or PDF goes in a new document: make OUT with image FILE")
    eng = Engine()
    plan = load_plan(plan_arg, eng, edit=True)
    ins = [inp] + [p.resolve() for p in plan_inputs(plan)]
    dst = out_path(out, ins, OUTS)
    try:
        before = eng.run("document.list")
        eng.run("file.open", path=str(inp))
        for d in before:
            eng.run("file.close", index=d["index"])
    except Failed as e:
        fail(f"DesignCraft could not open {inp.name}: {e}")
    pages = page_numbers(plan.output["pages"]) if plan.output.get("pages") else None
    ins += linked_files(eng)  # the document's own pictures are inputs too
    guard(dst, outputs_for(dst, max([page_count(eng.inspect())] + (pages or [])), pages), ins)
    b = Build(eng, plan, edit_doc=True)
    b.open_document()
    b.build()
    for w in b.report(dst, plan.output):
        warn(w)
    facts = save(eng, dst, plan.output, b.unit, bleed_of(eng), ins)
    eng.close()
    print(saved_line(dst, facts))


def bleed_of(eng: Engine) -> float:
    try:
        st = eng.run("layout.documentSetup")
        b = st.get("bleed", 0) if isinstance(st, dict) else 0
        return float(b[0] if isinstance(b, list) else (b.get("top", 0) if isinstance(b, dict) else b or 0))
    except (Failed, TypeError, ValueError):
        return 0.0


def cmd_check(plan_arg: str) -> None:
    eng = Engine()
    plan = load_plan(plan_arg, eng)
    for n in plan.output.get("_notes", []):
        print("note: " + n)
    eng.close()
    words = [it["word"] for it in plan.items]
    print(f"ok: {len(words)} line(s), {plan.pages} page(s), nothing wrong found")


def open_any(eng: Engine, p: Path) -> str:
    """Open a document, or put a picture/PDF on pages of its own size; return its kind."""
    ext = p.suffix.lower()
    before = eng.run("document.list")
    if ext in OPENS:
        eng.run("file.open", path=str(p))
        kind = "document"
    else:
        if ext not in IMAGES:
            raise Failed(f"can't look at {ext or 'a file without an ending'}: use {' '.join(OPENS + IMAGES)}")
        eng.run("file.new", width=1000, height=1000, pages=1, facingPages=False, margins=0)
        n = 1
        while True:
            p_ = {"path": str(p), "spread": n - 1, "x": 0, "y": 0, "width": 1000}
            if ext == ".pdf":
                p_["pdfPage"] = n
            try:
                if n > 1:
                    eng.run("layout.pages.insert", count=1)
                f = eng.run("file.place", **p_)
            except Failed:
                if n == 1:
                    raise
                eng.run("layout.pages.delete", pages=[n - 1])
                break
            b = next(i["bounds"] for sp in eng.inspect()["spreads"] for i in sp["items"] if i["id"] == f["id"])
            if n == 1:
                eng.run("layout.documentSetup", width=1000, height=round(b[3] - b[1], 3))
                eng.run("transform.move", ids=[f["id"]], dx=0, dy=-b[1])
            if ext != ".pdf" or n >= 60:
                break
            n += 1
        kind = "pdf" if ext == ".pdf" else "picture"
    for d in before:
        eng.run("file.close", index=d["index"])
    return kind


def cmd_look(f: str) -> None:
    try:
        p = resolve(f, Path.cwd(), "FILE")
    except Failed as e:
        q = Path(f).expanduser()
        if q.with_name(f"{q.stem}-1{q.suffix}").exists():
            fail(f"{e}; a document with several pages is saved one file per page: look at "
                 f"{q.with_name(q.stem + '-1' + q.suffix)}")
        fail(str(e))
    eng = Engine()
    try:
        kind = open_any(eng, p)
    except Failed as e:
        fail(f"DesignCraft could not open {p.name}: {e}")
    doc = eng.inspect()
    s = doc["settings"]
    n = page_count(doc)
    px = s.get("intent") in ("web", "mobile")
    if kind == "document":
        size = f"{fmt(round(s['pageWidth']))}x{fmt(round(s['pageHeight']))} px" if px else \
            f"{to_mm(s['pageWidth'])}x{to_mm(s['pageHeight'])} mm"
        print(f"{p.name}: {n} page(s), {size}{', facing pages' if s.get('facingPages') else ''}")
        styles = [x for x in doc.get("paragraphStyles", []) if not x.startswith("[")]
        if styles:
            print("  styles: " + ", ".join(styles))
    elif kind == "picture":
        print(f"{p.name}: a picture")
    else:
        print(f"{p.name}: {n} page(s)")
    stories = {st["id"]: st for st in doc["stories"]}
    scale = min(1.0, 300 / max(s["pageWidth"], s["pageHeight"]))
    STATE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=STATE) as td:
        for sp in doc["spreads"]:
            for pg in sp["pages"]:
                i = pg["index"]
                out = Path(td) / f"{i}.png"
                eng.render(i, out, scale)
                w, h, pxs = decode_png(out.read_bytes())
                describe(f"page {i + 1}" if kind != "picture" else "picture", w, h, pxs)
                if kind != "document":
                    continue
                x0, y0 = pg["bounds"][0], pg["bounds"][1]
                unit = (lambda v: fmt(round(v))) if px else to_mm
                for it in sp["items"]:
                    b = it["bounds"]
                    if b[2] <= pg["bounds"][0] or b[0] >= pg["bounds"][2]:
                        continue
                    pos = f"at {unit(b[0] - x0)},{unit(b[1] - y0)} size {unit(b[2] - b[0])}x{unit(b[3] - b[1])}" \
                          f"{' px' if px else ' mm'}"
                    k = it["kind"].strip("<>")
                    extra = ""
                    if it.get("story") in stories:
                        st = stories[it["story"]]
                        extra = f' "{st["preview"][:60].replace(chr(0xE000), "{page}")}"' + ("  TEXT DOESN'T FIT" if st.get("overset") else "")
                    elif it.get("fill") not in (None, "[None]"):
                        extra = f" fill {it['fill']}"
                    print(f"    {k} {pos}{extra}")
    if kind == "document":
        try:
            for i in eng.run("preflight.run").get("issues", []):
                if i.get("kind") in ("rgbInPrint", "emptyFrame"):
                    continue
                print(f"  problem: {i.get('message')}" + (f" (page {i['page']})" if i.get("page") else ""))
            for fnt in eng.run("font.list"):
                if fnt.get("missing"):
                    print(f"  problem: font {fnt['family']} {fnt['style']} is missing; {fnt['resolvedFamily']} "
                          "stands in for it")
        except Failed:
            pass
    eng.close()


def cmd_sheet(f: str, out: str) -> None:
    try:
        p = resolve(f, Path.cwd(), "FILE")
    except Failed as e:
        fail(str(e))
    dst = out_path(out, [p], (".png",))
    eng = Engine()
    try:
        open_any(eng, p)
    except Failed as e:
        fail(f"DesignCraft could not open {p.name}: {e}")
    guard(dst, [dst], [p] + linked_files(eng))  # a document's linked pictures are never written over
    doc = eng.inspect()
    s = doc["settings"]
    n = page_count(doc)
    scale = 360 / max(s["pageWidth"], s["pageHeight"])
    frames = []
    STATE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=STATE) as td:
        for i in range(n):
            o = Path(td) / f"{i}.png"
            eng.render(i, o, scale)
            frames.append(decode_png(o.read_bytes()))
    eng.close()
    cols = min(n, 4)
    W, H, px = sheet(frames, cols)
    dst.write_bytes(encode_png(W, H, px))
    print(f"saved {dst} ({n} page(s), {cols} per row, {W}x{H} px)")


def cmd_sizes() -> None:
    print("page sizes (page NAME [landscape]; or page WxH with mm, in or px: page 85x55mm):")
    for name, (w, h, u, *extra) in SIZES.items():
        note = "  (3 columns)" if extra else ""
        print(f"  {name:20} {fmt(w)} x {fmt(h)} {u}{note}")
    print("  px sizes are for screens (1 px = 1 pt); the others are for print: add bleed=3mm for a print shop")


def cmd_fonts() -> None:
    fams = sandbox_families()
    eng = Engine()
    styles = ("Regular", "Italic", "Light", "Medium", "SemiBold", "Bold", "Bold Italic", "Black")
    found = probe_fonts(eng, [(f, s) for f in fams for s in styles])
    eng.close()
    print("fonts (font=NAME on a style or text line; weight=bold|semibold|italic|bold-italic|light|...):")
    for f in fams:
        ws = [s for s in styles if found.get((f, s), ("", "", "missing"))[2] == "exact"]
        if ws:
            print(f"  {f}: {', '.join(w.lower().replace(' ', '-') for w in ws)}")
    print("  ready-made styles use Inter (titles), Source Serif 4 (body) and Source Sans 3 (captions)")


def cmd_styles() -> None:
    print("ready-made styles (style=NAME on a text line, or the name as the line's first word):")
    for name, (fam, sty, size, lead, extra) in STYLES.items():
        more = ", ".join(f"{k}={v}" for k, v in extra.items())
        print(f"  {name:9} {fam} {sty.lower()}, {fmt(size)} pt on A4{', ' + more if more else ''}")
    print("sizes grow on bigger pages and (title, headline, subhead, quote) shrink on smaller ones.")
    print("change one: style headline color=brand size=40   or make one: style price font=Inter weight=bold size=14")


def cmd_commands(word: str | None) -> None:
    eng = Engine()
    cmds = eng.m.tool_json("list_commands", {"filter": word} if word else {})["commands"]
    eng.close()
    if not cmds:
        fail(f'no command matches "{word}"')
    for c in cmds:
        print(f"{c['id']:34} {c.get('label', '')}")


def cmd_params(ident: str) -> None:
    eng = Engine()
    cat = catalog(eng)
    eng.close()
    if ident not in cat:
        fail(f'no command "{ident}"{did_you_mean(ident, cat)}; list them: designcraft-lite commands WORD')
    c = cat[ident]
    print(f"{ident}: {c['label']}")
    print(f"  {c['doc']}")
    if c["params"] is not None:
        print(f"  parameter names: {', '.join(sorted(c['params'])) or 'none'}")


# ---------- the open app ----------

def live_state() -> dict:
    try:
        return json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("the app is not started: run designcraft-lite start")


def live_engine() -> Engine:
    st = live_state()
    try:
        socket.create_connection(("127.0.0.1", st["port"]), timeout=2).close()
    except OSError:
        fail("the started app is not running any more: run designcraft-lite start")
    return Engine(port=st["port"])


def cmd_start(file: str | None, port: int) -> None:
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
    extra = []
    if file:
        try:
            extra.append(str(resolve(file, Path.cwd(), "FILE")))
        except Failed as e:
            fail(str(e))
    (STATE / "config").mkdir(parents=True, exist_ok=True)
    log = open(STATE / "app.log", "w")
    # Own settings folder; the control port is an argument (DesignCraft's channel has no token).
    run = APP.launch("--control", str(port), *extra, gui=True, env={"DESIGNCRAFT_CONFIG_DIR": STATE / "config"})
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, **detached())
    for _ in range(90):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            (STATE / "state.json").write_text(json.dumps({"port": port, "pid": proc.pid}))
            print(f"DesignCraft is open, remote control on port {port}")
            return
        except OSError:
            if proc.poll() is not None:
                fail(f"DesignCraft stopped at once; see {STATE / 'app.log'}")
            time.sleep(0.5)
    fail(f"DesignCraft did not start in 45 s; see {STATE / 'app.log'}")


def cmd_show(plan_arg: str) -> None:
    check = Engine()
    plan = load_plan(plan_arg, check)
    check.close()
    eng = live_engine()
    b = Build(eng, plan)
    b.new_document()
    b.build()
    for w in b.report():
        warn(w)
    eng.close()
    print(f"ok: {len(plan.items)} line(s) built as a new document in the open app ({plan.pages} page(s))")


def cmd_do(ident: str, rest: list[str]) -> None:
    chk = Problems()
    s = parse_step("do", " ".join([ident, *rest]), chk)
    report(chk, then="run")
    eng = live_engine()
    try:
        res = eng.run(s["id"], **s["params"])
    except Failed as e:
        hint = ""
        if "unknown command" in str(e):
            ids = [c["id"] for c in eng.m.tool_json("list_commands", {})["commands"]]
            hint = did_you_mean(s["id"], ids) or "; look it up with: designcraft-lite commands WORD"
        fail(f"{e}{hint}")
    eng.close()
    print(json.dumps(res)[:3000])


def cmd_save(out: str) -> None:
    dst = out_path(out, [], OUTS)
    eng = live_engine()
    doc = eng.inspect()
    unit = "px" if doc["settings"].get("intent") in ("web", "mobile") else "mm"
    try:
        facts = save(eng, dst, {}, unit, bleed_of(eng))
    except Failed as e:
        fail(str(e))
    eng.close()
    print(saved_line(dst, facts))


def cmd_quit() -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("no app was started by designcraft-lite")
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
    need = {"make": 2, "edit": 3, "check": 1, "look": 1, "sheet": 2, "sizes": 0, "fonts": 0, "styles": 0,
            "commands": 0, "params": 1, "start": 0, "show": 1, "do": 1, "save": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run designcraft-lite with no arguments for help')
    port = LIVE_PORT
    if "--port" in args:
        i = args.index("--port")
        port = int(args[i + 1]) if i + 1 < len(args) and args[i + 1].isdigit() else fail("--port needs a number")
        del args[i:i + 2]
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run designcraft-lite with no arguments for help")
    if cmd == "make":
        args = plan_and_out(args, plan_first=False)  # either order works
    try:
        {"make": lambda: cmd_make(args[0], args[1]), "edit": lambda: cmd_edit(*args[:3]),
         "check": lambda: cmd_check(args[0]), "look": lambda: cmd_look(args[0]),
         "sheet": lambda: cmd_sheet(args[0], args[1]), "sizes": cmd_sizes, "fonts": cmd_fonts, "styles": cmd_styles,
         "commands": lambda: cmd_commands(args[0] if args else None), "params": lambda: cmd_params(args[0]),
         "start": lambda: cmd_start(args[0] if args else None, port), "show": lambda: cmd_show(args[0]),
         "do": lambda: cmd_do(args[0], args[1:]), "save": lambda: cmd_save(args[0]), "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
