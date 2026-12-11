#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a pdfcraft/
# app: PdfCraft 0.23.2 (1955e5635)
"""pdfcraft-lite: merge, split, mark, fill, sign, redact, OCR and protect PDFs with PdfCraft, from plain plan lines.

A plan is lines like `open report.pdf`, `add appendix.pdf`, `delete 3`, `numbers`, `redact pattern=email`;
`make`/`edit` check every line against PdfCraft's own lists and the files themselves (pages, form fields,
passwords, text), report every problem at once, then do the whole job in one headless PdfCraft (its MCP
server) and save OUT by its ending. Run with no arguments for help. Standard library only; lite.py sits
next to this file.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lite import detached, end_process  # noqa: E402
from lite import plan_and_out  # noqa: E402
from lite import (PATH_KEYS, App, Failed, Mcp, Problems, decode_png, describe, did_you_mean,  # noqa: E402
                  encode_png, fail, fmt, guard_outputs, out_path, parse_step, plan_lines, raw_value,
                  read_plan_text, report, resolve, settings, sheet, step_files, unquote)

APP = App("ai.storyteller.pdfcraft", "pdfcraft-cli")
STATE = Path(os.environ.get("PDFCRAFT_LITE_STATE") or Path.home() / ".cache" / "pdfcraft-lite")
LIVE_PORT = 7966  # PdfCraft has no fixed control port; this one is ours, so a user's own app is never driven
PICTURES = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".bmp", ".jp2", ".pcx")
TEXTS = (".txt", ".text")
OFFICE = (".doc", ".docx", ".odt", ".rtf", ".xls", ".xlsx", ".ods", ".ppt", ".pptx", ".odp")
IMAGE_OUT = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".tif": "tiff", ".tiff": "tiff"}
OFFICE_OUT = (".docx", ".pptx", ".html", ".htm", ".rtf", ".md")
KINDS = (".pdf", *IMAGE_OUT, ".txt", *OFFICE_OUT)
PAPER = {"letter": (612, 792), "a4": (595.28, 841.89), "legal": (612, 1008), "a3": (841.89, 1190.55),
         "a5": (419.53, 595.28), "tabloid": (792, 1224)}
WHERE = ("top-left", "top", "top-right", "left", "center", "right", "bottom-left", "bottom", "bottom-right")
WHERE_ALIAS = {"middle": "center", "centre": "center", "top-center": "top", "bottom-center": "bottom",
               "top-centre": "top", "bottom-centre": "bottom", "upper-right": "top-right", "upper-left": "top-left",
               "lower-right": "bottom-right", "lower-left": "bottom-left", "bottom-middle": "bottom",
               "top-middle": "top", "middle-left": "left", "middle-right": "right", "center-left": "left",
               "center-right": "right", "topleft": "top-left", "topright": "top-right", "bottomleft": "bottom-left",
               "bottomright": "bottom-right"}
STAMPS = ("approved", "completed", "confidential", "draft", "final", "for comment", "for public release",
          "information only", "not approved", "not for public release", "preliminary results", "void", "accepted",
          "initial here", "rejected", "sign here", "witness")
PATTERNS = ("email", "phone", "ssn", "credit-card", "date", "iban")
FIELD_TYPES = ("text", "date", "checkbox", "radio", "combo", "list", "button", "image", "signature")
MARK_STYLES = ("highlight", "underline", "strikeout", "squiggly")
LABEL_STYLES = ("decimal", "upper-roman", "lower-roman", "upper-alpha", "lower-alpha", "none")
HIDDEN = ("metadata", "attachments", "comments", "form-fields", "hidden-text", "hidden-layers", "bookmarks",
          "links-actions-scripts", "private-data")
CHANGES = ("none", "pages", "fill-sign", "comment-fill-sign", "any-except-extract")
FONTS = ("helvetica", "times", "courier")
TOKENS = {"{page}": "<<1>>", "{pages}": "<<n>>", "{date}": "<<yyyy-mm-dd>>"}
# Tools a `step` line may not use: they write files or change which document the plan works on.
NO_STEP = ("doc_save", "doc_open", "doc_close", "doc_create", "doc_combine", "doc_create_multiple", "doc_split",
           "page_extract", "doc_optimize", "doc_reduce", "doc_export_text", "doc_export_office", "doc_export_images",
           "doc_export_all_images", "doc_export_data", "sign_document", "sign_id_create", "doc_print", "doc_batch",
           "doc_bates_multi", "action_run", "ocr_recognize_files", "form_merge_data", "comments_summarize",
           "bookmark_export", "measure_export", "accessibility_report", "accessibility_review_save",
           "doc_compare_report", "image_save", "ocr_review_apply", "doc_rename", "doc_open_revision")
# Tools that write a file their descriptions don't say in a way lite.step_files can read ("write a JSON
# record to path" after "two open versions", "add/remove words in a dictionary file").
STEP_WRITES = {"ocr_dictionary": "it writes the OCR dictionary file at path",
               "accessibility_review_record": "it writes a JSON record to path",
               "accessibility_review_html": "it writes an HTML summary to path"}
# Tools that run other tools (and so would skip every check here).
WRAPPERS = ("command_run", "command_batch")
# Tools whose path/file settings only name a picture, PDF or data file they read (step_files would guess
# they change it), and tools that hand back a picture over MCP and write nothing.
STEP_READS = ("attachment_add", "bookmark_copy", "bookmark_import", "comment_add", "content_update",
              "doc_background", "doc_import_data", "doc_watermark", "fill_sign_add", "form_set_image",
              "image_edit", "model_add", "page_add_image", "page_insert_file", "page_replace", "sign_trust",
              "stamp_custom", "text_font_import")
NO_FILES = ("page_render", "model_render", "render_preview", "comment_image_preview")
PASSWORD_ENV = "PDFCRAFT_PASSWORD"
REDACTED = "[redacted]"
# What redact pattern= matches, for the places outside the page text (bookmarks, comments, fields,
# metadata, attachments); the page text itself is searched by PdfCraft's own patterns.
MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
PY_PATTERNS = {
    "email": r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}",
    "phone": r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-]?)\d{3}[\s.-]?\d{4}(?!\d)",
    "ssn": r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)",
    "credit-card": r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)",
    "date": rf"(?<!\d)(?:\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2,4}}|\d{{4}}-\d{{1,2}}-\d{{1,2}})(?!\d)"
            rf"|\b{MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}\b|\b\d{{1,2}}\s+{MONTH}\s+\d{{4}}\b",
    "iban": r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30}\b",
}
SECRETS: set[str] = set()  # every password this run was given: never shown in a message

USAGE = {
    "open": "open FILE [pages=1-3,7] [password=PW] [fit=a4|letter] [dpi=N]   (a PDF, picture or .txt)",
    "add": "add FILE [pages=1-3] [at=N] [password=PW] [fit=a4|letter] [dpi=N]   (adds at the end, or so it starts at page N)",
    "blank": "blank [count=1] [at=N] [size=a4|letter|legal|WxH]",
    "keep": "keep 1-3,7   (only these pages, in this order: also reorders, e.g. keep 3,1,2,4-last)",
    "delete": "delete 2,4-6",
    "move": "move 5 to=1   (page 5 becomes page 1; move 4-5 to=1 moves both)",
    "rotate": "rotate 90|180|270|left|right [pages=2,4]",
    "reverse": "reverse [pages=3-8]",
    "duplicate": "duplicate 2 [at=N]",
    "crop": "crop POINTS [pages=]   or crop left=N top=N right=N bottom=N   (margins cut off, in points; 72 = 1 inch)",
    "split": "split every=N | split before=3,7 | split bookmarks=true | split size=MB   (saves OUT-1.pdf, OUT-2.pdf...; a password line protects each part)",
    "watermark": "watermark TEXT [opacity=0.3] [size=N] [color=#rrggbb] [angle=45] [behind=true] [pages=]  or watermark image=FILE [scale=0.5]",
    "header": "header TEXT [where=left|center|right] [size=10] [color=] [font=helvetica|times|courier] [pages=]   ({page} {pages} {date})",
    "footer": "footer TEXT [where=left|center|right] [size=10] [color=] [font=] [pages=]   ({page} {pages} {date})",
    "numbers": "numbers [where=bottom|bottom-right|top-right|...] [format=\"Page {page} of {pages}\"] [start=1] [size=10] [pages=]",
    "bates": "bates PREFIX [start=1] [digits=6] [where=bottom-right]",
    "background": "background #rrggbb [opacity=1] [pages=]  or background image=FILE",
    "stamp": "stamp NAME [page=1] [where=top-right | at=X,Y]  (names: pdfcraft-lite names)  or stamp image=FILE page=N [where=|at=] [width=150]",
    "labels": "labels 1-4 style=lower-roman [prefix=] [start=1]   (page labels: i, ii, iii...)",
    "text": "text WORDS page=N [where=top-left|...|bottom-right | at=X,Y] [size=12] [color=] [font=] [bold=true] [italic=true] [width=]",
    "image": "image FILE page=N [where=...| at=X,Y] [width=200]",
    "replace": "replace OLD with=NEW [case=true] [whole=true]",
    "bookmark": "bookmark TITLE page=N",
    "highlight": "highlight TEXT [color=yellow] [style=highlight|underline|strikeout|squiggly] [pages=]",
    "note": "note TEXT page=N [where=top-right | at=X,Y] [color=]",
    "fill": "fill FIELD = VALUE   (one field per line; check boxes: true/false)",
    "field": "field NAME type=text|checkbox|combo|list|radio|date|signature page=N rect=X0,Y0,X1,Y1 [options=a|b|c]",
    "flatten": "flatten [forms|comments]   (bakes fields/comments into the page; default both)",
    "sign": "sign NAME page=N [where=bottom-right | at=X,Y]  or sign image=FILE page=N [where=|at=]",
    "digital": "digital id=FILE.p12 password=PW [field=NAME | page=N where=bottom-right] [reason=] [location=] [certify=true]",
    "redact": "redact TEXT | redact pattern=email|phone|ssn|credit-card|date|iban | redact regex=RE | "
              "redact page=N area=X0,Y0,X1,Y1 | redact pages=2,5   [page=N or pages=: only there] [overlay=TEXT] [color=#000000]",
    "sanitize": "sanitize [metadata,comments,...]   (removes hidden information; names: pdfcraft-lite names)",
    "ocr": "ocr [pages=] [force=true] [dpi=300] [clean=true]   (English text from scanned pages)",
    "password": "password OPEN_PW [owner=PW] [printing=none|low|high] [copy=false] [changes=none|...]  or password owner=PW printing=none",
    "unlock": "unlock   (removes the password; open the file with password=PW)",
    "title": "title TEXT", "author": "author TEXT", "subject": "subject TEXT", "keywords": "keywords TEXT",
    "pdfa": "pdfa [2b|3b]   (PDF/A archive format)",
    "compress": "compress [quality=60] [ppi=150] [target=2MB] [mobile=true]",
    "dpi": "dpi N   (pictures saved as .png/.jpg/.tif; default 150)",
    "quality": "quality 1-100   (.jpg pictures)",
    "step": "step TOOL key=value ...   (any PdfCraft tool: pdfcraft-lite commands WORD; doc= is filled in)",
}
ALIASES = {"pdf": "open", "file": "open", "merge": "add", "append": "add", "insert": "add", "combine": "add",
           "extract": "keep", "pages": "keep", "order": "keep", "reorder": "keep", "remove": "delete",
           "turn": "rotate", "number": "numbers", "page-numbers": "numbers", "pagenumbers": "numbers",
           "underline": "highlight", "strikeout": "highlight", "comment": "note", "protect": "password",
           "encrypt": "password", "decrypt": "unlock", "optimize": "compress", "reduce": "compress",
           "signature": "sign", "certify": "digital", "form": "fill", "words": "text", "picture": "image",
           "logo": "image", "pdf/a": "pdfa", "archive": "pdfa", "find": "highlight"}
HINTS = {
    "save": "saving is OUT on the command line; its ending decides the file", "export": "OUT's ending decides the file",
    "convert": "OUT's ending decides: .pdf .png .jpg .txt .docx .md .html", "images": "use one add FILE line per picture",
    "merge": "use add FILE", "resize": "PdfCraft can't scale pages; crop cuts margins off",
    "font": "fonts are a setting: text WORDS page=1 font=times", "page": "start the line with what to do, e.g. text WORDS page=2",
}

HELP = """pdfcraft-lite: PDFs with PdfCraft, every line checked before anything runs.

  make OUT PLAN          do the PLAN (a file, or the lines in quotes); its open/add lines name the files
  edit IN OUT PLAN       the same, starting from IN (like a first line `open IN`); IN is never changed
  check PLAN             report every mistake in a PLAN without running it (reads its files)
  info FILE              pages, sizes, title, security, form fields, comments, signatures, PDF/A
  text FILE [PAGE]       the text, page by page (prove a redaction, an OCR, a replace)
  look FILE [PAGE...]    page pictures described: brightness, ink, 3x3 colours (no vision needed)
  sheet FILE OUT.png     every page as a thumbnail, in one picture (for models that see)
  names                  stamps, redact patterns, field types, places, page sizes, sanitize names
  newid NAME OUT.p12 [PASSWORD]   make a self-signed digital ID for `digital` lines (the password: the
                         third word, or --password-file FILE / PDFCRAFT_PASSWORD, kept out of ps)
  commands [WORD]        PdfCraft's tools (for `step` lines)
  params TOOL            one tool's settings, with types and ranges
  start [FILE]           open PdfCraft with remote control (its own window)
  show PLAN|FILE.pdf     open a file in the started app, or do a PLAN and show the result there
  do ID [key=value ...]  run one menu command in the started app (view.next_page, view.zoom.in...)
  save OUT               save what `show PLAN` showed last
  quit                   close the app that start opened

OUT's ending decides the file: .pdf, .png/.jpg/.tif (one per page: OUT-1.png...), .txt,
.docx .pptx .html .rtf .md. --password PW opens a protected IN/FILE (--password-file FILE, or the
environment variable PDFCRAFT_PASSWORD, keep it out of ps and shell history); --replace lets OUT
replace a file.

