#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a wordcraft/
# app: WordCraft 0.19.1 (5d658dc03)
"""wordcraft-lite: write and edit documents with WordCraft (ArtCraft's Word) from plain plan lines.

A plan is lines like `title My Report`, `h1 Introduction`, `p Some **bold** text.`, `row A | B`,
`image photo.jpg width=50%`, `paper A4`, `replace OLD with=NEW`; `make`/`edit` check every line against
WordCraft's own lists, build the document in one headless WordCraft and save OUT by its ending.
Run with no arguments for help. Standard library only; lite.py sits next to this file.
"""
from __future__ import annotations

import csv
import difflib
import glob
import json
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
from lite import (App, Failed, Mcp, Problems, check_steps, decode_png, describe, did_you_mean, fail,  # noqa: E402
                  fmt, guard_outputs, out_path, parse_step, plan_lines, read_plan_text, report, resolve, settings,
                  warn)

APP = App("ai.storyteller.wordcraft", "wordcraft-cli")
STATE = Path(os.environ.get("WORDCRAFT_LITE_STATE") or Path.home() / ".cache" / "wordcraft-lite")
LIVE_PORT = 7964  # never a port the user's own WordCraft is likely to use
OUT_KINDS = (".docx", ".odt", ".pdf", ".rtf", ".html", ".md", ".txt", ".tex", ".png", ".dotx")
IN_KINDS = (".docx", ".docm", ".dotx", ".dotm", ".doc", ".dot", ".odt", ".ott", ".fodt", ".rtf", ".md", ".markdown",
            ".txt", ".html", ".htm", ".tex", ".xml", ".json")
PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".wmf", ".emf")
TEMPLATES = ("letter", "resume", "report", "sample", "blank")
PAPERS = {"a3": "A3", "a4": "A4", "a5": "A5", "letter": "Letter", "legal": "Legal", "executive": "Executive",
          "tabloid": "Tabloid"}
MARGIN_PRESETS = ("normal", "narrow", "moderate", "wide", "mirrored")
STYLESETS = ("default", "basic", "lines", "shaded", "casual", "centered", "minimalist", "title")
HIGHLIGHTS = ("yellow", "brightGreen", "turquoise", "pink", "blue", "red", "darkBlue", "teal", "green", "violet",
              "darkRed", "darkYellow", "gray50", "gray25", "black", "none")
COLORS = {"black": "000000", "white": "FFFFFF", "red": "C00000", "dark-red": "8B0000", "green": "2E7D32",
          "blue": "1F4E79", "light-blue": "2E75B6", "navy": "1F3864", "gray": "595959", "grey": "595959",
          "orange": "E36C09", "purple": "7030A0", "teal": "00808C", "gold": "BF9000", "auto": "auto"}
ALIGNS = ("left", "center", "right", "justify")
SAVE_STEPS = ("file.save", "file.saveAs", "file.exportPdf", "file.exportPng", "file.printPdf", "file.print",
              "file.saveTemplate", "file.close", "file.closeDocument", "file.open", "file.new", "file.newFromTemplate",
              "mailings.finish", "mailings.printDocuments", "app.quit")
# file.rename renames the open document's file on disk (edit IN ... `step file.rename name=x` moved IN to x.docx)
MOVE_STEPS = ("file.rename",)
# runs the steps a macro holds: wc.py checks each of them (Doc.check_macro)
MACROS = "tools.macros"
# commands that read the file their path= names (lite.step_files can't tell from their ids and signatures,
# and would refuse an existing picture as a file the step might change)
READ_STEPS = ("insert.picture", "insert.object", "review.combine", "tools.updateStyles", "styles.organizer")

# Paragraph words -> WordCraft style (the style list is checked against the app's own).
PARA_WORDS = {"title": "Title", "subtitle": "Subtitle", "p": "Normal", "quote": "Quote",
              **{f"h{n}": f"Heading {n}" for n in range(1, 10)}}
ALIASES = {"para": "p", "paragraph": "p", "text": "p", "body": "p", "heading1": "h1", "heading2": "h2",
           "heading3": "h3", "bullets": "bullet", "numbered": "number", "list": "bullet", "img": "image",
           "picture": "image", "pagebreak": "pagebreak", "page-break": "pagebreak", "newpage": "pagebreak",
           "hr": "line", "rule": "line", "blockquote": "quote", "contents": "toc", "orientation": "orientation",
           "parenthetical": "paren", "slug": "scene", "dialog": "dialogue", "pagenumber": "pagenumbers",
           "page-numbers": "pagenumbers", "linespacing": "spacing", "line-spacing": "spacing", "props": "properties",
           "metadata": "properties", "find-replace": "replace", "substitute": "replace"}
CHAR_SETTINGS = ("size", "font", "color", "bold", "italic", "underline", "highlight", "caps")
PARA_SETTINGS = ("align", "after", "space-before", "space-after", "tab", "indent", "first-line")
SCREEN = {  # screenplay words -> (style name, chr, para); indents in pt from a 1.5in left margin
    "scene": ("Scene Heading", {"caps": True, "bold": True}, {"spaceBefore": 24, "keepNext": True}),
    "action": ("Action", {}, {"spaceBefore": 12}),
    "character": ("Character", {"caps": True}, {"spaceBefore": 12, "indentLeft": 158.4, "keepNext": True}),
    "paren": ("Parenthetical", {}, {"indentLeft": 115.2, "indentRight": 144, "keepNext": True}),
    "dialogue": ("Dialogue", {}, {"indentLeft": 72, "indentRight": 108}),
    "transition": ("Transition", {"caps": True}, {"spaceBefore": 12, "align": "right"}),
}

USAGE = {
    "title": "title TEXT [align=] [size=] [color=] ...",
    "subtitle": "subtitle TEXT",
    "h1": "h1 TEXT (h1 to h9 are heading levels; heading TEXT level=2 works too)",
    "heading": "heading TEXT [level=1-9]",
    "p": "p TEXT [align=left|center|right|justify] [size=12] [font=NAME] [color=#RRGGBB] [bold=true] [italic=true] "
         "[space-before=PT] [space-after=PT] [tab=right|dots|center] [indent=0.5in] [first-line=0] [style=NAME] [after=WORDS]   (text may hold "
         "**bold**, *italic*, [link](https://...), \\n for a line break, \\t for a tab)",
    "quote": "quote TEXT",
    "bullet": "bullet TEXT [level=1-9]",
    "number": "number TEXT [level=1-9] [restart=true] [kind=numbered|upperLetter|lowerLetter|lowerRoman]",
    "row": "row CELL | CELL | CELL [style=TABLE STYLE] [header=true|false]   (rows in a row make one table)",
    "image": "image FILE [width=50%|3in|8cm] [align=center|left|right] [alt=TEXT]",
    "caption": "caption TEXT [where=above|below]   (right after an image or table)",
    "toc": "toc [levels=3] [title=Contents]",
    "pagebreak": "pagebreak",
    "line": "line   (a horizontal rule)",
    "footnote": "footnote TEXT   (attached to the end of the line above)",
    "endnote": "endnote TEXT",
    "cover": "cover title=TEXT [subtitle=TEXT] [author=TEXT]   (a cover page at the start)",
    "equation": "equation LATEX   (the whole line is the formula, e.g. equation E=mc^2)",
    "signature": "signature [name=TEXT] [title=TEXT]",
    "date": "date [format=MMMM d, yyyy]",
    "insert": "insert FILE   (the content of a .md, .txt, .docx, .odt, .html or .rtf file)",
    "template": "template letter|resume|report|sample   (start from WordCraft's own; make only)",
    "paper": "paper A4|Letter|Legal|A3|A5|Executive|Tabloid, or paper 6x9in / 148x210mm",
    "landscape": "landscape",
    "portrait": "portrait",
    "margins": "margins normal|narrow|moderate|wide|mirrored, or margins 1in (or 2.5cm), [top=] [bottom=] [left=] [right=]",
    "columns": "columns 2 [gap=0.5in] [line=true]",
    "header": "header TEXT [align=left|center|right]   ({page} {pages} {date} become fields)",
    "footer": "footer TEXT [align=left|center|right]   (e.g. footer Page {page} of {pages} align=center)",
    "pagenumbers": "pagenumbers [where=bottom|top] [align=center|left|right] [total=true]",
    "font": "font NAME [size=11] [headings=NAME]   (the body font, and the headings' font)",
    "spacing": "spacing 1.15|1.5|2   (line spacing of the body text)",
    "style": "style NAME [font=] [size=] [color=] [bold=] [italic=] [caps=] [align=] [space-before=PT] [space-after=PT] "
             "[spacing=1.5] [indent=0.5in] [first-line=0.5in]",
    "theme": "theme NAME   (wordcraft-lite styles lists them)",
    "styleset": "styleset " + "|".join(STYLESETS),
    "watermark": "watermark TEXT [color=#RRGGBB]",
    "properties": "properties [title=] [author=] [subject=] [keywords=] [comments=] [category=]",
    "replace": "replace OLD with=NEW [case=true] [whole=true]   (everywhere, headers and footers too)",
    "delete": "delete TEXT [paragraph=true]   (paragraph=true removes the whole paragraph holding TEXT)",
    "fill": "fill KEY=VALUE [KEY=VALUE ...]   (replaces {{KEY}} everywhere)",
    "merge": "merge DATA.csv   (one copy per row, {{column}} filled from it; .csv .tsv .xlsx .ods)",
    "format": "format WORDS [bold=] [italic=] [underline=] [color=] [highlight=yellow] [size=] [font=] [all=true]",
    "comment": "comment TEXT on=WORDS",
    "track": "track on|off   (record later changes as tracked changes)",
    "author": "author NAME   (who tracked changes and comments are by)",
    "accept": "accept all",
    "reject": "reject all",
    "tidy": "tidy   (remove extra spaces, leading spaces and blank paragraphs)",
    "scene": "scene INT. KITCHEN - NIGHT   (screenplay words: scene, action, character, paren, dialogue, transition)",
    "action": "action TEXT", "character": "character NAME", "paren": "paren TEXT", "dialogue": "dialogue TEXT",
    "transition": "transition CUT TO:",
    "step": "step ID key=value ...   (any WordCraft command: wordcraft-lite commands WORD)",
}
for _n in range(2, 10):
    USAGE[f"h{_n}"] = USAGE["h1"]
SETUP = {"paper", "landscape", "portrait", "orientation", "margins", "columns", "header", "footer", "pagenumbers",
         "font", "spacing", "style", "theme", "styleset", "watermark", "properties", "template"}
HINTS = {  # words models reach for -> what to write instead
    "save": "OUT's ending decides the file; leave saving out of the plan",
    "export": "OUT's ending decides the file (.docx .pdf .odt .md .html .txt ...); leave it out of the plan",
    "bold": "write **bold** inside the text, or format WORDS bold=true",
    "italic": "write *italic* inside the text, or format WORDS italic=true",
    "underline": "use format WORDS underline=true", "highlight": "use format WORDS highlight=yellow",
    "table": "write the table as row lines: row Name | Qty | Price (one line per row)",
    "link": "write [text](https://...) inside a p line",
    "find": "use replace OLD with=NEW", "orientation": "write landscape or portrait",
    "size": "font size is a setting: p TEXT size=14, or style Normal size=11; page size is paper A4",
    "align": "alignment is a setting: p TEXT align=center", "center": "write p TEXT align=center",
    "break": "write pagebreak", "newline": "write \\n inside the text for a line break",
    "address": "write the lines with \\n between them: p 12 Main St\\nSpringfield",
    "list": "write bullet TEXT or number TEXT, one line per item",
    "h": "write h1 TEXT, h2 TEXT ... (the number is the level)",
    "toc-update": "the table of contents is updated by itself when saving",
    "update": "fields and the table of contents are updated by themselves when saving",
}


