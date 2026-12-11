#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a gridcraft/
# app: GridCraft 0.20.0 (fc9fd456b)
"""gridcraft-lite: spreadsheets with GridCraft (ArtCraft's Excel) from plain plan lines.

A plan is lines like `row Item, Qty, Price`, `formula D2:D9 =B2*C2`, `format C2:D9 currency`,
`chart A1:B9 type=column`; `make`/`edit` check every line against GridCraft's own command and
function lists, run them in one headless GridCraft, read the results back (formula errors, `expect`
lines) and save OUT by its ending. Run with no arguments for help. Standard library only; lite.py
sits next to this file.
"""
from __future__ import annotations

import csv
import io
import json
import math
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
from lite import detached, end_process, WINDOWS  # noqa: E402
from lite import plan_and_out  # noqa: E402
from lite import (App, Failed, Problems, check_steps, did_you_mean, fail, fmt, guard_outputs, out_path,  # noqa: E402
                  parse_step, plan_lines, read_plan_text, report, resolve, step_files, value)

APP = App("ai.storyteller.gridcraft", "gridcraft-cli")
STATE = Path(os.environ.get("GRIDCRAFT_LITE_STATE") or Path.home() / ".cache" / "gridcraft-lite")
LIVE_PORT = 7967  # not GridCraft's usual 7979, so the user's own open app is never driven
OUTS = (".xlsx", ".csv", ".tsv", ".json", ".html", ".pdf", ".png", ".svg")
INS = (".xlsx", ".xlsm", ".xltx", ".xltm", ".xls", ".xlt", ".xlsb", ".ods", ".slk", ".csv", ".tsv", ".txt",
       ".html", ".htm")
MAX_READ = 300_000
APP_VERSION = "0.20.0"  # the GridCraft these traps were met in  # cells: bigger sheets are not read back after a job

# ---------- names a plan can use ----------

FORMATS = {  # format NAME -> a number-format code ({d} = decimals, {s} = currency symbol)
    "general": "General", "number": "#,##0{d}", "integer": "#,##0", "whole": "#,##0",
    "currency": "{s}#,##0{d}", "money": "{s}#,##0{d}", "percent": "0{d}%", "percentage": "0{d}%",
    "date": "yyyy-mm-dd", "short-date": "m/d/yyyy", "long-date": "dddd, mmmm d, yyyy", "time": "h:mm",
    "datetime": "yyyy-mm-dd h:mm", "text": "@", "scientific": "0{d}E+00", "fraction": "# ?/?",
    "accounting": None, "comma": None,
}
DECIMALS = {"number": 2, "currency": 2, "money": 2, "percent": 0, "percentage": 0, "scientific": 2,
            "accounting": 2, "comma": 2}
CHARTS = ("column", "bar", "line", "pie", "doughnut", "area", "scatter", "bubble", "radar", "combo",
          "histogram", "waterfall", "funnel", "treemap", "sunburst", "boxWhisker", "stock")
CHART_ALIASES = {"donut": "doughnut", "box": "boxWhisker", "boxplot": "boxWhisker", "xy": "scatter",
                 "columns": "column", "bars": "bar", "lines": "line", "boxwhisker": "boxWhisker"}
PALETTE = ["#4472C4", "#ED7D31", "#A5A5A5", "#FFC000", "#5B9BD5", "#70AD47", "#264478", "#9E480E"]
LEGENDS = ("bottom", "top", "left", "right", "none")
TRENDS = ("linear", "exponential", "linearForecast", "movingAverage", "logarithmic", "power", "polynomial")
BORDERS = {"all": "all", "outside": "outside", "thick-outside": "thickOutside", "bottom": "bottom", "top": "top",
           "left": "left", "right": "right", "inside": "inside", "inside-horizontal": "insideHorizontal",
           "inside-vertical": "insideVertical", "thick-bottom": "thickBottom", "double-bottom": "doubleBottom",
           "top-bottom": "topBottom", "none": "none"}
LINE_STYLES = ("thin", "medium", "thick", "dashed", "dotted", "double", "hair")
ICON_SETS = ("3Arrows", "3ArrowsGray", "3Flags", "3TrafficLights1", "3TrafficLights2", "3Signs", "3Symbols",
             "3Symbols2", "3Stars", "3Triangles", "4Arrows", "4ArrowsGray", "4RedToBlack", "4Rating",
             "4TrafficLights", "5Arrows", "5ArrowsGray", "5Rating", "5Quarters", "5Boxes")
OPS = {">": "greaterThan", ">=": "greaterThanOrEqual", "<": "lessThan", "<=": "lessThanOrEqual", "=": "equal",
       "<>": "notEqual", "!=": "notEqual"}
PERIODS = {"today": "today", "yesterday": "yesterday", "tomorrow": "tomorrow", "last-7-days": "last7Days",
           "this-week": "thisWeek", "last-week": "lastWeek", "next-week": "nextWeek", "this-month": "thisMonth",
           "last-month": "lastMonth", "next-month": "nextMonth"}
FUNCS = ("sum", "count", "average", "max", "min", "product", "countNumbers", "distinctCount", "stdDev", "var")
TOTAL_FUNCS = ("sum", "average", "count", "min", "max", "percentTotal", "runningTotal")
PAPERS = ("Letter", "Legal", "A4", "A3", "A5", "Tabloid", "Executive", "Ledger")
VALIDATE = {"whole": "whole", "decimal": "decimal", "number": "decimal", "date": "date", "time": "time",
            "length": "textLength"}
COLOR_NAMES = {"red": "#FF0000", "green": "#00B050", "blue": "#0070C0", "yellow": "#FFFF00", "orange": "#FFC000",
               "purple": "#7030A0", "black": "#000000", "white": "#FFFFFF", "grey": "#808080", "gray": "#808080",
               "lightgrey": "#D9D9D9", "lightgray": "#D9D9D9", "lightblue": "#DDEBF7", "lightgreen": "#C6EFCE",
               "lightred": "#FFC7CE", "pink": "#FFC7CE", "lightyellow": "#FFEB9C", "darkblue": "#1F3864",
               "darkgreen": "#006100", "darkred": "#9C0006"}
TABLE_STYLE = re.compile(r"TableStyle(Light([1-9]|1\d|2[01])|Medium([1-9]|1\d|2[0-8])|Dark([1-9]|1[01]))")
STEP_REFUSE = ("file.save", "file.saveAs", "file.saveBytes", "file.exportCsv", "file.exportHtml", "file.exportPdf",
               "file.print", "file.open", "file.close", "file.new", "window.close", "app.quit", "link.open")
STEP_REFUSE_WHY = "OUT's ending decides the file (.xlsx .csv .pdf .png ...)"
READERS = ("pageLayout.background", "insert.picture")  # read their picture; neither the id nor the doc says so
NUMBERISH = re.compile(r"[-+]?[$€£]?(\d[\d,]*\.?\d*|\.\d+)([eE][-+]?\d+)?%?")
STORED_RUNNERS = ("macro.run", "macro.debug", "control.press", "automate.runScript")  # run what the book holds

USAGE = {
    "sheet": "sheet NAME [color=#hex]   (the sheet the next lines work on; added when new)",
    "at": "at A5   (where the next row lines start)",
    "row": "row VALUE, VALUE, =FORMULA, ...   (one row of cells, written below the last one)",
    "cell": "cell B7 VALUE or =FORMULA",
    "formula": "formula D2:D20 =B2*C2   (written for the first cell; references move down/right like a fill)",
    "format": "format RANGE currency|number|integer|percent|date|time|text|accounting|... or a code like "
              "0.0% [decimals=2] [symbol=€]",
    "header": "header RANGE [fill=#DDEBF7] [color=#000000]   (bold, filled, line below)",
    "style": "style RANGE [bold=true] [italic=true] [underline=true] [fill=#hex] [color=#hex] [size=12] "
             "[font=Arial] [align=left|center|right] [valign=top|middle|bottom] [wrap=true]",
    "bold": "bold RANGE",
    "border": "border RANGE [all|outside|thick-outside|bottom|double-bottom|inside|none] [style=thin] [color=#hex]",
    "width": "width A:C 18 (characters), width A:C 120px, or width A:C auto",
    "height": "height 1 30 (points), or height 2:9 auto",
    "freeze": "freeze A2 (rows above and columns left of A2 stay put), freeze top, freeze first-column, "
              "freeze none",
    "merge": "merge A1:D1 [center=false]",
    "hide": "hide C:D (columns) or hide 5:9 (rows)",
    "sort": "sort RANGE by=D [order=desc] [header=true]   (several: by=D desc, B asc)",
    "filter": "filter RANGE [D>100 | A=East,West | A<>West | D top 5 | D bottom 5 | D above-average]",
    "dedupe": "dedupe RANGE [columns=A,C] [header=true]",
    "trim": "trim [RANGE]   (also clean, upper, lower, proper; the whole sheet when no RANGE)",
    "numbers": "numbers RANGE   (numbers stored as text become numbers)",
    "split": "split A2:A50 [by=,|;|space|tab|X] [into=B2]   (the parts go right from into=, default: the column "
             "itself, so its first part replaces it)",
    "replace": "replace RANGE OLD with=NEW [case=true] [whole=true]",
    "highlight": "highlight RANGE >100 | <0 | between 10 and 20 | =Done | contains TEXT | duplicates | unique | "
                 "top 3 | bottom 10% | above-average | below-average | blanks | errors | today | last-7-days | "
                 "formula =$C2>100   [fill=#FFC7CE] [color=#9C0006] [bold=true]",
    "colorscale": "colorscale RANGE [colors=#F8696B,#FFEB84,#63BE7B]   (low to high)",
    "databar": "databar RANGE [color=#638EC6]",
    "icons": "icons RANGE [set=3Arrows]   (sets: gridcraft-lite lists icons)",
    "table": "table RANGE [style=TableStyleMedium2] [name=Sales] [totals=true]",
    "total": "total RANGE [function=sum|average|count|min|max] [direction=columns|rows] [label=Total]   (every "
             "number column of RANGE gets a total under it; the header row is skipped)",
    "chart": "chart RANGE (from the header row) [type=column|bar|line|pie|doughnut|area|scatter|...] [title=TEXT] [at=H2] "
             "[legend=bottom] [labels=true] [stacked=true|percent] [colors=#hex,#hex|theme] [xtitle=] [ytitle=] "
             "[trend=linear] [width=480] [height=288]",
    "pivot": "pivot SOURCE rows=FIELD[,FIELD] values=FIELD[,FIELD] [columns=FIELD] [func=sum|count|average|max|min] "
             "[at=new|H3|Summary!A3] [chart=column|bar|pie|...] [title=]",
    "sparkline": "sparkline B2:M2 at=N2 [type=line|column|winloss]",
    "dropdown": "dropdown RANGE Yes,No,Maybe",
    "validate": "validate RANGE whole|decimal|date|time|length [min=] [max=] [message=TEXT]",
    "note": "note B2 TEXT",
    "link": "link B2 https://... [text=TEXT]",
    "name": "name NAME RANGE   (a defined name for formulas: =SUM(NAME))",
    "page": "page [landscape|portrait] [paper=A4] [fit=width|page] [gridlines=true] [repeat=1:1] [area=A1:F40]",
    "expect": "expect CELL VALUE   (after the job, CELL must show VALUE, or the job fails and nothing is saved)",
    "step": "step ID key=value ...   (any GridCraft command: gridcraft-lite commands WORD)",
}
CLEANERS = {"trim": "TRIM({c})", "clean": "TRIM(CLEAN({c}))", "upper": "UPPER({c})", "lower": "LOWER({c})",
            "proper": "PROPER({c})"}
for _w in ("clean", "upper", "lower", "proper"):
    USAGE[_w] = USAGE["trim"]