Plan lines (one per line; # comments ok):
  open report.pdf             add appendix.pdf pages=1-3     delete 2       rotate 90 pages=3
  keep 3,1,2,4-last           numbers                        watermark DRAFT
  header ACME where=right     text Approved page=1 where=top-right          image logo.png page=1 where=top-left
  highlight total             note Check this page=2         fill Name = Ann Example
  sign Ann Example page=3 where=bottom-right                 redact pattern=email     ocr
  password secret             compress                       split every=1  step TOOL key=value
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


# ---------- PdfCraft ----------

_TOOLS: dict = {}


def tools() -> dict:
    """{tool name: {"schema", "description", "read_only"}} from PdfCraft itself."""
    if not _TOOLS:
        for t in APP.json("tools"):
            _TOOLS[t["name"]] = {"schema": t.get("input_schema") or {}, "description": t.get("description", ""),
                                 "read_only": t.get("read_only")}
    return _TOOLS


class Engine:
    """One `pdfcraft-cli mcp` process for the whole job: tools run one by one, results read as they come."""

    def __init__(self) -> None:
        self.mcp = Mcp(APP.launch("mcp"), APP)

    def __call__(self, tool: str, **args):
        try:
            return self.mcp.tool_json(tool, args)
        except Failed as e:
            raise Failed(hide(str(e))) from None

    def render(self, doc: int, page: int, dpi: float) -> bytes:
        return self.mcp.image("page_render", {"doc": doc, "page": page, "dpi": dpi})

    def close(self) -> None:
        try:
            self.mcp.proc.stdin.close()
            self.mcp.proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            self.mcp.proc.kill()


def secret(v) -> str:
    """A password, as text exactly as written; remembered so no message ever shows it."""
    s = str(v)
    if s:
        SECRETS.add(s)
    return s


def hide(msg: str) -> str:
    """msg with every password this run was given put out of sight (as a whole word: ***)."""
    for s in sorted(SECRETS, key=len, reverse=True):
        msg = re.sub(rf"(?<![\w]){re.escape(s)}(?![\w])", "***", msg)
    return msg


def password_setting(o: dict, key: str) -> str | None:
    """A password setting (password=, owner=) exactly as written: 1.50 stays "1.50", true stays "true"."""
    return None if key not in o else secret(raw_value(o, key))


def tmpdir() -> Path:
    """This run's scratch folder (inside home, so the Flatpak's sandboxed app can write there too), removed
    at exit."""
    import atexit
    d = STATE / "tmp" / str(os.getpid())
    d.mkdir(parents=True, exist_ok=True)
    atexit.register(shutil.rmtree, d, True)
    return d


# ---------- small parsers ----------

def parse_pages(spec, count: int | None, where: str, chk: Problems, what: str = "pages") -> list[int] | None:
    """1-3,7 / 4-last / odd / even / all -> page numbers (checked against count when it is known)."""
    if isinstance(spec, list):
        spec = ",".join(map(str, spec))
    s = str(spec).strip().lower().replace(" ", "")
    if s in ("all", ""):
        if count is None:
            return None
        return list(range(1, count + 1))
    if s in ("odd", "even"):
        if count is None:
            chk.add(where, f"{what}={s} needs the page count, which isn't known here: give page numbers")
            return None
        return list(range(1 if s == "odd" else 2, count + 1, 2))
    out = []
    for part in s.split(","):
        m = re.fullmatch(r"(\d+|last)(?:-(\d+|last))?", part)
        if not m:
            chk.add(where, f'{what} "{spec}"? write page numbers and ranges like 1-3,7 or 4-last')
            return None
        a, b = m.group(1), m.group(2) or m.group(1)
        if "last" in (a, b) and count is None:
            chk.add(where, f"{what}: \"last\" needs the page count, which isn't known here: give a number")
            return None
        a = count if a == "last" else int(a)
        b = count if b == "last" else int(b)
        if a < 1 or b < 1:
            chk.add(where, f"{what}: pages start at 1")
            return None
        out += list(range(a, b + 1)) if a <= b else list(range(a, b - 1, -1))
    if count is not None and (bad := [p for p in out if p > count]):
        chk.add(where, f"{what}: page {bad[0]} is past the end (the document has {count} page(s) here)")
        return None
    return out


def numbers(v, n: int, where: str, chk: Problems, what: str) -> list[float] | None:
    """X,Y or X0,Y0,X1,Y1 (or a JSON list) -> n numbers."""
    if isinstance(v, list):
        parts = v
    else:
        parts = str(v).strip("[]() ").replace(" ", "").split(",")
    try:
        vals = [float(p) for p in parts]
    except (TypeError, ValueError):
        vals = []
    if len(vals) != n:
        chk.add(where, f"{what} needs {n} numbers separated by commas (points from the page's top-left), not {v}")
        return None
    return vals


def num(v, where: str, what: str, chk: Problems, low=None, high=None):
    try:
        x = float(v)
        if isinstance(v, bool):
            raise ValueError
    except (TypeError, ValueError):
        chk.add(where, f"{what} must be a number, not {json.dumps(v)}")
        return None
    if (low is not None and x < low) or (high is not None and x > high):
        rng = f"from {fmt(low)} to {fmt(high)}" if low is not None and high is not None else \
            f"at least {fmt(low)}" if low is not None else f"at most {fmt(high)}"
        chk.add(where, f"{what} must be {rng}, not {fmt(x)}")
        return None
    return x


def boolean(v, where: str, what: str, chk: Problems):
    if isinstance(v, bool):
        return v
    s = str(v).lower()
    if s in ("yes", "on", "checked", "1", "true"):
        return True
    if s in ("no", "off", "unchecked", "0", "false"):
        return False
    chk.add(where, f"{what} must be true or false, not {json.dumps(v)}")
    return None


def color(v, where: str, chk: Problems, what: str = "color"):
    s = str(v)
    if re.fullmatch(r"#[0-9a-fA-F]{6}", s) or re.fullmatch(r"[a-zA-Z]+", s):
        return s
    chk.add(where, f"{what} must look like #ff0000 or a colour name such as red, not {json.dumps(v)}")
    return None


def size_bytes(v, where: str, chk: Problems) -> int | None:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(kb|mb|gb|k|m|b)?\s*", str(v).lower())
    if not m:
        chk.add(where, f"target must be a size such as 2MB or 500KB, not {json.dumps(v)}")
        return None
    k = {"kb": 1024, "k": 1024, "mb": 1024 ** 2, "m": 1024 ** 2, "gb": 1024 ** 3, "b": 1, None: 1024 ** 2}[m.group(2)]
    return int(float(m.group(1)) * k)


def tokens(text: str, where: str, chk: Problems) -> str:
    for bad in re.findall(r"\{[^}]*\}", text):
        if bad not in TOKENS:
            chk.add(where, f'"{bad}" is not a token: use {{page}}, {{pages}} or {{date}}')
    for k, v in TOKENS.items():
        text = text.replace(k, v)
    return text


def image_size(p: Path) -> tuple[int, int] | None:
    """Pixel size of a PNG, JPEG, GIF or BMP from its header (None for other kinds)."""
    try:
        data = p.read_bytes()[:256 * 1024]
    except OSError:
        return None
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return struct.unpack("<HH", data[6:10])
    if data[:2] == b"BM":
        w, h = struct.unpack("<ii", data[18:26])
        return w, abs(h)
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack(">HH", data[i + 5:i + 9])
                return w, h
            i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    return None


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


# ---------- the plan ----------

class Line:
    def __init__(self, where: str, word: str, arg: str, opts: dict, raw: str) -> None:
        self.where, self.word, self.arg, self.opts, self.raw = where, word, arg, opts, raw
        self.data: dict = {}


class Plan:
    """Plan lines checked in two passes: on their own (words, settings, values), then against the files
    (pages, sizes, fields, text), with the page list followed line by line."""

    def __init__(self, text: str, base: Path, chk: Problems, first: str | None = None, password: str | None = None):
        self.chk, self.base = chk, base
        self.lines: list[Line] = []
        self.out_opts: dict = {}  # compress, split, dpi, quality, digital: done when saving
        self.step_reads: list[Path] = []  # existing files step lines read: inputs, never outputs
        if first:
            self.lines.append(Line("IN", "open", first, {"password": password} if password else {}, f"open {first}"))
        for where, raw in plan_lines(text):
            opts, rest = settings(" " + raw)
            rest = rest.strip()
            head, _, arg = rest.partition(" ")
            word = head.lower()
            if word in ("step", "steps"):
                opts, arg = {}, raw.partition(" ")[2]
            elif word == "fill":
                arg, opts = raw.partition(" ")[2].strip(), {}
            word = ALIASES.get(word, word)
            if head.lower() in ("underline", "strikeout"):
                opts.setdefault("style", head.lower())
            if head.lower() == "insert" and "at" not in opts:
                chk.add(where, f"insert needs at=N (the page it starts at); usage: {USAGE['add']}")
            self.lines.append(Line(where, word, unquote(arg.strip()), opts, raw))
        self.static()

    # --- pass 1: each line on its own ---

    def keys(self, ln: Line, allowed=()) -> None:
        self.chk.keys(ln.opts, allowed, ln.where, USAGE.get(ln.word, ""))

    def need_arg(self, ln: Line) -> bool:
        if not ln.arg:
            self.chk.add(ln.where, f"{ln.word} needs something after it; usage: {USAGE[ln.word]}")
            return False
        return True

    def static(self) -> None:
        chk = self.chk
        seen_open = False
        for ln in self.lines:
            w, o, d = ln.word, ln.opts, ln.data
            if w == "open":
                self.keys(ln, ("pages", "password", "fit", "dpi"))
                if seen_open:
                    chk.add(ln.where, "edit IN already opens IN: use add FILE for more files" if self.lines[0].where == "IN"
                            else "only one open line (the first file): use add FILE for the others")
                    ln.data["skip"] = True
                seen_open = True
                self.source(ln)
            elif w == "add":
                self.keys(ln, ("pages", "password", "fit", "dpi", "at"))
                self.source(ln)
                if "at" in o:
                    d["at"] = num(o["at"], ln.where, "at", chk, 1)
            elif w == "blank":
                self.keys(ln, ("count", "at", "size"))
                d["count"] = int(num(o.get("count", ln.arg or 1), ln.where, "count", chk, 1, 1000) or 1)
                if "at" in o:
                    d["at"] = num(o["at"], ln.where, "at", chk, 1)
                if "size" in o:
                    d["size"] = self.paper(o["size"], ln.where)
            elif w in ("keep", "delete", "duplicate"):
                self.keys(ln, ("at",) if w == "duplicate" else ())
                self.need_arg(ln)
                if "at" in o:
                    d["at"] = num(o["at"], ln.where, "at", chk, 1)
            elif w == "move":
                self.keys(ln, ("to",))
                self.need_arg(ln)
                if "to" not in o:
                    chk.add(ln.where, f"move needs to=N (where the pages go); usage: {USAGE['move']}")
                else:
                    d["to"] = num(o["to"], ln.where, "to", chk, 1)
            elif w == "rotate":
                self.keys(ln, ("pages",))
                deg = {"left": -90, "right": 90, "": None}.get(ln.arg.lower(), ln.arg)
                try:
                    deg = int(str(deg))
                    if deg % 90:
                        raise ValueError
                    d["degrees"] = deg
                except ValueError:
                    chk.add(ln.where, f'rotate "{ln.arg}"? usage: {USAGE["rotate"]}')
            elif w == "reverse":
                self.keys(ln, ("pages",))
            elif w == "crop":
                self.keys(ln, ("left", "top", "right", "bottom", "pages"))
                every = num(ln.arg, ln.where, "crop", chk, 0, 2000) if ln.arg else 0
                sides = [num(o.get(k, every or 0), ln.where, k, chk, 0, 2000) for k in ("left", "bottom", "right", "top")]
                if None not in sides and not any(sides):
                    chk.add(ln.where, f"crop how much? usage: {USAGE['crop']}")
                d["margins"] = sides
            elif w == "split":
                self.keys(ln, ("every", "before", "bookmarks", "size"))
                if ln.arg and not o:
                    chk.add(ln.where, f"split needs a setting; usage: {USAGE['split']}")
                if len(o) != 1:
                    chk.add(ln.where, f"split takes one of every=, before=, bookmarks=true, size=; usage: {USAGE['split']}")
                if "every" in o:
                    d["every"] = int(num(o["every"], ln.where, "every", chk, 1) or 1)
                if "size" in o:
                    d["max_mb"] = num(o["size"], ln.where, "size (MB)", chk, 0.01)
                if "bookmarks" in o:
                    d["bookmarks"] = boolean(o["bookmarks"], ln.where, "bookmarks", chk)
                self.out_opts["split"] = ln
            elif w == "watermark":
                self.keys(ln, ("opacity", "size", "color", "angle", "behind", "pages", "image", "scale"))
                if not ln.arg and "image" not in o:
                    chk.add(ln.where, f"watermark what? usage: {USAGE['watermark']}")
                self.check_common(ln)
            elif w in ("header", "footer", "numbers", "bates"):
                allowed = ("where", "size", "color", "font", "pages")
                allowed += {"numbers": ("format", "start"), "bates": ("start", "digits")}.get(w, ())
                self.keys(ln, allowed)
                if w in ("header", "footer"):
                    self.need_arg(ln)
                    d["text"] = tokens(ln.arg, ln.where, chk)
                    place = str(o.get("where", "center")).lower()
                    if place not in ("left", "center", "right", "centre"):
                        chk.add(ln.where, f"where must be left, center or right for a {w}{did_you_mean(place, ('left', 'center', 'right'))}")
                    d["box"] = f"{w}_{'center' if place == 'centre' else place}"
                else:
                    fmt_ = o.get("format", "Page {page} of {pages}" if w == "numbers" else "")
                    if w == "numbers":
                        d["text"] = tokens(str(fmt_), ln.where, chk)
                        if "<<1>>" not in d["text"]:
                            chk.add(ln.where, "format must contain {page}, e.g. format=\"Page {page} of {pages}\"")
                    else:
                        if not re.fullmatch(r"[\w.-]*", ln.arg):
                            chk.add(ln.where, "bates PREFIX is letters, digits, - or _ (e.g. bates ACME-)")
                        digits = int(num(o.get("digits", 6), ln.where, "digits", chk, 1, 12) or 6)
                        start = int(num(o.get("start", 1), ln.where, "start", chk, 1) or 1)
                        d["text"] = f"<<Bates Number#{digits}#{start}#{ln.arg}#>>"
                    place = str(o.get("where", "bottom" if w == "numbers" else "bottom-right")).lower()
                    place = WHERE_ALIAS.get(place, place)
                    place = {"left": "bottom-left", "right": "bottom-right", "center": "bottom"}.get(place, place)
                    boxes = {"top-left": "header_left", "top": "header_center", "top-right": "header_right",
                             "bottom-left": "footer_left", "bottom": "footer_center", "bottom-right": "footer_right"}
                    if place not in boxes:
                        chk.add(ln.where, f"where must be one of: {', '.join(boxes)} (numbers sit in the header or "
                                          f"footer){did_you_mean(place, boxes)}")
                    d["box"] = boxes.get(place, "footer_center")
                    if w == "numbers" and "start" in o:
                        d["start"] = int(num(o["start"], ln.where, "start", chk, 1) or 1)
                if "font" in o:
                    f = str(o["font"]).lower()
                    if f not in FONTS:
                        chk.add(ln.where, f"font must be one of: {', '.join(FONTS)}{did_you_mean(f, FONTS)}")
                    d["font"] = f.capitalize()
                self.check_common(ln)
            elif w == "background":
                self.keys(ln, ("opacity", "pages", "image", "scale"))
                if ln.arg:
                    d["color"] = color(ln.arg, ln.where, chk)
                elif "image" not in o:
                    chk.add(ln.where, f"background what? usage: {USAGE['background']}")
                self.check_common(ln)
            elif w == "stamp":
                self.keys(ln, ("page", "where", "at", "image", "width"))
                if "image" not in o:
                    name = ln.arg.lower().replace("-", " ").replace("_", " ")
                    if name not in STAMPS:
                        chk.add(ln.where, f'no stamp "{ln.arg}"{did_you_mean(name, STAMPS)}; stamps: {", ".join(STAMPS)} '
                                          "(or stamp image=FILE)")
                    d["stamp"] = name
                elif ln.arg:
                    chk.add(ln.where, f'stamp image=FILE takes no name ("{ln.arg}"); usage: {USAGE["stamp"]}')
                self.check_place(ln, need_page=False)
                self.check_common(ln)
            elif w == "labels":
                self.keys(ln, ("style", "prefix", "start"))
                self.need_arg(ln)
                st = str(o.get("style", "decimal")).lower()
                if st not in LABEL_STYLES:
                    chk.add(ln.where, f"style must be one of: {', '.join(LABEL_STYLES)}{did_you_mean(st, LABEL_STYLES)}")
                d["style"] = st
                if "start" in o:
                    d["start"] = int(num(o["start"], ln.where, "start", chk, 1) or 1)
            elif w == "text":
                self.keys(ln, ("page", "where", "at", "size", "color", "font", "bold", "italic", "width", "align"))
                self.need_arg(ln)
                self.check_place(ln)
                self.check_common(ln)
                for k in ("bold", "italic"):
                    if k in o:
                        d[k] = boolean(o[k], ln.where, k, chk)
                if "align" in o and str(o["align"]).lower() not in ("left", "center", "right", "justify"):
                    chk.add(ln.where, "align must be left, center, right or justify")
                if "font" in o and str(o["font"]).lower() not in FONTS:
                    chk.add(ln.where, f"font must be one of: {', '.join(FONTS)}{did_you_mean(str(o['font']), FONTS)}")
            elif w == "image":
                self.keys(ln, ("page", "where", "at", "width"))
                if self.need_arg(ln):
                    d["file"] = self.file(ln, ln.arg, "image", PICTURES)
                self.check_place(ln)
            elif w == "replace":
                self.keys(ln, ("with", "case", "whole"))
                self.need_arg(ln)
                if "with" not in o:
                    chk.add(ln.where, f"replace needs with=NEW; usage: {USAGE['replace']}")
                for k in ("case", "whole"):
                    if k in o:
                        d[k] = boolean(o[k], ln.where, k, chk)
            elif w == "bookmark":
                self.keys(ln, ("page",))
                self.need_arg(ln)
                if "page" not in o:
                    chk.add(ln.where, f"bookmark needs page=N; usage: {USAGE['bookmark']}")
            elif w == "highlight":
                self.keys(ln, ("color", "style", "pages", "note"))
                self.need_arg(ln)
                st = str(o.get("style", "highlight")).lower()
                if st not in MARK_STYLES:
                    chk.add(ln.where, f"style must be one of: {', '.join(MARK_STYLES)}{did_you_mean(st, MARK_STYLES)}")
                d["style"] = st
                self.check_common(ln)
            elif w == "note":
                self.keys(ln, ("page", "where", "at", "color"))
                self.need_arg(ln)
                self.check_place(ln)
                self.check_common(ln)
            elif w == "fill":
                if "=" not in ln.arg:
                    chk.add(ln.where, f"write fill FIELD = VALUE (field names: pdfcraft-lite info FILE); usage: {USAGE['fill']}")
                else:
                    name, _, val = ln.arg.partition("=")
                    d["field"], d["value"] = unquote(name.strip()), unquote(val.strip())
                    if not d["field"]:
                        chk.add(ln.where, f"which field? usage: {USAGE['fill']}")
            elif w == "field":
                self.keys(ln, ("type", "page", "rect", "options", "multiline"))
                self.need_arg(ln)
                t = str(o.get("type", "text")).lower()
                if t not in FIELD_TYPES:
                    chk.add(ln.where, f"type must be one of: {', '.join(FIELD_TYPES)}{did_you_mean(t, FIELD_TYPES)}")
                d["type"] = t
                if "rect" not in o or "page" not in o:
                    chk.add(ln.where, f"field needs page=N and rect=X0,Y0,X1,Y1; usage: {USAGE['field']}")
                else:
                    d["rect"] = numbers(o["rect"], 4, ln.where, chk, "rect")
                if t in ("combo", "list", "radio") and "options" not in o:
                    chk.add(ln.where, f"a {t} field needs options=a|b|c")
                if "options" in o:
                    d["options"] = [x.strip() for x in str(o["options"]).split("|") if x.strip()]
                self.check_common(ln)
            elif w == "flatten":
                self.keys(ln)
                what = ln.arg.lower()
                if what not in ("", "all", "forms", "fields", "comments", "annotations"):
                    chk.add(ln.where, f"usage: {USAGE['flatten']}")
                d["fields"] = what in ("", "all", "forms", "fields")
                d["comments"] = what in ("", "all", "comments", "annotations")
            elif w == "sign":
                self.keys(ln, ("page", "where", "at", "image"))
                if "image" in o:
                    d["file"] = self.file(ln, o["image"], "image", (".png", ".jpg", ".jpeg"))
                elif not ln.arg:
                    chk.add(ln.where, f"sign with what name? usage: {USAGE['sign']}")
                self.check_place(ln)
            elif w == "digital":
                self.keys(ln, ("id", "password", "field", "page", "where", "at", "reason", "location", "certify"))
                if "id" not in o or "password" not in o:
                    chk.add(ln.where, f"digital needs id=FILE.p12 and password=PW (make an ID: pdfcraft-lite newid); "
                                      f"usage: {USAGE['digital']}")
                else:
                    d["id"] = self.file(ln, o["id"], "id", (".p12", ".pfx"))
                    d["password"] = password_setting(o, "password")
                if "page" in o:
                    self.check_place(ln)
                if "certify" in o:
                    d["certify"] = boolean(o["certify"], ln.where, "certify", chk)
                self.out_opts["digital"] = ln
            elif w == "redact":
                self.keys(ln, ("pattern", "regex", "page", "pages", "area", "overlay", "color", "case", "whole"))
                kinds = [k for k in ("pattern", "regex", "area") if k in o] + (["text"] if ln.arg else [])
                if ("pages" in o or "page" in o) and not kinds:
                    kinds = ["pages"]  # redact page=2 / pages=2,5: the whole pages
                if "page" in o and "pages" in o:
                    chk.add(ln.where, "give page= or pages=, not both")
                if len(kinds) != 1:
                    chk.add(ln.where, f"redact one thing per line; usage: {USAGE['redact']}")
                d["kind"] = kinds[0] if kinds else None
                if "pattern" in o and str(o["pattern"]).lower() not in PATTERNS:
                    chk.add(ln.where, f"pattern must be one of: {', '.join(PATTERNS)}{did_you_mean(str(o['pattern']), PATTERNS)}")
                if "area" in o:
                    d["rect"] = numbers(o["area"], 4, ln.where, chk, "area")
                    if "page" not in o:
                        chk.add(ln.where, "redact area= needs page=N")
                if "color" in o:
                    color(o["color"], ln.where, chk)
                if "regex" in o:
                    try:
                        re.compile(raw_value(o, "regex"))
                    except re.error as e:
                        chk.add(ln.where, f"regex is broken ({e})")
            elif w == "sanitize":
                self.keys(ln)
                cats = [c.strip() for c in ln.arg.replace(" ", ",").split(",") if c.strip()]
                for c in cats:
                    if c not in HIDDEN:
                        chk.add(ln.where, f'no hidden-information kind "{c}"{did_you_mean(c, HIDDEN)}; kinds: {", ".join(HIDDEN)}')
                d["categories"] = cats
            elif w == "ocr":
                self.keys(ln, ("pages", "force", "dpi", "clean"))
                if "dpi" in o:
                    d["dpi"] = num(o["dpi"], ln.where, "dpi", chk, 72, 600)
                for k in ("force", "clean"):
                    if k in o:
                        d[k] = boolean(o[k], ln.where, k, chk)
            elif w == "password":
                self.keys(ln, ("owner", "printing", "copy", "changes"))
                if not ln.arg and "owner" not in o:
                    chk.add(ln.where, f"which password? usage: {USAGE['password']}")
                restrict = [k for k in ("printing", "copy", "changes") if k in o]
                d["open"], d["owner"] = (secret(ln.arg) if ln.arg else None), password_setting(o, "owner")
                if ln.arg and d["owner"] == ln.arg:
                    chk.add(ln.where, "owner= must differ from the open password (PdfCraft refuses the same one): "
                                      "pick a second password and tell the user both")
                if restrict and "owner" not in o:
                    chk.add(ln.where, f"{', '.join(restrict)} need owner=PW (the password that lifts them)")
                if "printing" in o and str(o["printing"]) not in ("none", "low", "high"):
                    chk.add(ln.where, "printing must be none, low or high")
                if "changes" in o and str(o["changes"]) not in CHANGES:
                    chk.add(ln.where, f"changes must be one of: {', '.join(CHANGES)}{did_you_mean(str(o['changes']), CHANGES)}")
                if "copy" in o:
                    d["copy"] = boolean(o["copy"], ln.where, "copy", chk)
            elif w in ("unlock", "reverse"):
                self.keys(ln, ("pages",) if w == "reverse" else ())
            elif w in ("title", "author", "subject", "keywords"):
                self.keys(ln)
                self.need_arg(ln)
            elif w == "pdfa":
                self.keys(ln, ("level",))
                lvl = str(o.get("level", ln.arg or "2b")).lower().removeprefix("pdf/a-").removeprefix("pdfa-")
                if lvl not in ("2b", "3b"):
                    chk.add(ln.where, f"PdfCraft makes PDF/A-2b or 3b, not {lvl}: write pdfa 2b")
                d["level"] = lvl
            elif w == "compress":
                self.keys(ln, ("quality", "ppi", "target", "mobile"))
                if "quality" in o:
                    d["quality"] = int(num(o["quality"], ln.where, "quality", chk, 1, 100) or 60)
                if "ppi" in o:
                    d["ppi"] = num(o["ppi"], ln.where, "ppi", chk, 36, 1200)
                if "target" in o:
                    d["target"] = size_bytes(o["target"], ln.where, chk)
                if "mobile" in o:
                    d["mobile"] = boolean(o["mobile"], ln.where, "mobile", chk)
                self.out_opts["compress"] = ln
            elif w == "dpi":
                self.keys(ln)
                self.out_opts["dpi"] = num(ln.arg, ln.where, "dpi", chk, 18, 1200)
            elif w == "quality":
                self.keys(ln)
                self.out_opts["quality"] = num(ln.arg, ln.where, "quality", chk, 1, 100)
            elif w == "step":
                s = parse_step(ln.where, ln.arg, chk)
                d["step"] = s
                if s:
                    check_tool(s["id"], s["params"], ln.where, chk, step=True, inputs=self.step_reads, base=self.base)
            elif w in HINTS:
                chk.add(ln.where, f'"{ln.word}" is not a plan word: {HINTS[w]}')
            else:
                words = list(USAGE) + list(ALIASES)
                chk.add(ln.where, f'"{ln.raw.split(" ")[0]}" is not a plan word{did_you_mean(ln.word, words)}. '
                                  f"Words: {', '.join(USAGE)}")

    def paper(self, v, where: str):
        s = str(v).lower()
        if s in PAPER:
            return PAPER[s]
        if m := re.fullmatch(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)", s):
            return float(m.group(1)), float(m.group(2))
        self.chk.add(where, f"size must be {', '.join(PAPER)} or WxH in points, not {json.dumps(v)}")
        return None

    def file(self, ln: Line, name, what: str, kinds=()) -> Path | None:
        try:
            p = resolve(str(name), self.base, f"{ln.where}: {what}")
        except Failed as e:
            self.chk.add(ln.where, str(e).split(": ", 1)[1] if str(e).startswith(ln.where) else str(e))
            return None
        if kinds and p.suffix.lower() not in kinds:
            self.chk.add(ln.where, f"{p.name}: {what} must be {' '.join(kinds)}")
            return None
        return p

    def source(self, ln: Line) -> None:
        d, o = ln.data, ln.opts
        if not self.need_arg(ln):
            return
        p = self.file(ln, ln.arg, "file", (".pdf", *PICTURES, *TEXTS, *OFFICE))
        d["file"] = p
        if p is None:
            return
        d["kind"] = "pdf" if p.suffix.lower() == ".pdf" else "picture" if p.suffix.lower() in PICTURES else \
            "text" if p.suffix.lower() in TEXTS else "office"
        if ("fit" in o or "dpi" in o) and d["kind"] != "picture":
            self.chk.add(ln.where, "fit= and dpi= are for pictures")
        if "fit" in o:
            fit = str(o["fit"]).lower()
            if fit not in PAPER:
                self.chk.add(ln.where, f"fit must be one of: {', '.join(PAPER)}{did_you_mean(fit, PAPER)}")
            else:
                d["fit"] = PAPER[fit]
        if "dpi" in o:
            d["dpi"] = num(o["dpi"], ln.where, "dpi", self.chk, 1, 1200)
        if "password" in o and d["kind"] != "pdf":
            self.chk.add(ln.where, "password= is for PDFs")
        d["password"] = password_setting(o, "password")

    def check_place(self, ln: Line, need_page: bool = True) -> None:
        o, d = ln.opts, ln.data
        if "page" not in o and need_page:
            self.chk.add(ln.where, f"{ln.word} needs page=N; usage: {USAGE[ln.word]}")
        if "where" in o and "at" in o:
            self.chk.add(ln.where, "give where= or at=, not both")
        if "where" in o:
            pl = WHERE_ALIAS.get(str(o["where"]).lower(), str(o["where"]).lower())
            if pl not in WHERE:
                self.chk.add(ln.where, f"where must be one of: {', '.join(WHERE)}{did_you_mean(pl, WHERE)}")
            d["place"] = pl
        if "at" in o:
            d["at"] = numbers(o["at"], 2, ln.where, self.chk, "at")
        if "width" in o:
            d["width"] = num(o["width"], ln.where, "width", self.chk, 1, 5000)
        if "image" in o and ln.word in ("stamp",):
            d["file"] = self.file(ln, o["image"], "image", PICTURES + (".pdf",))

    def check_common(self, ln: Line) -> None:
        o, d, chk = ln.opts, ln.data, self.chk
        if "opacity" in o:
            d["opacity"] = num(o["opacity"], ln.where, "opacity", chk, 0, 1)
        if "size" in o and ln.word not in ("blank",):
            d["size"] = num(o["size"], ln.where, "size", chk, 1, 500)
        if "color" in o:
            d["color"] = color(o["color"], ln.where, chk)
        if "angle" in o:
            d["angle"] = num(o["angle"], ln.where, "angle", chk, -360, 360)
        if "scale" in o:
            d["scale"] = num(o["scale"], ln.where, "scale", chk, 0.01, 1)
        if "behind" in o:
            d["behind"] = boolean(o["behind"], ln.where, "behind", chk)
        if "image" in o and ln.word in ("watermark", "background"):
            d["file"] = self.file(ln, o["image"], "image", PICTURES + (".pdf",))

    # --- pass 2: against the files, following the pages line by line ---

    def follow(self, probe) -> None:
        """Pages, sizes, fields and text through the plan. probe(line) -> facts about a source file."""
        chk = self.chk
        self.has_source = any(ln.word in ("open", "add", "blank") for ln in self.lines)
        sizes: list | None = None
        fields: dict | None = {}
        text: str | None = ""
        encrypted = None
        opened = False
        numbered = None
        textless = 0  # pages with no text (scans, pictures): words can't be found there before an ocr line
        input_pw = None  # the open line's file is protected and no unlock/password line has dealt with it yet
        self.warnings = []
        for ln in self.lines:
            w, o, d = ln.word, ln.opts, ln.data
            count = None if sizes is None else len(sizes)
            scans = False
            if w in ("numbers", "bates") or (w in ("header", "footer") and "<<" in d.get("text", "")):
                numbered = numbered or ln
            elif numbered and w in ("add", "blank", "keep", "delete", "move", "duplicate", "reverse"):
                self.warnings.append(f"{numbered.where}: page numbers are drawn when that line runs, and {ln.where} "
                                     f"({w}) changes the pages after it: put {numbered.word} below the page changes")
                numbered = None
            if d.get("skip"):
                continue
            if w in ("open", "add"):
                if d.get("file") is None:
                    if w == "open":
                        opened, sizes, fields, text = True, None, None, None
                    continue
                info = probe(ln)
                if info.get("error"):
                    msg = info["error"]
                    if ln.where == "IN":
                        msg = msg.replace("add password=PW to this line", "add --password PW")
                    chk.add(ln.where, msg)
                    if w == "open":
                        opened, sizes, fields, text = True, None, None, None
                    continue
                src = info.get("sizes")
                if src is not None and "pages" in o:
                    sel = parse_pages(o["pages"], len(src), ln.where, chk)
                    if w == "open" and sel and len(set(sel)) != len(sel):
                        chk.add(ln.where, "open pages= lists a page twice: open each page once, then copy one "
                                          "with duplicate N (or add FILE pages=N)")
                        sel = None
                    d["pages"] = sel
                    src = None if sel is None else [src[p - 1] for p in sel]
                elif "pages" in o:
                    d["pages"] = parse_pages(o["pages"], None, ln.where, chk)
                textless = (0 if w == "open" else textless) + info.get("textless", 0)
                if w == "open":
                    opened = True
                    sizes, fields, encrypted = src, dict(info.get("fields") or {}), info.get("encrypted")
                    input_pw = ln if encrypted else None
                    text = info.get("text")
                else:
                    if not opened:
                        chk.add(ln.where, "add comes after the first file: start the plan with open FILE (or blank)")
                        opened = True
                        sizes = []
                    at = d.get("at")
                    if at is not None and count is not None and at > count + 1:
                        chk.add(ln.where, f"at={fmt(at)} is past the end (the document has {count} page(s) here)")
                    if sizes is not None and src is not None:
                        i = count if at is None else int(at) - 1
                        sizes = sizes[:i] + src + sizes[i:]
                    else:
                        sizes = None
                    if fields is not None:
                        fields.update(info.get("fields") or {})
                    text = None if text is None or info.get("text") is None else text + "\n" + info["text"]
                continue
            if w == "blank" and not opened:
                opened, fields, text = True, {}, ""
                sizes = [d.get("size") or PAPER["letter"]] * d["count"]
                ln.data["first"] = True
                continue
            if not opened and self.has_source and w not in ("step", "dpi", "quality", "compress", "split", "digital", "password",
                                        "title", "author", "subject", "keywords", "pdfa"):
                chk.add(ln.where, "the plan opens no file before this line: start it with open FILE (or blank)")
                opened, sizes, fields, text = True, None, None, None
            if w == "blank":
                at = d.get("at")
                if at is not None and count is not None and at > count + 1:
                    chk.add(ln.where, f"at={fmt(at)} is past the end (the document has {count} page(s) here)")
                if sizes is not None:
                    i = len(sizes) if at is None else int(at) - 1
                    size = d.get("size") or (sizes[min(i, len(sizes) - 1)] if sizes else PAPER["letter"])
                    sizes = sizes[:i] + [size] * d["count"] + sizes[i:]
            elif w in ("keep", "delete", "duplicate", "move"):
                sel = parse_pages(ln.arg, count, ln.where, chk)
                d["pages"] = sel
                if sel is None or sizes is None:
                    continue  # reported (or the page count is unknown): later lines are checked as if it were fixed
                if w == "keep":
                    if len(set(sel)) != len(sel):
                        chk.add(ln.where, "keep lists a page twice: use duplicate N to copy a page")
                    sizes = [sizes[p - 1] for p in sel]
                elif w == "delete":
                    if len(set(sel)) >= len(sizes):
                        chk.add(ln.where, "this deletes every page: keep at least one")
                    sizes = [s for i, s in enumerate(sizes, 1) if i not in sel]
                elif w == "duplicate":
                    at = d.get("at")
                    i = (max(sel) if at is None else int(at) - 1)
                    sizes = sizes[:i] + [sizes[p - 1] for p in sel] + sizes[i:]
                else:
                    to = d.get("to")
                    if to and to > len(sizes):
                        chk.add(ln.where, f"to={fmt(to)} is past the end (the document has {len(sizes)} page(s) here)")
                    elif to:
                        d["order"] = move_order(len(sizes), sel, int(to))
                        sizes = [sizes[p - 1] for p in d["order"]]
            elif w in ("rotate", "reverse", "crop", "watermark", "header", "footer", "numbers", "bates", "background",
                       "highlight", "ocr", "redact"):
                if "pages" in o:
                    d["pages"] = parse_pages(o["pages"], count, ln.where, chk)
                    if w == "reverse" and d["pages"] is not None and len(d["pages"]) < 2:
                        chk.add(ln.where, "reverse needs at least two pages")
                if w == "rotate" and sizes is not None and d.get("degrees") is not None and d["degrees"] % 180:
                    on = d.get("pages") or range(1, len(sizes) + 1)
                    sizes = [(s[1], s[0]) if i in on else s for i, s in enumerate(sizes, 1)]
                if w == "reverse" and sizes is not None:
                    on = d.get("pages") or list(range(1, len(sizes) + 1))
                    sizes = list(sizes)
                    for a, b in zip(sorted(on), sorted(on, reverse=True)):
                        sizes[a - 1] = sizes[b - 1] if a < b else sizes[a - 1]
                if w == "crop" and sizes is not None and None not in d["margins"]:
                    l_, b_, r_, t_ = d["margins"]
                    on = d.get("pages") or range(1, len(sizes) + 1)
                    for i in on:
                        sw, sh = sizes[i - 1]
                        if l_ + r_ >= sw or t_ + b_ >= sh:
                            chk.add(ln.where, f"crop cuts all of page {i} away ({fmt(sw)}x{fmt(sh)} points)")
                            break
                    sizes = [(s[0] - l_ - r_, s[1] - t_ - b_) if i in on else s for i, s in enumerate(sizes, 1)]
                if w == "ocr":
                    text, textless = None, 0  # anything may be on the page now
                if textless and (w in ("highlight",) or (w == "redact" and d.get("kind") in ("text", "pattern", "regex"))):
                    self.warnings.append(f"{ln.where}: {textless} page(s) are pictures with no text (scans): {w} can't "
                                         "find words on them; put an ocr line above it")
                    scans = True
                if w in ("highlight",) or (w == "redact" and d.get("kind") == "text"):
                    self.phrase(ln, ln.arg, None if textless else text)  # a scan's words show only after ocr
                if scans:
                    textless = 0
                if w == "redact" and "page" in o:
                    d["page"] = self.page(ln, o["page"], count)
                    if d.get("rect") and sizes is not None and d["page"]:
                        self.on_page(ln, d["rect"], sizes[d["page"] - 1], "area")
            elif w in ("text", "image", "note", "stamp", "sign", "field", "bookmark", "digital"):
                if "page" in o:
                    d["page"] = self.page(ln, o["page"], count)
                    if sizes is not None and d["page"]:
                        size = sizes[d["page"] - 1]
                        if d.get("at"):
                            self.on_page(ln, d["at"] + d["at"], size, "at")
                        if d.get("rect"):
                            self.on_page(ln, d["rect"], size, "rect")
                elif w == "stamp":
                    d["page"] = 1
                if w == "text" and text is not None:
                    text += "\n" + ln.arg
                if w == "field" and fields is not None:
                    fields[ln.arg] = {"type": d.get("type"), "options": d.get("options")}
                if w == "digital" and o.get("field") and fields is not None:
                    f = fields.get(o["field"])
                    if not f:
                        sig = [n for n, v in fields.items() if v.get("type") == "signature"]
                        chk.add(ln.where, f'no signature field "{o["field"]}"{did_you_mean(o["field"], sig)}; '
                                          f'signature fields: {", ".join(sig) or "none (use page=N where=... instead)"}')
            elif w == "labels":
                d["range"] = parse_pages(ln.arg, count, ln.where, chk)
                if d["range"] and d["range"] != list(range(d["range"][0], d["range"][-1] + 1)):
                    chk.add(ln.where, "labels takes one range of pages, e.g. labels 1-4 style=lower-roman")
            elif w == "replace":
                self.phrase(ln, ln.arg, text)
                if text is not None:
                    text = re.sub(re.escape(ln.arg), str(o.get("with", "")), text, flags=re.I)
            elif w == "fill":
                if fields is not None and d.get("field"):
                    self.check_fill(ln, fields)
            elif w == "flatten" and fields is not None and d.get("fields"):
                fields = {}
            if w in ("unlock", "password") or (w == "step" and (d.get("step") or {}).get("id") in
                                               ("doc_protect", "doc_unprotect")):
                input_pw = None  # removed, or replaced by protection pdfcraft-lite applies itself
            if w == "unlock" and encrypted is False:
                chk.add(ln.where, "the file has no password to remove")
            elif w == "unlock" and encrypted and not self.lines[0].opts.get("password"):
                chk.add(ln.where, "unlock needs the password: add password=PW to the open line")
        self.sizes, self.fields = sizes, fields
        split = self.out_opts.get("split")
        if split is not None and input_pw is not None:
            chk.add(split.where, f"split can't keep the file's password on the parts ({input_pw.data['file'].name} is "
                                 "protected): add unlock, then a password line (password PW [owner=PW ...]) to "
                                 "protect each part")
        if split is not None and split.data.get("bookmarks") is None and "before" in split.opts:
            split.data["before"] = parse_pages(split.opts["before"], None if sizes is None else len(sizes),
                                               split.where, chk, "before")

    def page(self, ln: Line, v, count) -> int | None:
        sel = parse_pages(v, count, ln.where, self.chk, "page")
        if sel is not None and len(sel) != 1:
            self.chk.add(ln.where, f"page= takes one page, not {v}")
            return None
        return sel[0] if sel else None

    def on_page(self, ln: Line, rect, size, what: str) -> None:
        w, h = size
        if rect[0] < 0 or rect[1] < 0 or rect[2] > w or rect[3] > h or rect[0] > rect[2] or rect[1] > rect[3]:
            self.chk.add(ln.where, f"{what}={','.join(fmt(v) for v in (rect[:2] if what == 'at' else rect))} is off the page: "
                                   f"the page is {fmt(w)}x{fmt(h)} points, from 0,0 at its top-left "
                                   f"(or use where=top-right...)")

    def phrase(self, ln: Line, phrase: str, text: str | None) -> None:
        if phrase and text is not None and norm(phrase) not in norm(text):
            words, k = re.findall(r"[\w@.'-]+", text), len(phrase.split())
            close = did_you_mean(phrase, {" ".join(words[i:i + k]) for i in range(len(words) - k + 1)})
            self.chk.add(ln.where, f'"{phrase}" is not in the document\'s text{close} '
                                   "(see it with: pdfcraft-lite text FILE)")

    def check_fill(self, ln: Line, fields: dict) -> None:
        name, val = ln.data["field"], ln.data["value"]
        if name not in fields:
            if not fields:
                self.chk.add(ln.where, f'there is no form field "{name}": the document has no form fields '
                                       "(add some with field lines, or write on the page with text lines)")
            else:
                self.chk.add(ln.where, f'no form field "{name}"{did_you_mean(name, fields)}; '
                                       f'fields: {", ".join(list(fields)[:20])}')
            return
        f = fields[name]
        t = f.get("type")
        if t == "checkbox":
            b = boolean(val, ln.where, "x", Problems())
            if b is None:
                self.chk.add(ln.where, f'"{name}" is a check box: write fill {name} = yes (or no), not "{val}"')
            ln.data["value"] = b
        elif t in ("combo", "list", "radio") and f.get("options"):
            opts = [str(x) for x in f["options"]]
            if val not in opts and not (t == "combo" and f.get("editable")):
                self.chk.add(ln.where, f'"{val}" is not a choice of "{name}"{did_you_mean(val, opts)}; '
                                       f'choices: {", ".join(opts)}')
        elif t == "signature":
            self.chk.add(ln.where, f'"{name}" is a signature field: sign it with a digital line (field={name})')


def move_order(n: int, sel: list[int], to: int) -> list[int]:
    """The page order after moving pages `sel` so the first of them becomes page `to`."""
    rest = [p for p in range(1, n + 1) if p not in sel]
    i = min(to - 1, len(rest))
    return rest[:i] + sel + rest[i:]


def check_tool(name: str, args: dict, where: str, chk: Problems, step: bool = False, inputs: list | None = None,
               base: Path | None = None) -> None:
    """A tool's name and settings against its JSON Schema: names, required, types, choices, ranges. A step
    (step=True) that may write or change a file is refused; the existing files a reading step names are
    added to inputs (so no output may replace them)."""
    cat = tools()
    if step and name in NO_STEP:
        chk.add(where, f'leave out "{name}": OUT\'s ending decides what is saved, and open/add lines '
                       "choose the files (split, compress, dpi lines change how it saves)")
        return
    if step and name in WRAPPERS:
        chk.add(where, f'leave out "{name}": it runs other tools without these checks; write each tool as its '
                       "own line: step TOOL key=value")
        return
    if name not in cat:
        chk.add(where, f'no tool "{name}"{did_you_mean(name, cat) or "; look it up with: pdfcraft-lite commands WORD"}')
        return
    if step and (why := step_refusal(name, args, inputs, base)):
        chk.add(where, f'leave out "{name}": {why}; only OUT is saved, and no other file is changed')
        return
    schema = cat[name]["schema"]
    props = schema.get("properties", {})
    for k in sorted(set(args) - set(props)):
        chk.add(where, f'{name} has no setting "{k}"{did_you_mean(k, props)} (its settings: {", ".join(sorted(props))})')
    for k in schema.get("required", []):
        if k not in args and not (k == "doc" and step):
            chk.add(where, f"{name} needs {k}=... (pdfcraft-lite params {name})")
    for k, v in list(args.items()):
        if k in props:
            if props[k].get("type") == "string" and not isinstance(v, str) and not isinstance(v, (list, dict)):
                v = raw_value(args, k)  # text as written: password=1.50 stays "1.50", value=true stays "true"
            if "password" in k and isinstance(v, str):
                secret(v)
            v = args[k] = coerce(v, props[k])
            bad = schema_problem(v, props[k])
            if bad:
                chk.add(where, f"{name} {k}: " + ("must be text (a password)" if "password" in k else bad))


def step_refusal(name: str, args: dict, inputs: list | None = None, base: Path | None = None) -> str | None:
    """Why a raw step may write or change a file (None: it doesn't). PdfCraft's own list first (tools whose
    descriptions don't say it plainly, tools that only read the files they name), then lite.step_files.
    The existing files a reading step names go into inputs."""
    if name in STEP_WRITES:
        return STEP_WRITES[name]
    if name == "ocr_recognize" and ("out" in args or args.get("output_mode") == "editable"):
        return "with out= (output_mode editable) it writes a new document there"
    if name in NO_FILES:
        return None
    base = base or Path.cwd()
    if name in STEP_READS:
        reads = []
        for k, v in args.items():
            for x in (v if isinstance(v, list) else [v]):
                if PATH_KEYS.search(k) and isinstance(x, str) and x.strip():
                    f = Path(os.path.expanduser(x))
                    f = (f if f.is_absolute() else base / f).resolve()
                    if f.exists():
                        reads.append(f)
    else:
        files = step_files(name, args, tools()[name]["description"], inputs or (), base)
        if files.writes:
            return files.writes
        reads = files.reads
    if inputs is not None:
        inputs.extend(f for f in reads if f not in inputs)
    return None


def coerce(v, s: dict):
    """What a plan line naturally says -> what the schema wants: pages=1,3-5 or pages=2 -> [1, 3, 4, 5]/[2],
    rect=72,72,300,100 -> [72, 72, 300, 100]."""
    if s.get("type") != "array" or isinstance(v, list) or not isinstance(s.get("items"), dict):
        return v
    it = s["items"].get("type")
    parts = [x.strip() for x in str(v).strip("[]").split(",") if x.strip()]
    try:
        if it == "integer":
            out = []
            for x in parts:
                a, _, b = x.partition("-")
                out += list(range(int(a), int(b or a) + 1))
            return out
        if it == "number":
            return [float(x) for x in parts]
    except ValueError:
        return v
    return parts if it == "string" else v


def schema_problem(v, s: dict) -> str | None:
    types = s.get("type")
    types = types if isinstance(types, list) else [types] if types else []
    ok = {"integer": lambda x: isinstance(x, int) and not isinstance(x, bool),
          "number": lambda x: isinstance(x, (int, float)) and not isinstance(x, bool),
          "string": lambda x: isinstance(x, str), "boolean": lambda x: isinstance(x, bool),
          "array": lambda x: isinstance(x, list), "object": lambda x: isinstance(x, dict),
          "null": lambda x: x is None}
    if types and not any(ok.get(t, lambda x: True)(v) for t in types):
        return f"must be {' or '.join(types)}, not {json.dumps(v)}" + (
            " (a list looks like [1,2] or [\"a\",\"b\"])" if "array" in types else "")
    if "enum" in s and v not in s["enum"]:
        return f"must be one of: {', '.join(map(str, s['enum']))}{did_you_mean(str(v), s['enum'])}"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if "minimum" in s and v < s["minimum"]:
            return f"must be at least {fmt(s['minimum'])}"
        if "maximum" in s and v > s["maximum"]:
            return f"must be at most {fmt(s['maximum'])}"
    if isinstance(v, list) and isinstance(s.get("items"), dict):
        for x in v:
            if bad := schema_problem(x, s["items"]):
                return "each item " + bad
    return None


# ---------- reading the files before anything runs ----------

class Prober:
    """Facts about each source file (pages, sizes, fields, text, encryption), read in the job's own process."""

    def __init__(self, eng: Engine) -> None:
        self.eng = eng

    def __call__(self, ln: Line) -> dict:
        d, o = ln.data, ln.opts
        p, kind = d["file"], d["kind"]
        try:
            if kind == "pdf":
                args = {"path": str(p)}
                if d.get("password") is not None:
                    args["password"] = d["password"]
                try:
                    doc = self.eng("doc_open", **args)
                except Failed as e:
                    msg = str(e)
                    if "password" in msg.lower():
                        if "password" in o:
                            return {"error": f"{p.name}: the password is wrong ({msg})"}
                        return {"error": f"{p.name} is password-protected: add password=PW to this line"}
                    return {"error": f"{p.name}: {msg}"}
                return self.facts(doc, text=True)
            if kind == "office":
                return {"sizes": None, "fields": {}, "text": None}
            doc = self.eng("doc_create", **create_args(d))
            return self.facts(doc, text=kind == "text")
        except Failed as e:
            return {"error": f"{p.name}: {e}"}

    def facts(self, doc: dict, text: bool) -> dict:
        n = doc["doc"]
        info = self.eng("doc_info", doc=n)
        sizes = [shown(pg) for pg in info.get("pages", [])]
        fields = {}
        if info.get("fields"):
            for f in self.eng("form_fields", doc=n).get("fields", []):
                fields[f["name"]] = {"type": f.get("type"), "options": field_options(f), "editable": f.get("editable")}
        words, textless = None, 0
        try:
            pages = self.eng("text_extract", doc=n).get("pages", [])
            blank = [pg["page"] for pg in pages if not pg.get("text", "").strip()][:50]
            textless = sum(1 for pg in blank if self.eng("page_images", doc=n, page=pg).get("count"))
            if text:
                words = "\n".join(pg.get("text", "") for pg in pages)
        except Failed:
            pass
        self.eng("doc_close", doc=n, discard_changes=True)
        return {"sizes": sizes, "fields": fields, "text": words, "encrypted": doc.get("encrypted"), "textless": textless}


def field_options(f: dict) -> list[str]:
    """The values a combo/list/radio field takes (check boxes: their export values)."""
    opts = [o if isinstance(o, str) else str(o.get("value", o.get("label"))) for o in (f.get("options") or [])]
    return opts or [str(v) for v in (f.get("export_values") or [])]


def shown(pg: dict) -> tuple[float, float]:
    """A page's size as shown (doc_info already turns it with the page's rotation)."""
    return float(pg.get("width", 612)), float(pg.get("height", 792))


def create_args(d: dict) -> dict:
    p = d["file"]
    if d["kind"] == "text":
        return {"from": "text", "path": str(p)}
    args = {"from": "images", "paths": [str(p)]}
    if d.get("dpi"):
        args["dpi"] = d["dpi"]
    elif d.get("fit") and (px := image_size(p)):
        pw, ph = d["fit"] if px[1] >= px[0] else d["fit"][::-1]
        args["dpi"] = round(max(px[0] / (pw / 72), px[1] / (ph / 72)), 3)
    return args


def load(text: str, base: Path, first=None, password=None, out_ext: str | None = None) -> tuple[Plan, Engine]:
    """Every check, then the engine left open for the job (one PdfCraft process for both). out_ext (OUT's
    ending, when there is an OUT) also refuses lines that would do nothing for that kind of file."""
    chk = Problems()
    plan = Plan(text, base, chk, first, password)
    if not any(ln.word in ("open", "add", "blank") for ln in plan.lines):
        chk.add("plan", "the plan opens no file: start it with open FILE (or blank to start from empty pages)")
    eng = Engine()
    try:
        plan.follow(Prober(eng))
    except Failed as e:
        eng.close()
        fail(str(e))
    out = plan.out_opts
    if "split" in out and "digital" in out:
        chk.add(out["split"].where, "split and digital can't go together: sign each part on its own")
    if "split" in out and "compress" in out:
        chk.add(out["compress"].where, "compress and split can't go together (the parts would not be compressed): "
                                       "make one compressed PDF first, then split that file in a second job")
    if out_ext:
        out_lines(plan, out_ext, chk)
    if chk.items:
        eng.close()
    chk.items = [hide(i) for i in chk.items]
    report(chk)
    for w in plan.warnings:
        print("warning: " + w)
    return plan, eng


def out_lines(plan: Plan, ext: str, chk: Problems) -> None:
    """Lines that only change how a PDF (or a picture) is saved, refused when OUT is another kind of file:
    run, they would do nothing."""
    for ln in plan.lines:
        w = ln.word
        protect = w == "step" and (ln.data.get("step") or {}).get("id") == "doc_protect"
        if ext != ".pdf" and w == "split":
            chk.add(ln.where, "split makes PDFs: OUT must end in .pdf (the parts are saved as OUT-1.pdf, OUT-2.pdf...)")
        elif ext != ".pdf" and (w == "password" or protect):
            chk.add(ln.where, f"a password protects PDFs only: OUT must end in .pdf, or leave the password line "
                              f"out of a {ext} job")
        elif ext != ".pdf" and w == "compress":
            chk.add(ln.where, f"compress makes a smaller PDF: OUT ends in {ext}, so it would do nothing; leave it out "
                              "(for smaller pictures use a lower dpi line)" if ext in IMAGE_OUT else
                    f"compress makes a smaller PDF: OUT ends in {ext}, so it would do nothing; leave it out")
        elif ext != ".pdf" and w == "digital":
            chk.add(ln.where, f"a digital signature is for PDFs: OUT ends in {ext}; save a .pdf, or leave it out")
        elif ext not in IMAGE_OUT and w == "dpi":
            chk.add(ln.where, f"dpi sets the size of .png/.jpg/.tif pages: OUT ends in {ext}, so leave it out")
        elif IMAGE_OUT.get(ext) != "jpeg" and w == "quality":
            chk.add(ln.where, f"quality is for .jpg pages: OUT ends in {ext}, so leave it out")


# ---------- doing the job ----------

class Target:
    """One text, pattern= or regex= redact line, as a Python regex for the places PdfCraft's redaction
    leaves alone (bookmark titles, comments, form fields, metadata, attachments)."""

    def __init__(self, ln: Line, pages: list[int] | None) -> None:
        o = ln.opts
        self.where, self.kind, self.pages, self.ln = ln.where, ln.data["kind"], pages, ln
        if self.kind == "text":
            self.label = ln.arg
            rx = r"\s+".join(map(re.escape, ln.arg.split()))
            if o.get("whole") is True:
                rx = rf"(?<!\w){rx}(?!\w)"
            self.rx = re.compile(rx, 0 if o.get("case") is True else re.I)
        elif self.kind == "pattern":
            name = str(o["pattern"]).lower()
            self.label = f"pattern={name}"
            self.rx = re.compile(PY_PATTERNS[name], re.I if name == "date" else 0)
        else:
            self.label = f"regex={raw_value(o, 'regex')}"
            self.rx = re.compile(raw_value(o, "regex"))

    def finds(self, text) -> list[str]:
        if not isinstance(text, str) or not text:
            return []
        hits = [m.group(0) for m in self.rx.finditer(text) if m.group(0)]
        if self.kind == "pattern" and self.label == "pattern=credit-card":
            hits = [h for h in hits if luhn(h)]
        return hits

    def sub(self, text: str) -> str:
        if self.label == "pattern=credit-card":
            return self.rx.sub(lambda m: REDACTED if luhn(m.group(0)) else m.group(0), text)
        return self.rx.sub(REDACTED, text)


def luhn(number: str) -> bool:
    digits = [int(c) for c in number if c.isdigit()]
    total = sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2) for i, d in enumerate(reversed(digits)))
    return len(digits) >= 13 and total % 10 == 0