HELP = """wordcraft-lite: write and edit documents with WordCraft (ArtCraft's Word), checked before anything runs.

  make OUT PLAN          a new document from the PLAN (a file, or the lines in quotes), saved as OUT
                         (.docx .odt .pdf .rtf .html .md .txt .tex .png .dotx)
  edit IN OUT PLAN       open IN, apply the PLAN (new lines go at the end), save OUT; IN is never changed
  convert IN OUT         change format (e.g. notes.md to notes.docx, report.docx to report.pdf)
  check PLAN [IN]        report every mistake in a PLAN without running it
  read FILE              the document as text with its structure: styles, lists, tables, pictures,
                         headers, footers, notes, comments, tracked changes, page size, placeholders
  page FILE OUT.png [--page N]   draw one page as a picture (for models that can see)
  styles [FILE]          paragraph and table styles, themes, style sets, installed fonts
  fonts [WORD]           installed font families (WORD filters)
  commands [WORD]        list WordCraft's commands (for `step` lines)
  params ID              one command's parameters
  start [FILE]           open WordCraft with remote control (its own window and settings)
  show PLAN              apply a PLAN to the document open in the started app (no saving)
  do ID [key=value ...]  run one command in the started app
  save OUT               save the started app's document as OUT
  quit                   close the app that start opened

Plan lines (one per line; # comments ok; text may hold **bold**, *italic*, [link](url), \\n):
  title Annual Report        h1 Introduction          p Plain text, **bold** and *italic*.
  bullet An item             number Step one          quote A wise saying.
  row Name | Qty | Price     image photo.jpg width=50%   caption A photo      toc
  paper A4   margins 1in   font Liberation Serif size=11   footer Page {page} of {pages}
  replace OLD with=NEW       fill name=Ann Lee        comment Check this on=WORDS    track on
  step ID key=value          (any WordCraft command; see: commands WORD)
Add --replace to let OUT replace a file that exists. Exit status 0 on success, 1 on any problem."""


# ---------- the WordCraft session (headless, or the started app) ----------

def required_params(doc: str) -> set[str]:
    """Names a command can't do without: the keys of its first {...} written without `?`. Nothing when the
    command offers alternatives ({...} | {...}, "a": x | "b": y, exactly one)."""
    doc = doc.strip()
    if not doc.startswith("{"):
        return set()
    depth, top, end = 0, [], len(doc)
    for i, ch in enumerate(doc):
        if ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
        elif depth == 1:
            top.append(ch)
    top, rest = "".join(top), doc[end:].lstrip()
    if rest.startswith(("|", "or ")) or "exactly one" in rest or re.search(r'\|\s*"\w+"\??\s*:', top):
        return set()
    return set(re.findall(r'"(\w+)"\s*:', top))


class Doc:
    """One WordCraft process: `wordcraft-cli mcp` headless, or bridged to the app `start` opened."""

    def __init__(self, live: bool = False) -> None:
        secret = None
        args = ["mcp"]
        if live:
            st = live_state()
            secret = {"WORDCRAFT_CONTROL_KEY": st["key"]}  # the key only through the environment
            args += ["--connect", f"127.0.0.1:{st['port']}"]
        self.mcp = Mcp(APP.launch(*args, secret_env=secret), APP)
        self.live = live
        self._cache: dict = {}
        self.macros: set = set()  # macros the step lines checked so far define

    def x(self, cmd: str, **params):
        return self.mcp.tool_json("execute", {"command": cmd, "params": params})

    def inspect(self) -> dict:
        return self.mcp.tool_json("inspect_document", {})

    def open(self, path: Path) -> None:
        self.mcp.tool("open_document", {"path": str(path)})

    def cached(self, key: str, fn):
        if key not in self._cache:
            self._cache[key] = fn()
        return self._cache[key]

    def commands(self) -> dict:
        def load():
            res = {}
            self.required = {}
            for c in json.loads(self.mcp.tool("list_commands", {})["text"]):
                # top-level names without ? are required (open-ended commands too: a misspelt "with" in
                # edit.replaceAll would otherwise delete every match)
                self.required[c["id"]] = required_params(c.get("params") or "")
                # optional params are written "name"?: in WordCraft's list; lite.param_names reads "name": only
                doc = re.sub(r'"(\w+)"\?\s*:', r'"\1":', c.get("params") or "")
                open_ended = any(s in doc for s in ("…", "...", "<part>")) or doc.strip() in ("", "{}")
                res[c["id"]] = None if open_ended else doc
            return res
        return self.cached("commands", load)

    def missing(self, step: dict, where: str, chk: Problems) -> None:
        closed = self.commands().get(step["id"]) is not None  # then a misspelt name already has a did-you-mean
        need = getattr(self, "required", {}).get(step["id"], set()) - set(step["params"])
        for k in sorted(need):
            if closed and difflib.get_close_matches(k, list(step["params"]), 1, 0.6):
                continue
            chk.add(where, f'{step["id"]} needs {k}=... (wordcraft-lite params {step["id"]})')

    def all_text(self) -> str:
        """Every word of the open document: body, table cells, headers, footers, notes, comments."""
        def load():
            d = self.inspect()
            out = []
            for b in d.get("blocks", []):
                out.append(b.get("text", ""))
                out.extend(c for row in b.get("cells", []) for c in row)
            out.extend(p.get("text", "") for p in d.get("parts", []))
            return "\n".join(out)
        return self.cached("all_text", load)

    def body_text(self) -> str:
        """The open document's body words (paragraphs and table cells): what after= can find."""
        def load():
            out = []
            for b in self.inspect().get("blocks", []):
                out.append(b.get("text", ""))
                out.extend(c for row in b.get("cells", []) for c in row)
            return "\n".join(out)
        return self.cached("body_text", load)

    def step_commands(self) -> dict:
        """The command list for checking raw steps' files: READ_STEPS' signatures say that they read."""
        def load():
            cmds = dict(self.commands())
            for c in READ_STEPS:
                if c in cmds:
                    cmds[c] = (cmds[c] or "") + " (reads the file at path)"
            return cmds
        return self.cached("step_commands", load)

    def check_step(self, s: dict, chk: Problems, inputs: list, base: Path | None, saving: str,
                   seen: frozenset = frozenset()) -> None:
        """A raw step: never one that saves, closes, renames or otherwise writes a file (lite.step_files),
        nor one leaving out a parameter it needs. Existing files a reading step names join INPUTS."""
        if s["id"] in MOVE_STEPS:
            chk.add(s["_where"], f'leave out "{s["id"]}": it renames the document\'s file on disk; only OUT is '
                                 "saved, and no other file is changed")
            return
        before = len(chk.items)
        check_steps([s], self.step_commands(), chk, refuse=SAVE_STEPS, refuse_msg=saving,
                    lookup="wordcraft-lite commands WORD", inputs=inputs, refuse_writes=True, base=base)
        if not any(f'leave out "{s["id"]}"' in m for m in chk.items[before:]):
            self.missing(s, s["_where"], chk)
        if s["id"] == MACROS and isinstance(s["params"], dict):
            self.check_macro(s, chk, inputs, base, saving, seen)

    def check_macro(self, s: dict, chk: Problems, inputs: list, base: Path | None, saving: str,
                    seen: frozenset) -> None:
        """tools.macros runs the steps it is given: every step a macro holds is checked as a step line of its
        own (a define, and a run of a macro the app holds that no line above defined), so a macro can't carry
        a save, a rename or an export past the checks."""
        where, p = s["_where"], s["params"]
        defined = self.macros
        # run= and delete= take a name: WordCraft ignores any other value (an object, a list, a number such as
        # run=5) and only lists the macros, so the macro the line means would never run
        bad = [k for k in ("run", "delete") if p.get(k) is not None and not isinstance(p[k], str)]
        for k in bad:
            chk.add(where, f'{MACROS} {k}={json.dumps(p[k], separators=(",", ":"))} takes a macro\'s name as '
                           f'text: write it as {k}=NAME, or {k}="5" in quotes for a name that is a number')
        d = p.get("define")
        if d is not None:
            steps = d.get("steps") if isinstance(d, dict) else None
            if (not isinstance(d, dict) or not isinstance(d.get("name"), str) or not isinstance(steps, list)
                    or not all(isinstance(t, dict) and isinstance(t.get("command"), str)
                               and isinstance(t.get("params", {}), dict) for t in steps)):
                chk.add(where, f'{MACROS} define needs {{"name": NAME, "steps": [{{"command": ID, "params": '
                               "{...}}, ...]} (JSON with no spaces, or the whole step as one {...})")
            else:
                self.check_macro_steps(d["name"], steps, where, chk, inputs, base, saving, seen)
                defined.add(d["name"])
        name = p.get("run")
        if (not isinstance(name, str) or (isinstance(d, dict) and name == d.get("name")) or name in defined
                or name in seen):
            return
        held = self.x(MACROS)
        steps = held.get(name) if isinstance(held, dict) else None
        if not isinstance(steps, list):
            chk.add(where, f'{MACROS} run="{name}": no step line above defines that macro, so its steps can\'t '
                           "be checked; define it first")
            return
        self.check_macro_steps(name, steps, where, chk, inputs, base, saving, seen)

    def check_macro_steps(self, name: str, steps: list, where: str, chk: Problems, inputs: list,
                          base: Path | None, saving: str, seen: frozenset) -> None:
        inner = Problems()
        for t in steps:
            t = t if isinstance(t, dict) else {}
            step = {"_where": "x", "id": str(t.get("command", "")), "params": t.get("params") or {}}
            self.check_step(step, inner, inputs, base, saving, seen | {name})  # seen: a macro running itself
        for m in inner.items:
            chk.add(where, f'in the macro "{name}": {m.partition(": ")[2]}')

    def styles(self) -> list[dict]:
        return self.cached("styles", lambda: self.x("styles.manage"))

    def themes(self) -> list[str]:
        return self.cached("themes", lambda: self.x("design.themes"))

    def fonts(self) -> list[str]:
        return self.cached("fonts", lambda: self.x("font.list", all=True).get("families", []))

    # caret helpers
    def body_end(self) -> dict:
        self.x("caret.set", pos={"story": "body", "path": [0], "off": 0})
        return self.x("caret.docEnd")["anchor"]

    def to_body_start(self) -> None:
        self.x("caret.set", pos={"story": "body", "path": [0], "off": 0})

    def selection(self) -> dict:
        return self.x("document.selection")["anchor"]


# ---------- small parsers ----------

LENGTH = re.compile(r"^(-?\d+(?:\.\d+)?)\s*(in|inch|inches|cm|mm|pt)$")


def length(v, where: str, what: str, chk: Problems, allow_pct=False):
    """3in, 2.5cm, 20mm, 72pt -> points (or ('%', 50) when allowed). Bare numbers need a unit."""
    s = str(v).strip().lower().replace('"', "in")
    if allow_pct and re.fullmatch(r"\d+(\.\d+)?%", s):
        p = float(s[:-1])
        if not 1 <= p <= 100:
            chk.add(where, f"{what} must be 1% to 100%")
            return None
        return ("%", p)
    if s in ("0", "-0"):
        return 0.0
    m = LENGTH.match(s)
    if not m:
        extra = ", 50%" if allow_pct else ""
        chk.add(where, f"{what} needs a unit: e.g. {what}=1in, 2.5cm, 20mm or 72pt{extra} (not {json.dumps(v)})")
        return None
    n, unit = float(m.group(1)), m.group(2)
    return n * {"in": 72, "inch": 72, "inches": 72, "cm": 72 / 2.54, "mm": 72 / 25.4, "pt": 1}[unit]


def color(v, where: str, what: str, chk: Problems):
    s = str(v).strip()
    if s.lower() in COLORS:
        return COLORS[s.lower()]
    if re.fullmatch(r"#?[0-9a-fA-F]{6}", s):
        return s.lstrip("#").upper()
    chk.add(where, f"{what} must look like #C00000 or be one of: {', '.join(COLORS)} (not {json.dumps(v)})"
                   f"{did_you_mean(s, COLORS)}")
    return None