SETTINGS = {  # every setting a word takes (anything else is reported with did-you-mean)
    "sheet": ("color",), "format": ("decimals", "symbol"), "header": ("fill", "color"),
    "style": ("bold", "italic", "underline", "strike", "fill", "color", "size", "font", "align", "valign", "wrap"),
    "border": ("style", "color"), "merge": ("center",), "sort": ("by", "order", "header"),
    "dedupe": ("columns", "header"), "split": ("by", "into"), "replace": ("with", "case", "whole"),
    "highlight": ("fill", "color", "bold"), "colorscale": ("colors",), "databar": ("color",), "icons": ("set",),
    "table": ("style", "name", "totals"), "total": ("function", "direction", "label"),
    "chart": ("type", "title", "at", "legend", "labels", "stacked", "colors", "xtitle", "ytitle", "trend",
              "width", "height", "markers", "smooth"),
    "pivot": ("rows", "columns", "values", "func", "at", "name", "filters", "chart", "title"), "sparkline": ("at", "type"),
    "validate": ("min", "max", "message"), "link": ("text",),
    "page": ("paper", "fit", "gridlines", "repeat", "area", "header", "footer"),
}
ALL_KEYS = sorted({k for v in SETTINGS.values() for k in v})
HINTS = {  # words models reach for -> what to write instead
    "rows": "write one `row a, b, c` line per row", "data": "write one `row a, b, c` line per row",
    "values": "write one `row a, b, c` line per row", "set": "use cell B2 VALUE", "value": "use cell B2 VALUE",
    "fill": "use style RANGE fill=#hex (background), or formula RANGE =... to fill a formula down",
    "color": "use style RANGE color=#hex (text) or fill=#hex (background)",
    "numberformat": "use format RANGE currency|percent|date|...", "currency": "use format RANGE currency",
    "percent": "use format RANGE percent", "date": "use format RANGE date",
    "italic": "use style RANGE italic=true", "align": "use style RANGE align=center", "wrap": "use style RANGE wrap=true",
    "autofit": "use width A:D auto", "columnwidth": "use width A:D 15", "conditional": "use highlight RANGE RULE",
    "condition": "use highlight RANGE RULE", "cf": "use highlight RANGE RULE", "save": "saving is OUT, not a plan line",
    "export": "saving is OUT's ending (.xlsx .csv .pdf .png ...), not a plan line",
    "rename": "use sheet NAME (the first sheet line names the first sheet)", "newsheet": "use sheet NAME",
    "sum": "use cell B9 =SUM(B2:B8), or total RANGE", "average": "use cell B9 =AVERAGE(B2:B8)",
    "unique": "use dedupe RANGE", "duplicates": "use dedupe RANGE (or highlight RANGE duplicates)",
    "removeduplicates": "use dedupe RANGE", "check": "use expect CELL VALUE", "assert": "use expect CELL VALUE",
    "comment": "use note CELL TEXT", "hyperlink": "use link CELL URL", "validation": "use dropdown or validate",
    "list": "use dropdown RANGE a,b,c", "print": "use page ... and save OUT as .pdf",
    "colour": "use style RANGE color=#hex (text) or fill=#hex (background)", "background": "use style RANGE fill=#hex",
    "textcolumns": "use split RANGE by=,", "texttocolumns": "use split RANGE by=,", "column": "use width / hide / "
    "formula", "font": "use style RANGE font=Arial size=12", "fontsize": "use style RANGE size=12",
}
HELP = """gridcraft-lite: spreadsheets with GridCraft (ArtCraft's Excel), checked before anything runs.

  make OUT PLAN           build a new workbook from the PLAN (a file, or the lines in quotes), save OUT
  edit IN OUT PLAN        open IN (.xlsx .csv .tsv .xls .ods ...), apply the PLAN, save OUT (IN is never changed)
  check PLAN [IN]         report every mistake in a PLAN without running it
  read FILE [RANGE] [--sheet S] [--rows N]   what a workbook holds: sheets, cells as shown, formulas
                          with their values, errors (the check after every job)
  convert IN OUT [--sheet S]   another format (.xlsx .csv .tsv .json .html .pdf; .png/.svg = a chart)
  picture BOOK OUT [--sheet S] [--chart N]   a chart of BOOK as a picture (.png or .svg)
  lists [WHAT]            names a plan can use: formats charts borders icons tables highlight functions
  functions [WORD]        spreadsheet functions with their arguments
  commands [WORD]         GridCraft's commands (for `step` lines)
  params ID               one command's parameters
  start [FILE]            open GridCraft with remote control (its own window)
  show PLAN               apply a PLAN to the workbook open in the started app
  do ID [key=value ...]   run one command in the started app
  save OUT                save the open workbook (by OUT's ending)
  shot OUT.png            a screenshot of the started app's window
  quit                    close the app that start opened

OUT's ending decides the file: .xlsx .csv .tsv .json (rows as records) .html .pdf (every sheet),
.png/.svg (the plan's last chart). An existing OUT is refused unless you add --replace.

Plan lines (one per line; # comments ok):
  sheet Budget            row Item, Qty, Price, Total      formula D2:D9 =B2*C2
  cell D10 =SUM(D2:D9)    header A1:D1                     format C2:D10 currency
  width A:D auto          freeze A2                        chart A1:B9 type=column title=Qty
  highlight D2:D9 >100    sort A1:D9 by=D desc             expect D10 42
  step ID key=value       (any GridCraft command; see: commands WORD)
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


# ---------- what GridCraft offers ----------

_CAT: dict = {}


def _dotless(doc: str) -> str:
    """A command's params doc with `[...]`-style placeholders inside nested brackets taken out, so
    lite.prose_params reads its names (an open-ended `...` at the top level still counts)."""
    out, depth = [], 0
    for ch in doc:
        depth += ch in "{[("
        depth -= ch in "}])"
        out.append("x" if depth >= 2 and ch in ".…" else ch)
    return "".join(out)


def catalog() -> dict:
    if not _CAT:
        try:
            cmds = APP.json("commands", "--json")
            funcs = APP.json("functions", "--json")
        except Failed as e:
            fail(str(e))
        _CAT["docs"] = {c["id"]: c.get("params") or "" for c in cmds}
        _CAT["commands"] = {c["id"]: _dotless(c.get("params") or "") or None for c in cmds}
        _CAT["labels"] = {c["id"]: c.get("label", "") for c in cmds}
        _CAT["functions"] = {f["name"]: f for f in funcs}
    return _CAT


# ---------- cells and ranges ----------

REF = re.compile(r"^(?:(?P<sheet>'(?:[^']|'')+'|[A-Za-z_][\w.]*)!)?(?P<body>[A-Za-z$0-9:]+)$")


def col_num(s: str) -> int:
    n = 0
    for ch in s.upper():
        n = n * 26 + ord(ch) - 64
    return n


def col_name(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def quote_sheet(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z_][\w.]*", name) else "'" + name.replace("'", "''") + "'"


def split_ref(text: str) -> tuple[str | None, str] | None:
    m = REF.match(text.strip())
    if not m:
        return None
    sheet = m.group("sheet")
    if sheet and sheet.startswith("'"):
        sheet = sheet[1:-1].replace("''", "'")
    return sheet, m.group("body").replace("$", "").upper()


def cell_box(body: str):
    """'B2' -> (2, 2, 2, 2); 'A1:D9' -> (1, 1, 4, 9) as (c1, r1, c2, r2); None when not cells."""
    m = re.fullmatch(r"([A-Z]{1,3})(\d+)(?::([A-Z]{1,3})(\d+))?", body)
    if not m:
        return None
    c1, r1 = col_num(m.group(1)), int(m.group(2))
    c2, r2 = (col_num(m.group(3)), int(m.group(4))) if m.group(3) else (c1, r1)
    if not (1 <= c1 <= 16384 and 1 <= c2 <= 16384 and 1 <= r1 <= 1048576 and 1 <= r2 <= 1048576):
        return None
    return min(c1, c2), min(r1, r2), max(c1, c2), max(r1, r2)


def box_text(b) -> str:
    c1, r1, c2, r2 = b
    return f"{col_name(c1)}{r1}" + ("" if (c1, r1) == (c2, r2) else f":{col_name(c2)}{r2}")


# ---------- plan-line helpers ----------

KEY_KV = re.compile(r'\s([a-z][a-z_-]*)=("(?:[^"\\]|\\.)*"|\S+)\s*$')
KEY_LOOSE = re.compile(r'^(.*?)\s([a-z][a-z_-]*)=(\S.*)$')


def peel(line: str, keys) -> tuple[dict, str]:
    """Settings (only the names in `keys`) peeled off the end of a line, and what is left."""
    opts, s = {}, " " + line
    while True:
        m = KEY_KV.search(s)
        if m and m.group(1) in keys:
            opts.setdefault(m.group(1), value(m.group(2)))
            s = s[:m.start()]
            continue
        last = None
        for m2 in re.finditer(r"\s([a-z][a-z_-]*)=", s):  # the last known key= takes the rest of the line
            if m2.group(1) in keys:
                last = m2
        if last:
            v = s[last.end():].strip()
            if m3 := re.search(r"\s([a-z][a-z_-]*)=\S", " " + v):  # a later key= GridCraft-lite doesn't know
                for k2, v2 in re.findall(r"\s([a-z][a-z_-]*)=(\S+)", " " + v[m3.start():]):
                    opts.setdefault(k2, value(v2))
                v = v[:m3.start()].strip()
            opts.setdefault(last.group(1), v[1:-1] if len(v) > 1 and v[0] == v[-1] == '"' else value(v))
            s = s[:last.start()]
            continue
        return opts, s.strip()


def split_cells(text: str) -> list[str]:
    """`a, "b, c", =IF(A1>0,1,2)` -> 3 cells: commas inside quotes or brackets don't split.
    Tabs split instead when the line has any; `| a | b |` (a markdown table row) splits on bars."""
    t = text.strip()
    if t.startswith("|"):
        return [c.strip() for c in t.strip("|").split("|")]
    sep = "\t" if "\t" in t else ","
    out, cur, depth, quote = [], "", 0, False
    for ch in t:
        if ch == '"':
            quote = not quote
        elif not quote and ch in "([{":
            depth += 1
        elif not quote and ch in ")]}":
            depth -= 1
        if ch == sep and not quote and depth <= 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [c.strip() for c in out]


def cell_value(raw: str):
    """A typed cell: '' -> None (empty); "quoted" -> the text inside; anything else as typed."""
    if raw == "":
        return None
    if len(raw) >= 2 and raw[0] == raw[-1] == '"' and not raw.startswith("="):
        return raw[1:-1].replace('""', '"')
    return raw


def color(v, where: str, key: str, chk: Problems):
    if isinstance(v, str) and v.lower() in COLOR_NAMES:
        return COLOR_NAMES[v.lower()]
    if isinstance(v, str) and re.fullmatch(r"#?[0-9a-fA-F]{6}", v):
        return "#" + v.lstrip("#").upper()
    chk.add(where, f"{key} must be a colour like #FFC7CE (or red, green, blue, yellow, orange, grey, lightblue, "
                   f"lightgreen, lightred...), not {json.dumps(v)}")
    return None


def flag(v, where, key, chk) -> bool | None:
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.lower() in ("yes", "no", "on", "off"):
        return v.lower() in ("yes", "on")
    chk.add(where, f"{key} must be true or false, not {json.dumps(v)}")
    return None


def number(v, where, key, chk, low=None, high=None):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        try:
            v = float(str(v))
        except ValueError:
            chk.add(where, f"{key} must be a number, not {json.dumps(v)}")
            return None
    if (low is not None and v < low) or (high is not None and v > high):
        chk.add(where, f"{key} must be from {fmt(low)} to {fmt(high)}, not {fmt(v)}")
        return None
    return int(v) if float(v).is_integer() else v


def check_formula(where: str, text: str, chk: Problems) -> None:
    """Brackets and quotes balanced, every function known to GridCraft (else #NAME?)."""
    body = text[1:]
    if body.count('"') % 2:
        chk.add(where, f"{text}: a \" is not closed")
        return
    bare = re.sub(r'"[^"]*"', '""', body)
    if bare.count("(") != bare.count(")"):
        chk.add(where, f"{text}: {bare.count('(')} ( but {bare.count(')')} )")
    funcs = catalog()["functions"]
    lets = set(re.findall(r"\b(?:LET|LAMBDA)\s*\(\s*([A-Za-z_]\w*)", bare, re.I))
    lets |= {n for n in re.findall(r",\s*([A-Za-z_]\w*)\s*,", bare)}
    for name in re.findall(r"(?<![\w.$!])([A-Za-z_][\w.]*)\s*\(", bare):
        up = name.upper().removeprefix("_XLFN.")
        if up not in funcs and name not in lets and up not in {n.upper() for n in lets}:
            chk.add(where, f'no function "{name}" in GridCraft (the cell would show #NAME?)'
                           f'{did_you_mean(up, funcs)}; list them: gridcraft-lite functions WORD')


# ---------- raw steps ----------

def inner_steps(params):
    """(id, params) of every command a step carries inside it: a macro's steps ({type: command, id,
    params}), a script's commands ({command, params}), at any depth."""
    if isinstance(params, dict):
        if "params" in params:  # a control's own id (control.assign {id: "1", command, params}) is no command
            for ident in (params.get("id"), params.get("command")):
                if isinstance(ident, str) and re.fullmatch(r"[a-z][A-Za-z]*\.[A-Za-z.]+", ident):
                    yield ident, params.get("params")
                    break
        for v in params.values():
            yield from inner_steps(v)
    elif isinstance(params, list):
        for v in params:
            yield from inner_steps(v)


def step_refusal(ident: str, params, inputs: list) -> str | None:
    """Why a raw step must be left out (it saves, opens or writes a file, or carries a step that does),
    or None; the existing files a reading step names are added to inputs, so OUT is never one of them."""
    if ident in STEP_REFUSE or ident.startswith("file.export"):
        return STEP_REFUSE_WHY
    for sub, sub_params in inner_steps(params):
        if why := step_refusal(sub, sub_params, inputs):
            why = why.removesuffix("; only OUT is saved, and no other file is changed").split(" (.xlsx")[0]
            return f'it holds the step "{sub}", which a plan can\'t run ({why})'
    doc = catalog()["commands"].get(ident)
    if ident in READERS:
        doc = "reads a file " + (doc or "")
    files = step_files(ident, params, doc, inputs)
    if files.writes:
        return files.writes + "; only OUT is saved, and no other file is changed"
    inputs.extend(f for f in files.reads if f not in inputs)
    return None


def check_step(s: dict, chk: Problems, inputs: list, runners: list | None = None) -> bool:
    """One raw step: refused when it may write a file, else its id and parameter names checked. A step
    that runs a macro, button or script the workbook holds goes into runners as (where, id, inner id)."""
    if why := step_refusal(s["id"], s["params"], inputs):
        chk.add(s["_where"], f'leave out "{s["id"]}": {why}')
        return False
    check_steps([s], catalog()["commands"], chk, lookup="gridcraft-lite commands WORD", refuse_writes=False)
    if runners is not None:
        for sub in [s["id"]] + [i for i, _ in inner_steps(s["params"])]:
            if sub in STORED_RUNNERS:
                runners.append((s["_where"], s["id"], sub))
    return True


def stored_writers(run, sheets: list[str], active: str | None = None) -> list[str]:
    """The macros and buttons a workbook holds that write files ('macro "M1" (file.exportCsv)'). run(steps)
    runs steps on it and returns their results; active (live) is the sheet to show again afterwards."""
    w = "reading the workbook's macros"
    steps = [{"_where": w, "id": "macro.list", "params": {}}]
    for sh in sheets:  # control.list lists the active sheet's controls
        steps += [{"_where": w, "id": "sheet.activate", "params": {"sheet": sh}},
                  {"_where": w, "id": "control.list", "params": {}}]
    if active and sheets:
        steps.append({"_where": w, "id": "sheet.activate", "params": {"sheet": active}})
    res = run(steps)
    names = [m["name"] for r in res if r.get("command") == "macro.list" for m in r.get("result") or []
             if isinstance(m, dict) and isinstance(m.get("name"), str)]
    bad = []
    got = run([{"_where": w, "id": "macro.get", "params": {"name": n}} for n in names]) if names else []
    for r in got:
        m = r.get("result") or {}
        if r.get("command") == "macro.get" and isinstance(m, dict):
            sub = next((i for i, p in inner_steps(m.get("steps")) if step_refusal(i, p, [])), None)
            if sub:
                bad.append(f'macro "{m.get("name")}" ({sub})')
    for r in res:
        for c in (r.get("result") or []) if r.get("command") == "control.list" else ():
            a = c.get("action") if isinstance(c, dict) else None
            if isinstance(a, dict) and isinstance(a.get("id"), str) and \
                    step_refusal(a["id"], a.get("params") or {}, []):
                bad.append(f'button "{c.get("name")}" ({a["id"]})')
    return bad


def refuse_runners(runners: list, bad: list[str], book: str, then: str = "saved") -> None:
    """Every step that runs a macro, button or script is refused while the workbook holds one that
    writes files: macros run each other and can be renamed, so no single one is safe to run."""
    if not (runners and bad):
        return
    chk = Problems()
    which = (", ".join(bad[:-1]) + " and " + bad[-1]) if len(bad) > 1 else bad[0]
    why = (f'{book} holds {which}, which {"write files" if len(bad) > 1 else "writes a file"}; '
           f"a plan can't run {book}'s macros or buttons while one does")
    for where, ident, sub in runners:
        chk.add(where, f'leave out "{ident}": ' + (why if ident == sub else f'it holds the step "{sub}" ({why})')
                + "; only OUT is saved, and no other file is changed")
    report(chk, then=then)


# ---------- the plan ----------

class Book:
    """What the plan compiler knows of the workbook: sheets, how far each is filled, filters."""

    def __init__(self, sheets: list[dict], active: int = 0, fresh: bool = False) -> None:
        self.sheets = [s["name"] for s in sheets]
        self.extent, self.filters, self.cells = {}, set(), {}
        for s in sheets:
            b = cell_box((s.get("usedRange") or "").replace("$", "")) if s.get("usedRange") else None
            self.extent[s["name"]] = (b[2], b[3]) if b else (0, 0)
            self.cells[s["name"]] = s.get("cells", 0)
            if s.get("autofilter"):
                self.filters.add(s["name"])
        self.current = self.active = self.sheets[active] if self.sheets else "Sheet1"
        self.fresh = fresh  # a new workbook whose Sheet1 nothing has touched yet

    def grow(self, sheet: str, c: int, r: int) -> None:
        oc, orow = self.extent.get(sheet, (0, 0))
        self.extent[sheet] = (max(oc, c), max(orow, r))


class Plan:
    def __init__(self, book: Book, chk: Problems, inputs: list | None = None) -> None:
        self.book, self.chk = book, chk
        self.inputs: list = list(inputs or [])  # the files the job reads (IN, files reading steps name)
        self.runners: list[tuple[str, str, str]] = []  # steps that run the book's macros, buttons, scripts
        self.steps: list[dict] = []
        self.expects: list[tuple[str, str, str, str]] = []  # (where, sheet, cell, wanted)
        self.touched: list[str] = []
        self.written: dict[tuple[str, str], str] = {}  # (sheet, cell) -> the plan line that put a formula there
        self.cursor: dict[str, tuple[int, int]] = {}
        self.chart_sheet: str | None = None
        self.charts = 0
        self.header_width: dict[str, int] = {}
        self.vals: dict[tuple[str, int, int], object] = {}  # (sheet, col, row) -> what a row line typed

    # steps
    def emit(self, where: str, ident: str, **params) -> None:
        b = self.book
        if b.active != b.current:
            self.steps.append({"_where": where, "id": "sheet.activate", "params": {"sheet": b.current}})
            b.active = b.current
        self.steps.append({"_where": where, "id": ident, "params": params})
        if b.current not in self.touched:
            self.touched.append(b.current)
        b.fresh = False

    def rng(self, where: str, text: str, what="range", kind="cells") -> str | None:
        """A range of the current sheet (or Sheet!range); None and a problem when it isn't one."""
        sp = split_ref(text or "")
        if sp:
            sheet, body = sp
            if sheet and sheet not in self.book.sheets:
                self.chk.add(where, f'no sheet "{sheet}"{did_you_mean(sheet, self.book.sheets)}; '
                                    "sheets: " + ", ".join(self.book.sheets))
                return None
            ok = (cell_box(body) if kind == "cells" else None) or \
                (kind in ("cells", "cols") and re.fullmatch(r"[A-Z]{1,3}(:[A-Z]{1,3})?", body)) or \
                (kind == "rows" and re.fullmatch(r"\d+(:\d+)?", body))
            if ok:
                return (quote_sheet(sheet) + "!" if sheet else "") + body
        eg = {"cells": "A1:D10 or B2", "cols": "A:C or B", "rows": "1:3 or 2"}[kind]
        self.chk.add(where, f'{what} "{text}" is not a {"cell range" if kind == "cells" else kind[:-1] + " range"} '
                            f"like {eg}")
        return None

    def box(self, where: str, text: str, what="range"):
        """A cells range as a box on the current sheet; whole columns (A:C) run to the last filled row."""
        r = self.rng(where, text, what)
        if not r:
            return None
        body = r.split("!")[-1]
        if b := cell_box(body):
            return b
        cols = body.split(":")
        rows = max(1, self.book.extent.get(self.book.current, (0, 0))[1])
        return col_num(cols[0]), 1, col_num(cols[-1]), rows

    def keys(self, where: str, word: str, opts: dict, rest: str, formula_ok=False) -> None:
        """Unknown settings: anything left that looks like key=value and is not a formula."""
        allowed = SETTINGS.get(word, ())
        for k in opts:
            if k not in allowed:
                self.chk.add(where, f'{word} has no setting "{k}"{did_you_mean(k, allowed) if allowed else ""} '
                                    f"(usage: {USAGE[word]})")
        if not formula_ok:
            for m in re.finditer(r"\s([a-z][a-z_-]*)=", " " + rest):
                self.chk.add(where, f'{word} has no setting "{m.group(1)}"{did_you_mean(m.group(1), allowed)} '
                                    f"(usage: {USAGE[word]})")

    # the lines
    def compile(self, text: str) -> None:
        for where, line in plan_lines(text):
            head, _, rest = line.partition(" ")
            word = head.lower()
            rest = rest.strip()
            if word in ("step", "steps"):
                self.step(where, rest)
                continue
            if word in ("row", "cell", "formula", "expect", "at"):
                getattr(self, "w_" + word)(where, rest)
                continue
            if word in CLEANERS:
                opts, rest2 = peel(rest, ALL_KEYS)
                self.keys(where, word, opts, rest2)
                self.w_clean(where, word, rest2)
                continue
            if "w_" + word not in dir(self) or word in ("clean",):
                if word in HINTS:
                    self.chk.add(where, f'"{head}" is not a plan word: {HINTS[word]}')
                elif re.fullmatch(r"[a-z]+\.[a-zA-Z.]+", head) and head in catalog()["commands"]:
                    self.chk.add(where, f'"{head}" is a GridCraft command: write it as step {line}')
                else:
                    self.chk.add(where, f'"{head}" is not a plan word{did_you_mean(word, USAGE)}. Words: '
                                        + ", ".join(w for w in USAGE if w not in ("clean", "upper", "lower", "proper")))
                continue
            opts, rest2 = peel(rest, ALL_KEYS)
            self.keys(where, word, opts, rest2, formula_ok=(word == "highlight" and "formula" in rest2))
            getattr(self, "w_" + word)(where, rest2, opts)

    def step(self, where: str, rest: str) -> None:
        s = parse_step(where, rest, self.chk)
        if not s:
            return
        ident = s["id"]
        if not check_step(s, self.chk, self.inputs, self.runners):
            return
        for v in s["params"].values() if isinstance(s["params"], dict) else ():
            if isinstance(v, str) and v.startswith("="):
                check_formula(where, v, self.chk)
        self.emit(where, ident, **(s["params"] if isinstance(s["params"], dict) else {}))
        if ident.startswith(("insert.pivotTable", "home.insertSheet", "sheet.", "insert.recommendedPivot",
                             "data.fromTextCsv", "data.getData", "data.fromTableRange", "table.summarizePivot",
                             "data.scenarioSummary", "pivot.showDetails")):
            self.book.active = "?"  # it may have changed the active sheet
        if ident == "insert.chart":
            self.chart_sheet = self.book.current
            self.charts += 1

    # ---- sheets and cells ----
    def w_sheet(self, where, rest, opts):
        name = rest.strip().strip('"')
        b = self.book
        if not name:
            self.chk.add(where, f"which sheet? usage: {USAGE['sheet']}")
            return
        if len(name) > 31 or re.search(r"[\[\]:*?/\\]", name):
            self.chk.add(where, f'"{name}" can\'t be a sheet name: at most 31 characters, none of [ ] : * ? / \\')
            return
        if name in b.sheets:
            b.current = name
        elif b.fresh and len(b.sheets) == 1:
            self.steps.append({"_where": where, "id": "sheet.rename", "params": {"sheet": b.sheets[0], "name": name}})
            b.extent[name] = b.extent.pop(b.sheets[0], (0, 0))
            b.sheets[0] = b.current = b.active = name
            if name not in self.touched:
                self.touched.append(name)
            b.fresh = False
        else:
            self.steps.append({"_where": where, "id": "home.insertSheet", "params": {"name": name,
                                                                                    "before": len(b.sheets)}})
            b.sheets.append(name)
            b.extent[name] = (0, 0)
            b.current = b.active = name
            self.touched.append(name)
            b.fresh = False
        if "color" in opts and (c := color(opts["color"], where, "color", self.chk)):
            self.emit(where, "sheet.tabColor", sheet=name, color=c)

    def w_at(self, where, rest):
        sp = split_ref(rest)
        b = cell_box(sp[1]) if sp and not sp[0] else None
        if not b or b[:2] != b[2:]:
            self.chk.add(where, f'at takes one cell of this sheet, not "{rest}": {USAGE["at"]}')
            return
        self.cursor[self.book.current] = (b[1], b[0])

    def w_row(self, where, rest):
        b = self.book
        if not rest:
            self.chk.add(where, f"an empty row: {USAGE['row']} (an empty line needs nothing)")
            return
        if re.fullmatch(r"\|?[\s:|-]+\|?", rest):  # a markdown table's |---|---| line
            return
        cells = split_cells(rest)
        r, c = self.cursor.get(b.current, (b.extent.get(b.current, (0, 0))[1] + 1, 1))
        vals = []
        for i, raw in enumerate(cells):
            v = cell_value(raw)
            if isinstance(v, str) and v.startswith("=") and len(v) > 1:
                check_formula(where, v, self.chk)
                self.written[(b.current, f"{col_name(c + i)}{r}")] = where
            vals.append(v)
            self.vals[(b.current, c + i, r)] = v
        width = self.header_width.setdefault(b.current, len(vals))
        if len(vals) > width and re.search(r"(?<![\d.])\d{1,3},\d{3}(?!\d)", rest):
            self.chk.add(where, f"{len(vals)} cells but the first row has {width}: a number like 1,200 splits at "
                                "its comma; write 1200 (or put it in quotes: \"1,200\")")
        last = self.steps[-1] if self.steps else None
        if last and last.get("_row") == (b.current, r - 1, c, len(vals)) and b.active == b.current:
            last["params"]["values"].append(vals)
            last["_row"] = (b.current, r, c, len(vals))
            last.setdefault("_lines", []).append(where)
        else:
            self.emit(where, "range.setValues", range=f"{col_name(c)}{r}", values=[vals])
            self.steps[-1]["_row"] = (b.current, r, c, len(vals))
            self.steps[-1]["_lines"] = [where]
        self.cursor[b.current] = (r + 1, c)
        b.grow(b.current, c + len(vals) - 1, r)

    def w_cell(self, where, rest):
        ref, _, val = rest.partition(" ")
        val = val.strip()
        if not ref or not val:
            self.chk.add(where, f"usage: {USAGE['cell']}")
            return
        r = self.rng(where, ref, "cell")
        if not r:
            return
        bx = cell_box(r.split("!")[-1])
        if not bx or bx[:2] != bx[2:]:
            self.chk.add(where, f'cell takes one cell, not "{ref}" (for a range use formula RANGE =...)')
            return
        if val.startswith("="):
            check_formula(where, val, self.chk)
            self.written[(self.book.current, box_text(bx))] = where
        v = cell_value(val)
        self.emit(where, "cell.set", cell=r, input="" if v is None else v)
        self.book.grow(self.book.current, bx[0], bx[1])

    def w_formula(self, where, rest):
        ref, _, val = rest.partition(" ")
        val = val.strip()
        if val and not val.startswith("="):
            val = "=" + val
        if not ref or len(val) < 2:
            self.chk.add(where, f"usage: {USAGE['formula']}")
            return
        bx = self.box(where, ref)
        if not bx:
            return
        check_formula(where, val, self.chk)
        for rr in range(bx[1], min(bx[3], bx[1] + 5000) + 1):
            for cc in range(bx[0], bx[2] + 1):
                self.written[(self.book.current, f"{col_name(cc)}{rr}")] = where
        self.emit(where, "selection.set", range=box_text(bx), active=f"{col_name(bx[0])}{bx[1]}")
        self.emit(where, "range.fill", range=box_text(bx), input=val)
        self.book.grow(self.book.current, bx[2], bx[3])

    def w_expect(self, where, rest):
        ref, _, want = rest.partition(" ")
        sp = split_ref(ref)
        bx = cell_box(sp[1]) if sp else None
        if not bx or bx[:2] != bx[2:] or not want.strip():
            self.chk.add(where, f"usage: {USAGE['expect']}")
            return
        sheet = sp[0] or self.book.current
        if sheet not in self.book.sheets:
            self.chk.add(where, f'no sheet "{sheet}"{did_you_mean(sheet, self.book.sheets)}')
            return
        self.expects.append((where, sheet, box_text(bx), want.strip()))

    # ---- looks ----
    def w_format(self, where, rest, opts):
        ref, _, name = rest.partition(" ")
        name = name.strip().strip('"')
        r = self.rng(where, ref)
        if not r:
            return
        if not name:
            self.chk.add(where, f"which format? usage: {USAGE['format']}")
            return
        key = name.lower().replace(" ", "-").replace("_", "-")
        dec = DECIMALS.get(key, 2)
        if "decimals" in opts:
            d = number(opts["decimals"], where, "decimals", self.chk, 0, 10)
            dec = d if d is not None else dec
        sym = str(opts.get("symbol", "$"))
        if key in FORMATS:
            if key == "accounting":
                self.emit(where, "home.accounting", range=r, symbol=sym)
                return
            if key == "comma":
                self.emit(where, "home.numberFormat", range=r, code="#,##0" + ("." + "0" * dec if dec else ""))
                return
            code = FORMATS[key].replace("{d}", ("." + "0" * dec) if dec else "")
            code = code.replace("{s}", sym if sym in ("$", "") else f'"{sym}"')
            self.emit(where, "home.numberFormat", range=r, **({"format": code} if code == "General" else {"code": code}))
        elif re.fullmatch(r"[A-Za-z-]+", name) and not re.fullmatch(r"[dmyhsAMP/]+", name):
            self.chk.add(where, f'no format "{name}"{did_you_mean(key, FORMATS)}; formats: '
                                f'{", ".join(FORMATS)}, or a code such as 0.0% or dd/mm/yyyy')
        else:
            if "decimals" in opts or "symbol" in opts:
                self.chk.add(where, "decimals= and symbol= go with a format name (currency, percent...), not a code")
            self.emit(where, "home.numberFormat", range=r, code=name)

    def w_header(self, where, rest, opts):
        r = self.rng(where, rest)
        if not r:
            return
        fill = color(opts.get("fill", "#DDEBF7"), where, "fill", self.chk)
        fg = color(opts["color"], where, "color", self.chk) if "color" in opts else None
        self.emit(where, "home.bold", range=r, on=True)
        if fill:
            self.emit(where, "home.fillColor", range=r, color=fill)
        if fg:
            self.emit(where, "home.fontColor", range=r, color=fg)
        self.emit(where, "home.borders", range=r, preset="bottom", style="medium")

    def w_bold(self, where, rest, opts):
        if r := self.rng(where, rest):
            self.emit(where, "home.bold", range=r, on=True)

    def w_style(self, where, rest, opts):
        r = self.rng(where, rest)
        if not r:
            return
        if not opts:
            self.chk.add(where, f"say what to change: {USAGE['style']}")
        for k, cmd in (("bold", "home.bold"), ("italic", "home.italic"), ("underline", "home.underline"),
                       ("strike", "home.strikethrough"), ("wrap", "home.wrapText")):
            if k in opts and (f := flag(opts[k], where, k, self.chk)) is not None:
                self.emit(where, cmd, range=r, on=f)
        if "fill" in opts:
            c = "none" if opts["fill"] == "none" else color(opts["fill"], where, "fill", self.chk)
            if c:
                self.emit(where, "home.fillColor", range=r, color=c)
        if "color" in opts and (c := color(opts["color"], where, "color", self.chk)):
            self.emit(where, "home.fontColor", range=r, color=c)
        if "size" in opts and (n := number(opts["size"], where, "size", self.chk, 1, 409)) is not None:
            self.emit(where, "home.fontSize", range=r, size=n)
        if "font" in opts:
            self.emit(where, "home.fontName", range=r, name=str(opts["font"]))
        if "align" in opts:
            a = {"left": "home.alignLeft", "center": "home.alignCenter", "centre": "home.alignCenter",
                 "right": "home.alignRight", "justify": "home.justify"}.get(str(opts["align"]).lower())
            if a:
                self.emit(where, a, range=r)
            else:
                self.chk.add(where, f"align must be left, center, right or justify, not {json.dumps(opts['align'])}")
        if "valign" in opts:
            a = {"top": "home.alignTop", "middle": "home.alignMiddle", "center": "home.alignMiddle",
                 "bottom": "home.alignBottom"}.get(str(opts["valign"]).lower())
            if a:
                self.emit(where, a, range=r)
            else:
                self.chk.add(where, f"valign must be top, middle or bottom, not {json.dumps(opts['valign'])}")

    def w_border(self, where, rest, opts):
        ref, _, kind = rest.partition(" ")
        r = self.rng(where, ref)
        kind = kind.strip().lower() or "all"
        p = {}
        if kind not in BORDERS:
            self.chk.add(where, f'no border "{kind}"{did_you_mean(kind, BORDERS)}; borders: {", ".join(BORDERS)}')
        if "style" in opts:
            if opts["style"] in LINE_STYLES:
                p["style"] = opts["style"]
            else:
                self.chk.add(where, f'style must be one of: {", ".join(LINE_STYLES)}'
                                    f'{did_you_mean(str(opts["style"]), LINE_STYLES)}')
        if "color" in opts and (c := color(opts["color"], where, "color", self.chk)):
            p["color"] = c
        if r and kind in BORDERS:
            self.emit(where, "home.borders", range=r, preset=BORDERS[kind], **p)

    def w_width(self, where, rest, opts):
        ref, _, size = rest.partition(" ")
        r = self.rng(where, ref, "columns", kind="cols")
        size = size.strip().lower()
        if not r:
            return
        if size == "auto":
            self.emit(where, "home.autofitColumnWidth", cols=r if ":" in r else f"{r}:{r}")
        elif m := re.fullmatch(r"(\d+(?:\.\d+)?)\s*(px)?", size):
            v = float(m.group(1))
            cols = r if ":" in r else f"{r}:{r}"
            if m.group(2):
                self.emit(where, "home.columnWidth", cols=cols, width=int(v))
            elif number(v, where, "width", self.chk, 0, 255) is not None:
                self.emit(where, "home.columnWidth", cols=cols, chars=v)
        else:
            self.chk.add(where, f"usage: {USAGE['width']}")

    def w_height(self, where, rest, opts):
        ref, _, size = rest.partition(" ")
        r = self.rng(where, ref, "rows", kind="rows")
        size = size.strip().lower()
        if not r:
            return
        rows = r if ":" in r else f"{r}:{r}"
        if size == "auto":
            self.emit(where, "home.autofitRowHeight", rows=rows)
        elif (v := number(size, where, "height", self.chk, 0, 409)) is not None and size:
            self.emit(where, "home.rowHeight", rows=rows, points=v)
        elif not size:
            self.chk.add(where, f"usage: {USAGE['height']}")

    def w_freeze(self, where, rest, opts):
        a = rest.strip().lower()
        if a in ("top", "top-row", "header", "first-row"):
            self.emit(where, "view.freezeTopRow")
        elif a in ("first-column", "left", "first-col"):
            self.emit(where, "view.freezeFirstColumn")
        elif a in ("none", "off", "no"):
            self.emit(where, "view.unfreezePanes")
        elif (sp := split_ref(rest)) and not sp[0] and (bx := cell_box(sp[1])) and bx[:2] == bx[2:]:
            self.emit(where, "view.freezePanes", cell=sp[1])
        else:
            self.chk.add(where, f"usage: {USAGE['freeze']}")

    def w_merge(self, where, rest, opts):
        r = self.rng(where, rest)
        center = flag(opts.get("center", True), where, "center", self.chk)
        if r:
            self.emit(where, "home.mergeCenter" if center is not False else "home.mergeCells", range=r)

    def w_hide(self, where, rest, opts):
        a = rest.strip().upper()
        if re.fullmatch(r"[A-Z]{1,3}(:[A-Z]{1,3})?", a):
            self.emit(where, "home.hideColumns", cols=a if ":" in a else f"{a}:{a}")
        elif re.fullmatch(r"\d+(:\d+)?", a):
            self.emit(where, "home.hideRows", rows=a if ":" in a else f"{a}:{a}")
        else:
            self.chk.add(where, f"usage: {USAGE['hide']}")

    # ---- data ----
    def w_sort(self, where, rest, opts):
        bx = self.box(where, rest)
        if "by" not in opts:
            self.chk.add(where, f"sort by which column? usage: {USAGE['sort']}")
            return
        orders = [o.strip().lower() for o in str(opts.get("order", "")).split(",") if o.strip()]
        keys = []
        for i, part in enumerate(str(opts["by"]).split(",")):
            col, _, order = part.strip().partition(" ")
            order = (order.strip().lower() or (orders[i] if i < len(orders) else "asc"))
            order = {"ascending": "asc", "descending": "desc", "up": "asc", "down": "desc"}.get(order, order)
            if not re.fullmatch(r"[A-Za-z]{1,3}", col):
                self.chk.add(where, f'sort by a column letter (by=D), not "{col}"')
                continue
            if order not in ("asc", "desc"):
                self.chk.add(where, f'order must be asc or desc, not "{order}"')
                continue
            if bx and not (bx[0] <= col_num(col) <= bx[2]):
                self.chk.add(where, f"column {col.upper()} is outside {box_text(bx)}: sort by a column of the range")
            keys.append({"column": col.upper(), "order": order})
        header = flag(opts.get("header", True), where, "header", self.chk)
        if bx and keys:
            self.emit(where, "data.sort", range=box_text(bx), header=bool(header), keys=keys)

    def w_filter(self, where, rest, opts):
        ref, _, cond = rest.partition(" ")
        bx = self.box(where, ref)
        if not bx:
            return
        cond = cond.strip()
        p = None
        if cond:
            m = re.fullmatch(r"([A-Za-z]{1,3})\s*(>=|<=|<>|!=|>|<|=)\s*(.+)", cond)
            m2 = re.fullmatch(r"([A-Za-z]{1,3})\s+(top|bottom)\s+(\d+)(%?)", cond, re.I)
            m3 = re.fullmatch(r"([A-Za-z]{1,3})\s+(above-average|below-average|blanks)", cond, re.I)
            if m:
                col, op, val = m.group(1).upper(), m.group(2), m.group(3).strip()
                if op == "=" and "," in val:
                    p = {"column": col, "values": [unq(v) for v in val.split(",")]}
                elif op == "=":
                    p = {"column": col, "values": [unq(val)]}
                else:
                    p = {"column": col, "custom": {"op": "<>" if op == "!=" else op, "value": unq(val)}}
            elif m2:
                p = {"column": m2.group(1).upper(), "top": {"count": int(m2.group(3)),
                                                            "bottom": m2.group(2).lower() == "bottom",
                                                            "percent": bool(m2.group(4))}}
            elif m3:
                kind = m3.group(2).lower()
                p = {"column": m3.group(1).upper(), **({"blanks": True} if kind == "blanks" else
                                                     {"aboveAverage": kind == "above-average"})}
            else:
                self.chk.add(where, f'can\'t read the filter "{cond}"; usage: {USAGE["filter"]}')
                return
            if not (bx[0] <= col_num(p["column"]) <= bx[2]):
                self.chk.add(where, f"column {p['column']} is outside {box_text(bx)}")
                return
        if self.book.current not in self.book.filters:
            self.emit(where, "selection.set", range=box_text(bx))
            self.emit(where, "data.filter")
            self.book.filters.add(self.book.current)
        if p:
            self.emit(where, "data.filterBy", **p)

    def w_dedupe(self, where, rest, opts):
        bx = self.box(where, rest)
        p = {}
        if "columns" in opts:
            cols = [c.strip().upper() for c in str(opts["columns"]).split(",")]
            if not all(re.fullmatch(r"[A-Z]{1,3}", c) for c in cols):
                self.chk.add(where, "columns= takes column letters: columns=A,C")
            p["columns"] = cols
        header = flag(opts.get("header", True), where, "header", self.chk)
        if bx:
            self.emit(where, "data.removeDuplicates", range=box_text(bx), header=bool(header), **p)

    def w_clean(self, where, word, rest):
        b = self.book
        if rest:
            bx = self.box(where, rest)
        else:
            c, r = b.extent.get(b.current, (0, 0))
            bx = (1, 1, c, r) if c and r else None
            if not bx:
                self.chk.add(where, f"{word} what? the sheet {b.current} looks empty here: give a range "
                                    f"({USAGE['trim']})")
        if not bx:
            return
        if (bx[2] - bx[0] + 1) * (bx[3] - bx[1] + 1) > 1_000_000:
            self.chk.add(where, f"{box_text(bx)} is over a million cells: give a smaller range")
            return
        sheet = quote_sheet(b.current)
        first = f"{sheet}!{col_name(bx[0])}{bx[1]}"
        expr = CLEANERS[word].format(c=first)
        formula = f'=IF(ISTEXT({first}),{expr},IF(ISBLANK({first}),"",{first}))'
        tmp = "_gridcraft_lite_tmp"
        rng = box_text(bx)
        self.emit(where, "home.insertSheet", name=tmp, before=len(b.sheets))
        self.steps.append({"_where": where, "id": "selection.set",
                           "params": {"range": rng, "active": f"{col_name(bx[0])}{bx[1]}"}})
        self.steps.append({"_where": where, "id": "range.fill", "params": {"range": rng, "input": formula}})
        self.steps.append({"_where": where, "id": "edit.copy", "params": {"range": rng}})
        self.steps.append({"_where": where, "id": "sheet.activate", "params": {"sheet": b.current}})
        self.steps.append({"_where": where, "id": "selection.set", "params": {"range": rng}})
        self.steps.append({"_where": where, "id": "edit.pasteSpecial", "params": {"what": "values"}})
        self.steps.append({"_where": where, "id": "home.deleteSheet", "params": {"sheet": tmp}})
        self.steps.append({"_where": where, "id": "sheet.activate", "params": {"sheet": b.current}})
        b.active = b.current

    def w_numbers(self, where, rest, opts):
        if bx := self.box(where, rest):
            self.emit(where, "formulas.convertToNumber", range=box_text(bx))

    def w_split(self, where, rest, opts):
        bx = self.box(where, rest)
        by = str(opts.get("by", ","))
        p = {}
        named = {",": ",", "comma": ",", ";": ";", "semicolon": ";", "space": " ", " ": " ", "tab": "\t"}
        if by.lower() in named:
            p["delimiters"] = [named[by.lower()]]
        elif len(by) == 1:
            p["other"] = by
        else:
            self.chk.add(where, f'by= is one character, or comma, semicolon, space, tab (not "{by}")')
        if "into" in opts:
            sp = split_ref(str(opts["into"]))
            if not sp or sp[0] or not cell_box(sp[1]):
                self.chk.add(where, f'into= is one cell of this sheet, like into=B2 (not "{opts["into"]}")')
            else:
                p["destination"] = sp[1]
        if bx:
            if bx[0] != bx[2]:
                self.chk.add(where, f"split works on one column at a time, not {box_text(bx)}")
                return
            self.emit(where, "data.textToColumns", range=box_text(bx), treatConsecutive=by.lower() == "space", **p)
            self.book.grow(self.book.current, bx[0] + 4, bx[3])

    def w_replace(self, where, rest, opts):
        ref, _, old = rest.partition(" ")
        bx = self.box(where, ref)
        old = unq(old.strip())
        if not old or "with" not in opts:
            self.chk.add(where, f"usage: {USAGE['replace']}")
            return
        p = {"what": old, "with": "" if opts["with"] in ("", '""') else str(opts["with"]), "all": True,
             "within": "selection"}
        if "case" in opts:
            p["matchCase"] = bool(flag(opts["case"], where, "case", self.chk))
        if "whole" in opts:
            p["wholeCell"] = bool(flag(opts["whole"], where, "whole", self.chk))
        if bx:
            self.emit(where, "selection.set", range=box_text(bx))
            self.emit(where, "edit.replace", **p)

    # ---- rules ----
    def style_of(self, where, opts):
        st = {}
        if "fill" in opts and (c := color(opts["fill"], where, "fill", self.chk)):
            st["fill"] = c
        font = {}
        if "color" in opts and (c := color(opts["color"], where, "color", self.chk)):
            font["color"] = c
        if "bold" in opts and flag(opts["bold"], where, "bold", self.chk):
            font["bold"] = True
        if font:
            st["font"] = font
        return st

    def w_highlight(self, where, rest, opts):
        ref, _, rule = rest.partition(" ")
        r = self.rng(where, ref)
        rule = rule.strip()
        low = rule.lower()
        p = None
        num = r"(-?\d+(?:\.\d+)?)"
        if m := re.fullmatch(r"(>=|<=|<>|!=|>|<|=)\s*(.+)", rule):
            p = {"type": "cellIs", "operator": OPS[m.group(1)], "value": unq(m.group(2).strip())}
        elif m := re.fullmatch(rf"between\s+{num}\s+(?:and\s+)?{num}", low):
            p = {"type": "cellIs", "operator": "between", "value": m.group(1), "value2": m.group(2)}
        elif m := re.fullmatch(r"(contains|begins|begins-with|starts-with|ends|ends-with)\s+(.+)", rule, re.I):
            kind = {"contains": "containsText", "begins": "beginsWith", "begins-with": "beginsWith",
                    "starts-with": "beginsWith", "ends": "endsWith", "ends-with": "endsWith"}[m.group(1).lower()]
            p = {"type": kind, "text": unq(m.group(2).strip())}
        elif low in ("duplicates", "duplicate", "unique", "blanks", "no-blanks", "errors", "no-errors"):
            p = {"type": {"duplicates": "duplicate", "no-blanks": "noBlanks", "no-errors": "noErrors"}.get(low, low)}
        elif m := re.fullmatch(r"(top|bottom)\s+(\d+)(%?)", low):
            p = {"type": "top10", "rank": int(m.group(2)), "bottom": m.group(1) == "bottom",
                 "percent": bool(m.group(3))}
        elif low in ("above-average", "below-average"):
            p = {"type": "aboveAverage", "below": low == "below-average"}
        elif low in PERIODS:
            p = {"type": "timePeriod", "period": PERIODS[low]}
        elif m := re.fullmatch(r"formula\s+(=.+)", rule, re.I):
            check_formula(where, m.group(1), self.chk)
            p = {"type": "expression", "formula": m.group(1)}
        else:
            self.chk.add(where, f'can\'t read the rule "{rule}"; usage: {USAGE["highlight"]}')
            return
        st = self.style_of(where, opts)
        if st:
            p["style"] = st
        else:
            p["preset"] = "lightRedFillDarkRedText"
        if r:
            self.emit(where, "home.conditionalFormat", range=r, rule=p)

    def w_colorscale(self, where, rest, opts):
        r = self.rng(where, rest)
        cols = [c.strip() for c in str(opts.get("colors", "#F8696B,#FFEB84,#63BE7B")).split(",")]
        if len(cols) not in (2, 3):
            self.chk.add(where, "colors= takes 2 or 3 colours, low to high: colors=#F8696B,#63BE7B")
            return
        cols = [color(c, where, "colors", self.chk) for c in cols]
        if r and None not in cols:
            self.emit(where, "home.conditionalFormat", range=r, rule={"type": "colorScale", "colors": cols})

    def w_databar(self, where, rest, opts):
        r = self.rng(where, rest)
        c = color(opts.get("color", "#638EC6"), where, "color", self.chk)
        if r and c:
            self.emit(where, "home.conditionalFormat", range=r, rule={"type": "dataBar", "color": c})

    def w_icons(self, where, rest, opts):
        r = self.rng(where, rest)
        s = str(opts.get("set", "3Arrows"))
        names = {n.lower(): n for n in ICON_SETS}
        if s.lower() not in names:
            self.chk.add(where, f'no icon set "{s}"{did_you_mean(s, ICON_SETS)}; sets: {", ".join(ICON_SETS)}')
        elif r:
            self.emit(where, "home.conditionalFormat", range=r, rule={"type": "iconSet", "set": names[s.lower()]})

    # ---- tables, totals, charts, pivots ----
    def w_table(self, where, rest, opts):
        r = self.rng(where, rest)
        p = {}
        style = str(opts.get("style", "TableStyleMedium2"))
        if not style.startswith("TableStyle"):
            style = "TableStyle" + style[:1].upper() + style[1:]
        if not TABLE_STYLE.fullmatch(style):
            self.chk.add(where, f'no table style "{opts.get("style")}": TableStyleLight1-21, TableStyleMedium1-28, '
                                "TableStyleDark1-11 (or light9, medium2, dark3)")
        p["style"] = style
        if "name" in opts:
            if not re.fullmatch(r"[A-Za-z_][\w.]*", str(opts["name"])):
                self.chk.add(where, f'table name "{opts["name"]}": letters, digits and _ only, no spaces')
            p["name"] = str(opts["name"])
        if r:
            self.emit(where, "insert.table", range=r, header=True, **p)
            if "totals" in opts and flag(opts["totals"], where, "totals", self.chk):
                self.emit(where, "table.totalRow", on=True, **({"table": p["name"]} if "name" in p else {}))

    def w_total(self, where, rest, opts):
        bx = self.box(where, rest)
        f = str(opts.get("function", "sum"))
        d = str(opts.get("direction", "columns"))
        if f not in TOTAL_FUNCS:
            self.chk.add(where, f'function must be one of: {", ".join(TOTAL_FUNCS)}{did_you_mean(f, TOTAL_FUNCS)}')
        if d not in ("columns", "rows"):
            self.chk.add(where, "direction must be columns (a total under each column) or rows (one right of each row)")
        if "label" in opts and f in ("percentTotal", "runningTotal"):  # they write a block, not one line
            self.chk.add(where, "label= goes with function=sum, average, count, min or max (a percentTotal or "
                                "runningTotal is a block of the range's shape, with no line to label)")
            return
        if not (bx and f in TOTAL_FUNCS and d in ("columns", "rows")):
            return
        label = str(opts["label"]) if "label" in opts else None
        # The label goes left of the totals (columns) or above them (rows): in the range's first column or
        # row when that is a label column or header row, which gets no total, else just outside the range.
        # What the plan typed tells which it is; for other data finish() checks the cell the label took.
        cols = d == "columns"
        first = [(bx[0], r) for r in range(bx[1], bx[3] + 1)] if cols else \
            [(c, bx[1]) for c in range(bx[0], bx[2] + 1)]
        outside = (bx[0] == bx[2] if cols else bx[1] == bx[3]) or self.has_numbers(first)
        if label is not None and outside and (bx[0] if cols else bx[1]) == 1:
            self.chk.add(where, "label= has no free cell left of the totals: the range starts in column A and its "
                                "first column gets a total; leave out label=, or start the range at a text column"
                         if cols else
                         "label= has no free cell above the totals: the range starts in row 1 and its first row "
                         "gets a total; leave out label=, or start the range at a header row")
            return
        self.emit(where, "analysis.addTotal", range=box_text(bx), function=f, direction=d)
        tot = self.steps[-1]
        if cols:
            self.book.grow(self.book.current, bx[2], bx[3] + 1)
            at, span = (bx[0] - outside, bx[3] + 1), (bx[2], bx[3] + 1)
        else:
            self.book.grow(self.book.current, bx[2] + 1, bx[3])
            at, span = (bx[2] + 1, bx[1] - outside), (bx[2] + 1, bx[3])
        if label is not None:
            cell = f"{col_name(at[0])}{at[1]}"
            tot["_label"] = (cell, label, d)
            self.emit(where, "cell.get", cell=cell)  # what is there before the label goes in
            self.steps[-1]["_label_of"] = tot
            self.emit(where, "cell.set", cell=cell, input=label)
            self.emit(where, "home.bold", range=f"{cell}:{col_name(span[0])}{span[1]}", on=True)

    def has_numbers(self, cells) -> bool:
        """Whether a row line typed a number or formula in any of these (col, row) cells of this sheet."""
        sh = self.book.current
        return any(isinstance(v, str) and (NUMBERISH.fullmatch(v.strip()) or v.startswith("="))
                   for v in (self.vals.get((sh, c, r)) for c, r in cells))

    def w_chart(self, where, rest, opts):
        """A chart goes on the sheet of its data: a range of another sheet (Data!A1:B9) puts it there."""
        areas = [a.strip() for a in rest.split(",") if a.strip()] or [""]
        rs = [self.rng(where, a, "data range") for a in areas]
        sheets = {split_ref(r)[0] for r in rs if r and split_ref(r)[0]}
        if len(sheets) > 1:
            self.chk.add(where, "a chart's ranges must all be on one sheet")
            return
        home = self.book.current
        if sheets and None not in rs:
            self.book.current = sheets.pop()
            rs = [r.split("!")[-1] for r in rs]
        try:
            self.chart(where, rs, opts)
        finally:
            self.book.current = home

    def chart(self, where, rs, opts):
        r = ",".join(rs) if None not in rs else None
        t = str(opts.get("type", "column"))
        t = CHART_ALIASES.get(t.lower(), t)
        if t not in CHARTS:
            self.chk.add(where, f'no chart type "{t}"{did_you_mean(t, CHARTS)}; types: {", ".join(CHARTS)} '
                                "(column = upright bars, bar = sideways bars)")
            return
        if r:
            self.chart_columns(where, rs, t)
        if t in ("pie", "doughnut") and "colors" in opts and opts["colors"] != "theme":
            self.chk.add(where, f"leave out colors= on a {t}: GridCraft {APP_VERSION} colours only its first slice "
                                "(the slices are shades of grey)")
            return
        p = {"range": r, "type": t}
        if "title" in opts:
            p["title"] = str(opts["title"])
        if "stacked" in opts:
            s = opts["stacked"]
            p["subtype"] = "stacked100" if s in ("percent", "100", 100) else "stacked" if s in (True, "true") else None
            if not p["subtype"]:
                self.chk.add(where, "stacked must be true or percent")
        if "markers" in opts and flag(opts["markers"], where, "markers", self.chk):
            p["subtype"] = "markers" if t == "line" else p.get("subtype")
        if "at" in opts:
            sp = split_ref(str(opts["at"]))
            if not sp or sp[0] or not cell_box(sp[1]):
                self.chk.add(where, f'at= is one cell of this sheet, like at=F2 (not "{opts["at"]}")')
            else:
                p["at"] = sp[1]
        for k in ("width", "height"):
            if k in opts and (v := number(opts[k], where, k, self.chk, 50, 4000)) is not None:
                p[k] = v
        if not r:
            return
        self.emit(where, "insert.chart", **{k: v for k, v in p.items() if v is not None})
        self.chart_sheet = self.book.current
        self.charts += 1
        cs = {}
        if "legend" in opts:
            if opts["legend"] in LEGENDS:
                cs["legend"] = opts["legend"]
            else:
                self.chk.add(where, f'legend must be one of: {", ".join(LEGENDS)}')
        if "labels" in opts:
            cs["dataLabels"] = bool(flag(opts["labels"], where, "labels", self.chk))
        if "xtitle" in opts:
            cs["xTitle"] = str(opts["xtitle"])
        if "ytitle" in opts:
            cs["yTitle"] = str(opts["ytitle"])
        if cs:
            self.emit(where, "chart.set", **cs)
        cols = opts.get("colors", "default" if t not in ("pie", "doughnut") else "theme")
        if cols != "theme":
            if cols == "default":
                pal = PALETTE
            else:
                pal = [color(c.strip(), where, "colors", self.chk) for c in str(cols).split(",")]
            if None not in pal:
                self.emit(where, "chart.changeColors", colors=pal)
        if "trend" in opts:
            tr = str(opts["trend"])
            if tr not in TRENDS:
                self.chk.add(where, f'trend must be one of: {", ".join(TRENDS)}{did_you_mean(tr, TRENDS)}')
            else:
                self.emit(where, "chart.addElement", element="trendline", type=tr)
        if "smooth" in opts and flag(opts["smooth"], where, "smooth", self.chk):
            self.emit(where, "chart.addElement", element="smooth", on=True)

    def chart_columns(self, where, rs: list[str], t: str) -> None:
        """Catch the common chart mistakes in plan-typed data: a text column among the numbers
        (its series is empty), and a pie given more than one column of numbers."""
        cols, top, bottom, sheet = [], None, None, self.book.current
        for r in rs:
            sh, body = split_ref(r)
            bx = cell_box(body)
            if not bx or (sh and sh != sheet):
                return
            cols += list(range(bx[0], bx[2] + 1))
            top, bottom = bx[1] if top is None else top, bx[3]
        if len(cols) < 2:
            return
        heads = [self.vals.get((sheet, c, top)) for c in cols[1:]]
        if heads and all(v is not None and not texty(v) for v in heads):
            self.chk.add(where, f"start the chart range at the header row (row {top} holds numbers): the headers "
                                "name the series, e.g. chart A1:A9,C1:C9")
            return
        for c in cols[1:]:
            data = [self.vals.get((sheet, c, rr)) for rr in range(top + 1, bottom + 1)]
            typed = [v for v in data if v is not None]
            if typed and all(texty(v) for v in typed):
                name = self.vals.get((sheet, c, top)) or col_name(c)
                keep = [x for x in cols if x != c]
                self.chk.add(where, f"column {col_name(c)} ({name}) holds text, so its series would be empty: leave "
                                    f"it out, e.g. chart {self.areas(keep, top, bottom)}")
                return
        if t in ("pie", "doughnut") and len(cols) > 2:
            self.chk.add(where, f"a {t} shows one column of numbers: give the label column and one number column, "
                                f"e.g. chart {self.areas([cols[0], cols[-1]], top, bottom)} type={t}")

    @staticmethod
    def areas(cols: list[int], top: int, bottom: int) -> str:
        out, run = [], [cols[0]]
        for c in cols[1:]:
            if c == run[-1] + 1:
                run.append(c)
            else:
                out.append(run)
                run = [c]
        out.append(run)
        return ",".join(f"{col_name(r[0])}{top}:{col_name(r[-1])}{bottom}" for r in out)

    def w_pivot(self, where, rest, opts):
        src = rest.strip()
        b = self.book
        if not src or "rows" not in opts and "columns" not in opts or "values" not in opts:
            self.chk.add(where, f"usage: {USAGE['pivot']}")
            return
        sp = split_ref(src)
        if sp and cell_box(sp[1]):
            sheet = sp[0] or b.current
            if sheet not in b.sheets:
                self.chk.add(where, f'no sheet "{sheet}"{did_you_mean(sheet, b.sheets)}')
                return
            source = f"{quote_sheet(sheet)}!{sp[1]}"
        elif re.fullmatch(r"[A-Za-z_][\w.]*", src):
            source = src  # a table name
        else:
            self.chk.add(where, f'pivot SOURCE is a range like A1:D50 (headers in the first row) or a table name, '
                                f'not "{src}"')
            return
        names = lambda k: [f.strip() for f in str(opts.get(k, "")).split(",") if f.strip()]  # noqa: E731
        funcs = [f.strip() for f in str(opts.get("func", "sum")).split(",")]
        for f in funcs:
            if f not in FUNCS:
                self.chk.add(where, f'func must be one of: {", ".join(FUNCS)}{did_you_mean(f, FUNCS)}')
                return
        if sp and (bx := cell_box(sp[1])):  # headers the plan typed: check the field names now
            heads = [self.vals.get((sp[0] or b.current, c, bx[1])) for c in range(bx[0], bx[2] + 1)]
            heads = [str(h) for h in heads if h is not None]
            if heads:
                for k in ("rows", "columns", "values", "filters"):
                    for f in names(k):
                        if f not in heads:
                            self.chk.add(where, f'{k}: no column "{f}" in {sp[1]}{did_you_mean(f, heads)}; '
                                                f'its headers: {", ".join(heads)}')
        vals = [{"field": v, "func": funcs[min(i, len(funcs) - 1)]} for i, v in enumerate(names("values"))]
        p = {"source": source, "rows": names("rows"), "values": vals}
        if names("columns"):
            p["columns"] = names("columns")
        if names("filters"):
            p["filters"] = names("filters")
        if "name" in opts:
            p["name"] = str(opts["name"])
        at = str(opts.get("at", "new"))
        if at == "new":  # a sheet of its own with a name the plan can use: Pivot, Pivot2, ...
            k = 1
            while (name := "Pivot" + (str(k) if k > 1 else "")) in b.sheets:
                k += 1
            at = f"{name}!A3"
        sp2 = split_ref(at)
        if not sp2 or not cell_box(sp2[1]):
            self.chk.add(where, f'at= is new, a cell (H3) or Sheet!cell (Summary!A3), not "{at}"')
            return
        sheet = sp2[0] or b.current
        if sheet not in b.sheets:  # a new sheet for the report
            self.steps.append({"_where": where, "id": "home.insertSheet", "params": {"name": sheet,
                                                                                    "before": len(b.sheets)}})
            b.sheets.append(sheet)
            b.extent[sheet] = (0, 0)
            b.active = sheet
        p["destination"] = f"{quote_sheet(sheet)}!{sp2[1]}"
        if sheet not in self.touched:
            self.touched.append(sheet)
        self.emit(where, "insert.pivotTable", **p)
        b.active = "?"
        if "chart" in opts:  # a chart of the report (its rows, without the grand total)
            t = CHART_ALIASES.get(str(opts["chart"]).lower(), str(opts["chart"]))
            if t not in CHARTS:
                self.chk.add(where, f'no chart type "{t}"{did_you_mean(t, CHARTS)}; types: {", ".join(CHARTS)}')
                return
            self.steps.append({"_where": where, "id": "insert.pivotChart",
                               "params": {"type": t, "title": str(opts.get("title") or " and ".join(names("values"))
                                                                    + " by " + " and ".join(names("rows") or names("columns")))}})
            if t not in ("pie", "doughnut"):
                self.steps.append({"_where": where, "id": "chart.changeColors", "params": {"colors": PALETTE}})
            self.chart_sheet = p["destination"].rsplit("!", 1)[0].strip("'")
            self.charts += 1

    def w_sparkline(self, where, rest, opts):
        r = self.rng(where, rest)
        t = {"line": "line", "column": "column", "winloss": "winLoss", "win-loss": "winLoss"}.get(
            str(opts.get("type", "line")).lower())
        at = split_ref(str(opts.get("at", "")))
        if not t:
            self.chk.add(where, "type must be line, column or winloss")
        if not at or at[0] or not cell_box(at[1]):
            self.chk.add(where, f"where does it go? usage: {USAGE['sparkline']}")
        elif r and t:
            self.emit(where, "insert.sparkline", range=r, location=at[1], type=t)

    def w_dropdown(self, where, rest, opts):
        ref, _, items = rest.partition(" ")
        r = self.rng(where, ref)
        items = items.strip()
        if not items:
            self.chk.add(where, f"usage: {USAGE['dropdown']}")
        elif r:
            src = items if items.startswith("=") else ",".join(i.strip() for i in items.split(","))
            self.emit(where, "data.validation", range=r, type="list", formula1=src, dropdown=True)

    def w_validate(self, where, rest, opts):
        ref, _, kind = rest.partition(" ")
        r = self.rng(where, ref)
        kind = kind.strip().lower()
        if kind not in VALIDATE:
            self.chk.add(where, f'validate {kind or "what"}? kinds: {", ".join(VALIDATE)}; usage: {USAGE["validate"]}')
            return
        lo, hi = opts.get("min"), opts.get("max")
        if lo is None and hi is None:
            self.chk.add(where, f"give min= and/or max=; usage: {USAGE['validate']}")
            return
        p = {"type": VALIDATE[kind]}
        if lo is not None and hi is not None:
            p.update(operator="between", formula1=str(lo), formula2=str(hi))
        elif lo is not None:
            p.update(operator="greaterOrEqual", formula1=str(lo))
        else:
            p.update(operator="lessOrEqual", formula1=str(hi))
        if "message" in opts:
            p.update(errorMessage=str(opts["message"]), errorStyle="stop")
        if r:
            self.emit(where, "data.validation", range=r, **p)

    def w_note(self, where, rest, opts):
        ref, _, text = rest.partition(" ")
        r = self.rng(where, ref, "cell")
        if not text.strip():
            self.chk.add(where, f"usage: {USAGE['note']}")
        elif r:
            self.emit(where, "review.newNote", cell=r, text=text.strip())

    def w_link(self, where, rest, opts):
        ref, _, url = rest.partition(" ")
        r = self.rng(where, ref, "cell")
        url = url.strip()
        if not url:
            self.chk.add(where, f"usage: {USAGE['link']}")
        elif r:
            self.emit(where, "insert.link", cell=r, target=url, **({"text": str(opts["text"])} if "text" in opts else {}))

    def w_name(self, where, rest, opts):
        name, _, ref = rest.partition(" ")
        r = self.rng(where, ref.strip())
        if not re.fullmatch(r"[A-Za-z_][\w.]*", name) or cell_box(name.upper()):
            self.chk.add(where, f'"{name}" can\'t be a name: letters, digits and _, not like a cell (A1)')
        elif r:
            sheet, body = split_ref(r)
            bx = cell_box(body)
            absref = "$" + "$".join(re.findall(r"[A-Z]+|\d+", box_text(bx).split(":")[0])) if bx else body
            if bx and ":" in box_text(bx):
                c2 = box_text(bx).split(":")[1]
                absref += ":$" + "$".join(re.findall(r"[A-Z]+|\d+", c2))
            self.emit(where, "formulas.defineName", name=name,
                      refersTo=f"={quote_sheet(sheet or self.book.current)}!{absref}")

    def w_page(self, where, rest, opts):
        p = {}
        o = rest.strip().lower()
        if o in ("landscape", "portrait"):
            p["orientation"] = o
        elif o:
            self.chk.add(where, f'page "{o}"? usage: {USAGE["page"]}')
        if "paper" in opts:
            paper = {x.lower(): x for x in PAPERS}.get(str(opts["paper"]).lower())
            if paper:
                p["paper"] = paper
            else:
                self.chk.add(where, f'paper must be one of: {", ".join(PAPERS)}')
        if "fit" in opts:
            f = str(opts["fit"]).lower()
            if f == "width":
                p.update(fitToPage=True, fitWidth=1, fitHeight=0)
            elif f == "page":
                p.update(fitToPage=True, fitWidth=1, fitHeight=1)
            elif f != "none":
                self.chk.add(where, "fit must be width (one page wide), page (all on one page) or none")
        if "gridlines" in opts:
            p["gridlines"] = bool(flag(opts["gridlines"], where, "gridlines", self.chk))
        if "repeat" in opts:
            if re.fullmatch(r"\d+(:\d+)?", str(opts["repeat"])):
                rr = str(opts["repeat"])
                p["titleRows"] = rr if ":" in rr else f"{rr}:{rr}"
            else:
                self.chk.add(where, "repeat= takes rows to print on every page: repeat=1:1")
        if "area" in opts and (a := self.rng(where, str(opts["area"]), "area")):
            p["printArea"] = a
        for k in ("header", "footer"):
            if k in opts:
                p[k] = "&C" + str(opts[k])
        if not p:
            self.chk.add(where, f"usage: {USAGE['page']}")
            return
        self.emit(where, "pageLayout.pageSetup", **p)


def texty(v) -> bool:
    """A typed cell that GridCraft keeps as text (not a number, %, money, date, time or formula)."""
    if not isinstance(v, str) or v.startswith("=") or v.upper() in ("TRUE", "FALSE"):
        return False
    t = v.replace(" ", "")
    return not (re.fullmatch(r"[-+(]?[$€£]?[\d,]*\.?\d+%?\)?", t) or re.fullmatch(r"\d{4}-\d\d?-\d\d?", t)
                or re.fullmatch(r"\d\d?/\d\d?/\d{2,4}", t) or re.fullmatch(r"\d\d?:\d\d(:\d\d)?([AaPp][Mm])?", t))


def unq(s: str) -> str:
    s = s.strip()
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'" else s


# ---------- running GridCraft ----------

def headless(steps: list[dict], infile: Path | None) -> list[dict]:
    """Run every step in one headless GridCraft; fail naming the plan line whose step failed."""
    script = "".join(json.dumps({"command": s["id"], "params": s["params"]}) + "\n" for s in steps)
    args = ["run"] + (["--in", str(infile)] if infile else []) + ["--script", "/dev/stdin"]
    run = APP.launch(*args)
    try:
        proc = subprocess.run(run.argv, env=run.env, input=script, capture_output=True, text=True, timeout=1800)
    except subprocess.TimeoutExpired:
        fail("GridCraft took longer than 30 minutes")
    except FileNotFoundError:
        fail(f"can't run {run.argv[0]}: {APP.missing()}")
    if proc.returncode != 0:
        APP.check_installed(proc.stderr)
        err = (proc.stderr.strip().splitlines() or ["GridCraft stopped"])[-1]
        m = re.search(r"step (\d+) \([^,]*, ([^)]*)\): (.*)", err)
        if m and int(m.group(1)) <= len(steps):
            s = steps[int(m.group(1)) - 1]
            msg = m.group(3).replace("invalid parameters for ", "")
            print(f"FAILED at {s['_where']}: {msg} ({m.group(2)})")
            print("nothing was saved; fix that line and run again.")
            sys.exit(1)
        fail(err.removeprefix("gridcraft-cli: "))
    return [json.loads(ln) for ln in proc.stdout.splitlines() if ln.startswith("{")]


class Live:
    """The started app's control channel: `auth` first, then one engine.execute per step."""

    def __init__(self) -> None:
        st = live_state()
        try:
            self.sock = socket.create_connection(("127.0.0.1", st["port"]), timeout=120)
        except OSError:
            fail("the app is not running (closed?): run gridcraft-lite start")
        self.file = self.sock.makefile("r", encoding="utf-8")
        self.n = 0
        token = (STATE / "control.token").read_text().strip()
        self.call("auth", {"token": token})

    def call(self, method: str, params: dict):
        self.n += 1
        self.sock.sendall((json.dumps({"id": self.n, "method": method, "params": params}) + "\n").encode())
        line = self.file.readline()
        if not line:
            fail("the app closed the connection (is the token right? run start again)")
        reply = json.loads(line)
        if reply.get("ok") is False:
            raise Failed(str(reply.get("error")))
        return reply.get("result")

    def run(self, steps: list[dict]) -> list[dict]:
        out = []
        for s in steps:
            try:
                res = self.call("engine.execute", {"command": s["id"], "params": s["params"]})
            except Failed as e:
                print(f"FAILED at {s['_where']}: {e} ({s['id']})")
                print("the lines before it were applied to the open workbook (undo: gridcraft-lite do edit.undo).")
                sys.exit(1)
            if res is not None:
                out.append({"command": s["id"], "result": res})
        return out


# ---------- one job: plan -> steps -> read back -> save ----------

def book_info(path: Path) -> dict:
    try:
        return APP.json("info", str(path), "--json")
    except Failed as e:
        fail(f"GridCraft can't open {path.name}: {e}")


def compile_plan(text: str, book: Book, inputs: list | None = None) -> Plan:
    chk = Problems()
    plan = Plan(book, chk, inputs)
    plan.compile(text)
    report(chk)
    return plan


def readback(plan: Plan, live: bool = False) -> list[dict]:
    """Steps that read the job's sheets and expect cells back (their results end the output)."""
    steps = []
    for sh in plan.touched or plan.book.sheets:
        if sh not in plan.book.sheets or plan.book.cells.get(sh, 0) > MAX_READ:
            continue
        steps.append({"_where": "reading back", "id": "sheet.read", "params": {"sheet": sh}, "_sheet": sh})
        steps.append({"_where": "reading back", "id": "sheet.read", "params": {"sheet": sh, "formulas": True},
                      "_sheet": sh})
    for where, sh, cell, _ in plan.expects:
        steps.append({"_where": where, "id": "cell.get", "params": {"cell": cell, "sheet": sh}})
    steps.append({"_where": "reading back", "id": "document.inspect", "params": {}})
    return steps


def save_steps(dst: Path, part: Path, sheet: str | None, tmp: Path) -> list[dict]:
    ext = dst.suffix.lower()
    act = [{"_where": "saving", "id": "sheet.activate", "params": {"sheet": sheet}}] if sheet else []
    if ext == ".xlsx":
        return [{"_where": "saving", "id": "file.saveAs", "params": {"path": str(part)}}]
    if ext in (".csv", ".tsv"):
        return act + [{"_where": "saving", "id": "file.saveAs", "params": {"path": str(part)}}]
    if ext == ".json":
        return act + [{"_where": "saving", "id": "file.exportCsv",
                       "params": {"path": str(tmp / "records.csv"), "values": True}}]
    if ext == ".html":
        return act + [{"_where": "saving", "id": "file.exportHtml", "params": {"path": str(part)}}]
    if ext == ".pdf":  # every sheet, or only --sheet
        return act + [{"_where": "saving", "id": "file.exportPdf",
                       "params": {"path": str(part), "sheets": "active" if sheet else "all"}}]
    if ext in (".png", ".svg"):
        return act + [{"_where": "saving", "id": "file.exportHtml", "params": {"path": str(tmp / "charts.html")}}]
    raise Failed(f"can't save {ext}")


def part_of(dst: Path) -> Path:
    return dst.with_name(f".{dst.stem}.part{dst.suffix}")


def work_dir() -> Path:
    d = STATE / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(dir=d))