class Job:
    def __init__(self, plan: Plan, eng: Engine) -> None:
        self.plan, self.eng = plan, eng
        self.doc: int | None = None
        self.notes: list[str] = []
        self.redacted: list[str] = []
        self.signed_marks = False
        self.passwords: dict = {}
        self.protect: dict | None = None  # the last password line's doc_protect settings (unlock clears them)
        self.locked_input = False  # the open line's file is protected and no unlock/password line changed that
        self.targets: list[Target] = []  # text/pattern/regex redactions of every page: audited in the saved file
        self.left = ([], [], [])  # (text, places, not checked) a page=/pages= redaction left, checked as it ran
        self.inputs = plan_inputs(plan)
        self.tmp = tmpdir()

    def guard(self, targets: list[Path]) -> None:
        """lite.guard_outputs, closing the engine when it refuses."""
        try:
            guard_outputs(targets, self.inputs)
        except SystemExit:
            self.eng.close()
            raise

    def run(self) -> None:
        for ln in self.plan.lines:
            try:
                self.do(ln)
            except Failed as e:
                print(f"FAILED at {ln.where}: {e}")
                print("nothing was saved; fix that line and run again.")
                self.eng.close()
                sys.exit(1)

    def protected(self, args: dict) -> None:
        """doc_protect ran (a password line or a step): saving checks the file needs its password, split
        parts get the same protection, and the read-back opens OUT with these passwords."""
        self.protect = {k: v for k, v in args.items() if k != "doc"}
        self.passwords = {k: args[a] for k, a in (("open", "open_password"), ("owner", "permissions_password"))
                          if args.get(a)}
        self.locked_input = False

    def unprotected(self) -> None:
        self.passwords.pop("open", None)
        self.protect, self.locked_input = None, False

    # --- what a redaction leaves: bookmarks, comments, fields, metadata, attachments ---

    def holders(self, doc: int, pages: list[int] | None, unchecked: list[str]):
        """(kind, where, text, fix) for every place outside the page text that holds text: fix(new_text) takes the
        redacted words out (None: it can't be changed, only reported). With pages, only the bookmarks,
        comments and fields on those pages. A place that can't be read goes into unchecked."""
        e = self.eng
        on = (lambda p: True) if pages is None else (lambda p: p in pages)
        try:
            off, marks = 0, []
            while off is not None:
                r = e("bookmark_list", doc=doc, offset=off, limit=1000)
                todo = list(r.get("bookmarks", []))
                while todo:
                    b = todo.pop(0)
                    todo += b.get("children") or []
                    marks.append(b)
                off = r.get("next")
            for b in marks:
                if on(b.get("page")) and b.get("title"):
                    yield ("bookmark title", f'bookmark title "{b["title"]}"', b["title"],
                           lambda new, b=b: e("bookmark_rename", doc=doc, path=b["path"], title=new))
        except Failed as err:
            unchecked.append(f"bookmarks ({err})")
        try:
            for c in e("comment_list", doc=doc).get("comments", []):
                if not on(c.get("page")):
                    continue
                for x in (c.get("replies") or []) + [c]:  # replies first: deleting a comment takes its replies
                    kind = "reply" if x is not c else f"{str(c.get('type', '')).lower() or 'comment'} comment"
                    place = f"{kind} on page {c.get('page')}"
                    for key in ("contents", "subject", "rich_text"):
                        if isinstance(x.get(key), str) and key == "contents":
                            yield ("comment", place, x[key],
                                   lambda new, x=x: e("comment_edit", doc=doc, id=x["id"], contents=new))
                        elif isinstance(x.get(key), str):
                            yield ("comment (deleted)", f"{place} ({key})", x[key],
                                   lambda new, x=x: e("comment_delete", doc=doc, id=x["id"]))
                    if isinstance(x.get("author"), str):
                        yield ("comment (deleted)", f"{place} (author)", x["author"],
                               lambda new, x=x: e("comment_delete", doc=doc, id=x["id"]))
        except Failed as err:
            unchecked.append(f"comments ({err})")
        try:
            for f in e("form_fields", doc=doc).get("fields", []):
                if not on(f.get("page")):
                    continue
                yield "form field name", f'form field name "{f["name"]}"', f["name"], None
                v = f.get("value")
                if isinstance(v, str) and f.get("type") == "text":
                    yield ("form field", f'form field "{f["name"]}"', v,
                           lambda new, f=f: e("form_fill", doc=doc, values={f["name"]: new}))
                elif v is not None:
                    yield "form field", f'form field "{f["name"]}"', json.dumps(v, ensure_ascii=False), None
                for opt in f.get("options") or []:
                    yield "form field choice", f'a choice of form field "{f["name"]}"', json.dumps(opt, ensure_ascii=False), None
        except Failed as err:
            unchecked.append(f"form fields ({err})")
        if pages is not None:
            return  # the document's metadata and attachments belong to no page
        try:
            info = e("doc_info", doc=doc)
            for key in ("title", "author", "subject", "keywords", "creator", "producer"):
                if isinstance(info.get(key), str):
                    yield ("metadata entry", f"the document's {key}", info[key],
                           lambda new, key=key: e("doc_set_info", doc=doc, key=key.capitalize(), value=new))
            for c in info.get("custom") or []:
                yield "metadata name", f'the name of custom property "{c.get("name")}"', str(c.get("name", "")), None
                if isinstance(c.get("value"), str):
                    yield ("metadata entry", f'custom property "{c.get("name")}"', c["value"],
                           lambda new, c=c: e("doc_set_info", doc=doc, key=c["name"], value=new))
            for a in info.get("attachments") or []:
                yield "attachment name", f'attachment name "{a.get("name")}"', str(a.get("name", "")), None
                if a.get("name") != a.get("key"):
                    yield "attachment name", f'attachment "{a.get("name")}"', str(a.get("key", "")), None
                if isinstance(a.get("description"), str):
                    yield ("attachment description", f'attachment "{a.get("name")}" (description)', a["description"],
                           lambda new, a=a: e("attachment_edit", doc=doc, key=a["key"], description=new))
        except Failed as err:
            unchecked.append(f"metadata and attachments ({err})")

    def scrub(self, t: Target) -> None:
        """Take what a redaction removed from the page out of the places it leaves alone."""
        fixed: list[str] = []
        for kind, _, text, fix in list(self.holders(self.doc, t.pages, [])):
            if t.finds(text) and fix is not None:
                try:
                    fix(t.sub(text))
                    fixed.append(kind)
                except Failed:
                    pass  # reported by the audit
        if fixed:
            kinds = {k: fixed.count(k) for k in dict.fromkeys(fixed)}
            self.notes.append(f'{t.where}: took {t.label} out of ' + ", ".join(f"{n} {k}" for k, n in kinds.items())
                              + f" (now {REDACTED})")

    def page_text_left(self, doc: int, t: Target) -> list[int]:
        """Pages whose text still has what t redacted (t.pages only, when set)."""
        e = self.eng
        if t.kind == "text":
            found = e("text_find", doc=doc, query=t.ln.arg, limit=10000).get("matches", [])
            return sorted({m["page"] for m in found if not t.pages or m["page"] in t.pages})
        args = {"doc": doc, t.kind: str(t.ln.opts[t.kind]).lower() if t.kind == "pattern" else raw_value(t.ln.opts, "regex")}
        if t.pages:
            args["pages"] = t.pages
        try:
            r = e("redact_mark", **args)  # PdfCraft's own search, as the redaction did it
        except Failed as err:
            if "nothing matched" in str(err):
                return []
            pages = e("text_extract", doc=doc).get("pages", [])  # e.g. a protected file: search in Python
            return [pg["page"] for pg in pages if (not t.pages or pg["page"] in t.pages)
                    and t.finds(re.sub(r"\s+", " ", pg.get("text", "")))]
        e("redact_clear", doc=doc)
        return list(r.get("pages_marked") or ["?"])

    def audit_target(self, doc: int, t: Target) -> tuple[list[str], list[str], list[str]]:
        """(left in the page text, left in other places, couldn't be checked) of one redaction, in doc."""
        text, places, unchecked = [], [], []
        try:
            if on := self.page_text_left(doc, t):
                text.append(f"{t.label} (page(s) {', '.join(map(str, on))})")
        except Failed as err:
            unchecked.append(f"the page text for {t.label} ({err})")
        for _, place, value, _ in self.holders(doc, t.pages, unchecked):
            for hit in dict.fromkeys(t.finds(value)):
                places.append(f'"{hit}"' + ("" if t.kind == "text" else f" ({t.label})") + f" in {place}")
        return text, places, unchecked

    def audit(self, doc: int) -> str:
        """The saved file's redaction audit: faux or unapplied redactions (PdfCraft's audit), then every
        text/pattern/regex redaction searched for in the page text, bookmarks, comments, form fields,
        metadata and attachments. "clean" only when every one of those was checked and holds nothing."""
        e = self.eng
        faux, (text, places, unchecked) = 0, [list(x) for x in self.left]
        try:
            faux = e("doc_audit_redactions", doc=doc).get("count") or 0
        except Failed as err:
            unchecked.append(f"faux redactions ({err})")
        for t in self.targets:
            for mine, found in zip((text, places, unchecked), self.audit_target(doc, t)):
                mine += [x for x in found if x not in mine]
        if self.targets:  # picture pages have no text to search: the words may still show on them
            try:
                for pg in e("text_extract", doc=doc).get("pages", []):
                    if not pg.get("text", "").strip() and e("page_images", doc=doc, page=pg["page"]).get("count"):
                        unchecked.append(f"page {pg['page']} (a picture with no text: put an ocr line above the redact lines)")
            except Failed as err:
                unchecked.append(f"picture pages ({err})")
        if not faux and not text and not places and not unchecked:
            return "redaction audit clean"
        parts = []
        if faux:
            parts.append(f"{faux} faux or unapplied redaction(s)")
        if text:
            parts.append("still in the text: " + "; ".join(text))
        if places:
            parts.append("still found " + "; ".join(places) + " (a sanitize line removes bookmarks, comments, "
                         "attachments and metadata)")
        if unchecked:
            parts.append("not checked: " + "; ".join(unchecked))
        return "WARNING: redaction audit: " + " | ".join(parts)

    def pages_now(self) -> list[tuple[float, float]]:
        return [shown(pg) for pg in self.eng("doc_info", doc=self.doc).get("pages", [])]

    def place(self, ln: Line, box: tuple[float, float], margin: float = 36) -> tuple[float, float]:
        """Top-left corner for something box=(w, h) big: at=X,Y, or where= on the page (36 pt margins)."""
        d = ln.data
        if d.get("at"):
            return d["at"][0], d["at"][1]
        pw, ph = self.pages_now()[d["page"] - 1]
        pl = d.get("place", "center")
        x = margin if "left" in pl else pw - margin - box[0] if "right" in pl else (pw - box[0]) / 2
        y = margin if "top" in pl else ph - margin - box[1] if "bottom" in pl else (ph - box[1]) / 2
        return round(x, 1), round(y, 1)

    def insert(self, ln: Line) -> None:
        d, o = ln.data, ln.opts
        path = d["file"]
        if d["kind"] != "pdf" or "password" in o:
            path = self.tmp / f"src{len(os.listdir(self.tmp))}.pdf"
            if d["kind"] == "pdf":
                n = self.eng("doc_open", path=str(d["file"]), password=d["password"])["doc"]
                self.eng("doc_unprotect", doc=n)
            elif d["kind"] == "office":
                n = self.eng("doc_create_multiple", paths=[str(d["file"])], open=True)["document"]["doc"]
            else:
                n = self.eng("doc_create", **create_args(d))["doc"]
            self.eng("doc_save", doc=n, path=str(path))
            self.eng("doc_close", doc=n, discard_changes=True)
        count = self.eng("doc_info", doc=self.doc)["document"]["pages"]
        at = int(d["at"]) if d.get("at") else count + 1
        args = {"doc": self.doc, "at": at, "path": str(path)}
        if d.get("pages"):
            args["pages"] = d["pages"]
        self.eng("page_insert_file", **args)

    def reorder(self, order: list[int]) -> None:
        """Pages into this order (a permutation of some pages; the others are deleted first)."""
        count = self.eng("doc_info", doc=self.doc)["document"]["pages"]
        drop = [p for p in range(1, count + 1) if p not in order]
        if drop:
            self.eng("page_delete", doc=self.doc, pages=drop)
        cur = sorted(order)
        for i, p in enumerate(order):
            j = cur.index(p)
            if j != i:
                self.eng("page_move", doc=self.doc, pages=[j + 1], to=i + 1)
                cur.insert(i, cur.pop(j))

    def do(self, ln: Line) -> None:  # noqa: C901 (one branch per plan word)
        e, d, o, w = self.eng, ln.data, ln.opts, ln.word
        doc = self.doc
        pages = {"pages": d["pages"]} if d.get("pages") else {}
        if w == "open":
            if d["kind"] == "pdf":
                args = {"path": str(d["file"])}
                if d.get("password") is not None:
                    args["password"] = self.passwords["open"] = d["password"]
                r = e("doc_open", **args)
            elif d["kind"] == "office":
                r = e("doc_create_multiple", paths=[str(d["file"])], open=True)["document"]
            else:
                r = e("doc_create", **create_args(d))
            self.doc = r["doc"]
            self.encrypted = r.get("encrypted")
            self.locked_input = bool(r.get("encrypted"))
            if d.get("pages"):
                self.reorder(d["pages"])
        elif w == "add":
            self.insert(ln)
        elif w == "blank":
            size = d.get("size")
            if d.get("first"):
                args = {"from": "blank", "pages": d["count"]}
                if size:
                    args.update(width=size[0], height=size[1])
                self.doc = e("doc_create", **args)["doc"]
            else:
                count = e("doc_info", doc=doc)["document"]["pages"]
                at = int(d["at"]) if d.get("at") else count + 1
                for _ in range(d["count"]):
                    args = {"doc": doc, "at": at}
                    if size:
                        args.update(width=size[0], height=size[1])
                    e("page_insert_blank", **args)
        elif w == "keep":
            self.reorder(d["pages"])
        elif w == "delete":
            e("page_delete", doc=doc, pages=d["pages"])
        elif w == "move":
            self.reorder(d["order"]) if d.get("order") else e("page_move", doc=doc, pages=d["pages"], to=int(d["to"]))
        elif w == "duplicate":
            e("page_duplicate", doc=doc, pages=d["pages"], **({"at": int(d["at"])} if d.get("at") else {}))
        elif w == "rotate":
            e("page_rotate", doc=doc, degrees=d["degrees"], **pages)
        elif w == "reverse":
            e("page_reverse", doc=doc, **pages)
        elif w == "crop":
            e("page_set_box", doc=doc, margins=d["margins"], **pages)
        elif w == "watermark":
            args = {"doc": doc, "opacity": d.get("opacity", 0.3), **pages}
            if d.get("file"):
                args["file"] = str(d["file"])
                args["scale"] = d.get("scale", 0.5)
            else:
                args["text"] = ln.arg
            for k, a in (("size", "font_size"), ("color", "color"), ("angle", "rotation"), ("behind", "behind")):
                if d.get(k) is not None:
                    args[a] = d[k]
            e("doc_watermark", **args)
        elif w in ("header", "footer", "numbers", "bates"):
            args = {"doc": doc, d["box"]: d["text"], **pages}
            for k, a in (("size", "font_size"), ("color", "color"), ("font", "font"), ("start", "start_number")):
                if d.get(k) is not None:
                    args[a] = d[k]
            e("doc_header_footer", **args)
        elif w == "background":
            args = {"doc": doc, **pages}
            if d.get("file"):
                args["file"] = str(d["file"])
            else:
                args["color"] = d["color"]
            if d.get("opacity") is not None:
                args["opacity"] = d["opacity"]
            e("doc_background", **args)
        elif w == "stamp":
            if d.get("file"):
                width = d.get("width", 150)
                px = image_size(d["file"]) or (4, 3)
                box = (width, width * px[1] / px[0])
                x, y = self.place(ln, box)
                e("stamp_custom", doc=doc, page=d["page"], path=str(d["file"]), rect=[x, y, x + box[0], y + box[1]])
            else:
                x, y = self.place(ln, (150, 40)) if not d.get("at") else (d["at"][0] - 75, d["at"][1] - 20)
                e("comment_add", doc=doc, page=d["page"], type="stamp", stamp=d["stamp"], at=[x + 75, y + 20])
        elif w == "labels":
            r = d["range"]
            args = {"doc": doc, "from": r[0], "to": r[-1], "style": d["style"]}
            if "prefix" in o:
                args["prefix"] = raw_value(o, "prefix")
            if d.get("start"):
                args["start"] = d["start"]
            e("page_number", **args)
        elif w == "text":
            size = d.get("size") or 12
            lines = ln.arg.replace("\\n", "\n").split("\n")
            pw, ph = self.pages_now()[d["page"] - 1]
            width = d.get("width") or (pw - 72 if d.get("place") else 200 if d.get("at") else pw - 72)
            if not d.get("width") and d.get("at"):
                width = max(50.0, pw - d["at"][0] - 36)
            x, y = self.place(ln, (width, size * 1.25 * len(lines)))
            pl = d.get("place", "")
            align = o.get("align") or ("right" if "right" in pl else "center" if pl in ("top", "center", "bottom") else "left")
            args = {"doc": doc, "page": d["page"], "text": "\n".join(lines), "at": [x, y], "width": width,
                    "size": size, "align": str(align).lower()}
            for k in ("color", "bold", "italic"):
                if d.get(k) is not None:
                    args[k] = d[k]
            if "font" in o:
                args["font"] = str(o["font"]).lower()
            e("page_add_text", **args)
        elif w == "image":
            width = d.get("width", 200)
            px = image_size(d["file"]) or (4, 3)
            box = (width, width * px[1] / px[0])
            x, y = self.place(ln, box)
            e("page_add_image", doc=doc, page=d["page"], path=str(d["file"]), rect=[x, y, x + box[0], y + box[1]])
        elif w == "replace":
            r = e("text_replace", doc=doc, find=ln.arg, replace=raw_value(o, "with"), all=True,
                  case_sensitive=bool(d.get("case")), whole_words=bool(d.get("whole")))
            if not r.get("replaced"):
                skipped = r.get("skipped_by") or {}
                raise Failed(f'"{ln.arg}" was not replaced' + (f" (PdfCraft skipped it: {json.dumps(skipped)})" if skipped else
                                                              " (not found as editable text)"))
            if r.get("skipped"):
                self.notes.append(f"{ln.where}: {r['skipped']} match(es) could not be replaced: {json.dumps(r.get('skipped_by'))}")
        elif w == "bookmark":
            e("bookmark_add", doc=doc, title=ln.arg, page=d["page"])
        elif w == "highlight":
            found = e("text_find", doc=doc, query=ln.arg, limit=10000)
            on = sorted({m["page"] for m in found.get("matches", []) if not d.get("pages") or m["page"] in d["pages"]})
            if not on:
                raise Failed(f'"{ln.arg}" is not in the document\'s text' + (" on those pages" if d.get("pages") else ""))
            for p in on:
                args = {"doc": doc, "page": p, "type": d["style"], "find": ln.arg, "all": True}
                if d.get("color"):
                    args["color"] = d["color"]
                if "note" in o:
                    args["contents"] = raw_value(o, "note")
                e("comment_add", **args)
            self.notes.append(f"{ln.where}: marked \"{ln.arg}\" on page(s) {', '.join(map(str, on))}")
        elif w == "note":
            x, y = self.place(ln, (24, 24))
            args = {"doc": doc, "page": d["page"], "type": "note", "at": [x, y], "contents": ln.arg}
            if d.get("color"):
                args["color"] = d["color"]
            e("comment_add", **args)
        elif w == "fill":
            e("form_fill", doc=doc, values={d["field"]: d["value"]})
        elif w == "field":
            args = {"doc": doc, "page": d["page"], "type": d["type"], "name": ln.arg, "rect": d["rect"]}
            if d.get("options"):
                args["options"] = d["options"]
            if "multiline" in o:
                args["multiline"] = bool(o["multiline"])
            e("form_add_field", **args)
        elif w == "flatten":
            e("doc_flatten", doc=doc, fields=d["fields"], comments=d["comments"])
        elif w == "sign":
            x, y = self.place(ln, (150, 32))  # PdfCraft fits a signature in 150x32 points
            args = {"doc": doc, "page": d["page"], "type": "signature", "at": [x, y + 16]}
            if d.get("file"):
                args["path"] = str(d["file"])
            else:
                args["text"] = ln.arg
            e("fill_sign_add", **args)
            self.signed_marks = True
        elif w == "redact":
            args = {"doc": doc}
            k = d["kind"]
            if k == "text":
                args.update(find=ln.arg, case_sensitive=bool(o.get("case")), whole_words=bool(o.get("whole")))
            elif k == "pattern":
                args["pattern"] = str(o["pattern"]).lower()
            elif k == "regex":
                args["regex"] = raw_value(o, "regex")
            elif k == "area":
                args.update(page=d["page"], rect=d["rect"])
            else:
                args["whole_pages"] = True
            if k != "area" and (d.get("pages") or d.get("page")):
                args["pages"] = d.get("pages") or [d["page"]]
            if "overlay" in o:
                args["overlay"] = raw_value(o, "overlay")
            if "color" in o:
                args["fill"] = str(o["color"])
            r = e("redact_mark", **args)
            e("redact_apply", doc=doc)
            self.redacted.append(f"{r.get('marked', '?')} mark(s) for {ln.arg or o.get('pattern') or o.get('regex') or 'area'}")
            if k in ("text", "pattern", "regex"):
                t = Target(ln, args.get("pages"))
                self.scrub(t)
                if t.pages:  # only those pages: prove it now, while their numbers still hold
                    for mine, found in zip(self.left, self.audit_target(doc, t)):
                        mine += [x for x in found if x not in mine]
                else:
                    self.targets.append(t)
        elif w == "sanitize":
            args = {"doc": doc}
            if d["categories"]:
                args["categories"] = d["categories"]
            r = e("doc_remove_hidden", **args)
            self.notes.append(f"{ln.where}: removed {r.get('removed', '?')} hidden item(s)")
        elif w == "ocr":
            args = {"doc": doc, **pages}
            if d.get("force"):
                args["force_ocr"] = True
            if d.get("dpi"):
                args["dpi"] = d["dpi"]
            if d.get("clean"):
                args.update(deskew=True, denoise=True)
            r = e("ocr_recognize", **args)
            n = r.get("words", 0)
            self.notes.append(f"{ln.where}: OCR read {n} word(s)" + ("" if n else
                              " - nothing: pages that already have text are skipped (force=true redoes them)"))
        elif w == "password":
            args = {"doc": doc}
            if d.get("open"):
                args["open_password"] = d["open"]
            if d.get("owner") is not None:
                args["permissions_password"] = d["owner"]
            if "printing" in o:
                args["printing"] = str(o["printing"])
            if d.get("copy") is not None:
                args["copy"] = d["copy"]
            if "changes" in o:
                args["changes"] = str(o["changes"])
            e("doc_protect", **args)
            self.protected(args)
        elif w == "unlock":
            e("doc_unprotect", doc=doc)
            self.unprotected()
        elif w in ("title", "author", "subject", "keywords"):
            e("doc_set_info", doc=doc, key=w.capitalize(), value=ln.arg)
        elif w == "pdfa":
            r = e("pdfa_convert", doc=doc, level=d["level"])
            left = [i.get("message") for i in r.get("issues", [])]
            self.notes.append(f"{ln.where}: declares PDF/A-{d['level']}" + (
                "; NOT compliant: " + "; ".join(left) if left else ", compliant"))
        elif w == "step":
            s = d["step"]
            args = dict(s["params"])
            if "doc" in tools()[s["id"]]["schema"].get("properties", {}) and "doc" not in args:
                args["doc"] = doc
            r = e(s["id"], **args)
            if s["id"] == "doc_protect":  # as a password line: the save checks it, split parts get it
                self.protected(args)
            elif s["id"] == "doc_unprotect":
                self.unprotected()
            short = json.dumps(r)
            self.notes.append(f"{ln.where}: {s['id']} -> {short[:300]}{'...' if len(short) > 300 else ''}")
        # dpi, quality, compress, split, digital: done when saving

    # --- saving by OUT's ending ---

    def save(self, dst: Path, first_name: str) -> list[Path]:
        e, doc, oo = self.eng, self.doc, self.plan.out_opts
        ext = dst.suffix.lower()
        part = dst.with_name(f".{dst.stem}.part{ext}")
        moves: list[tuple[Path, Path]] = []  # (written in the scratch folder, where it goes): moved when all are ready
        try:
            if ext == ".pdf" and "split" in oo:
                sp = oo["split"].data
                args = {"doc": doc, "out_dir": str(self.tmp / "split")}
                for k in ("every", "before", "bookmarks", "max_mb"):
                    if sp.get(k) is not None:
                        args[k] = sp[k]
                files = [Path(f["path"]) for f in e("doc_split", **args).get("files", [])]
                for i, f in enumerate(files, 1):
                    if self.protect:  # doc_split writes the parts without the password: protect each one
                        n = e("doc_open", path=str(f))["doc"]
                        e("doc_protect", doc=n, **self.protect)
                        f = self.tmp / f"locked-{i}.pdf"
                        e("doc_save", doc=n, path=str(f), full=True)
                        e("doc_close", doc=n, discard_changes=True)
                    moves.append((f, dst.with_name(f"{dst.stem}-{i}.pdf")))
            elif ext == ".pdf":
                comp, dig = oo.get("compress"), oo.get("digital")
                src = doc
                if comp is not None:
                    c = comp.data
                    args = {"doc": doc, "path": str(part if dig is None else self.tmp / "small.pdf")}
                    if c.get("mobile"):
                        args["preset"] = "mobile"
                    if c.get("quality") or c.get("ppi"):
                        img = {"downsample": True, "compression": "jpeg"}
                        if c.get("ppi"):
                            img.update(ppi=c["ppi"], above_ppi=c["ppi"] * 1.5)
                        if c.get("quality"):
                            img["quality"] = c["quality"]
                        args.update(color=img, gray=dict(img))
                    if c.get("target"):
                        args["target_bytes"] = c["target"]
                    r = e("doc_optimize", **args)
                    self.compressed = r
                    if dig is not None:
                        src = e("doc_open", path=args["path"], **({"password": self.passwords["open"]}
                                                                   if "open" in self.passwords else {}))["doc"]
                if dig is not None:
                    self.sign(dig, src, part)
                elif comp is None:
                    e("doc_save", doc=doc, path=str(part), full=True, flatten_fill_sign=self.signed_marks)
                moves.append((part, dst))
            elif ext in IMAGE_OUT:
                folder = self.tmp / "pages"
                args = {"doc": doc, "folder": str(folder), "format": IMAGE_OUT[ext], "dpi": self.plan.out_opts.get("dpi") or 150}
                if self.plan.out_opts.get("quality") and IMAGE_OUT[ext] == "jpeg":
                    args["quality"] = int(self.plan.out_opts["quality"])
                files = [Path(f) for f in e("doc_export_images", **args).get("files", [])]
                if len(files) == 1:
                    moves.append((files[0], dst))
                else:
                    for f in files:
                        n = re.search(r"_page_(\d+)\.\w+$", f.name).group(1)
                        moves.append((f, dst.with_name(f"{dst.stem}-{n}{ext}")))
            elif ext == ".txt":
                e("doc_export_text", doc=doc, path=str(part))
                moves.append((part, dst))
            else:
                e("doc_export_office", doc=doc, path=str(part))
                moves.append((part, dst))
            for src, _ in moves:
                if not src.exists():
                    raise Failed(f"PdfCraft reported success but wrote no {src.name}")
                if ext == ".pdf" and (self.protect or self.locked_input):
                    self.check_protected(src)
            self.guard([d for _, d in moves])  # every name, before the first file is moved there
        except SystemExit:
            part.unlink(missing_ok=True)
            raise
        except Failed as err:
            print(f"FAILED while saving {dst.name}: {err}")
            print("nothing was saved.")
            self.eng.close()
            part.unlink(missing_ok=True)
            sys.exit(1)
        for src, d in moves:
            shutil.move(str(src), str(d))  # the state folder may be on another disk than OUT
        return [d for _, d in moves]

    def check_protected(self, f: Path) -> None:
        """A file that should be protected really is: it won't open without its open password, or (with only
        owner=) opens marked protected. Anything else stops the job before it is saved."""
        try:
            r = self.eng("doc_open", path=str(f))
        except Failed as err:
            if "password" in str(err).lower() and (not self.protect or "open_password" in self.protect):
                return
            raise
        self.eng("doc_close", doc=r["doc"], discard_changes=True)
        if not r.get("encrypted") or (self.protect and "open_password" in self.protect):
            raise Failed("the result would open without its password, so it is not saved")

    def sign(self, ln: Line, src: int, part: Path) -> None:
        d, o = ln.data, ln.opts
        args = {"doc": src, "id": str(d["id"]), "password": d["password"], "out": str(part)}
        if "field" in o:
            args["field"] = str(o["field"])
        elif d.get("page"):
            x, y = self.place(ln, (200, 50)) if not d.get("at") else d["at"]
            args.update(page=d["page"], rect=[x, y, x + 200, y + 50])
        for k in ("reason", "location"):
            if k in o:
                args[k] = raw_value(o, k)
        if d.get("certify"):
            args["certify"] = "form_fill"
        r = self.eng("sign_document", **args)
        sig = r.get("signature", {})
        self.notes.append(f"{ln.where}: digitally signed by {sig.get('certificate', {}).get('name', '?')} "
                          f"({sig.get('algorithm', '')})")

    def facts(self, made: list[Path]) -> None:
        e = self.eng
        first = made[0]
        if first.suffix.lower() == ".pdf":
            for f in made:
                args = {"path": str(f)}
                pw = self.passwords.get("owner") or self.passwords.get("open")
                if pw:
                    args["password"] = pw
                r = e("doc_open", **args)
                extra = []
                if r.get("encrypted"):
                    extra.append("password-protected")
                if self.redacted:
                    extra.append(self.audit(r["doc"]))
                if getattr(self, "compressed", None):
                    c = self.compressed
                    before, after = c.get("bytes_before", 0), c.get("bytes_after", 0)
                    extra.append(f"compressed {before // 1024} KB -> {after // 1024} KB" if after < before else
                                 "compress found nothing to make smaller")
                    if c.get("target_reached") is False:
                        extra.append("target size NOT reached")
                e("doc_close", doc=r["doc"], discard_changes=True)
                print(f"saved {f} ({r['pages']} page(s), {kb(f)}{''.join(', ' + x for x in extra)})")
        else:
            for f in made:
                print(f"saved {f} ({kb(f)})")
        if self.redacted:
            print("redacted: " + "; ".join(self.redacted))
        for n in self.notes:
            print("  " + n)