def boolean(v, where: str, what: str, chk: Problems):
    if isinstance(v, bool):
        return v
    if str(v).lower() in ("yes", "on", "1"):
        return True
    if str(v).lower() in ("no", "off", "0"):
        return False
    chk.add(where, f"{what} must be true or false (not {json.dumps(v)})")
    return None


def number(v, where: str, what: str, chk: Problems, low=None, high=None):
    try:
        n = float(str(v).removesuffix("pt"))
    except ValueError:
        chk.add(where, f"{what} must be a number (not {json.dumps(v)})")
        return None
    if (low is not None and n < low) or (high is not None and n > high):
        chk.add(where, f"{what} must be from {fmt(low)} to {fmt(high)} (not {fmt(n)})")
        return None
    return n


def split_line(line: str) -> tuple[str, str, dict]:
    """`word TEXT key=value ...` -> (word, text, settings). A text in "quotes" keeps any = inside it."""
    head, _, rest = line.partition(" ")
    rest = rest.strip()
    if rest.startswith('"') and (end := rest.find('"', 1)) > 0 and (rest[end + 1:end + 2] in ("", " ")):
        text, tail = rest[1:end], rest[end + 1:]
        opts, left = settings(" " + tail)
        return head, (text + " " + left.strip()).strip(), opts
    opts, left = settings(" " + rest)
    return head, left.strip(), opts


INLINE = re.compile(r"(\*\*\*[^*]+?\*\*\*|\*\*[^*]+?\*\*|(?<![\w*])\*[^*\s][^*]*?(?<!\s)\*(?![\w*])"
                    r"|\[[^\]]+\]\([^)\s]+\)|\\n|\\t|\{page\}|\{pages\}|\{date\})")


def inline_pieces(text: str) -> list[tuple[str, str]]:
    """Text with **bold**, *italic*, [link](url), \\n and {page} fields -> [(kind, text)]."""
    out = []
    for part in INLINE.split(text):
        if not part:
            continue
        if part.startswith("***") and part.endswith("***") and len(part) > 6:
            out.append(("bolditalic", part[3:-3]))
        elif part.startswith("**") and part.endswith("**") and len(part) > 4:
            out.append(("bold", part[2:-2]))
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            out.append(("italic", part[1:-1]))
        elif m := re.fullmatch(r"\[([^\]]+)\]\(([^)\s]+)\)", part):
            out.append(("link", m.group(1) + "\0" + m.group(2)))
        elif part == "\\n":
            out.append(("br", ""))
        elif part == "\\t":
            out.append(("tab", ""))
        elif part in ("{page}", "{pages}", "{date}"):
            out.append(("field", part[1:-1]))
        else:
            out.append(("text", part))
    return out


def plain(text: str) -> str:
    return "".join(t.split("\0")[0] if k == "link" else ("\n" if k == "br" else t) for k, t in inline_pieces(text))


# ---------- the plan ----------

class Plan:
    def __init__(self) -> None:
        self.setup: list[dict] = []   # page and style lines: applied first, in order
        self.body: list[dict] = []    # everything else, in order
        self.template: str | None = None
        self.files: list[Path] = []
        self.merge: dict | None = None
        self.uses_screen = False
        self.has_margins = self.has_font = False
        self.fonts: set[str] = set()


def band_text(text: str) -> str:
    """The words every header and footer line of a plan writes. The page set-up (headers and footers too)
    is built before any body line, so replace, fill, delete and merge find them wherever the line sits."""
    out = []
    for _, line in plan_lines(text):
        head, arg, _ = split_line(line)
        if ALIASES.get(head.lower(), head.lower()) in ("header", "footer"):
            out.append(plain(re.sub(r"\{(?:page|pages|date)\}", " ", arg)))
    return "\n".join(out)


def compile_plan(text: str, base: Path, doc: Doc, chk: Problems, editing: bool, inputs=()) -> Plan:
    plan = Plan()
    written = []  # body text written by earlier lines (to check fill/replace in a new document)
    band_words = band_text(text)  # header and footer text: replace, fill and merge reach it too
    table = None
    prev = None
    bands = {}  # header/footer -> (line, word) that fills it
    for where, line in plan_lines(text):
        head, arg, opts = split_line(line)
        word = head.lower()
        word = ALIASES.get(word, word)
        if word == "equation":  # LaTeX is full of =: the whole line is the formula
            arg, opts = line.partition(" ")[2].strip().strip('"'), {}
        if word == "heading":
            lvl = opts.pop("level", 1)
            if not (isinstance(lvl, int) and 1 <= lvl <= 9):
                chk.add(where, f"level must be 1 to 9; usage: {USAGE['heading']}")
                lvl = 1
            word = f"h{lvl}"
        usage = USAGE.get(word, "")
        item = {"_where": where, "word": word, "text": arg, "opts": opts}

        def keys(allowed):
            bad = set(opts) - set(allowed)
            texty = {k for k in bad if k[:1].isupper() or " " in str(opts[k]) or word in ("p", "quote", "title")
                     and not did_you_mean(k, allowed)}
            for k in sorted(texty):
                chk.add(where, f'"{k}={opts[k]}" reads as a setting: if it is part of your text, put the whole text '
                               f'in quotes: {head} "... {k}={opts[k]}"')
            chk.keys({k: opts[k] for k in bad - texty}, allowed, where, usage)

        if word != "row":
            table = None
        if word in PARA_WORDS or word in ("bullet", "number") or word in SCREEN:
            allowed = CHAR_SETTINGS + PARA_SETTINGS + ("style",) if word == "p" else CHAR_SETTINGS + PARA_SETTINGS
            if word in ("bullet", "number"):
                allowed += ("level",) + (("restart", "kind") if word == "number" else ())
            keys(allowed)
            if not arg and word != "p":
                chk.add(where, f"{word} needs its text; usage: {usage}")
            item["fmt"] = char_format(opts, where, chk, doc, plan)
            item["para"] = para_format(opts, where, chk)
            if "style" in opts:
                item["style"] = style_name(str(opts["style"]), where, chk, doc, kinds=("paragraph", "linked"))
            after = opts.get("after")
            if isinstance(after, str) and not re.fullmatch(r"-?\d+(\.\d+)?(pt)?", after):
                if after not in "\n".join(written) + ("\n" + doc.body_text() if editing else ""):
                    chk.add(where, f'after="{after}" is not in the document (wordcraft-lite read IN shows its '
                                   'text)' if editing else f'after="{after}": no line above writes those words '
                                   '(after= puts this line after the paragraph that holds them)')
            if word in ("bullet", "number"):
                lvl = opts.get("level", 1)
                if not (isinstance(lvl, int) and 1 <= lvl <= 9):
                    chk.add(where, "level must be 1 to 9 (1 = top level)")
                    lvl = 1
                item["level"] = lvl
                if word == "number":
                    item["restart"] = boolean(opts.get("restart", False), where, "restart", chk)
                    kind = opts.get("kind", "numbered")
                    kinds = ("numbered", "numberedParen", "upperLetter", "lowerLetter", "lowerRoman")
                    item["kind"] = chk.choice({"kind": kind}, "kind", where, kinds, "numbered")
            if word in SCREEN:
                plan.uses_screen = True
            written.append(plain(arg))
            plan.body.append(item)
        elif word == "row":
            keys(("style", "header"))
            cells = [c.strip() for c in arg.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c) and any(cells):
                continue  # a Markdown |---|---| line
            cells = [plain(c.replace("**", "")) for c in cells]
            if table is None:
                table = {"_where": where, "word": "table", "rows": [], "style": None, "header": True}
                plan.body.append(table)
            elif len(cells) != len(table["rows"][0]):
                chk.add(where, f"this row has {len(cells)} cell(s) but the table's first row has "
                               f"{len(table['rows'][0])}: give every row the same number of | cells (empty: a |  | c)")
            if "style" in opts:
                table["style"] = style_name(str(opts["style"]), where, chk, doc, kinds=("table",))
            if "header" in opts:
                table["header"] = boolean(opts["header"], where, "header", chk)
            table["rows"].append(cells)
            written.extend(cells)
            if len(table["rows"]) > 1000 or len(cells) > 63:
                chk.add(where, "a table holds at most 1000 rows and 63 columns")
            item = table
        elif word == "image":
            keys(("width", "align", "alt"))
            try:
                p = resolve(arg, base, "image")
                if p.suffix.lower() not in PICTURES:
                    chk.add(where, f"WordCraft can't place {p.suffix or 'that'} pictures (no SVG, HEIC or ICO): "
                                   f"convert it to .png or .jpg first; it takes {' '.join(PICTURES)}")
                item["path"] = p
                plan.files.append(p)
            except Failed as e:
                chk.add(where, str(e) if arg else f"which picture? usage: {usage}")
            if "width" in opts:
                item["width"] = length(opts["width"], where, "width", chk, allow_pct=True)
            item["align"] = chk.choice(opts, "align", where, ("left", "center", "right"), "center")
            plan.body.append(item)
        elif word == "caption":
            keys(("where", "label"))
            if not prev or prev["word"] not in ("table", "image"):
                chk.add(where, "caption goes on the line right after an image or the rows of a table")
            else:
                item["of"] = prev
            item["position"] = chk.choice(opts, "where", where, ("above", "below"),
                                          "above" if prev and prev["word"] == "table" else "below")
            plan.body.append(item)
        elif word == "toc":
            keys(("levels", "title"))
            lv = opts.get("levels", 3)
            if not (isinstance(lv, int) and 1 <= lv <= 9):
                chk.add(where, "levels must be 1 to 9")
            plan.body.append(item)
        elif word in ("pagebreak", "line", "tidy"):
            keys(())
            if arg:
                chk.add(where, f'"{word}" takes nothing after it; usage: {usage}')
            plan.body.append(item)
        elif word in ("footnote", "endnote"):
            keys(())
            if not arg:
                chk.add(where, f"{word} needs its text; usage: {usage}")
            if not prev or prev["word"] not in set(PARA_WORDS) | {"bullet", "number"} | set(SCREEN):
                if not editing:
                    chk.add(where, f"{word} attaches to the text line right above it (p, h1, bullet...): put it "
                                   "after one")
            plan.body.append(item)
        elif word == "cover":
            keys(("title", "subtitle", "author"))
            if "title" not in opts:
                chk.add(where, f"cover needs title=; usage: {usage}")
            written.extend(str(v) for v in opts.values())
            plan.body.append(item)
        elif word == "equation":
            keys(())
            if not arg:
                chk.add(where, f"usage: {usage}")
            plan.body.append(item)
        elif word == "signature":
            keys(("name", "title"))
            plan.body.append(item)
        elif word == "date":
            keys(("format",))
            plan.body.append(item)
        elif word == "insert":
            keys(())
            try:
                p = resolve(arg, base, "insert")
                if p.suffix.lower() not in IN_KINDS:
                    chk.add(where, f"WordCraft can't read {p.suffix or 'that'} files; it reads {' '.join(IN_KINDS)}")
                item["path"] = p
                plan.files.append(p)
                if p.suffix.lower() in (".md", ".txt", ".markdown"):
                    written.append(p.read_text(errors="replace"))
            except Failed as e:
                chk.add(where, str(e) if arg else f"which file? usage: {usage}")
            plan.body.append(item)
        elif word == "template":
            keys(())
            if editing:
                chk.add(where, "template is for make; edit already starts from IN")
            elif arg.lower() not in TEMPLATES:
                chk.add(where, f'no template "{arg}": use one of {", ".join(TEMPLATES)}{did_you_mean(arg, TEMPLATES)} '
                               "(for your own .docx/.dotx, use: wordcraft-lite edit TEMPLATE OUT PLAN)")
            else:
                plan.template = arg.lower()
                written.append(TEMPLATE_TEXT.get(plan.template, ""))
        elif word in SETUP:
            setup_line(item, word, arg, opts, where, chk, doc, plan, keys)
        elif word in ("replace", "delete", "fill", "format", "comment"):
            edit_line(item, word, arg, opts, where, chk, doc, plan, keys, written, editing, band_words)
            if word == "replace" and item.get("with") is not None:
                written.append(item["with"])
            plan.body.append(item)
        elif word == "merge":
            keys(())
            try:
                p = resolve(arg, base, "merge")
                fields = merge_fields(p)
                item.update(path=p, fields=fields)
                plan.files.append(p)
                if plan.merge:
                    chk.add(where, "only one merge line per plan")
                plan.merge = item
            except Failed as e:
                chk.add(where, str(e) if arg else f"which data file? usage: {usage}")
        elif word == "track":
            keys(())
            if arg.lower() not in ("on", "off"):
                chk.add(where, f"usage: {usage}")
            item["value"] = arg.lower() == "on"
            plan.body.append(item)
        elif word == "author":
            keys(())
            if not arg:
                chk.add(where, f"usage: {usage}")
            plan.body.append(item)
        elif word in ("accept", "reject"):
            keys(())
            if arg.lower() not in ("all", ""):
                chk.add(where, f"usage: {usage}")
            plan.body.append(item)
        elif word in ("step", "steps"):
            s = parse_step(where, line.partition(" ")[2], chk)
            if s:
                ins = [*inputs, *plan.files]
                doc.check_step(s, chk, ins, base,
                               "OUT's ending decides how the document is saved; the tool opens and saves")
                plan.files.extend(f for f in ins[len(inputs):] if f not in plan.files)  # files it reads
                item.update(id=s["id"], params=s["params"])
                plan.body.append(item)
        elif word in HINTS:
            chk.add(where, f'"{head}" is not a plan word: {HINTS[word]}')
        else:
            words = sorted(set(USAGE) - {f"h{n}" for n in range(2, 10)})
            close = difflib.get_close_matches(word, words + list(ALIASES), n=1, cutoff=0.75)
            close = [ALIASES.get(c, c) for c in close]  # suggest the word SKILL.md uses, not its alias
            if close:
                chk.add(where, f'"{head}" is not a plan word; did you mean "{close[0]}"? (usage: '
                               f'{USAGE.get(ALIASES.get(close[0], close[0]), close[0])})')
            else:
                chk.add(where, f'"{head}" is not a plan word: start every text line with a word, e.g. '
                               f'p {line[:40]}  (words: title, h1-h9, p, bullet, number, quote, row, image ...; '
                               "all of them: references/plan.md)")
        prev = item if item.get("word") not in SETUP else prev
        if word in ("header", "footer") or (word == "pagenumbers" and item.get("where")):
            place = word if word != "pagenumbers" else ("header" if item["where"] == "top" else "footer")
            if place in bands:
                other = bands[place]
                chk.add(where, f"{other[1]} (line {other[0]}) already fills the {place}; the later line would replace "
                               f"it: use one {place} line with {{page}} in its text, e.g. "
                               f"{place} Acme Ltd · Page {{page}} of {{pages}} align=right")
            bands[place] = (where.replace("line ", ""), word)
    if plan.merge and plan.merge.get("fields") and not editing:
        where, fields = plan.merge["_where"], plan.merge["fields"]
        holes = set(re.findall(r"\{\{([^{}]+)\}\}", "\n".join(written) + "\n" + band_words))
        for h in sorted(holes - set(fields)):
            chk.add(where, f'{{{{{h}}}}} is in the text but {plan.merge["path"].name} has no column "{h}"'
                           f"{did_you_mean(h, fields)} (its columns: {', '.join(fields)})")
        if not holes:
            chk.add(where, "merge fills {{column}} placeholders, but no line writes one "
                           f"(columns: {', '.join(fields)}); e.g. p Dear {{{{{fields[0]}}}}},")
    return plan