def record_keys(header: list[str]) -> tuple[list[str], list[str]]:
    """One JSON key per column, all different (a JSON object keeps one value per key, so a repeated key
    would drop a column). A header keeps its name the first time; a repeat gets _2, _3...; a blank header
    is its column letter, unless a real header already has that name."""
    names = [h.strip() for h in header]
    taken = {n for n in names if n}
    keys, notes, seen = [], [], set()
    for i, name in enumerate(names):
        col = col_name(i + 1)
        if name and name not in seen:
            key = name
        else:
            base = name or col
            key, n = base, 2
            while key in seen or (key != name and key in taken):
                key, n = f"{base}_{n}", n + 1
            notes.append(f'column {col} has no header, so its key is "{key}"' if not name else
                         f'column {col} repeats the header "{name}", so its key is "{key}"')
        seen.add(key)
        keys.append(key)
    return keys, notes


def records(csv_path: Path, dst: Path) -> tuple[int, list[str]]:
    """Write the sheet's rows as JSON records; returns the count and a note per column whose key was made up."""
    rows = list(csv.reader(io.StringIO(csv_path.read_text(encoding="utf-8-sig"))))
    if not rows:
        dst.write_text("[]\n")
        return 0, []
    head, notes = record_keys(rows[0])

    def typed(v: str):
        if v == "":
            return None
        if v in ("TRUE", "FALSE"):
            return v == "TRUE"
        if re.fullmatch(r"-?\d+", v):
            return int(v)
        if re.fullmatch(r"-?(\d+\.\d*|\.\d+|\d+)([eE][-+]?\d+)?", v):
            return float(v)
        return v
    out = [{head[i]: typed(v) for i, v in enumerate(r) if i < len(head)} for r in rows[1:] if any(r)]
    dst.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
    return len(out), notes