def kb(p: Path) -> str:
    n = p.stat().st_size
    return f"{n // 1024} KB" if n >= 10240 else f"{n / 1024:.1f} KB"


def cmd_make(out: str, plan_arg: str, first: str | None = None, password: str | None = None) -> None:
    text, base = read_plan_text(plan_arg, words=set(USAGE) | set(ALIASES))
    inputs = []
    if first:
        try:
            inputs.append(resolve(first, Path.cwd(), "IN"))
        except Failed as e:
            fail(str(e))
    for where, raw in plan_lines(text):  # a quick first look; every input is checked again after load
        head, _, rest = raw.partition(" ")
        word = ALIASES.get(head.lower(), head.lower())
        opts, name = settings(" " + rest)
        names = [unquote(name.strip())] if word in ("open", "add", "image") else []
        if word in ("watermark", "background", "stamp", "sign", "digital"):
            names += [str(opts[k]) for k in ("image", "id") if k in opts]
        for n in names:
            p = Path(os.path.expanduser(n))
            p = p if p.is_absolute() else (base / p if (base / p).exists() else Path.cwd() / p)
            inputs.append(p.resolve())
    dst = out_path(out, inputs, KINDS)
    plan, eng = load(text, base, first, password, dst.suffix.lower())
    job = Job(plan, eng)
    job.guard(planned_targets(plan, dst))  # every file it will write, before anything is written
    job.run()
    made = job.save(dst, dst.stem)
    job.facts(made)
    eng.close()
    shutil.rmtree(job.tmp, ignore_errors=True)