def char_format(opts: dict, where: str, chk: Problems, doc: Doc, plan: Plan) -> dict:
    f = {}
    if "size" in opts:
        f["size"] = number(opts["size"], where, "size", chk, 1, 1638)
    if "font" in opts:
        f["font"] = str(opts["font"])
        plan.fonts.add(f["font"])
    if "color" in opts:
        f["color"] = color(opts["color"], where, "color", chk)
    for k in ("bold", "italic", "underline", "caps"):
        if k in opts:
            f[k] = boolean(opts[k], where, k, chk)
    if "highlight" in opts:
        f["highlight"] = chk.choice(opts, "highlight", where, HIGHLIGHTS)
    return {k: v for k, v in f.items() if v is not None}


def para_format(opts: dict, where: str, chk: Problems) -> dict:
    p = {}
    if "align" in opts:
        p["align"] = chk.choice(opts, "align", where, ALIGNS)
    if "tab" in opts:
        p["tab"] = chk.choice(opts, "tab", where, ("right", "dots", "center"))
    for k, key in (("space-before", "spaceBefore"), ("space-after", "spaceAfter"), ("before", "spaceBefore"),
                   ("after", "spaceAfter")):
        if k in opts:
            if isinstance(opts[k], str) and not re.fullmatch(r"-?\d+(\.\d+)?(pt)?", opts[k]):
                if k == "after":
                    continue  # after=WORDS places the paragraph (handled by the builder)
                chk.add(where, f"{k} is space in points, e.g. {k}=12")
                continue
            p[key] = number(opts[k], where, k, chk, 0, 1584)
    for k, key in (("indent", "left"), ("first-line", "firstLine")):
        if k in opts and (v := length(opts[k], where, k, chk)) is not None:
            p[key] = v
    return {k: v for k, v in p.items() if v is not None}


def style_name(name: str, where: str, chk: Problems, doc: Doc, kinds=("paragraph", "linked")) -> str | None:
    styles = [s for s in doc.styles() if s["type"] in kinds]
    for s in styles:
        if name.lower() in (s["name"].lower(), s["id"].lower(),
                            s["name"].lower().replace(" – ", " ").replace("–", "-")):
            return s["name"]
    loose = name.lower().replace("-", " ").replace("  ", " ")
    for s in styles:
        if loose == s["name"].lower().replace(" – ", " ").replace("–", " "):
            return s["name"]
    what = "table style" if kinds == ("table",) else "style"
    chk.add(where, f'no {what} "{name}"{did_you_mean(name, [s["name"] for s in styles])}; '
                   "list them: wordcraft-lite styles")
    return None


def setup_line(item, word, arg, opts, where, chk, doc, plan, keys) -> None:
    usage = USAGE.get(word, "")
    if word == "orientation":
        word = arg.lower()
        item["word"] = word
        arg = ""
    if word == "paper":
        keys(())
        if arg.lower() in PAPERS:
            item["name"] = PAPERS[arg.lower()]
        elif m := re.fullmatch(r"(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)\s*(in|cm|mm)", arg.lower()):
            w = length(m.group(1) + m.group(3), where, "width", chk)
            h = length(m.group(2) + m.group(3), where, "height", chk)
            if w and h and not (7.2 <= w <= 1584 and 7.2 <= h <= 1584):
                chk.add(where, "each side of the paper must be 0.1in to 22in")
            item["size"] = (w, h)
        else:
            chk.add(where, f'paper "{arg}"? usage: {usage}{did_you_mean(arg, PAPERS.values())}')
    elif word in ("landscape", "portrait"):
        keys(())
    elif word == "margins":
        keys(("top", "bottom", "left", "right"))
        plan.has_margins = True
        if arg.lower() in MARGIN_PRESETS:
            item["preset"] = arg.lower()
        elif arg:
            v = length(arg, where, "margins", chk)
            item["all"] = v
            if v is not None and not 0 <= v <= 300:
                chk.add(where, "margins must be 0 to about 4in")
        elif not opts:
            chk.add(where, f"usage: {usage}")
        for k in ("top", "bottom", "left", "right"):
            if k in opts:
                item[k] = length(opts[k], where, k, chk)
    elif word == "columns":
        keys(("gap", "line"))
        item["count"] = number(arg or "x", where, "columns", chk, 1, 12)
        if "gap" in opts:
            item["gap"] = length(opts["gap"], where, "gap", chk)
        if "line" in opts:
            item["line"] = boolean(opts["line"], where, "line", chk)
    elif word in ("header", "footer"):
        keys(("align",))
        item["align"] = chk.choice(opts, "align", where, ("left", "center", "right"))
        if not arg:
            chk.add(where, f"{word} needs its text; usage: {usage}")
    elif word == "pagenumbers":
        keys(("where", "align", "total"))
        item["where"] = chk.choice(opts, "where", where, ("bottom", "top"), "bottom")
        item["align"] = chk.choice(opts, "align", where, ("left", "center", "right"), "center")
        item["total"] = boolean(opts.get("total", False), where, "total", chk)
        if arg:
            chk.add(where, f"pagenumbers takes settings only; usage: {usage} (for words around the number: "
                           "footer Page {page} of {pages})")
    elif word == "font":
        keys(("size", "headings"))
        plan.has_font = True
        if not arg:
            chk.add(where, f"which font? usage: {usage}")
        item["font"] = arg
        plan.fonts.add(arg)
        if "size" in opts:
            item["size"] = number(opts["size"], where, "size", chk, 4, 72)
        if "headings" in opts:
            item["headings"] = str(opts["headings"])
            plan.fonts.add(item["headings"])
    elif word == "spacing":
        keys(())
        names = {"single": 1.0, "double": 2.0}
        item["value"] = names.get(arg.lower()) or number(arg or "x", where, "spacing", chk, 0.5, 5)
    elif word == "style":
        allowed = ("font", "size", "color", "bold", "italic", "underline", "caps", "align", "space-before",
                   "space-after", "before", "after",
                   "spacing", "indent", "first-line")
        keys(allowed)
        item["style"] = style_name(arg, where, chk, doc, kinds=("paragraph", "linked", "character")) if arg else None
        if not arg:
            chk.add(where, f"which style? usage: {usage}")
        f = char_format(opts, where, chk, doc, plan)
        p = para_format(opts, where, chk)
        if "after" in opts and "spaceAfter" not in p:
            chk.add(where, "space-after is the space below in points, e.g. space-after=6")
        if "spacing" in opts and (v := number(opts["spacing"], where, "spacing", chk, 0.5, 5)):
            p["lineSpacing"] = {"rule": "multiple", "value": v}
        if "indent" in opts and (v := length(opts["indent"], where, "indent", chk)) is not None:
            p["indentLeft"] = v
        if "first-line" in opts and (v := length(opts["first-line"], where, "first-line", chk)) is not None:
            p["indentFirst"] = v
        if not f and not p and arg:
            chk.add(where, f"say what to change; usage: {usage}")
        item["chr"], item["para"] = f, p
    elif word == "theme":
        keys(())
        names = doc.themes()
        match = next((t for t in names if t.lower() == arg.lower()), None)
        if not match:
            chk.add(where, f'no theme "{arg}"{did_you_mean(arg, names)}; themes: {", ".join(names)}')
        item["name"] = match
    elif word == "styleset":
        keys(())
        if arg.lower() not in STYLESETS:
            chk.add(where, f'no style set "{arg}"{did_you_mean(arg, STYLESETS)}; usage: {usage}')
    elif word == "watermark":
        keys(("color",))
        if not arg:
            chk.add(where, f"usage: {usage}")
        if "color" in opts:
            item["color"] = color(opts["color"], where, "color", chk)
    elif word == "properties":
        keys(("title", "author", "subject", "keywords", "comments", "category"))
        if not opts:
            chk.add(where, f"usage: {usage}")
    elif word == "template":
        return
    else:
        chk.add(where, f"usage: {usage}")
    plan.setup.append(item)