def chart_svgs(html: str) -> list[str]:
    svgs = re.findall(r"<svg\b.*?</svg>", html, re.S)
    return [re.sub(r'\sstyle="position:absolute[^"]*"', "", s, count=1) for s in svgs]


def write_picture(html_path: Path, dst: Path, part: Path, n: int | None, sheet: str) -> str:
    svgs = chart_svgs(html_path.read_text())
    if not svgs:
        raise Failed(f"no chart on {sheet}: add a chart line (chart A1:B9 type=column), or pick the sheet with "
                     "--sheet NAME")
    i = (n or len(svgs)) - 1
    if not 0 <= i < len(svgs):
        raise Failed(f"--chart {n}: {sheet} has {len(svgs)} chart(s)")
    svg = svgs[i]
    title = re.search(r'<text[^>]*font-size="14"[^>]*>([^<]*)</text>', svg)
    if dst.suffix.lower() == ".svg":
        part.write_text(svg)
    else:
        src = html_path.with_suffix(".svg")
        src.write_text(svg)
        try:
            # The Flatpak runtime's rsvg-convert; with GridCraft installed any other way, your system's
            # (2026-12-03: the tools run any install). Without one, an .svg OUT still works.
            run = APP.launch("-z", "2", "-o", str(part), str(src), tool="rsvg-convert")
        except Failed as e:
            raise Failed(f"could not draw the chart as a picture: {e}; install rsvg-convert (librsvg), "
                         f"or save it as {dst.with_suffix('.svg').name} instead")
        try:
            subprocess.run(run.argv, env=run.env, capture_output=True, text=True, check=True, timeout=120)
        except subprocess.CalledProcessError as e:
            raise Failed(f"could not draw the chart: {(e.stderr or '').strip()[:200]}")
    w = re.search(r'width="(\d+)"', svg)
    h = re.search(r'height="(\d+)"', svg)
    size = f"{int(w.group(1)) * (2 if dst.suffix.lower() == '.png' else 1)}x" \
           f"{int(h.group(1)) * (2 if dst.suffix.lower() == '.png' else 1)}" if w and h else "?"
    return (f"chart {i + 1} of {len(svgs)} on {sheet}" + (f' "{title.group(1)}"' if title and title.group(1) else "")
            + f", {size}")