def plan_inputs(plan: Plan) -> list[Path]:
    """Every file the plan reads: open/add files, pictures (image lines, image= settings), digital IDs and
    the existing files step lines read."""
    return [p for ln in plan.lines for p in (ln.data.get("file"), ln.data.get("id")) if isinstance(p, Path)] + \
        plan.step_reads


def planned_targets(plan: Plan, dst: Path) -> list[Path]:
    """The files saving will write, as far as the plan tells (split size=/bookmarks= parts are counted only
    once split, and checked then, still before the first is saved)."""
    ext, n = dst.suffix.lower(), None if plan.sizes is None else len(plan.sizes)
    split = plan.out_opts.get("split")
    if split is not None:
        sp, k = split.data, None
        if n is not None and sp.get("every"):
            k = -(-n // sp["every"])
        elif n is not None and sp.get("before") is not None:
            k = len({b for b in sp["before"] if 1 < b <= n}) + 1
        return [dst.with_name(f"{dst.stem}-{i}.pdf") for i in range(1, (k or 0) + 1)]
    if ext in IMAGE_OUT and n != 1:
        return [dst.with_name(f"{dst.stem}-{i}{ext}") for i in range(1, (n or 0) + 1)] or [dst]
    return [dst]


def cmd_check(plan_arg: str) -> None:
    text, base = read_plan_text(plan_arg, words=set(USAGE) | set(ALIASES))
    plan, eng = load(text, base)
    eng.close()
    n = "?" if plan.sizes is None else len(plan.sizes)
    print(f"ok: {len(plan.lines)} line(s), nothing wrong found; the result will have {n} page(s)")


# ---------- reading PDFs ----------

def open_file(eng: Engine, name: str, password: str | None) -> tuple[Path, dict]:
    try:
        p = resolve(name, Path.cwd(), "FILE")
    except Failed as e:
        fail(str(e))
    args = {"path": str(p)}
    if password:
        args["password"] = password
    try:
        return p, eng("doc_open", **args)
    except Failed as e:
        eng.close()
        if "password" in str(e).lower():
            fail(f"{p.name} is password-protected: add --password PW" if not password else f"{p.name}: wrong password ({e})")
        fail(f"{p.name}: {e}")


def cmd_info(name: str, password: str | None) -> None:
    eng = Engine()
    p, doc = open_file(eng, name, password)
    n = doc["doc"]
    info = eng("doc_info", doc=n)
    pages = info.get("pages", [])
    sizes = [shown(pg) for pg in pages]
    paper = next((k for k, v in PAPER.items() if sizes and abs(v[0] - sizes[0][0]) < 2 and abs(v[1] - sizes[0][1]) < 2), "")
    print(f"{p.name}: {len(pages)} page(s), {fmt(sizes[0][0])}x{fmt(sizes[0][1])} points"
          f"{' (' + paper.capitalize() + ')' if paper else ''}, PDF {info.get('pdf_version')}, {kb(p)}")
    odd = [f"{pg['page']}: {fmt(s[0])}x{fmt(s[1])}{' turned ' + str(pg['rotation']) if pg.get('rotation') else ''}"
           for pg, s in zip(pages, sizes) if s != sizes[0] or pg.get("rotation")]
    if odd:
        print("  other page sizes: " + "; ".join(odd[:20]))
    labels = [pg.get("label") for pg in pages]
    if labels != [str(i) for i in range(1, len(pages) + 1)]:
        print("  page labels: " + ", ".join(map(str, labels[:30])))
    meta = [f"{k}: {info.get(k)}" for k in ("title", "author", "subject", "keywords") if info.get(k)]
    print("  " + (" | ".join(meta) if meta else "no title or author"))
    sec = info.get("security") or {}
    if sec.get("protected"):
        rules = [f"{k} {'no' if v is False else v}" for k, v in sec.items()
                 if k in ("printing", "copy", "modify", "annotate", "fill_forms") and v not in (True, "high")]
        print(f"  password-protected ({sec.get('method', '?')})" + (": " + ", ".join(rules) if rules else ""))
    else:
        print("  no password")
    try:
        words = eng("text_word_count", doc=n)
        wc = (words.get("total") or {}).get("words")
    except Failed:
        wc = None
    if wc is not None:
        print(f"  text: {wc} word(s)" + ("  (no text: a scan? add an ocr line)" if not wc else ""))
    if info.get("outline"):
        print(f"  bookmarks: " + ", ".join(f"{b.get('title')} (p{b.get('page')})" for b in info["outline"][:15]))
    sigs = eng("sign_list", doc=n)
    signed = {s.get("field") for s in sigs.get("signatures", []) if s.get("signed")}
    if info.get("fields"):
        print(f"  form fields ({len(info['fields'])}):")
        for f in eng("form_fields", doc=n).get("fields", [])[:60]:
            if f.get("type") == "signature":
                print(f"    {f['name']} (signature, page {f.get('page')}) = {'signed' if f['name'] in signed else 'empty'}")
                continue
            opts = field_options(f) if f.get("type") in ("combo", "list", "radio") else []
            print(f"    {f['name']} ({f.get('type')}{': ' + '|'.join(map(str, opts)) if opts else ''}, page {f.get('page')})"
                  f" = {json.dumps(f.get('value'))}")
    comments = eng("comment_list", doc=n).get("comments", [])
    if comments:
        print(f"  comments ({len(comments)}): " + "; ".join(
            f"p{c.get('page')} {c.get('type')}" + (f" \"{c['contents'][:40]}\"" if c.get("contents") else "") for c in comments[:20]))
    for s in sigs.get("signatures", []):
        if not s.get("signed"):
            print(f"  empty signature field: {s.get('field')} (page {s.get('page')})")
            continue
        cert = s.get("certificate") or {}
        print(f"  signature: {cert.get('name') or s.get('signer')}, field {s.get('field')}, {s.get('status')}"
              f"{' (self-signed)' if cert.get('self_signed') else ''}: {s.get('summary', '')}")
    try:
        pa = eng("pdfa_verify", doc=n)
        dec = (pa.get("declared") or {}).get("pdfa")
        print(f"  PDF/A: {dec or 'not declared'}" + (", compliant" if pa.get("compliant") and dec else
                                                      f", not compliant ({len(pa.get('issues', []))} issue(s))" if dec else ""))
    except Failed:
        pass
    fonts = [f"{f['name']}{'' if f.get('embedded') else ' (not embedded)'}" for f in info.get("fonts", [])]
    if fonts:
        print("  fonts: " + ", ".join(fonts[:10]))
    if info.get("attachments"):
        print(f"  attachments: {len(info['attachments'])}")
    eng.close()


def cmd_text(name: str, page: str | None, password: str | None) -> None:
    eng = Engine()
    p, doc = open_file(eng, name, password)
    args = {"doc": doc["doc"]}
    if page:
        if not page.isdigit():
            eng.close()
            fail("PAGE is a page number")
        args["pages"] = [int(page)]
    try:
        res = eng("text_extract", **args)
    except Failed as e:
        eng.close()
        fail(f"{e}" + ("; add --password OWNER_PASSWORD" if "password" in str(e).lower() else ""))
    eng.close()
    for pg in res.get("pages", []):
        t = pg.get("text", "").strip()
        print(f"--- page {pg['page']} ---")
        print(t if t else "(no text on this page)")


def thumbs(name: str, password: str | None, pages: list[int] | None, dpi_for) -> tuple[Path, list]:
    eng = Engine()
    if Path(name).suffix.lower() in PICTURES:  # a saved page picture: look at it as a one-page PDF
        try:
            p = resolve(name, Path.cwd(), "FILE")
            doc = eng("doc_create", **{"from": "images", "paths": [str(p)], "dpi": 72})
        except Failed as e:
            eng.close()
            fail(str(e))
    else:
        p, doc = open_file(eng, name, password)
    n = doc["doc"]
    info = eng("doc_info", doc=n)
    count = len(info.get("pages", []))
    want = pages or list(range(1, min(count, 24) + 1))
    out = []
    for pg in want:
        if pg < 1 or pg > count:
            eng.close()
            fail(f"page {pg} is past the end ({p.name} has {count} page(s))")
        size = shown(info["pages"][pg - 1])
        out.append((pg, size, decode_png(eng.render(n, pg, dpi_for(size)))))
    eng.close()
    return p, out


def cmd_look(name: str, pages: list[str], password: str | None) -> None:
    sel = [int(x) for x in pages if x.isdigit()] or None
    p, pics = thumbs(name, password, sel, lambda s: max(18.0, min(72.0, 72 * 300 / max(s))))
    for pg, size, (w, h, px) in pics:
        ink = sum(1 for c in px if sum(c) < 600) / len(px) * 100
        unit = "px" if p.suffix.lower() in PICTURES else "pt"
        describe(f"{p.name} page {pg} ({fmt(size[0])}x{fmt(size[1])} {unit}, ink {ink:.0f}%)", w, h, px)
        print("  ink by area: " + " / ".join("  ".join(f"{v:.0f}%" for v in row) for row in ink_grid(w, h, px))
              + "   (rows top to bottom, left to right)")


def ink_grid(w: int, h: int, px: list) -> list[list[float]]:
    """Share of dark-ish (inked) pixels in each cell of a 3x3 grid, in percent."""
    grid = []
    for gy in range(3):
        row = []
        for gx in range(3):
            cell = [px[y * w + x] for y in range(gy * h // 3, (gy + 1) * h // 3) for x in range(gx * w // 3, (gx + 1) * w // 3)]
            row.append(100 * sum(1 for c in cell if sum(c) < 600) / max(1, len(cell)))
        grid.append(row)
    return grid


def cmd_sheet(name: str, out: str, password: str | None) -> None:
    try:
        inp = resolve(name, Path.cwd(), "FILE")
    except Failed as e:
        fail(str(e))
    dst = out_path(out, [inp], (".png",))
    p, pics = thumbs(name, password, None, lambda s: 72 * 260 / max(s))
    fw = max(w for _, _, (w, h, px) in pics)
    fh = max(h for _, _, (w, h, px) in pics)
    frames = []
    for _, _, (w, h, px) in pics:  # pad each page onto a grey frame of one size
        canvas = [(60, 60, 60)] * (fw * fh)
        for y in range(h):
            canvas[y * fw:y * fw + w] = px[y * w:(y + 1) * w]
        frames.append((fw, fh, canvas))
    cols = min(6, len(frames))
    W, H, px = sheet(frames, cols)
    dst.write_bytes(encode_png(W, H, px))
    print(f"saved {dst} ({len(frames)} page(s), {cols} per row, left to right, top to bottom)")


def cmd_names() -> None:
    print("stamps (stamp NAME): " + ", ".join(STAMPS))
    print("redact patterns (redact pattern=NAME): " + ", ".join(PATTERNS))
    print("places (where=): " + ", ".join(WHERE) + "; header/footer: left, center, right")
    print("page sizes (blank size=, fit=): " + ", ".join(f"{k} {fmt(v[0])}x{fmt(v[1])}" for k, v in PAPER.items())
          + " (points; 72 = 1 inch)")
    print("field types (field NAME type=): " + ", ".join(FIELD_TYPES))
    print("highlight styles: " + ", ".join(MARK_STYLES))
    print("page label styles (labels 1-4 style=): " + ", ".join(LABEL_STYLES))
    print("sanitize kinds: " + ", ".join(HIDDEN))
    print("fonts: " + ", ".join(FONTS) + "   tokens in header/footer/numbers: {page} {pages} {date}")
    print("password changes=: " + ", ".join(CHANGES) + "   printing=: none, low, high")
    print("OUT endings: " + " ".join(KINDS))


def cmd_newid(name: str, out: str, password: str) -> None:
    dst = out_path(out, [], (".p12", ".pfx"))
    if len(password) < 8:
        fail("the password must have at least 8 characters")
    eng = Engine()
    try:
        r = eng("sign_id_create", name=name, password=password, path=str(dst))
    except Failed as e:
        eng.close()
        fail(str(e))
    eng.close()
    print(f"saved {dst} (self-signed digital ID for {r['certificate']['name']}, valid to {r['certificate']['valid_to']})")
    print(f"use it with: digital id={dst} password=... page=N where=bottom-right")


def cmd_commands(word: str | None) -> None:
    cat = tools()
    rows = [n for n in cat if not word or word.lower() in n.lower() or word.lower() in cat[n]["description"].lower()[:200]]
    if not rows:
        fail(f'no tool matches "{word}"; run commands with no word to list all')
    for n in rows:
        mark = "  (not in steps: OUT decides)" if n in NO_STEP else ""
        print(f"{n:32} {cat[n]['description'][:90].split('. ')[0]}{mark}")


def cmd_params(name: str) -> None:
    cat = tools()
    if name not in cat:
        fail(f'no tool "{name}"{did_you_mean(name, cat)}')
    t = cat[name]
    print(f"{name}: {t['description'][:600]}")
    s = t["schema"]
    for k, v in s.get("properties", {}).items():
        typ = "|".join(map(str, v["enum"])) if "enum" in v else v.get("type", "?")
        if isinstance(typ, list):
            typ = "/".join(typ)
        if v.get("type") == "array" and isinstance(v.get("items"), dict):
            it = v["items"]
            typ = "[" + ("|".join(map(str, it["enum"])) if "enum" in it else str(it.get("type", "?"))) + "]"
        rng = "".join(f" {b}={fmt(v[b])}" for b in ("minimum", "maximum") if b in v)
        req = " (needed)" if k in s.get("required", []) else ""
        desc = (v.get("description") or "")[:100]
        print(f"  {k}: {typ}{rng}{req}{'  ' + desc if desc else ''}")
    if name not in NO_STEP:
        print(f"use: step {name} key=value ...   (doc= is filled in; lists as [1,2], text as words)")


# ---------- the open app ----------

def state() -> dict:
    try:
        return json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        return {}


def port_open(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return True
    except OSError:
        return False


def ui(method: str, *kv: str, out: str | None = None) -> dict:
    st = state()
    if not st.get("port") or not port_open(st["port"]):
        fail("the app is not started: run pdfcraft-lite start")
    args = ["ui", "--control", str(st["port"]), "--control-token-file", str(STATE / "control.token"), method, *kv]
    if out:
        args += ["--out", out]
    try:
        res = APP.cli(*args, timeout=60)
    except Failed as e:
        fail(f"{e} (is the app still open? run start)")
    try:
        return json.loads(res)
    except json.JSONDecodeError:
        return {"text": res.strip()}


def cmd_start(file: str | None, port: int) -> None:
    st = state()
    if st.get("port") and port_open(st["port"]):
        print(f"already running on port {st['port']}")
        return
    if port_open(port):
        fail(f"port {port} is busy: pick another with --port N")
    extra = []
    if file:
        try:
            extra.append(str(resolve(file, Path.cwd(), "FILE")))
        except Failed as e:
            fail(str(e))
    STATE.mkdir(parents=True, exist_ok=True)
    tok = STATE / "control.token"
    old = os.umask(0o077)
    tok.write_text(os.urandom(32).hex())
    os.umask(old)
    log = open(STATE / "app.log", "w")
    run = APP.launch("--new-window", "--control", str(port), "--control-token-file", tok, *extra, gui=True)
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            **detached())
    for _ in range(90):
        if port_open(port):
            (STATE / "state.json").write_text(json.dumps({"port": port, "pid": proc.pid, "source": extra[0] if extra else None}))
            print(f"PdfCraft is open, remote control on port {port}")
            return
        if proc.poll() is not None:
            fail(f"PdfCraft stopped at once; see {STATE / 'app.log'}")
        time.sleep(0.5)
    fail(f"PdfCraft did not start in 45 s; see {STATE / 'app.log'}")


def cmd_show(arg: str) -> None:
    st = state()
    if not st.get("port") or not port_open(st["port"]):
        fail("the app is not started: run pdfcraft-lite start")
    p = Path(arg).expanduser()
    if p.suffix.lower() == ".pdf" and p.is_file():
        r = ui("ui.open", f"path={p.resolve()}")
        print(f"showing {p.resolve()}" if r.get("accepted") else f"the app said: {json.dumps(r)}")
        return
    text, base = read_plan_text(arg, words=set(USAGE) | set(ALIASES))
    has_source = any(ALIASES.get(r.split(" ")[0].lower(), r.split(" ")[0].lower()) in ("open", "blank")
                     for _, r in plan_lines(text))
    first = None if has_source else st.get("source")
    if not has_source and not first:
        fail("the plan opens no file and the app was started without one: add an open FILE line")
    n = int(st.get("previews", 0)) + 1
    prev = STATE / f"preview-{n}.pdf"
    plan, eng = load(text, base, first, out_ext=".pdf")
    job = Job(plan, eng)
    job.run()
    made = job.save(prev, prev.stem)
    eng.close()
    st.update(previews=n, last=str(made[0]))
    (STATE / "state.json").write_text(json.dumps(st))
    ui("ui.open", f"path={made[0]}")
    print(f"showing the result ({made[0].name}); keep it with: pdfcraft-lite save OUT.pdf")


def do_refusal(ident: str, params: dict, entry: dict | None = None) -> str | None:
    """Why a menu command for `do` may write or change a file (None: it doesn't): its tool is one a step
    may not use, or lite.step_files says so from its id, label and settings."""
    tool = (entry or {}).get("tool")
    if (tool in NO_STEP and tool not in ("doc_open", "doc_close", "doc_create", "doc_open_revision")) or \
            tool in WRAPPERS:  # opening or closing a window in the app writes no file
        return f"it runs {tool}, which writes files"
    if tool in STEP_WRITES:
        return STEP_WRITES[tool]
    label = (entry or {}).get("label")
    return step_files(ident, params, label if isinstance(label, str) else None).writes


def cmd_do(ident: str, rest: list[str]) -> None:
    params, left = settings(" " + " ".join(rest))
    if left.strip():
        fail(f'"{left.strip()}" is not key=value: write do ID key=value ...')

    def refuse(why: str) -> None:
        fail(f'not running "{ident}": {why}; save files with pdfcraft-lite save OUT (or make/edit), '
             "and no other file is changed")
    if why := do_refusal(ident, params):  # by its name, before the app is asked
        refuse(why)
    cmds = {c["id"]: c for c in ui("ui.commands").get("commands", [])}
    if ident not in cmds:
        fail(f'no menu command "{ident}"{did_you_mean(ident, cmds)}; for edits write a plan and use show PLAN')
    if why := do_refusal(ident, params, cmds[ident]):
        refuse(why)
    r = ui("ui.command", f"id={ident}", *rest)
    print(json.dumps(r)[:500])


def cmd_save(out: str) -> None:
    st = state()
    last = st.get("last")
    if not last or not Path(last).exists():
        fail("nothing to save yet: show PLAN first (save keeps what show PLAN made)")
    dst = out_path(out, [], (".pdf",))
    shutil.copyfile(last, dst)
    print(f"saved {dst} ({kb(dst)})")


def cmd_quit() -> None:
    st = state()
    if not st.get("pid"):
        fail("no app was started by pdfcraft-lite")
    try:
        end_process(st["pid"])
    except (ProcessLookupError, PermissionError):
        pass
    (STATE / "state.json").unlink(missing_ok=True)
    print("closed")


def read_password_file(name: str) -> str:
    """The password on a file's first line (its line ending taken off): kept out of ps and shell history."""
    try:
        lines = Path(name).expanduser().read_text().splitlines()
    except (OSError, UnicodeDecodeError) as e:
        fail(f"can't read --password-file {name}: {getattr(e, 'strerror', None) or e}")
    if not lines or not lines[0]:
        fail(f"--password-file {name} is empty: put the password on its first line")
    return lines[0]


def take(args: list[str], flag: str) -> str | None:
    if flag in args:
        i = args.index(flag)
        if i + 1 >= len(args):
            fail(f"{flag} needs a value")
        v = args[i + 1]
        del args[i:i + 2]
        return v
    return None


def main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return
    cmd, args = argv[0], list(argv[1:])
    need = {"make": 2, "edit": 3, "check": 1, "info": 1, "text": 1, "look": 1, "sheet": 2, "names": 0, "newid": 2,
            "commands": 0, "params": 1, "start": 0, "show": 1, "do": 1, "save": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run pdfcraft-lite with no arguments for help')
    password, given = take(args, "--password"), True
    pw_file = take(args, "--password-file")
    if password is None and pw_file is not None:
        password = read_password_file(pw_file)
    elif password is None and os.environ.get(PASSWORD_ENV):
        password, given = os.environ[PASSWORD_ENV], False  # set for the shell: only for a protected PDF
    if password is not None:
        secret(password)
    port = take(args, "--port")
    if port is not None and not port.isdigit():
        fail("--port needs a number")
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run pdfcraft-lite with no arguments for help")
    if cmd == "make":
        args = plan_and_out(args, plan_first=False)  # either order works
    if cmd == "edit" and not given and Path(args[0]).suffix.lower() != ".pdf":
        password = None
    if cmd == "newid":
        if len(args) < 3 and password is None:
            fail("newid needs the ID's password: put it on the first line of a file and add --password-file FILE "
                 f"(or set {PASSWORD_ENV}, or give it as the third word)")
        args = args[:2] + [args[2] if len(args) > 2 else password]
        secret(args[2])
    try:
        {"make": lambda: cmd_make(args[0], args[1]),
         "edit": lambda: cmd_make(args[1], args[2], first=args[0], password=password),
         "check": lambda: cmd_check(args[0]), "info": lambda: cmd_info(args[0], password),
         "text": lambda: cmd_text(args[0], args[1] if len(args) > 1 else None, password),
         "look": lambda: cmd_look(args[0], args[1:], password), "sheet": lambda: cmd_sheet(args[0], args[1], password),
         "names": cmd_names, "newid": lambda: cmd_newid(*args[:3]),
         "commands": lambda: cmd_commands(args[0] if args else None), "params": lambda: cmd_params(args[0]),
         "start": lambda: cmd_start(args[0] if args else None, int(port or LIVE_PORT)),
         "show": lambda: cmd_show(args[0]), "do": lambda: cmd_do(args[0], args[1:]),
         "save": lambda: cmd_save(args[0]), "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(hide(str(e)))


if __name__ == "__main__":
    main(sys.argv[1:])