def edit_line(item, word, arg, opts, where, chk, doc, plan, keys, written, editing, bands="") -> None:
    usage = USAGE[word]
    targets = []
    if word == "replace":
        keys(("with", "case", "whole"))
        if "with" not in opts:
            chk.add(where, f"replace needs with=NEW; usage: {usage}")
        if not arg:
            chk.add(where, f"what to replace? usage: {usage}")
        item["with"] = None if "with" not in opts else str(opts["with"])
        item["case"] = boolean(opts.get("case", False), where, "case", chk)
        item["whole"] = boolean(opts.get("whole", False), where, "whole", chk)
        targets = [arg]
    elif word == "delete":
        keys(("paragraph",))
        item["paragraph"] = boolean(opts.get("paragraph", False), where, "paragraph", chk)
        if not arg:
            chk.add(where, f"usage: {usage}")
        targets = [arg]
    elif word == "fill":
        if arg or not opts:
            chk.add(where, f'"{arg}" is not KEY=VALUE; usage: {usage}' if arg else f"usage: {usage}")
        item["pairs"] = {k: str(v) for k, v in opts.items()}
        targets = [f"{{{{{k}}}}}" for k in opts]
    elif word == "format":
        keys(("bold", "italic", "underline", "color", "highlight", "size", "font", "caps", "all"))
        item["fmt"] = char_format(opts, where, chk, doc, plan)
        item["all"] = boolean(opts.get("all", False), where, "all", chk)
        if not item["fmt"]:
            chk.add(where, f"say how to format it; usage: {usage}")
        if not arg:
            chk.add(where, f"which words? usage: {usage}")
        targets = [arg]
    elif word == "comment":
        keys(("on",))
        if "on" not in opts:
            chk.add(where, f"comment needs on=WORDS (the words it is about); usage: {usage}")
        if not arg:
            chk.add(where, f"comment needs its text; usage: {usage}")
        item["on"] = str(opts.get("on", ""))
        targets = [item["on"]]
    # replace, fill and delete reach headers and footers; format, comment and delete paragraph=true the body
    reach = bands if word in ("replace", "fill") or (word == "delete" and not item.get("paragraph")) else ""
    if not editing:  # a new document: the words must come from a line above (or a header or footer line)
        body = "\n".join(written) + "\n" + reach
        gone = [t for t in targets if t and t not in body]
        if gone:
            chk.add(where, f'{", ".join(json.dumps(t, ensure_ascii=False) for t in gone)} not in any line above: '
                           f"{word} works on what is already written, so put it after those lines (to change an "
                           "existing file: wordcraft-lite edit IN OUT PLAN, or check PLAN IN)")
    else:  # editing: the words must be in IN (or written by a line above)
        body = doc.all_text() + "\n" + "\n".join(written) + "\n" + reach
        gone = sorted(t for t in targets if t and t not in body)
        if gone:
            left = sorted(set(re.findall(r"\{\{[^{}]+\}\}", body)))
            hint = (f" (its placeholders: {' '.join(left)})" if word == "fill" and left else
                    " (wordcraft-lite read IN shows its text)")
            chk.add(where, f'{", ".join(json.dumps(t, ensure_ascii=False) for t in gone)} not in the document'
                           f"{hint}")
    if word == "fill":
        written.extend(item["pairs"].values())


def merge_fields(p: Path) -> list[str]:
    if p.suffix.lower() in (".csv", ".tsv", ".txt"):
        try:
            with open(p, newline="", encoding="utf-8-sig") as f:
                rows = list(csv.reader(f, delimiter="\t" if p.suffix.lower() == ".tsv" else ","))
        except (OSError, UnicodeDecodeError) as e:
            raise Failed(f"can't read {p.name}: {e}")
        rows = [r for r in rows if any(c.strip() for c in r)]
        if len(rows) < 2:
            raise Failed(f"{p.name} needs a first row of column names and at least one row of data")
        return [c.strip() for c in rows[0]]
    if p.suffix.lower() in (".xlsx", ".xlsm", ".xls", ".ods"):
        return []  # WordCraft reads workbooks itself; their columns are checked when the merge runs
    raise Failed(f"merge reads .csv .tsv .txt .xlsx .xls .ods, not {p.suffix}")


TEMPLATE_TEXT = {
    "letter": "Your Name 123 Your Street · City, ST 00000 · you@example.com Recipient Name Title, Company Street Address "
              "Dear Recipient, Start with a sentence that says why you are writing. Thank you for your time. Sincerely,",
    "resume": "Alex Rivera Illustrator · alex@example.com · portfolio.example.com Experience Lead Illustrator, Harbor "
              "Books 2021 – present Freelance Illustrator 2016 – 2021 Education BFA Illustration, Coastal College of "
              "Art 2016 Skills Ink, gouache, digital painting, book layout, lettering",
    "report": "Report Title Subtitle or date Summary Summarise the findings in two or three sentences. Background "
              "Describe the context and the question the report answers. Findings First finding Explain the "
              "evidence. Recommendations List what should happen next.",
}


# ---------- building the document ----------