def finish(plan: Plan, results: list[dict], dst: Path | None, part: Path | None, tmp: Path | None,
           sheet: str | None, chart_n: int | None, n_tail: int, n_save: int) -> None:
    """Read the results: warnings, formula errors, expect lines; then keep or drop the saved file."""
    problems, warnings = [], []
    # typed input that dropped leading zeros
    rows = [s for s in plan.steps if s["id"] == "range.setValues"]
    got = [r for r in results if r.get("command") == "range.setValues"]
    for s, r in zip(rows, got):
        lines = s.get("_lines") or [s["_where"]]  # row lines written together: one plan line per row
        top = (cell_box(str(s["params"].get("range", "")).split("!")[-1].replace("$", "").upper()) or (0, 0))[1]
        for cv in (r.get("result") or {}).get("converted", []):
            if re.fullmatch(r"0\d+", str(cv.get("input", ""))):
                at = cell_box(str(cv.get("cell", "")).split("!")[-1].replace("$", "").upper())
                i = at[1] - top if at and top else -1
                where = lines[i] if 0 <= i < len(lines) else s["_where"]
                warnings.append(f"{where}: {cv['cell']} {cv['input']} became the number {cv['stored']}; "
                                f"write '{cv['input']} to keep it as text")
    pivots = [r["result"] for r in results if r.get("command") == "insert.pivotTable"]
    head = results[:len(results) - n_tail]
    # a total's label: never over a total, nor over something already there
    totals = zip([s for s in plan.steps if s["id"] == "analysis.addTotal"],
                 [r.get("result") or {} for r in head if r.get("command") == "analysis.addTotal"])
    got_cells = zip([s for s in plan.steps if s["id"] == "cell.get"],
                    [r for r in head if r.get("command") == "cell.get"])
    before = {id(s["_label_of"]): r.get("result") or {} for s, r in got_cells if "_label_of" in s}
    for s, res in totals:
        if "_label" not in s:
            continue
        cell, label, d = s["_label"]
        out = cell_box(str(res.get("output") or "").split("!")[-1].replace("$", "").upper())
        at = cell_box(cell)
        was = before.get(id(s), {})
        if out and at and out[0] <= at[0] <= out[2] and out[1] <= at[1] <= out[3]:
            problems.append(f"{s['_where']}: label={label} would cover the total in {cell}: the range's first "
                            + ("column gets a total too; start the range at its label column"
                               if d == "columns" else "row gets a total too; start the range at its header row")
                            + ", or leave out label=")
        elif was.get("value") not in (None, "") or was.get("formula"):
            shown = was.get("text") if was.get("text") not in (None, "") else json.dumps(was.get("value"))
            problems.append(f"{s['_where']}: label={label} would replace {shown} in {cell}; clear {cell} first, "
                            "or leave out label=")
    tail = results[-n_tail:] if n_tail else []
    save_res = tail[len(tail) - n_save:] if n_save else []
    reads = tail[:len(tail) - n_save]
    # read-back: values, formulas
    facts, n_formulas, errors = [], 0, []
    inspect = next((r["result"] for r in reversed(reads) if r.get("command") == "document.inspect"), {})
    sheets_info = {s["name"]: s for s in (inspect or {}).get("sheets", [])}
    vals_by_sheet = {}
    pairs = [r for r in reads if r.get("command") == "sheet.read"]
    for i in range(0, len(pairs) - 1, 2):
        v, f = pairs[i]["result"], pairs[i + 1]["result"]
        sh = v.get("sheet")
        bx = cell_box(v.get("range") or "A1") or (1, 1, 1, 1)  # an empty sheet reads as range null
        vals_by_sheet[sh] = (bx, v.get("values") or [])
        for y, (vrow, frow) in enumerate(zip(v.get("values") or [], f.get("values") or [])):
            for x, (cv, fv) in enumerate(zip(vrow, frow)):
                if isinstance(fv, str) and fv.startswith("="):
                    n_formulas += 1
                if isinstance(cv, dict) and "error" in cv:
                    addr = f"{col_name(bx[0] + x)}{bx[1] + y}"
                    errors.append((sh, addr, cv["error"], fv if isinstance(fv, str) else ""))
    for sh, addr, err, formula in errors:
        line = plan.written.get((sh, addr))
        msg = f"{sh}!{addr} shows {err}" + (f" ({formula})" if formula.startswith("=") else "")
        if line and err not in ("#N/A", "#DIV/0!"):
            problems.append(f"{line}: {msg}; fix the formula")
        else:
            warnings.append(msg + ("" if err in ("#N/A", "#DIV/0!") else "; check that formula")
                            + ("  (fine if the cells it uses are still empty)" if err == "#DIV/0!" else ""))
    # expect lines
    gets = [r["result"] for r in reads if r.get("command") == "cell.get"]
    for (where, sh, cell, want), res in zip(plan.expects, gets):
        if not expect_ok(want, res):
            shown = res.get("text") if res.get("text") not in (None, "") else json.dumps(res.get("value"))
            formula = f" (formula {res['formula']})" if res.get("formula") else ""
            problems.append(f"{where}: expected {sh}!{cell} to be {want}, but it shows {shown}{formula}")
    if problems:
        if part:
            part.unlink(missing_ok=True)
        print(f"FAILED: {len(problems)} problem(s) after running the plan:")
        for p in sorted(problems, key=lambda p: int(m.group(1)) if (m := re.match(r"line (\d+)", p)) else 0):
            print("  " + p)
        for w in warnings:
            print("warning: " + w)
        print("nothing was saved; fix these lines and run again." if dst else
              "the open workbook has these mistakes; fix the plan lines and show it again.")
        sys.exit(1)
    for sh in plan.touched or list(sheets_info):
        info = sheets_info.get(sh)
        if not info:
            continue
        bits = [f"{sh} {info.get('usedRange') or 'empty'}"]
        if info.get("charts"):
            bits.append(f"{len(info['charts'])} chart(s)")
        if info.get("tables"):
            bits.append(f"{len(info['tables'])} table(s)")
        if info.get("conditionalFormats"):
            bits.append(f"{info['conditionalFormats']} highlight rule(s)")
        facts.append(" ".join(bits))
    for pv in pivots:
        facts.append(f"pivot {pv.get('name')} on {pv.get('sheet')} {pv.get('range')}")
        if pv.get("sheet") and pv.get("sheet") not in plan.touched:
            plan.touched.append(pv["sheet"])
    facts.append(f"{n_formulas} formula(s), {len(errors)} error(s)")
    if plan.expects:
        facts.append(f"{len(plan.expects)} expect line(s) ok")
    if dst is None:
        print("ok: the plan is in the open workbook (" + "; ".join(facts) + ")")
    else:
        ext = dst.suffix.lower()
        extra = ""
        if ext == ".json":
            n, notes = records(tmp / "records.csv", part)
            warnings += notes
            extra = f"{n} record(s) from {sheet or plan.book.current}; "
        elif ext in (".png", ".svg"):
            extra = write_picture(tmp / "charts.html", dst, part, chart_n, sheet or plan.chart_sheet or "") + "; "
        elif ext == ".pdf" and save_res:
            extra = f"{save_res[-1]['result'].get('pages', '?')} page(s); "
        if not part.exists() or part.stat().st_size == 0:
            fail(f"GridCraft reported success but wrote nothing for {dst.name}")
        part.replace(dst)
        print(f"saved {dst} ({extra}{'; '.join(facts)})")
    for w in warnings:
        print("warning: " + w)


def expect_ok(want: str, res: dict) -> bool:
    want = unq(want)
    val, text = res.get("value"), str(res.get("text") or "")
    if isinstance(val, dict) and "error" in val:
        return want == val["error"] or want == text
    if text == want:
        return True
    try:
        w = float(want.replace(",", "").replace("$", "").replace("€", "").replace("£", "").rstrip("%"))
        if want.rstrip().endswith("%"):
            w /= 100
        if isinstance(val, (int, float)) and not isinstance(val, bool):  # exactly, but for float noise
            return math.isclose(float(val), w, rel_tol=1e-9, abs_tol=1e-12)
    except ValueError:
        pass
    if isinstance(val, bool):
        return want.upper() == str(val).upper()
    return str(val) == want or text.strip().lower() == want.strip().lower()


def job(infile: Path | None, out: str | None, plan_text: str, sheet: str | None, chart_n: int | None) -> None:
    inputs = [infile] if infile else []
    dst = out_path(out, inputs, OUTS) if out else None
    if infile:
        info = book_info(infile)
        book = Book(info.get("sheets", []), info.get("activeSheet", 0))
    else:
        book = Book([{"name": "Sheet1"}], fresh=True)
    plan = compile_plan(plan_text, book, inputs)
    if infile and plan.runners:
        refuse_runners(plan.runners, stored_writers(lambda st: headless(st, infile), book.sheets), "IN")
    if dst:
        guard_outputs([dst], plan.inputs)  # never a file a step reads, even with --replace
    if sheet and sheet not in book.sheets:
        fail(f'--sheet {sheet}: no such sheet{did_you_mean(sheet, book.sheets)}; sheets: {", ".join(book.sheets)}')
    if dst and dst.suffix.lower() in (".png", ".svg") and not (sheet or plan.chart_sheet):
        if not infile or not any(s.get("charts") for s in info.get("sheets", [])):
            fail("the plan makes no chart to save as a picture: add a chart line, or save .xlsx")
        sheet = next(s["name"] for s in info["sheets"] if s.get("charts"))
    if dst and dst.suffix.lower() in (".csv", ".tsv", ".json", ".html") and not sheet:
        sheet = plan.book.current
    if dst and dst.suffix.lower() in (".png", ".svg") and not sheet:
        sheet = plan.chart_sheet
    tmp = work_dir()
    part = part_of(dst) if dst else None
    try:
        rb = readback(plan)
        sv = save_steps(dst, part, sheet, tmp) if dst else []
        results = headless(plan.steps + rb + sv, infile)
        finish(plan, results, dst, part, tmp, sheet, chart_n, len(rb) + len(sv), len(sv))
    finally:
        import shutil
        shutil.rmtree(tmp, True)
        if part and part.exists():
            part.unlink()