class Builder:
    def __init__(self, doc: Doc, plan: Plan) -> None:
        self.doc, self.plan = doc, plan
        self.last_end = None      # caret at the end of the last text line written
        self.last_block = None    # ("table", index) / ("image", pos)
        self.list_kind = None     # the list the last line belonged to
        self.made_styles: set[str] = set()
        self.notes: list[str] = []

    def run(self, item: dict, fn) -> None:
        try:
            fn(item)
        except Failed as e:
            print(f"FAILED at {item['_where']}: {e}")
            print("nothing was saved; fix that line and run again.")
            sys.exit(1)

    def build(self) -> None:
        d = self.doc
        d.x("tools.autocorrect", enabled=False)  # typed text stays exactly as written
        if self.plan.uses_screen:
            self.screenplay_page()
        for item in self.plan.setup:
            self.run(item, self.setup)
        for item in self.plan.body:
            self.run(item, self.block)
        if self.plan.merge:
            self.run(self.plan.merge, self.merge_fields)
        d.x("references.updateFields", all=True)
        d.x("references.updateToc")

    # -- page and styles --
    def screenplay_page(self) -> None:
        d = self.doc
        if not self.plan.has_margins:
            d.x("layout.margins", top=72, bottom=72, left=108, right=72)
        if not self.plan.has_font:
            d.x("styles.modify", style="Normal", chr={"font": "Courier New", "size": 12},
                para={"spaceAfter": 0, "spaceBefore": 0, "lineSpacing": {"rule": "multiple", "value": 1.0}})
        # styles.create applies the new style to the caret's paragraph, so make them all before any text
        for w in SCREEN:
            if any(it["word"] == w for it in self.plan.body):
                self.ensure_style(w)
        d.x("para.style", style="Normal")

    def setup(self, it: dict) -> None:
        d, w = self.doc, it["word"]
        if w == "paper":
            if "name" in it:
                d.x("layout.size", name=it["name"])
            else:
                d.x("layout.size", width=it["size"][0], height=it["size"][1])
        elif w in ("landscape", "portrait"):
            d.x("layout.orientation", value=w)
        elif w == "margins":
            p = {}
            if "preset" in it:
                p["preset"] = it["preset"]
            if it.get("all") is not None:
                p.update(top=it["all"], bottom=it["all"], left=it["all"], right=it["all"])
            p.update({k: it[k] for k in ("top", "bottom", "left", "right") if it.get(k) is not None})
            d.x("layout.margins", **p)
        elif w == "columns":
            p = {"count": int(it["count"]), "apply": "document"}
            if it.get("gap") is not None:
                p["space"] = it["gap"]
            if it.get("line") is not None:
                p["separator"] = it["line"]
            d.x("layout.columns", **p)
        elif w in ("header", "footer"):
            story = d.x(f"insert.{w}", text="")["story"]
            d.x("caret.set", pos={"story": {"part": story}, "path": [0], "off": 0})
            self.write(it["text"])
            if it.get("align"):
                d.x("para.align", value=it["align"])
            d.body_end()
        elif w == "pagenumbers":
            p = {"position": it["where"], "align": it["align"]}
            if it.get("total"):
                p["format"] = "x of y"
            d.x("insert.pageNumber", **p)
            d.body_end()
        elif w == "font":
            chr_ = {"font": it["font"]}
            if it.get("size"):
                chr_["size"] = it["size"]
            d.x("design.themeFonts", heading=it.get("headings") or it["font"], body=it["font"])
            d.x("styles.modify", style="Normal", chr=chr_)
            if it.get("headings"):
                for s in ["Title", "Subtitle"] + [f"Heading {n}" for n in range(1, 10)]:
                    d.x("styles.modify", style=s, chr={"font": it["headings"]})
        elif w == "spacing":
            d.x("styles.modify", style="Normal", para={"lineSpacing": {"rule": "multiple", "value": it["value"]}})
        elif w == "style":
            p = {"style": it["style"]}
            if it["chr"]:
                p["chr"] = it["chr"]
            if it["para"]:
                p["para"] = it["para"]
            d.x("styles.modify", **p)
        elif w == "theme":
            d.x("design.theme", name=it["name"])
        elif w == "styleset":
            d.x("design.styleSet", name=it["text"].lower())
        elif w == "watermark":
            p = {"text": it["text"], "diagonal": True}
            if it.get("color"):
                p["color"] = it["color"]
            d.x("design.watermark", **p)
        elif w == "properties":
            d.x("file.properties", **{k: str(v) for k, v in it["opts"].items()})

    # -- text --
    def write(self, text: str) -> None:
        d = self.doc
        for kind, t in inline_pieces(text):
            if kind == "text":
                d.x("text.insert", text=t, raw=True)
            elif kind in ("bold", "italic", "bolditalic"):
                on = {"bold": ("bold",), "italic": ("italic",), "bolditalic": ("bold", "italic")}[kind]
                for k in on:
                    d.x(f"format.{k}", value=True)
                d.x("text.insert", text=t, raw=True)
                for k in on:
                    d.x(f"format.{k}", value=False)
            elif kind == "link":
                label, url = t.split("\0")
                d.x("insert.link", url=url, text=label)
            elif kind == "br":
                d.x("text.lineBreak")
            elif kind == "tab":
                d.x("text.insertTab")
            elif kind == "field":
                instr = {"page": "PAGE", "pages": "NUMPAGES", "date": 'DATE \\@ "MMMM d, yyyy"'}[t]
                d.x("insert.field", instr=instr)

    def fresh(self, style: str | None, after: str | None = None, keep_list=False) -> None:
        """Put the caret in a new, clean paragraph of STYLE: at the end, or after the paragraph holding AFTER."""
        d = self.doc
        if after:
            d.to_body_start()
            try:
                d.x("select.text", text=after)
            except Failed:
                raise Failed(f'"{after}" is not in the document (wordcraft-lite read FILE shows its text)')
            sel = d.x("select.paragraph")
            a, f = sel["anchor"], sel["focus"]
            d.x("caret.set", pos=f)
            if f["path"] != a["path"]:
                d.x("caret.left")
            d.x("text.newParagraph")
        else:
            end = d.body_end()
            if end["off"] > 0:
                d.x("text.newParagraph")
        if keep_list:  # the next item of a list: keep its numbering, drop the item above's own settings
            d.x("para.reset")
            return
        # a non-list style drops a list the paragraph inherited (para.numbering off would leave a "no list"
        # mark that also cancels the style's own indents); para.reset clears direct alignment and spacing
        d.x("para.style", style="Normal")
        d.x("para.reset")
        if style is None:  # an inserted file keeps its first paragraph's style only on an unstyled paragraph
            d.x("format.clear")
            return
        if style != "Normal":
            d.x("para.style", style=style)
        d.x("format.resetChar")

    def apply_char(self, f: dict) -> None:
        d = self.doc
        for k in ("bold", "italic", "underline"):
            if k in f:
                d.x(f"format.{k}", value=f[k])
        if "caps" in f and f["caps"]:
            d.x("format.allCaps")
        if "size" in f:
            d.x("format.size", size=f["size"])
        if "font" in f:
            d.x("format.font", name=f["font"])
        if "color" in f:
            d.x("format.color", color=f["color"])
        if "highlight" in f:
            d.x("format.highlight", color=f["highlight"])

    def paragraph(self, it: dict, style: str, keep_list=False) -> None:
        d = self.doc
        after = it["opts"].get("after")
        after = after if isinstance(after, str) and not re.fullmatch(r"-?\d+(\.\d+)?(pt)?", after) else None
        self.fresh(it.get("style") or style, after, keep_list)
        if keep_list and it.get("level"):
            cur = d.x("document.paragraph", path=d.selection()["path"][:1]).get("paragraph", {})
            if ((cur.get("props") or {}).get("numbering") or {}).get("level", 0) != it["level"] - 1:
                d.x("para.listLevel", level=it["level"] - 1)
        self.apply_para(it)
        self.write(it["text"])
        if it.get("fmt"):
            d.x("select.paragraph")
            self.apply_char(it["fmt"])
            d.x("select.collapse", end=True)
        self.last_end = d.selection()

    def apply_para(self, it: dict) -> None:
        """The line's own paragraph settings (align, indents, tab, spacing) on the caret's paragraph."""
        d = self.doc
        if not it.get("para"):
            return
        p = dict(it["para"])
        if "align" in p:
            d.x("para.align", value=p.pop("align"))
        ind = {k: p.pop(k) for k in ("left", "right", "firstLine") if k in p}
        if ind:
            d.x("para.indents", **ind)
        if p.get("tab"):
            w = self.text_width()
            kind = p.pop("tab")
            stop = {"pos": w / 2, "align": "center"} if kind == "center" else {"pos": w, "align": "right"}
            if kind == "dots":
                stop["leader"] = "dot"
            d.x("para.tabs", set=[stop])
        p.pop("tab", None)
        if p:
            d.x("para.spacing", **{"before" if k == "spaceBefore" else "after": v for k, v in p.items()})

    def ensure_style(self, word: str) -> str:
        name, chr_, para = SCREEN[word]
        if name not in self.made_styles:
            d = self.doc
            if name not in [s["name"] for s in d.x("styles.manage")]:
                d.x("styles.create", name=name, basedOn="Normal", fromSelection=False)
            d.x("styles.modify", style=name, chr={"font": "Courier New", "size": 12, **chr_},
                para={"spaceAfter": 0, "spaceBefore": 0, "indentLeft": 0, "indentRight": 0,
                      "lineSpacing": {"rule": "multiple", "value": 1.0}, **para})
            self.made_styles.add(name)
        return name

    def block(self, it: dict) -> None:
        d, w = self.doc, it["word"]
        if w not in ("bullet", "number"):
            if w not in ("footnote", "endnote", "comment", "format", "replace", "fill", "delete", "track",
                         "author", "caption"):
                self.list_kind = None
        if w in PARA_WORDS:
            self.paragraph(it, PARA_WORDS[w])
        elif w in SCREEN:
            name = self.ensure_style(w)
            if w == "paren" and not it["text"].startswith("("):
                it["text"] = f"({it['text']})"
            if "indentRight" in SCREEN[w][2]:  # a style can't hold a right indent here; set it on the paragraph
                it["para"] = {**it.get("para", {}), "right": SCREEN[w][2]["indentRight"]}
            self.paragraph(it, name)
        elif w in ("bullet", "number"):
            kind = (w, it.get("kind"))
            cont = self.list_kind == kind and not it.get("restart") and not it["opts"].get("after")
            self.paragraph(it, "List Paragraph", keep_list=cont) if cont else self._new_list(it, w)
            self.list_kind = kind
        elif w == "table":
            self.fresh("Normal")
            p = {"values": it["rows"], "header": bool(it["header"])}
            if it.get("style"):
                p["style"] = it["style"]
            r = d.x("insert.spreadsheet", **p)
            self.last_block = ("table", r["anchor"]["path"][0])
        elif w == "image":
            self.fresh("Normal")
            d.x("para.align", value=it["align"])
            p = {"path": str(it["path"])}
            if it.get("width"):
                p["width"] = self.text_width() * it["width"][1] / 100 if isinstance(it["width"], tuple) else it["width"]
            if it["opts"].get("alt"):
                p["alt"] = str(it["opts"]["alt"])
            r = d.x("insert.picture", **p)
            self.notes.append(f"{it['path'].name} placed {fmt(r['width'])}x{fmt(r['height'])} pt")
            self.last_block = ("image", None)
        elif w == "caption":
            p = {"text": it["text"], "position": it["position"]}
            if it["opts"].get("label"):
                p["label"] = str(it["opts"]["label"])
            elif it["of"]["word"] == "table":
                p["label"] = "Table"
            else:
                p["label"] = "Figure"
            if self.last_block and self.last_block[0] == "table":
                d.x("caret.set", pos={"story": "body", "path": [self.last_block[1], 0, 0, 0], "off": 0})
            else:
                end = d.body_end()
                if p["position"] == "above":
                    d.x("caret.set", pos={"story": "body", "path": end["path"], "off": 0})
            d.x("references.caption", **p)
            d.body_end()
        elif w == "toc":
            self.fresh("Normal")
            d.x("references.toc", levels=it["opts"].get("levels", 3), title=str(it["opts"].get("title", "Contents")))
        elif w == "pagebreak":
            d.body_end()
            d.x("insert.pageBreak")
        elif w == "line":
            self.fresh("Normal")
            d.x("insert.horizontalLine")
        elif w in ("footnote", "endnote"):
            if self.last_end:
                d.x("caret.set", pos=self.last_end)
            else:
                d.body_end()
            d.x(f"references.{w}", text=it["text"])
            d.body_end()
        elif w == "cover":
            before = d.inspect().get("pages", 1)
            d.x("insert.coverPage", **{k: str(v) for k, v in it["opts"].items()})
            # WordCraft's cover is laid out for A4: on shorter paper (Letter) its last lines spill onto a second
            # page. Take spacer lines out from under the subtitle until it fits on one page again.
            for _ in range(20):
                info = d.inspect()
                if info.get("pages", 1) <= before + 1:
                    break
                blocks = info.get("blocks", [])
                top = next((k for k, b in enumerate(blocks) if b.get("style") in ("Subtitle", "Title")
                            and b.get("text")), None)
                gap = next((k for k in range((top or 0) + 1, len(blocks) - 1)
                            if not blocks[k].get("text") and not blocks[k + 1].get("text")), None)
                if top is None or gap is None:
                    break
                d.x("caret.set", pos={"story": "body", "path": [gap], "off": 0})
                d.x("text.delete")
            d.body_end()
        elif w == "equation":
            self.fresh("Normal")
            d.x("insert.equation", latex=it["text"], display=True, edit=False)
        elif w == "signature":
            self.fresh("Normal")
            d.x("insert.signatureLine", **{"signer" if k == "name" else k: str(v) for k, v in it["opts"].items()})
        elif w == "date":
            self.fresh("Normal")
            d.x("insert.dateTime", format=str(it["opts"].get("format", "MMMM d, yyyy")), update=False)
        elif w == "insert":
            self.fresh(None)
            d.x("insert.textFromFile", path=str(it["path"]))
        elif w == "tidy":
            for c in ("para.removeExtraSpaces", "para.trimLeadingSpaces", "para.removeBlank"):
                d.x(c, scope="all")
        elif w == "replace":
            n = self.replace_everywhere(it["text"], it["with"], it.get("case"), it.get("whole"))
            if not n:
                raise Failed(f'"{it["text"]}" is not in the document, so nothing was replaced '
                             "(wordcraft-lite read FILE shows its text; case=true matches capitals exactly)")
            self.notes.append(f"replaced {n} x \"{it['text']}\"")
        elif w == "delete":
            if it.get("paragraph"):
                d.to_body_start()
                try:
                    d.x("select.text", text=it["text"])
                except Failed:
                    raise Failed(f'"{it["text"]}" is not in the document')
                d.x("select.paragraph")
                d.x("text.delete")
                d.body_end()
            elif not self.replace_everywhere(it["text"], "", False, False):
                raise Failed(f'"{it["text"]}" is not in the document, so nothing was deleted')
        elif w == "fill":
            gone = [f"{{{{{k}}}}}" for k, v in it["pairs"].items()
                    if not self.replace_everywhere(f"{{{{{k}}}}}", v, True, False)]
            if gone:
                raise Failed(f"{' '.join(gone)} not in the document (fill replaces {{{{KEY}}}} placeholders; "
                             "wordcraft-lite read FILE lists the ones left)")
        elif w == "format":
            n = 0
            while True:
                d.to_body_start()
                try:
                    d.x("select.text", text=it["text"], occurrence=n + 1)
                except Failed:
                    break
                self.apply_char(it["fmt"])
                n += 1
                if not it.get("all"):
                    break
            if not n:
                raise Failed(f'"{it["text"]}" is not in the document')
            d.body_end()
        elif w == "comment":
            d.to_body_start()
            try:
                d.x("select.text", text=it["on"])
            except Failed:
                raise Failed(f'"{it["on"]}" is not in the document (on= must be words that are in it)')
            d.x("review.newComment", text=it["text"])
            d.body_end()
        elif w == "track":
            d.x("review.trackChanges", value=it["value"])
        elif w == "author":
            d.x("file.setAuthor", name=it["text"])
        elif w in ("accept", "reject"):
            d.x(f"review.{w}All")
        elif w == "step":
            d.x(it["id"], **it["params"]) if isinstance(it["params"], dict) else d.x(it["id"])

    def _new_list(self, it: dict, w: str) -> None:
        d = self.doc
        self.fresh("Normal", it["opts"].get("after") if isinstance(it["opts"].get("after"), str) else None)
        if w == "bullet":
            d.x("para.bullets")
        else:
            d.x("para.numbering", kind=it.get("kind") or "numbered")
            if it.get("restart"):
                d.x("para.restartNumbering")
        if it["level"] > 1:
            d.x("para.listLevel", level=it["level"] - 1)
        self.apply_para(it)  # every setting on the first item too, as on the items after it
        self.write(it["text"])
        if it.get("fmt"):
            d.x("select.paragraph")
            self.apply_char(it["fmt"])
            d.x("select.collapse", end=True)
        self.last_end = d.selection()

    def text_width(self) -> float:
        s = self.doc.inspect()["sections"][-1]["props"]
        w = s["pageH"] if s.get("landscape") and s["pageH"] > s["pageW"] else s["pageW"]
        return w - s["marginLeft"] - s["marginRight"]

    def replace_everywhere(self, old: str, new: str, case, whole) -> int:
        d = self.doc
        p = {"text": old, "with": new, "special": False}
        if case:
            p["matchCase"] = True
        if whole:
            p["wholeWord"] = True
        d.to_body_start()
        n = d.x("edit.replaceAll", **p).get("replaced", 0)
        for part in d.inspect().get("parts", []):
            if part.get("kind") in ("header", "footer", "footnote", "endnote") and old in part.get("text", ""):
                d.x("caret.set", pos={"story": {"part": part["id"]}, "path": [0], "off": 0})
                n += d.x("edit.replaceAll", **p).get("replaced", 0)
        d.body_end()
        return n

    def stories(self) -> list[tuple[dict, str]]:
        """(caret position at its start, text) for the body and every header and footer."""
        d = self.doc
        text = d.mcp.tool_json("get_text", {})
        out = [({"story": "body", "path": [0], "off": 0}, text.get("text", "") if isinstance(text, dict) else str(text))]
        for part in d.inspect().get("parts", []):
            if part.get("kind") in ("header", "footer"):
                out.append(({"story": {"part": part["id"]}, "path": [0], "off": 0}, part.get("text", "")))
        return out

    def merge_fields(self, it: dict) -> None:
        d = self.doc
        d.x("mailings.start", kind="letters")
        r = d.x("mailings.recipients", path=str(it["path"]))
        if r.get("chooseSheet"):
            raise Failed(f"{it['path'].name} has several sheets ({', '.join(map(str, r.get('sheets', [])))}): "
                         "save the one you want as .csv and merge that")
        fields = r.get("fields", [])
        stories = self.stories()
        holes = sorted(set(re.findall(r"\{\{([^{}]+)\}\}", "\n".join(t for _, t in stories))))
        missing = [h for h in holes if h not in fields]
        if missing:
            raise Failed(f"{', '.join('{{' + h + '}}' for h in missing)} not in {it['path'].name}'s columns "
                         f"({', '.join(fields)})")
        if not holes:
            raise Failed("the document has no {{column}} placeholders for merge to fill "
                         f"(columns: {', '.join(fields)})")
        for pos, text in stories:
            for h in holes:
                for _ in range(text.count(f"{{{{{h}}}}}")):
                    d.x("caret.set", pos=pos)
                    d.x("select.text", text=f"{{{{{h}}}}}")
                    d.x("mailings.insertField", field=h)
        it["records"] = r.get("records", 0)
        d.body_end()


# ---------- saving ----------

def save(doc: Doc, dst: Path, merge: dict | None = None, page: int = 1) -> str:
    """Save by OUT's ending to a hidden name next to it, then rename; return the facts line."""
    info = doc.inspect()
    tmp = dst.with_name(f".{dst.stem}.part{os.getpid()}{dst.suffix}")
    ext = dst.suffix.lower()
    try:
        if merge:
            r = doc.x("mailings.finish", path=str(tmp))
            merged = r.get("records", 0)
        elif ext == ".dotx":
            doc.x("file.saveTemplate", path=str(tmp))
        elif ext == ".png":
            doc.x("file.exportPng", path=str(tmp), page=page, scale=2)
        else:
            doc.mcp.tool("save_document", {"path": str(tmp)})
        if not tmp.exists():
            raise Failed(f"WordCraft reported success but wrote no {ext} file")
        tmp.replace(dst)
    except Failed as e:
        tmp.unlink(missing_ok=True)
        fail(f"saving {dst.name} failed: {e}")
    s = info["sections"][0]["props"] if info.get("sections") else {}
    facts = [f"{info.get('pages', '?')} page(s)" if not merge else f"{merged} cop{'y' if merged == 1 else 'ies'}, "
             f"{info.get('pages', '?')} page(s) each", f"{info.get('words', 0)} words"]
    if s:
        facts.append(paper_name(s))
    if info.get("trackChanges"):
        facts.append("tracking changes")
    if info.get("comments"):
        facts.append(f"{info['comments']} comment(s)")
    return f"saved {dst} ({', '.join(facts)}, {max(1, dst.stat().st_size // 1024)} KB)"


def paper_name(s: dict) -> str:
    w, h = round(s["pageW"]), round(s["pageH"])
    names = {(612, 792): "Letter", (595, 842): "A4", (612, 1008): "Legal", (842, 1191): "A3", (420, 595): "A5",
             (522, 756): "Executive", (792, 1224): "Tabloid"}
    short, long_ = min(w, h), max(w, h)
    name = names.get((short, long_), f"{fmt(w / 72)}x{fmt(h / 72)}in")
    return f"{name} {'landscape' if w > h else 'portrait'}"


def leftovers(doc: Doc, plan: Plan) -> None:
    """Warnings worth a look: placeholders still in the text, fonts this computer draws with another face."""
    text = doc.mcp.tool_json("get_text", {})
    text = text.get("text", "") if isinstance(text, dict) else str(text)
    holes = sorted(set(re.findall(r"\{\{[^{}]+\}\}", text)))
    if holes and not plan.merge:
        warn(f"placeholders left in the text: {' '.join(holes)} (fill KEY=VALUE replaces them)")
    if plan.fonts:
        try:
            missing = {m["font"].lower(): m for m in doc.x("font.missing").get("missing", [])}
        except Failed:
            missing = {}
        for f in sorted(plan.fonts):
            if f.lower() in missing:
                m = missing[f.lower()]
                same = "same spacing" if m.get("metricCompatible") else "lines may break differently"
                warn(f'font "{f}" is not installed here: drawn as {", ".join(m.get("shownAs", []))} ({same}); '
                     "readers who have it see it (wordcraft-lite fonts lists what is installed)")


# ---------- commands ----------

def load(doc: Doc, plan_arg: str, editing: bool, inputs=()) -> Plan:
    text, base = read_plan_text(plan_arg, words=set(USAGE) | set(ALIASES))
    chk = Problems()
    plan = compile_plan(text, base, doc, chk, editing, inputs)
    if not plan.body and not plan.setup and not plan.template and not plan.merge:
        chk.add("plan", "it has no lines; e.g. title My Report / p Some text.")
    report(chk)
    return plan


def cmd_make(out: str, plan_arg: str, inp: str | None = None, page: int = 1) -> None:
    src = input_file(inp, "IN") if inp else None
    dst = out_path(out, [src] if src else [], OUT_KINDS if not out.lower().endswith(".doc") else ())
    if dst.suffix.lower() == ".doc":
        fail("WordCraft can't write .doc (Word 97): save as .docx")
    doc = Doc()
    if src:
        try:
            doc.open(src)
        except Failed as e:
            fail(f"WordCraft could not open {src.name}: {e}")
    plan = load(doc, plan_arg, editing=bool(src), inputs=[src] if src else [])
    # OUT is none of the files the plan reads: pictures, inserts, merge data, files a step reads
    guard_outputs([dst], ([src] if src else []) + plan.files)
    if plan.template:
        doc.mcp.tool("new_document", {"template": plan.template})
    b = Builder(doc, plan)
    b.build()
    leftovers(doc, plan)
    print(save(doc, dst, plan.merge if plan.merge else None, page))
    for n in b.notes:
        print("  " + n)


def cmd_check(plan_arg: str, inp: str | None) -> None:
    doc = Doc()
    editing = False
    if inp:
        try:
            doc.open(input_file(inp, "IN"))
            editing = True
        except Failed as e:
            fail(str(e))
    plan = load(doc, plan_arg, editing, inputs=[Path(inp).expanduser().resolve()] if inp else [])
    print(f"ok: {len(plan.setup) + len(plan.body)} line(s), nothing wrong found")


def cmd_convert(inp: str, out: str) -> None:
    src = input_file(inp, "IN")
    if out.lower().endswith(".doc"):
        fail("WordCraft can't write .doc (Word 97): save as .docx")
    dst = out_path(out, [src], OUT_KINDS)
    doc = Doc()
    try:
        doc.open(src)
    except Failed as e:
        fail(f"WordCraft could not open {src.name}: {e}")
    print(save(doc, dst))


def input_file(name: str, what: str = "FILE") -> Path:
    try:
        src = resolve(name, Path.cwd(), what)
    except Failed as e:
        fail(str(e))
    if src.suffix.lower() == ".pdf":
        fail(f"WordCraft writes PDF but can't open it: use the .docx (or .md, .odt...) the PDF was made from")
    if src.suffix.lower() not in IN_KINDS:
        fail(f"WordCraft can't open {src.suffix or 'that'} files; it opens {' '.join(IN_KINDS)}")
    return src