# ---------- commands ----------

def plan_text_of(arg: str) -> str:
    if "\n" not in arg and " " not in arg.strip() and re.search(r"\.(txt|plan|md|gr)$", arg) and \
            not Path(arg).expanduser().is_file():
        fail(f"can't read the plan: no such file: {Path(arg).expanduser().resolve()}")
    text, _ = read_plan_text(arg, words=set(USAGE) | {"step", "steps"})
    return text


def input_file(arg: str) -> Path:
    try:
        p = resolve(arg, Path.cwd(), "IN")
    except Failed as e:
        fail(str(e))
    if p.suffix.lower() not in INS:
        fail(f"can't open {p.suffix or 'a file without an ending'}: GridCraft opens {' '.join(INS)}")
    return p


def cmd_check(plan: str, infile: str | None) -> None:
    if infile:
        p = input_file(infile)
        info = book_info(p)
        book = Book(info.get("sheets", []), info.get("activeSheet", 0))
    else:
        book = Book([{"name": "Sheet1"}], fresh=True)
    pl = compile_plan(plan_text_of(plan), book, [p] if infile else [])
    if infile and pl.runners:
        refuse_runners(pl.runners, stored_writers(lambda st: headless(st, p), book.sheets), "IN")
    print(f"ok: {len(pl.steps)} step(s), nothing wrong found" +
          (f"; {len(pl.expects)} expect line(s) are checked when it runs" if pl.expects else ""))


def cmd_read(path: str, rng: str | None, sheet: str | None, max_rows: int) -> None:
    if Path(path).suffix.lower() in (".pdf", ".png", ".svg"):
        fail(f"read takes a workbook (.xlsx .csv ...), not {Path(path).suffix}: the line `saved {Path(path).name} "
             "(...)` is the check for a PDF or picture; read the .xlsx it came from")
    p = input_file(path)
    info = book_info(p)
    sheets = info.get("sheets", [])
    names = [s["name"] for s in sheets]
    want_box = None
    if rng:
        sp = split_ref(rng)
        if not sp or not (cell_box(sp[1]) or re.fullmatch(r"[A-Z]{1,3}:[A-Z]{1,3}", sp[1])):
            fail(f'"{rng}" is not a range like A1:D20 or Sheet2!A1:C9')
        sheet = sp[0] or sheet
        want_box = sp[1]
    if sheet and sheet not in names:
        fail(f'no sheet "{sheet}" in {p.name}{did_you_mean(sheet, names)}; sheets: {", ".join(names)}')
    chosen = [s for s in sheets if not sheet or s["name"] == sheet]
    steps = []
    for s in chosen:
        if s.get("cells", 0) > MAX_READ and not want_box:
            continue
        base = {"sheet": s["name"], **({"range": want_box} if want_box else {})}
        steps += [{"_where": "read", "id": "sheet.read", "params": {**base, "formatted": True}},
                  {"_where": "read", "id": "sheet.read", "params": {**base, "formulas": True}},
                  {"_where": "read", "id": "sheet.read", "params": base}]
    res = [r["result"] for r in headless(steps, p) if r.get("command") == "sheet.read"] if steps else []
    print(f"{p.name}: {len(sheets)} sheet(s): {', '.join(names)}")
    k = 0
    for s in chosen:
        bits = [f"{s['name']}: {s.get('usedRange') or 'empty'}, {s.get('cells', 0)} cells"]
        if s.get("freeze"):
            fr = s["freeze"]
            bits.append(f"frozen at {col_name(fr[1] + 1)}{fr[0] + 1}")
        if s.get("autofilter"):
            bits.append(f"filter {s['autofilter']}")
        for t in s.get("tables", []):
            bits.append(f"table {t.get('name')} {t.get('range')}")
        for c in s.get("charts", []):
            bits.append(f"chart {c.get('id')} {c.get('kind')} \"{c.get('title') or ''}\" at {c.get('at')}, "
                        f"{c.get('series')} series")
        if s.get("conditionalFormats"):
            bits.append(f"{s['conditionalFormats']} highlight rule(s)")
        if s.get("validations"):
            bits.append(f"{s['validations']} dropdown/validation rule(s)")
        if s.get("merges"):
            bits.append(f"merged {', '.join(s['merges'][:5])}")
        print("; ".join(bits))
        if s.get("cells", 0) > MAX_READ and not want_box:
            print(f"  (too big to print: read a part, e.g. gridcraft-lite read {p.name} {quote_sheet(s['name'])}!A1:H40)")
            continue
        if k + 2 >= len(res) + 1:
            continue
        shown, forms, vals = res[k], res[k + 1], res[k + 2]
        k += 3
        print_grid(shown, forms, vals, max_rows)