def list_label(fmt_: str, n: int) -> str:
    if fmt_ == "bullet":
        return "•"
    if fmt_ in ("lowerLetter", "upperLetter"):
        s = ""
        while n:
            n, r = divmod(n - 1, 26)
            s = chr(97 + r) + s
        return (s.upper() if fmt_ == "upperLetter" else s) + "."
    if fmt_ in ("lowerRoman", "upperRoman"):
        vals = [(1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
                (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]
        s = ""
        for v, r in vals:
            while n >= v:
                s, n = s + r, n - v
        return (s.upper() if fmt_ == "upperRoman" else s) + "."
    return f"{n}."


def marked(block: dict) -> str:
    """A paragraph's text with **bold**, *italic*, [+inserted] and [-deleted] marks from its runs."""
    text = block.get("text", "")
    raw = text.encode()
    runs = sorted(block.get("runs", []), key=lambda r: r["start"])
    if not runs:
        return text
    out, pos = [], 0
    for r in runs:
        s, e = r["start"], min(r["end"], len(raw))
        if s < pos or s >= len(raw):
            continue
        out.append(raw[pos:s].decode(errors="replace"))
        piece = raw[s:e].decode(errors="replace")
        p = r.get("props", {})
        lead, core, trail = re.match(r"^(\s*)(.*?)(\s*)$", piece, re.S).groups()
        piece = core
        if piece:
            if p.get("bold") and p.get("italic"):
                piece = f"***{piece}***"
            elif p.get("bold"):
                piece = f"**{piece}**"
            elif p.get("italic"):
                piece = f"*{piece}*"
            if p.get("link") and not str(p["link"]).startswith("#"):
                piece = f"[{piece}]({p['link']})"
            if "ins" in p:
                piece = f"[+{piece}]"
            if "del" in p:
                piece = f"[-{piece}]"
        out.append(lead + piece + trail)
        pos = e
    out.append(raw[pos:].decode(errors="replace"))
    return "".join(out)


STYLE_SHOW = {"Heading1": "h1", "Heading2": "h2", "Heading3": "h3", "Heading4": "h4", "Heading5": "h5",
              "Heading6": "h6", "Title": "title", "Subtitle": "subtitle", "Quote": "quote", "Normal": "p",
              "ListParagraph": "p"}


def cmd_read(file: str) -> None:
    src = input_file(file)
    doc = Doc()
    try:
        doc.open(src)
    except Failed as e:
        fail(f"WordCraft could not open {src.name}: {e}")
    d = doc.inspect()
    names = {s["id"]: s["name"] for s in doc.styles()}
    secs = d.get("sections", [])
    s = secs[0]["props"] if secs else None
    head = f"{src.name}: {d.get('pages', '?')} page(s), {d.get('words', 0)} words"
    if s:
        m = [s["marginTop"], s["marginBottom"], s["marginLeft"], s["marginRight"]]
        marg = f"margins {fmt(m[0] / 72)}in" if len(set(round(v) for v in m)) == 1 else \
            "margins top {} bottom {} left {} right {} in".format(*(fmt(v / 72) for v in m))
        cols = s.get("columns", {}).get("count", 1)
        head += f", {paper_name(s)}, {marg}" + (f", {cols} columns" if cols > 1 else "")
        if len(secs) > 1:
            head += f", {len(secs)} sections"
    print(head)
    props = {k: v for k, v in d.get("properties", {}).items() if v and k in ("title", "subject", "creator", "keywords")}
    if props:
        print("properties: " + ", ".join(f"{k}={v}" for k, v in props.items()))
    parts = d.get("parts", [])
    shown = set()
    for p in parts:
        if p.get("kind") in ("header", "footer") and (p.get("text", "").strip() or p.get("fields")):
            text = p.get("text", "")
            try:  # the part's own paragraph shows where each field sits: write it as {page}, {pages}...
                para = doc.x("document.paragraph", path=[0], story={"part": p["id"]}).get("paragraph", {})
                if para.get("text", "").count("\ufffc") == len(para.get("objects", [])):
                    text = para["text"]
                    for o in para.get("objects", []):
                        code = (o.get("instr") or "").split()[0].lower() if o.get("type") == "field" else ""
                        text = text.replace("\ufffc", {"numpages": "{pages}"}.get(code, f"{{{code}}}" if code
                                                                                    else ""), 1)
            except Failed:
                pass
            row = f"{p['kind']}: {text.strip()!r}"
            if row not in shown:
                print(row)
                shown.add(row)
    formats: dict = {}
    counters: dict = {}
    last_num = None
    footnotes = {p["id"]: p for p in parts if p.get("kind") in ("footnote", "endnote")}
    for i, b in enumerate(d.get("blocks", []), 1):
        if b.get("type") == "table":
            cells = b.get("cells", [])
            rows = " / ".join(" | ".join(c for c in r) for r in cells[:12])
            more = f" / ... ({len(cells) - 12} more rows)" if len(cells) > 12 else ""
            print(f"{i:>3} table {b.get('rows')}x{b.get('cols')} ({names.get(b.get('style'), b.get('style'))}): "
                  f"{rows}{more}")
            continue
        style = b.get("style", "Normal")
        objs = b.get("objects", [])
        full = None
        if objs:  # inspect's text leaves objects out, but run offsets count them: use the paragraph's own text
            try:
                para = doc.x("document.paragraph", path=[i - 1]).get("paragraph", {})
                if len(para.get("objects", [])) == len(objs):
                    objs, full = para["objects"], para.get("text")
            except Failed:
                pass
        shown = []
        for o in objs:
            if o.get("type") == "image":
                alt = f' "{o["alt"]}"' if o.get("alt") else ""
                shown.append(f"[picture {fmt(o['w'])}x{fmt(o['h'])}pt{alt}]")
            elif o.get("type") == "noteRef":
                note = footnotes.get(o.get("id"), {})
                shown.append(f"[{o.get('kind', 'note')} {o.get('id')}: {note.get('text', '').strip()}]")
            elif o.get("type") == "equation":
                shown.append(f"[equation {o.get('linear', '')}]")
            elif o.get("type") == "signatureLine":
                shown.append("[signature line]")
            else:
                shown.append(str(o.get("result") or "") if o.get("type") == "field" else "")
        if full is not None and full.count("\ufffc") == len(objs) and len(full.encode()) == b.get("len"):
            text = marked(dict(b, text=full))
            for piece in shown:
                text = text.replace("\ufffc", piece, 1)
        else:
            text = marked(b) + "".join(shown)
        n_comments = sum(1 for o in objs if o.get("type") == "commentStart")
        label = STYLE_SHOW.get(style, f"[{names.get(style, style)}]")
        lst = b.get("list")
        if lst:
            num, lvl = lst["num"], lst["level"]
            if num not in formats:
                try:
                    formats[num] = [(lv.get("format", "decimal"), lv.get("text") or "%1.")
                                    for lv in doc.x("list.get", num=num)["levels"]]
                except (Failed, KeyError):
                    formats[num] = [("decimal", "%1.")] * 9
            key = (num, lvl)
            counters[key] = counters.get(key, 0) + 1
            for k in list(counters):
                if k[0] == num and k[1] > lvl:
                    del counters[k]
            f, pattern = formats[num][lvl] if lvl < len(formats[num]) else ("decimal", "%1.")
            one = list_label(f, counters[key])
            if f != "bullet":
                one = re.sub(r"%\d", one.rstrip("."), pattern) if re.search(r"%\d", pattern) else one
            label = "  " * lvl + one
            last_num = num
        al = (b.get("props") or {}).get("align")
        extra = f"  ({al})" if al and al != "left" else ""
        if n_comments:
            extra += f"  ({n_comments} comment(s))"
        if not text.strip() and not lst:
            if ((b.get("props") or {}).get("borders") or {}).get("bottom"):
                print(f"{i:>3} ---- (a line)")
            continue
        text = text.replace(chr(12), " [page break]").replace("\n", "\\n")
        if style.startswith("TOC"):
            text = text.replace("\t", " ... ")
        print(f"{i:>3} {label} {text}{extra}")
    _ = last_num
    comments = [p for p in parts if p.get("kind") == "comment"]
    for c in comments:
        print(f"comment {c['id']}: {c.get('text', '').strip()}")
    tracked = [r for b in d.get("blocks", []) for r in b.get("runs", []) if "ins" in r.get("props", {})
               or "del" in r.get("props", {})]
    if d.get("trackChanges") or tracked:
        print(f"tracked changes: {'on' if d.get('trackChanges') else 'off'}, {len(tracked)} change(s) marked "
              "[+inserted] [-deleted] above")
    text = doc.mcp.tool_json("get_text", {})
    text = text.get("text", "") if isinstance(text, dict) else str(text)
    holes = sorted(set(re.findall(r"\{\{[^{}]+\}\}", text + " ".join(p.get("text", "") for p in parts))))
    if holes:
        print("placeholders: " + " ".join(holes))


def cmd_page(file: str, out: str, page: int) -> None:
    src = input_file(file)
    dst = out_path(out, [src], (".png",))
    tmp = dst.with_name(f".{dst.stem}.part{os.getpid()}.png")
    try:
        APP.cli("render", str(src), str(tmp), "--page", str(page), "--scale", "1.5")
        tmp.replace(dst)
    except Failed as e:
        tmp.unlink(missing_ok=True)
        fail(f"{e} (wordcraft-lite read FILE says how many pages it has)")
    w, h, px = decode_png(dst.read_bytes())
    print(f"saved {dst} (page {page}, {w}x{h})")
    describe(f"page {page}", w, h, px)


def cmd_styles(file: str | None) -> None:
    doc = Doc()
    if file:
        try:
            doc.open(resolve(file, Path.cwd(), "FILE"))
        except Failed as e:
            fail(str(e))
    groups: dict = {}
    for s in doc.styles():
        if s.get("hidden") and s["type"] != "table":
            continue
        groups.setdefault(s["type"], []).append(s["name"])
    print("paragraph styles (p TEXT style=NAME, style NAME size=...): " +
          ", ".join(groups.get("paragraph", []) + groups.get("linked", [])))
    print("character styles: " + ", ".join(groups.get("character", [])))
    print("table styles (row ... style=NAME): " + ", ".join(n for n in groups.get("table", []) if n != "Normal Table"))
    print("themes (theme NAME): " + ", ".join(doc.themes()))
    print("style sets (styleset NAME): " + ", ".join(STYLESETS))
    print("templates (template NAME): letter, resume, report, sample")
    print("fonts: wordcraft-lite fonts (Liberation Serif/Sans/Mono stand in for Times New Roman/Arial/Courier New)")


def cmd_fonts(word: str | None) -> None:
    fams = Doc().fonts()
    rows = [f for f in fams if not word or word.lower() in f.lower()]
    if not rows:
        fail(f'no installed font matches "{word}"; run fonts with no word to list all')
    print(", ".join(rows))


_CMDS: dict = {}


def cli_commands() -> dict:
    if not _CMDS:
        for c in APP.json("commands", "--json"):
            _CMDS[c["id"]] = c
    return _CMDS


def cmd_commands(word: str | None) -> None:
    cmds = cli_commands()
    rows = [c for c in cmds.values() if not word or word.lower() in c["id"].lower() or word.lower() in c["label"].lower()]
    if not rows:
        fail(f'no command matches "{word}"')
    for c in rows:
        print(f"{c['id']:32} {c['label']}")


def cmd_params(ident: str) -> None:
    cmds = cli_commands()
    if ident not in cmds:
        fail(f'no command "{ident}"{did_you_mean(ident, cmds)}; list them: wordcraft-lite commands WORD')
    print(f"{ident} {cmds[ident]['params']}")


# ---------- the open app ----------

def live_state() -> dict:
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("the app is not started: run wordcraft-lite start")
    try:
        socket.create_connection(("127.0.0.1", st["port"]), timeout=1).close()
    except OSError:
        fail("the app is not running any more: run wordcraft-lite start")
    keys = sorted(glob.glob(str(STATE / "profile" / "control-key.*")), key=os.path.getmtime)
    if not keys:
        fail(f"the app wrote no control key in {STATE / 'profile'}: quit and start again")
    st["key"] = Path(keys[-1]).read_text().strip()
    return st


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
    prof = STATE / "profile"
    prof.mkdir(parents=True, exist_ok=True)
    for k in prof.glob("control-key.*"):
        k.unlink()
    log = open(STATE / "app.log", "w")
    run = APP.launch("--control", str(port), *extra, gui=True,
                     env={"WORDCRAFT_PROFILE_DIR": str(prof)})  # any install's window (2026-12-03)
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            **detached())
    for _ in range(90):
        if list(prof.glob("control-key.*")):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                (STATE / "state.json").write_text(json.dumps({"port": port, "pid": proc.pid}))
                print(f"WordCraft is open, remote control on port {port}")
                return
            except OSError:
                pass
        APP.stopped(proc, STATE / "app.log")  # a native app that died at once
        time.sleep(0.5)
    fail(f"WordCraft did not start in 45 s; see {STATE / 'app.log'}")


def cmd_show(plan_arg: str) -> None:
    doc = Doc(live=True)
    plan = load(doc, plan_arg, editing=True)
    if plan.merge or plan.template:
        fail("merge and template lines need make; show works on the open document")
    Builder(doc, plan).build()
    d = doc.inspect()
    print(f"ok: {len(plan.setup) + len(plan.body)} line(s) applied to the open document "
          f"({d.get('pages', '?')} page(s), {d.get('words', 0)} words); save it with: wordcraft-lite save OUT")


def cmd_do(ident: str, rest: list[str]) -> None:
    doc = Doc(live=True)
    chk = Problems()
    s = parse_step("do", " ".join([ident, *rest]), chk)
    if s:
        doc.check_step(s, chk, [], None, "use wordcraft-lite save OUT")
    report(chk, then="run")
    try:
        r = doc.x(s["id"], **s["params"])
    except Failed as e:
        fail(str(e))
    print(json.dumps(r)[:2000])


def cmd_save(out: str) -> None:
    dst = out_path(out, [], OUT_KINDS)
    doc = Doc(live=True)
    print(save(doc, dst))


def cmd_quit() -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("no app was started by wordcraft-lite")
    try:
        end_process(st["pid"])  # the app runs in the group start made for it
    except (ProcessLookupError, KeyError, PermissionError):
        pass
    (STATE / "state.json").unlink(missing_ok=True)
    print("closed")


def main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return
    cmd, args = argv[0], argv[1:]
    need = {"make": 2, "edit": 3, "convert": 2, "check": 1, "read": 1, "page": 2, "styles": 0, "fonts": 0,
            "commands": 0, "params": 1, "start": 0, "show": 1, "do": 1, "save": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run wordcraft-lite with no arguments for help')
    port, page = LIVE_PORT, 1
    for flag in ("--port", "--page"):
        if flag in args:
            i = args.index(flag)
            if i + 1 >= len(args) or not args[i + 1].isdigit():
                fail(f"{flag} needs a number")
            if flag == "--port":
                port = int(args[i + 1])
            else:
                page = int(args[i + 1])
            del args[i:i + 2]
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run wordcraft-lite with no arguments for help")
    if cmd == "make":
        args = plan_and_out(args, plan_first=False)  # either order works
    try:
        {"make": lambda: cmd_make(args[0], args[1], None, page), "edit": lambda: cmd_make(args[1], args[2], args[0], page),
         "convert": lambda: cmd_convert(args[0], args[1]),
         "check": lambda: cmd_check(args[0], args[1] if len(args) > 1 else None), "read": lambda: cmd_read(args[0]),
         "page": lambda: cmd_page(args[0], args[1], page), "styles": lambda: cmd_styles(args[0] if args else None),
         "fonts": lambda: cmd_fonts(args[0] if args else None),
         "commands": lambda: cmd_commands(args[0] if args else None), "params": lambda: cmd_params(args[0]),
         "start": lambda: cmd_start(args[0] if args else None, port), "show": lambda: cmd_show(args[0]),
         "do": lambda: cmd_do(args[0], args[1:]), "save": lambda: cmd_save(args[0]), "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