def print_grid(shown: dict, forms: dict, vals: dict, max_rows: int) -> None:
    bx = cell_box(shown.get("range", "A1")) or (1, 1, 1, 1)
    rows = shown.get("values") or []
    while rows and all(v in (None, "") for v in rows[-1]):  # formatted but empty rows at the end
        rows = rows[:-1]
    if not rows:
        return
    ncol = max(len(r) for r in rows)
    widths = [min(18, max([len(str(r[i])) if i < len(r) and r[i] is not None else 0 for r in rows[:max_rows]]
                          + [len(col_name(bx[0] + i))])) for i in range(ncol)]
    cut = lambda t, w: (t if len(t) <= w else t[:w - 1] + "…").ljust(w)  # noqa: E731
    rw = len(str(bx[1] + min(len(rows), max_rows)))
    print(" " * (rw + 4) + "  ".join(cut(col_name(bx[0] + i), widths[i]) for i in range(ncol)).rstrip())
    for y, r in enumerate(rows[:max_rows]):
        cells = [cut("" if i >= len(r) or r[i] is None else str(r[i]), widths[i]) for i in range(ncol)]
        print(f"  {str(bx[1] + y).rjust(rw)}" + "  " + "  ".join(cells).rstrip())
    if len(rows) > max_rows:
        print(f"  ... {len(rows) - max_rows} more row(s) (--rows N, or read a RANGE)")
    flist, errs = [], []
    for y, (fr, vr) in enumerate(zip(forms.get("values") or [], vals.get("values") or [])):
        for x, (f, v) in enumerate(zip(fr, vr)):
            addr = f"{col_name(bx[0] + x)}{bx[1] + y}"
            if isinstance(v, dict) and "error" in v:
                errs.append(f"{addr} {v['error']}" + (f" ({f})" if isinstance(f, str) and f.startswith("=") else ""))
            if isinstance(f, str) and f.startswith("="):
                vv = v["error"] if isinstance(v, dict) else (f"{v:.10g}" if isinstance(v, float) else v)
                flist.append(f"{addr} {f} -> {vv}")
    if flist:
        print(f"  formulas ({len(flist)}):")
        for f in flist[:40]:
            print("    " + f)
        if len(flist) > 40:
            print(f"    ... {len(flist) - 40} more")
    print("  errors: " + (", ".join(errs[:20]) + (f" ... {len(errs) - 20} more" if len(errs) > 20 else "")
                          if errs else "none"))


def cmd_convert(src: str, out: str, sheet: str | None, chart_n: int | None) -> None:
    p = input_file(src)
    dst = out_path(out, [p], OUTS)
    if dst.suffix.lower() in (".json", ".png", ".svg", ".pdf", ".tsv") or sheet:
        job(p, out, "", sheet, chart_n)
        return
    part = part_of(dst)
    try:
        APP.cli("convert", str(p), str(part))
        part.replace(dst)
    except Failed as e:
        part.unlink(missing_ok=True)
        fail(str(e))
    print(f"saved {dst} ({dst.stat().st_size // 1024} KB); check it: gridcraft-lite read {dst}")


def cmd_picture(src: str, out: str, sheet: str | None, chart_n: int | None) -> None:
    if Path(out).suffix.lower() not in (".png", ".svg"):
        fail("a picture is .png or .svg")
    p = input_file(src)
    info = book_info(p)
    with_charts = [s["name"] for s in info.get("sheets", []) if s.get("charts")]
    if not with_charts:
        fail(f"{p.name} has no chart: make one with a plan line such as chart A1:B9 type=column")
    if sheet and sheet not in with_charts:
        fail(f'no chart on "{sheet}"; sheets with charts: {", ".join(with_charts)}')
    job(p, out, "", sheet or with_charts[0], chart_n)


def cmd_lists(what: str | None) -> None:
    groups = {
        "formats": "format RANGE NAME: " + ", ".join(FORMATS) + "; or a code: 0.0%  $#,##0  dd/mm/yyyy  "
                   "mmm yyyy  h:mm AM/PM  [decimals=N] [symbol=€]",
        "charts": "chart RANGE type=" + ", ".join(CHARTS) + "  (column = upright bars, bar = sideways); "
                  "stacked=true|percent, legend=" + "|".join(LEGENDS) + ", trend=" + "|".join(TRENDS),
        "borders": "border RANGE " + ", ".join(BORDERS) + "  style=" + "|".join(LINE_STYLES),
        "icons": "icons RANGE set=" + ", ".join(ICON_SETS),
        "tables": "table RANGE style=TableStyleLight1..21, TableStyleMedium1..28, TableStyleDark1..11",
        "highlight": USAGE["highlight"],
        "colors": "colours: #RRGGBB, or " + ", ".join(COLOR_NAMES),
        "pivot": "pivot func=" + ", ".join(FUNCS) + "; total function=" + ", ".join(TOTAL_FUNCS),
        "functions": "spreadsheet functions: gridcraft-lite functions WORD (e.g. functions lookup)",
    }
    if what and what not in groups:
        fail(f'no list "{what}"{did_you_mean(what, groups)}; lists: {", ".join(groups)}')
    for k, v in groups.items():
        if not what or k == what:
            print(f"{k}: {v}")


def cmd_functions(word: str | None) -> None:
    fs = catalog()["functions"]
    hits = [f for f in fs.values() if not word or word.lower() in f["name"].lower()
            or word.lower() in f.get("category", "").lower() or word.lower() in f.get("description", "").lower()]
    if not hits:
        fail(f'no function matches "{word}"{did_you_mean(word.upper(), fs)}')
    for f in hits[:80]:
        print(f"{f['signature']}  - {f.get('description', '')}")
    if len(hits) > 80:
        print(f"... {len(hits) - 80} more: give a WORD")


def cmd_commands(word: str | None) -> None:
    cat = catalog()
    ids = [c for c in cat["docs"] if not word or word.lower() in c.lower() or word.lower() in cat["labels"][c].lower()]
    if not ids:
        fail(f'no command matches "{word}"')
    for c in ids:
        print(f"{c:30} {cat['labels'][c]}")


def cmd_params(ident: str) -> None:
    docs = catalog()["docs"]
    if ident not in docs:
        fail(f'no command "{ident}"{did_you_mean(ident, docs)}')
    print(f"{ident} {docs[ident] or '{}'}")


# ---------- the open app ----------

def live_state() -> dict:
    try:
        return json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("the app is not started: run gridcraft-lite start")


def port_open(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return True
    except OSError:
        return False


def instances() -> dict[str, int]:
    """The GridCraft Flatpak's running instances (instance id -> its sandboxed pid)."""
    try:
        out = subprocess.run(["flatpak", "ps", "--columns=instance,pid,application"], capture_output=True,
                             text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return {ln.split()[0]: int(ln.split()[1]) for ln in out.splitlines()
            if len(ln.split()) >= 3 and ln.split()[2] == APP.id}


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
    extra = [str(input_file(file))] if file else []
    import secrets
    STATE.mkdir(parents=True, exist_ok=True)
    old = os.umask(0o077)
    (STATE / "control.token").write_text(secrets.token_hex(32))
    os.umask(old)
    run = APP.launch("--control", str(port), *extra, gui=True, env={"GRIDCRAFT_NO_PREFS": "1"},
                     secret_env={"GRIDCRAFT_CONTROL_TOKEN": (STATE / "control.token").read_text()})
    # Under Flatpak `flatpak run` is not the app: its pid comes from the instance that appears. Any other
    # install (2026-12-03): the process launched is GridCraft itself.
    sandboxed = APP.sandboxed()
    before = instances() if sandboxed else {}

    def ours() -> dict[str, int]:
        if not sandboxed:
            return {"app": proc.pid} if proc.poll() is None else {}
        return {k: v for k, v in instances().items() if k not in before and f"--control {port}" in cmdline(v)}

    log = open(STATE / "app.log", "w")
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, **detached())
    for _ in range(90):
        time.sleep(0.5)
        if not sandboxed and proc.poll() is not None:
            break  # it stopped: app.log says why
        new = ours()
        if new and port_open(port):
            time.sleep(0.5)
            if "Address already in use" in (STATE / "app.log").read_text(errors="replace"):
                break
            (STATE / "state.json").write_text(json.dumps({"port": port, "pid": next(iter(new.values()))}))
            print(f"GridCraft is open, remote control on port {port}" + (f" ({Path(extra[0]).name})" if extra else ""))
            return
    for pid in ours().values():
        kill_app(pid)
    fail(f"GridCraft did not start with remote control on port {port}; see {STATE / 'app.log'} "
         "(another port: start --port N)")


def cmdline(pid: int) -> str:
    if WINDOWS:  # no /proc or ps: tasklist names the program (gridcraft.exe), enough for kill_app
        try:
            return subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                                  text=True, timeout=10, stdin=subprocess.DEVNULL).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        pass
    if Path("/proc/self").exists():
        return ""  # Linux: that process is gone
    try:  # macOS has no /proc (a native install there, 2026-12-03)
        return subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True,
                              timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def kill_app(pid: int) -> None:
    """Close the app start opened: its own process group, and only if it is still GridCraft."""
    if "gridcraft" not in cmdline(pid).lower():  # macOS: GridCraft.app/Contents/MacOS/GridCraft
        return
    try:
        end_process(pid if WINDOWS else os.getpgid(pid))
    except (ProcessLookupError, PermissionError):
        pass


def live_book(lv: Live) -> Book:
    d = lv.call("document.inspect", {})
    return Book(d.get("sheets", []), d.get("activeSheet", 0))


def cmd_show(plan_arg: str) -> None:
    text = plan_text_of(plan_arg)
    lv = Live()
    plan = compile_plan(text, live_book(lv))
    if plan.runners:
        refuse_runners(plan.runners, stored_writers(lv.run, plan.book.sheets, plan.book.active), "the open workbook")
    rb = readback(plan)
    results = lv.run(plan.steps + rb)
    finish(plan, results, None, None, None, None, None, len(rb), 0)


def cmd_do(ident: str, rest: list[str]) -> None:
    chk = Problems()
    s = parse_step("do", " ".join([ident, *rest]), chk)
    runners: list = []
    if s:
        check_step(s, chk, [], runners)
    report(chk, then="run")
    lv = Live()
    if runners:
        book = live_book(lv)
        refuse_runners(runners, stored_writers(lv.run, book.sheets, book.active), "the open workbook", "run")
    try:
        print(json.dumps(lv.call("engine.execute", {"command": s["id"], "params": s["params"]}))[:3000])
    except Failed as e:
        fail(str(e))


def cmd_save(out: str, sheet: str | None, chart_n: int | None) -> None:
    dst = out_path(out, [], OUTS)
    lv = Live()
    book = live_book(lv)
    plan = Plan(book, Problems())
    if dst.suffix.lower() in (".csv", ".tsv", ".json", ".html") and not sheet:
        sheet = book.current
    if dst.suffix.lower() in (".png", ".svg") and not sheet:
        d = lv.call("document.inspect", {})
        sheet = next((s["name"] for s in d.get("sheets", []) if s.get("charts")), None)
        if not sheet:
            fail("the open workbook has no chart")
    tmp = work_dir()
    part = part_of(dst)
    try:
        sv = save_steps(dst, part, sheet, tmp)
        plan.touched = [sheet] if sheet else []
        rb = readback(plan)
        results = lv.run(rb + sv)
        finish(plan, results, dst, part, tmp, sheet, chart_n, len(rb) + len(sv), len(sv))
    finally:
        import shutil
        shutil.rmtree(tmp, True)


def cmd_shot(out: str) -> None:
    dst = out_path(out, [], (".png",))
    lv = Live()
    try:
        res = lv.call("ui.screenshot", {"path": str(dst)})
    except Failed as e:
        fail(f"{e} (is the window open and visible?)")
    if not dst.exists():
        fail("GridCraft reported a screenshot but wrote nothing")
    print(f"saved {dst} ({res.get('width')}x{res.get('height')} screenshot of the window)")


def cmd_quit() -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("no app was started by gridcraft-lite")
    if st.get("pid"):
        kill_app(st["pid"])
    (STATE / "state.json").unlink(missing_ok=True)
    print("closed")


def main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return
    cmd, args = argv[0], argv[1:]
    need = {"make": 2, "edit": 3, "check": 1, "read": 1, "convert": 2, "picture": 2, "lists": 0, "functions": 0,
            "commands": 0, "params": 1, "start": 0, "show": 1, "do": 1, "save": 1, "shot": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run gridcraft-lite with no arguments for help')
    opts = {}
    for flag_, kind in (("--port", int), ("--sheet", str), ("--chart", int), ("--rows", int)):
        if flag_ in args:
            i = args.index(flag_)
            if i + 1 >= len(args) or (kind is int and not args[i + 1].isdigit()):
                fail(f"{flag_} needs a {'number' if kind is int else 'name'}")
            opts[flag_] = kind(args[i + 1])
            del args[i:i + 2]
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run gridcraft-lite with no arguments for help")
    sheet, chart_n = opts.get("--sheet"), opts.get("--chart")
    if cmd == "make":
        args = plan_and_out(args, plan_first=False)  # either order works
    try:
        {"make": lambda: job(None, args[0], plan_text_of(args[1]), sheet, chart_n),
         "edit": lambda: job(input_file(args[0]), args[1], plan_text_of(args[2]), sheet, chart_n),
         "check": lambda: cmd_check(args[0], args[1] if len(args) > 1 else None),
         "read": lambda: cmd_read(args[0], args[1] if len(args) > 1 else None, sheet, opts.get("--rows", 40)),
         "convert": lambda: cmd_convert(args[0], args[1], sheet, chart_n),
         "picture": lambda: cmd_picture(args[0], args[1], sheet, chart_n),
         "lists": lambda: cmd_lists(args[0] if args else None),
         "functions": lambda: cmd_functions(args[0] if args else None),
         "commands": lambda: cmd_commands(args[0] if args else None), "params": lambda: cmd_params(args[0]),
         "start": lambda: cmd_start(args[0] if args else None, opts.get("--port", LIVE_PORT)),
         "show": lambda: cmd_show(args[0]), "do": lambda: cmd_do(args[0], args[1:]),
         "save": lambda: cmd_save(args[0], sheet, chart_n), "shot": lambda: cmd_shot(args[0]),
         "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
