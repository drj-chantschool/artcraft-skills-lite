#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a figcraft/
# app: FigCraft 0.19.0 (929ccc1e7)
"""figcraft-lite: design screens, game UI, components and tokens with FigCraft (ArtCraft's Figma).

A plan is indented lines: `screen Home size=iphone`, then under it `text Welcome size=32`,
`row gap=12`, `button Sign in go=Home`... `make` checks every line against FigCraft's own lists,
builds the whole design in ONE headless FigCraft run (one undo step) and saves each OUT by its
ending (.figcraft .fig .penpot .json .png .jpg .webp .svg .pdf, or a folder/). Run with no
arguments for help. Standard library only; lite.py sits next to this file.
"""
from __future__ import annotations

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
from lite import detached, end_process  # noqa: E402
from lite import plan_and_out  # noqa: E402
from lite import (REPLACE, App, Failed, Problems, check_steps, decode_png, describe, did_you_mean,  # noqa: E402
                  fail, fmt, guard_outputs, parse_step, read_plan_text, report, resolve, settings)
from lite import in_sandbox  # noqa: E402

APP = App("ai.storyteller.figcraft", "figcraft-cli")
STATE = Path(os.environ.get("FIGCRAFT_LITE_STATE") or Path.home() / ".cache" / "figcraft-lite")
LIVE_PORT = 7963  # its own port: the user's own FigCraft (or the launcher's agent switch) is never driven
DOC_KINDS = (".figcraft", ".fig", ".penpot", ".json")
PIC_KINDS = (".png", ".jpg", ".jpeg", ".webp", ".svg", ".pdf")
OUT_KINDS = DOC_KINDS + PIC_KINDS
READS = (".figcraft", ".fig", ".penpot", ".sketch", ".json", ".svg", ".png", ".jpg", ".jpeg", ".webp")
FORMAT = {".png": "png", ".jpg": "jpg", ".jpeg": "jpg", ".webp": "webp", ".svg": "svg", ".pdf": "pdf"}
CODE = {".html": "html", ".jsx": "react", ".tsx": "react", ".vue": "vue", ".css": "css", ".swift": "swiftui",
        ".kt": "compose", ".dart": "flutter", ".rs": "leptos"}
TOKENS = {".css": "css", ".json": "json", ".dart": "dart"}
# Saving and opening are the tool's job (OUT decides); publishing online is never a plan's.
REFUSE = ("file.save", "file.saveAs", "file.export", "file.exportLayers", "file.exportSvg", "file.exportFramesPdf",
          "file.exportAssets", "file.open", "file.close", "file.new", "file.markSaved", "app.quit", "collab")
REFUSE_MSG = "OUT's ending decides what is saved (make PLAN OUT...), and the tool opens files itself (--on DOC)"
# The open app (do): its saves are `save OUT`'s job.
LIVE_SAVES = ("file.save", "file.saveAs", "file.export", "file.exportLayers", "file.exportSvg", "file.exportFramesPdf",
              "file.exportAssets")
# Saves kept inside the document (written with it to OUT), though their names say save.
IN_APP = ("file.saveVersion",)

# ---------- names a plan can use ----------

SIZES = {  # short size words -> (w, h); any FigCraft preset name works too (gc.py sizes)
    "phone": (393, 852), "iphone": (393, 852), "iphone-pro-max": (440, 956), "iphone-se": (320, 568),
    "android": (412, 917), "tablet": (834, 1194), "ipad": (834, 1194), "ipad-landscape": (1194, 834),
    "laptop": (1280, 832), "desktop": (1440, 1024), "web": (1440, 900), "watch": (187, 223),
    "hd": (1920, 1080), "1080p": (1920, 1080), "720p": (1280, 720), "tv": (1920, 1080), "slide": (1920, 1080),
    "4k": (3840, 2160), "a4": (595, 842), "letter": (612, 792),
    "instagram": (1080, 1350), "instagram-square": (1080, 1080), "square": (1080, 1080),
    "story": (1080, 1920), "reel": (1080, 1920), "tiktok": (1080, 1920), "facebook": (1200, 630),
    "x": (1200, 675), "twitter": (1200, 675), "linkedin": (1200, 1200), "linkedin-banner": (1584, 396),
    "youtube": (1280, 720), "youtube-thumbnail": (1280, 720), "og": (1200, 630), "banner": (1500, 500),
    "app-icon": (1024, 1024), "icon": (512, 512),
}
WEIGHTS = {"thin": 100, "extralight": 200, "light": 300, "regular": 400, "normal": 400, "medium": 500,
           "semibold": 600, "bold": 700, "extrabold": 800, "black": 900, "heavy": 900}
FACES = {100: ["Thin"], 200: ["Extra Light", "ExtraLight"], 300: ["Light"], 400: ["Regular"], 500: ["Medium"],
         600: ["Semi Bold", "SemiBold"], 700: ["Bold"], 800: ["Extra Bold", "ExtraBold"], 900: ["Black", "Heavy"]}
QUICK_STYLES = {"h1": (40, 700), "h2": (32, 700), "h3": (24, 600), "h4": (20, 600), "title": (28, 700),
                "subtitle": (18, 500), "body": (16, 400), "small": (14, 400), "caption": (12, 400),
                "label": (14, 500), "button": (16, 600), "display": (56, 800)}
JUSTIFY = {"start": "min", "center": "center", "end": "max", "between": "spaceBetween", "around": "spaceAround",
           "evenly": "spaceEvenly"}
ALIGN = {"start": "min", "center": "center", "end": "max", "baseline": "baseline"}
TEXT_ALIGN = {"left": "left", "center": "center", "right": "right", "justify": "justified"}
CASES = {"upper": "upper", "lower": "lower", "title": "title", "none": "original", "smallcaps": "smallCaps"}
SHADOWS = {"sm": ([0, 1], 3, "#0000001a"), "md": ([0, 4], 12, "#0000001f"), "lg": ([0, 12], 32, "#00000029"),
           "glow": ([0, 0], 24, None)}
PINS = {"top-left": ("min", "min"), "top": ("center", "min"), "top-right": ("max", "min"),
        "left": ("min", "center"), "center": ("center", "center"), "right": ("max", "center"),
        "bottom-left": ("min", "max"), "bottom": ("center", "max"), "bottom-right": ("max", "max")}
TRANSITIONS = {"instant": {"type": "instant"}, "dissolve": {"type": "dissolve"}, "smart": {"type": "smartAnimate"},
               **{f"{k}-{d}": {"type": t, "direction": d} for k, t in (("slide", "slideIn"), ("push", "push"),
                                                                     ("move", "moveIn"))
                  for d in ("left", "right", "top", "bottom")}}
COLOR_NAMES = {"white": "#ffffff", "black": "#000000", "transparent": None, "none": None}


def _circle(cx, cy, r):
    return f"M{cx + r} {cy} A{r} {r} 0 1 1 {cx - r} {cy} A{r} {r} 0 1 1 {cx + r} {cy}"


C = _circle
# Line icons on a 24 px grid, drawn for this tool (stroke 2, round caps): `icon NAME size= color=`.
ICONS = {
    "home": "M3 11 L12 3 L21 11 M5 9 V21 H19 V9 M10 21 V15 H14 V21",
    "search": C(11, 11, 7) + " M16 16 L21 21",
    "user": C(12, 8, 4) + " M4 21 C4 16 8 14 12 14 C16 14 20 16 20 21",
    "users": C(9, 8, 3.5) + " M2 20 C2 15.5 5 13.5 9 13.5 C13 13.5 16 15.5 16 20 M16 4.5 C18 5 19 6.5 19 8 "
             "C19 9.5 18 11 16 11.5 M18 14 C20.5 14.8 22 16.8 22 20",
    "menu": "M4 6 H20 M4 12 H20 M4 18 H20",
    "close": "M6 6 L18 18 M18 6 L6 18",
    "check": "M4 12 L10 18 L20 6",
    "plus": "M12 5 V19 M5 12 H19",
    "minus": "M5 12 H19",
    "heart": "M12 20 C5 15 2 11.5 2 8 C2 5 4.2 3 7 3 C9 3 11 4.2 12 6 C13 4.2 15 3 17 3 C19.8 3 22 5 22 8 "
             "C22 11.5 19 15 12 20 Z",
    "star": "M12 3 L14.6 9 L21 9.5 L16 13.8 L17.6 20 L12 16.6 L6.4 20 L8 13.8 L3 9.5 L9.4 9 Z",
    "bell": "M6 17 V11 C6 7.5 8.5 5 12 5 C15.5 5 18 7.5 18 11 V17 L20 19 H4 Z M10 21 H14 M12 3 V5",
    "settings": "M4 7 H14 M18 7 H20 M4 17 H6 M10 17 H20 M16 5 V9 M8 15 V19",
    "arrow-left": "M19 12 H5 M11 6 L5 12 L11 18", "arrow-right": "M5 12 H19 M13 6 L19 12 L13 18",
    "arrow-up": "M12 19 V5 M6 11 L12 5 L18 11", "arrow-down": "M12 5 V19 M6 13 L12 19 L18 13",
    "chevron-left": "M15 6 L9 12 L15 18", "chevron-right": "M9 6 L15 12 L9 18",
    "chevron-up": "M6 15 L12 9 L18 15", "chevron-down": "M6 9 L12 15 L18 9",
    "cart": "M3 4 H6 L8 16 H19 L21 7 H7 " + C(9.5, 20, 1.5) + " " + C(17.5, 20, 1.5),
    "mail": "M3 6 H21 V18 H3 Z M3 6 L12 13 L21 6",
    "lock": "M5 11 H19 V21 H5 Z M8 11 V7 C8 4.8 9.8 3 12 3 C14.2 3 16 4.8 16 7 V11",
    "play": "M7 4 L20 12 L7 20 Z", "pause": "M8 5 V19 M16 5 V19",
    "camera": "M3 7 H7 L9 4 H15 L17 7 H21 V20 H3 Z " + C(12, 13, 4),
    "calendar": "M3 5 H21 V21 H3 Z M3 10 H21 M8 3 V7 M16 3 V7",
    "clock": C(12, 12, 9) + " M12 7 V12 L15 15",
    "trash": "M4 7 H20 M9 7 V4 H15 V7 M6 7 L7 21 H17 L18 7 M10 11 V17 M14 11 V17",
    "edit": "M4 20 V16 L15 5 L19 9 L8 20 Z M13 7 L17 11",
    "share": "M12 3 V15 M7 8 L12 3 L17 8 M5 13 V21 H19 V13",
    "download": "M12 3 V15 M7 10 L12 15 L17 10 M5 21 H19",
    "upload": "M12 15 V3 M7 8 L12 3 L17 8 M5 21 H19",
    "filter": "M3 5 H21 L14 13 V20 L10 18 V13 Z",
    "grid": "M4 4 H10 V10 H4 Z M14 4 H20 V10 H14 Z M4 14 H10 V20 H4 Z M14 14 H20 V20 H14 Z",
    "list": "M9 6 H20 M9 12 H20 M9 18 H20 M4 6 H4.5 M4 12 H4.5 M4 18 H4.5",
    "info": C(12, 12, 9) + " M12 11 V17 M12 7.5 V8",
    "alert": "M12 3 L22 20 H2 Z M12 9 V14 M12 17 V17.5",
    "eye": "M2 12 C5 6 19 6 22 12 C19 18 5 18 2 12 Z " + C(12, 12, 3),
    "image": "M3 5 H21 V19 H3 Z M3 16 L9 11 L13 15 L16 12 L21 17 " + C(16, 9, 1.5),
    "map-pin": "M12 21 C12 21 5 14.5 5 9.5 C5 5.4 8.1 2.5 12 2.5 C15.9 2.5 19 5.4 19 9.5 C19 14.5 12 21 12 21 Z "
               + C(12, 9.5, 2.5),
    "chat": "M4 4 H20 V16 H9 L4 20 Z",
    "send": "M3 11 L21 3 L13 21 L11 13 Z M11 13 L21 3",
    "globe": C(12, 12, 9) + " M3 12 H21 M12 3 C8.5 6.5 8.5 17.5 12 21 M12 3 C15.5 6.5 15.5 17.5 12 21",
    "bookmark": "M6 3 H18 V21 L12 16 L6 21 Z",
    "logout": "M14 4 H20 V20 H14 M10 8 L6 12 L10 16 M6 12 H16",
    "refresh": "M20 12 A8 8 0 1 1 17.7 6.3 M20 3 V8 H15",
    "phone": "M5 3 H9 L11 8 L8.5 9.5 C9.5 11.8 12.2 14.5 14.5 15.5 L16 13 L21 15 V19 C21 20.1 20.1 21 19 21 "
             "C10.2 21 3 13.8 3 5 C3 3.9 3.9 3 5 3 Z",
    "sword": "M18 3 H21 V6 L10 17 L7 14 Z M5 12 L12 19 M7.5 16.5 L4 20",
    "shield": "M12 3 L20 6 V12 C20 16.5 16.5 19.5 12 21 C7.5 19.5 4 16.5 4 12 V6 Z",
    "coin": C(12, 12, 9) + " " + C(12, 12, 5),
    "trophy": "M8 4 H16 V10 C16 12.2 14.2 14 12 14 C9.8 14 8 12.2 8 10 Z M8 6 H4 C4 9 6 10 8 10 "
              "M16 6 H20 C20 9 18 10 16 10 M12 14 V18 M8 21 H16 M9 18 H15",
    "gamepad": "M6 8 H18 C20.2 8 22 9.8 22 12 V14 C22 16.2 20.2 18 18 18 C16.5 18 15.5 17 15 16 H9 C8.5 17 7.5 18 "
               "6 18 C3.8 18 2 16.2 2 14 V12 C2 9.8 3.8 8 6 8 Z M6 13 H10 M8 11 V15 M15 12 H15.5 M18 14 H18.5",
    "potion": "M9 3 H15 M10 3 V9 L5 18.5 C4.5 19.8 5.2 21 6.5 21 H17.5 C18.8 21 19.5 19.8 19 18.5 L14 9 V3 M7 15 H17",
    "bolt": "M13 2 L4 14 H12 L11 22 L20 10 H12 Z",
    "volume": "M4 9 H8 L13 5 V19 L8 15 H4 Z M17 9 C18.5 10.5 18.5 13.5 17 15 M19.5 6.5 C22.5 9.5 22.5 14.5 19.5 17.5",
    "music": "M9 18 V5 L20 3 V16 " + C(6, 18, 3) + " " + C(17, 16, 3),
    "battery": "M3 8 H19 V16 H3 Z M21 11 V13 M6 11 V13 M9 11 V13",
    "wifi": "M2 9 C8 3.5 16 3.5 22 9 M5 12.5 C9 8.8 15 8.8 19 12.5 M8.5 16 C10.5 14.3 13.5 14.3 15.5 16 M12 19.5 H12.5",
    "map": "M3 6 L9 3 L15 6 L21 3 V18 L15 21 L9 18 L3 21 Z M9 3 V18 M15 6 V21",
    "flag": "M5 21 V4 M5 4 H17 L15 8 L17 12 H5",
    "gift": "M3 8 H21 V12 H3 Z M5 12 V21 H19 V12 M12 8 V21 M12 8 C10 4 7 4 7 6 C7 8 12 8 12 8 "
            "C12 8 17 8 17 6 C17 4 14 4 12 8",
    "skull": "M12 3 C7 3 4 6.5 4 11 C4 13.5 5.5 15.5 7 16.5 V20 H17 V16.5 C18.5 15.5 20 13.5 20 11 C20 6.5 17 3 12 3 Z "
             + C(9, 11, 1.5) + " " + C(15, 11, 1.5) + " M10 20 V17 M14 20 V17",
    "key": C(8, 15, 4) + " M11 12 L20 3 M17 6 L20 9 M15 8 L17 10",
    "dot": C(12, 12, 4),
}
del C


def scale_path(path: str, k: float) -> str:
    """Scale an absolute SVG path (M L H V C Q A Z) by k; arc radii scale, arc angles and flags don't."""
    out, cmd, nums = [], "", []
    toks = re.findall(r"[MLHVCQAZ]|-?\d*\.?\d+", path)

    def flush():
        if not cmd:
            return
        if cmd == "A":
            vals = [v * k if i % 7 in (0, 1, 5, 6) else v for i, v in enumerate(nums)]
        else:
            vals = [v * k for v in nums]
        out.append(cmd + " ".join(fmt(round(v, 2)) for v in vals))

    for t in toks:
        if t.isalpha():
            flush()
            cmd, nums = t, []
        else:
            nums.append(float(t))
    flush()
    return " ".join(out)


# ---------- the plan's words ----------

LAYER = ("name", "fill", "gradient", "stroke", "thick", "radius", "opacity", "shadow", "blur", "backdrop",
         "width", "height", "at", "pin", "margin", "rotate", "go", "transition", "hidden", "clip")
BOX = LAYER + ("padding", "gap", "justify", "align", "wrap", "layout", "cols", "rows", "color", "font", "mode")
TEXTS = ("name", "color", "size", "weight", "font", "align", "line", "spacing", "case", "style", "width", "height",
         "at", "pin", "margin", "rotate", "opacity", "go", "transition", "hidden", "underline", "strike", "lines")
USAGE = {
    "screen": "screen NAME [size=iphone|desktop|hd|instagram|WxH] [fill=] [padding=24] [gap=16] "
              "[layout=column|row|grid|none] [color=] [mode=dark]",
    "row": "row [gap=12] [padding=] [justify=start|center|end|between] [align=center] [fill=] [radius=] [width=]",
    "column": "column [gap=12] [padding=] [justify=] [align=start|center|end] [fill=] [radius=] [width=]",
    "grid": "grid [cols=2] [gap=12] [padding=] [width=fill]",
    "card": "card [padding=16] [gap=8] [fill=#ffffff] [radius=16] [shadow=md|sm|lg|none] [width=]",
    "frame": "frame [WxH] [fill=] [radius=]   (no auto layout: children need at=X,Y or pin=)",
    "component": "component NAME [layout=row|column] [padding=] [gap=] [fill=] [radius=]   (then its lines, indented)",
    "variants": "variants NAME   (then indented `variant prop=value ...` lines, each with its own lines)",
    "variant": "variant PROP=VALUE [PROP2=VALUE] [fill=] ...   (only inside `variants NAME`)",
    "inside": "inside LAYER   (add the indented lines into a frame of the --on document)",
    "text": "text WORDS [size=16] [weight=bold] [color=] [font=] [align=left|center|right] [width=fill] "
            "[style=h1|h2|body|NAME] [line=] [spacing=] [case=upper]",
    "button": "button LABEL [fill=] [color=] [style=solid|outline|ghost] [icon=NAME] [radius=10] [size=16] "
              "[width=fill] [go=SCREEN]",
    "input": "input PLACEHOLDER [label=] [value=] [icon=NAME] [width=fill]",
    "toggle": "toggle on|off [color=]",
    "checkbox": "checkbox LABEL [checked=true] [color=]",
    "badge": "badge TEXT [fill=] [color=]",
    "avatar": "avatar INITIALS|FILE [size=40] [fill=]",
    "icon": "icon NAME|EMOJI [size=24] [color=]   (names: figcraft-lite icons)",
    "image": "image FILE|WxH [WxH] [fit=fill|fit|crop|tile] [radius=]   (WxH alone: a grey placeholder)",
    "rect": "rect WxH [fill=] [radius=] [stroke=] [thick=]",
    "circle": "circle DIAMETER [fill=] [stroke=]",
    "ellipse": "ellipse WxH [fill=]",
    "star": "star DIAMETER [points=5] [fill=]",
    "polygon": "polygon DIAMETER [sides=6] [fill=]",
    "line": "line LENGTH [stroke=] [thick=1] [rotate=]",
    "path": "path SVG-PATH-DATA [fill=] [stroke=] [thick=]   (e.g. path M0 0 L40 0 L20 30 Z)",
    "divider": "divider [color=#e4e7ec] [thick=1]",
    "spacer": "spacer [SIZE]   (no SIZE: takes the free space)",
    "bar": "bar VALUE(0-1 or N%) [fill=#3366ff] [track=#e4e7ec] [width=fill] [height=8]",
    "chart": "chart bar|line V1,V2,... [width=320] [height=160] [fill=] [gap=8]",
    "color": "color NAME #rrggbb [dark=#rrggbb]   (then fill=NAME, color=NAME anywhere)",
    "textstyle": "textstyle NAME [size=16] [weight=regular] [font=] [line=] [spacing=]   (then text ... style=NAME)",
    "font": "font FAMILY   (every text's font unless it says font=)",
    "template": "template NAME   (start from a FigCraft starter: figcraft-lite templates; first line)",
    "use": "use COMPONENT [TEXT] [PROP=VALUE ...] [width=fill] [go=SCREEN]",
    "set": "set LAYER key=value ... [all=true]   (change a layer of the --on document or template: text=, fill=, "
           "color=, size=, hidden=true ...; LAYER is a name, Screen/Name, or Name#2)",
    "delete": "delete LAYER",
    "step": "step ID key=value ...   (any FigCraft command: figcraft-lite commands WORD; $NAME = a named layer)",
}
CONTAINERS = ("screen", "row", "column", "grid", "card", "frame", "component", "variants", "variant", "inside")
ALIASES = {"col": "column", "stack": "column", "vstack": "column", "hstack": "row", "box": "frame",
           "rectangle": "rect", "label": "text", "heading": "text", "title": "text", "paragraph": "text",
           "img": "image", "picture": "image", "hr": "divider", "separator": "divider", "progress": "bar",
           "switch": "toggle", "field": "input", "textfield": "input", "tag": "badge", "chip": "badge",
           "page": "screen", "artboard": "screen", "instance": "use", "styles": "textstyle", "token": "color"}
HINTS = {
    "export": "saving is make's OUT (its ending decides: .png .svg .pdf .figcraft ...), not a plan line",
    "save": "saving is make's OUT, not a plan line",
    "border": "use stroke=#d0d5dd thick=1 on the layer's line",
    "background": "use fill=#rrggbb on the screen or box line",
    "link": "use go=SCREEN on the line of the layer to click",
    "prototype": "use go=SCREEN on the line of the layer to click",
    "group": "use row or column (auto layout), or frame WxH with children at=X,Y",
    "auto-layout": "use row, column or grid", "autolayout": "use row, column or grid",
    "hud": "use screen NAME size=hd, then pin=top-left|top-right|bottom-left... on its lines",
    "variable": "use color NAME #hex (then fill=NAME)", "style": "use textstyle NAME size= weight=",
}
# Settings each word takes, besides any FigCraft layer property (node.set keys such as letterSpacing).
SETTINGS = {
    "screen": BOX + ("size",), "row": BOX, "column": BOX, "grid": BOX, "card": BOX, "frame": BOX,
    "component": BOX, "variant": BOX, "variants": ("name",), "inside": (),
    "text": TEXTS, "button": LAYER + ("color", "style", "icon", "size", "weight", "font", "padding", "gap"),
    "input": LAYER + ("label", "value", "icon", "color", "size", "font"),
    "toggle": LAYER + ("color",), "checkbox": LAYER + ("checked", "color", "size", "font"),
    "badge": LAYER + ("color", "size", "font", "padding"), "avatar": LAYER + ("size", "color"),
    "icon": LAYER + ("size", "color"), "image": LAYER + ("fit",),
    "rect": LAYER, "circle": LAYER, "ellipse": LAYER, "star": LAYER + ("points", "inner"),
    "polygon": LAYER + ("sides",), "line": LAYER + ("color",), "path": LAYER, "divider": LAYER + ("color",),
    "spacer": ("name",), "bar": LAYER + ("track",), "chart": LAYER + ("gap", "color"),
    "color": ("dark",), "textstyle": ("size", "weight", "font", "line", "spacing", "case"), "font": (),
    "template": (), "use": LAYER + ("text",), "set": None, "delete": (), "step": None,
}
LEAVES_WITH_PROPS = set(SETTINGS) - {"color", "textstyle", "font", "template", "delete", "step", "spacer",
                                     "variants", "inside", "set"}

HELP = """figcraft-lite: design screens, game UI, components and tokens with FigCraft, checked before anything runs.

  make PLAN OUT [OUT...] [--on DOC] [--scale N] [--only NAME]
                         build the PLAN (a file, or the lines in quotes) and save each OUT by its ending:
                         .figcraft (FigCraft's file) .fig .penpot .json, .png .jpg .webp .svg (the screens;
                         one picture), .pdf (a page per screen), or a folder/ (a file per screen, --as png)
                         --on DOC: start from a .figcraft .fig .sketch .penpot .json .svg (never changed)
  check PLAN [--on DOC]  report every mistake in a PLAN without running it
  export DOC OUT [--scale N|1,2,3] [--only NAME] [--as png] [--page NAME]
                         save a design (.figcraft .fig .sketch .penpot .json .svg) as any OUT kind above
  info DOC               pages, frames with sizes, components, colours, text styles, fonts, import notes
  tree DOC [NAME] [--page NAME]   every layer: type, name, size, place, colours, text, layout
  look DOC [NAME...] [--page NAME]   each frame's size, brightness, average colour and 3x3 colour grid
  audit DOC [--strict]   FigCraft's design review: contrast, tiny text, clipped text, off-grid spacing
  code DOC NAME OUT      a frame as code: .html .jsx .tsx .vue .css .swift .kt .dart
  tokens DOC OUT         the colour tokens: .css, .json (FigCraft/Figma variables) or .dart
  sizes                  size words and FigCraft's device/social presets for screen size=
  icons                  icon names for `icon NAME`
  fonts [WORD]           installed font families for font=
  templates              FigCraft's starter files for `template NAME`
  commands [WORD]        FigCraft's commands (for `step` lines)
  params ID              one command's parameters
  start [DOC]            open FigCraft with remote control (its own window, port 7963)
  show PLAN              build a PLAN in the open app
  do ID [key=value ...]  run one command in the open app
  save OUT               save the open app's design (.figcraft .fig .penpot .png .svg .pdf)
  quit                   close the app that start opened

Plan (indent children under screen/row/column/grid/card/frame/component; # comments ok):
  color primary #3366ff
  screen Login size=iphone padding=24 gap=16
    text Welcome back style=h1
    input Email label=Email
    button Sign in width=fill go=Home
  screen Home size=iphone
    row justify=between
      text Hi, Ann size=20 weight=bold
      icon bell
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


# ---------- what FigCraft offers ----------

_CAT: dict = {}


def run_script(steps: list[dict], args=(), timeout: int = 900) -> list[dict]:
    """One headless `figcraft-cli run` of steps; the result lines (a failed step's line says ok:false)."""
    STATE.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".json", dir=STATE, delete=False) as f:
        json.dump([{k: v for k, v in s.items() if not k.startswith("_")} for s in steps], f)
        name = f.name
    try:
        run = APP.launch("run", name, *args)  # inside the try: the plan file goes even when nothing is found
        proc = subprocess.run(run.argv, env=run.env, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        fail(f"can't run {run.argv[0]}: {APP.missing()}")
    except subprocess.TimeoutExpired:
        fail(f"FigCraft took longer than {timeout} s")
    finally:
        os.unlink(name)
    APP.check_installed(proc.stderr)
    res = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.startswith("{")]
    if proc.returncode and not any(r.get("ok") is False for r in res):
        err = [ln for ln in proc.stderr.strip().splitlines() if ln.strip()]
        raise Failed((err[-1] if err else "figcraft-cli failed").removeprefix("error: "))
    return res


def catalog() -> dict:
    """Commands (with node.set's property names), presets, fonts and templates, from FigCraft itself."""
    if not _CAT:
        cmds = APP.json("commands", "--json")
        _CAT["commands"] = {c["id"]: c.get("params") for c in cmds}
        res = run_script([{"command": "frame.presets", "params": {}}, {"command": "text.fonts", "params": {}},
                          {"command": "template.list", "params": {}}])
        _CAT["presets"] = {p["name"]: (int(p["width"]), int(p["height"])) for p in res[0]["result"]}
        _CAT["fonts"] = res[1]["result"]
        _CAT["templates"] = {t["id"]: t for t in res[2]["result"]}
        _CAT["props"] = node_props(_CAT["commands"].get("node.set") or "")
    return _CAT


def node_props(doc: str) -> set[str]:
    """node.set's property names from its one-line doc (`name, visible, opacity (0-1), ...`)."""
    names, depth, piece = set(), 0, ""
    for ch in doc + ",":
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            names.update(re.findall(r"(?:^|/)\s*([a-z][A-Za-z]*)", piece.strip()))
            piece = ""
            continue
        if depth == 0:
            piece += ch
    return names


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def screen_size(v: str):
    """size= -> (w, h): a size word, WxH, or a FigCraft preset name (any case, dashes for spaces)."""
    v = str(v).strip()
    if m := re.fullmatch(r"(\d+)\s*[xX×]\s*(\d+)", v):
        return int(m.group(1)), int(m.group(2))
    if slug(v) in SIZES:
        return SIZES[slug(v)]
    for name, wh in catalog()["presets"].items():
        if slug(name) == slug(v):
            return wh
    return None


def font_family(name: str) -> str | None:
    fonts = catalog()["fonts"]
    low = {f.lower(): f for f in fonts}
    return low.get(name.lower().strip())


_FACES: dict = {}


def font_faces(family: str) -> list[str]:
    if family not in _FACES:
        try:
            res = run_script([{"command": "text.fonts", "params": {"family": family}}])
            r = res[0].get("result")
            _FACES[family] = [s if isinstance(s, str) else s.get("style") or s.get("name", "") for s in
                              (r.get("styles", []) if isinstance(r, dict) else r or [])]
        except Failed:
            _FACES[family] = []
    return _FACES[family]


# ---------- the base document (--on DOC or a template): names of its layers ----------

class Base:
    """Layers, components, colours and text styles of the document a plan starts from."""

    def __init__(self) -> None:
        self.layers: dict[str, list[dict]] = {}  # name (and Frame/Name path) -> [{id, type, path}]
        self.components: dict[str, dict] = {}  # name -> {id, props {name: [options]}}
        self.colors: set[str] = set()
        self.collections: set[str] = set()
        self.styles: set[str] = set()
        self.right = 0  # right edge of the top-level frames, so new screens go beside them
        self.bottom = 0

    def load(self, steps: list[dict], args=()) -> None:
        res = run_script(steps + [{"command": "inspect.designContext", "params": {"scope": "page", "depth": 64,
                                                                                    "maxNodes": 20000}},
                                  {"command": "variable.list", "params": {}}], args)
        bad = [r for r in res if r.get("ok") is False]
        if bad:
            raise Failed(bad[0].get("error", "FigCraft could not read it"))
        ctx, var = res[-2]["result"], res[-1]["result"]
        for n in ctx.get("nodes", []):
            b = (n.get("derived") or {}).get("absoluteBounds") or {}
            self.right = max(self.right, b.get("x", 0) + b.get("width", 0))
            self.bottom = max(self.bottom, b.get("y", 0) + b.get("height", 0))
            self.walk(n, "")
        for cid, c in (ctx.get("components") or {}).items():
            props = {p["name"]: p.get("options") or [] for p in c.get("properties", []) if p.get("type") == "variant"}
            self.components.setdefault(c["name"], {"id": int(cid), "props": props, "texts": []})
        self.colors = {v["name"] for v in var.get("variables", [])}
        self.collections = {c["name"] for c in var.get("collections", [])}
        self.styles = {s["name"] for s in (ctx.get("styles") or {}).values() if s.get("type") == "text"}

    def walk(self, n: dict, path: str, in_layout: bool = False) -> None:
        p = f"{path}/{n['name']}" if path else n["name"]
        entry = {"id": n["id"], "type": n["type"], "path": p, "in_layout": in_layout, "layout": bool(
            ((n.get("explicit") or {}).get("layout") or {}).get("mode", "none") not in ("none", None))}
        self.layers.setdefault(n["name"], []).append(entry)
        chars = ((n.get("explicit") or {}).get("characters") or "").strip()
        for said in {chars, " ".join(chars.split()), " / ".join(x.strip() for x in chars.splitlines() if x.strip())}:
            if said and said != n["name"] and entry not in self.layers.get(said, []):
                self.layers.setdefault(said, []).append(entry)  # a text is also found by what it says
        if path:
            self.layers.setdefault(p, []).append(entry)
            top = p.split("/")[0]
            if f"{top}/{n['name']}" != p:  # Screen/Layer, whatever lies between
                self.layers.setdefault(f"{top}/{n['name']}", []).append(entry)
        for c in n.get("children") or []:
            self.walk(c, p, entry["layout"])

    def find(self, name: str, where: str, chk: Problems) -> dict | None:
        nth = None
        if m := re.fullmatch(r"(.+)#(\d+)", name):
            name, nth = m.group(1), int(m.group(2))
        hits = self.layers.get(name)
        if hits:
            hits = [h for h in hits if h["path"] == name] or hits
            if nth is not None:
                if not 1 <= nth <= len(hits):
                    chk.add(where, f'"{name}" names {len(hits)} layer(s), so #{nth} is not one of them')
                    return None
                return hits[nth - 1]
        if not hits:
            chk.add(where, f'no layer "{name}" in the document{did_you_mean(name, self.layers)}; '
                           "list them with: figcraft-lite tree DOC")
            return None
        if len(hits) > 1:
            chk.add(where, f'"{name}" names {len(hits)} layers; say which with its path ('
                           + ", ".join(h["path"] for h in hits[:4]) + f'), or #N for the Nth: {name}#2')
            return None
        return hits[0]


# ---------- reading the plan into a tree ----------

class Item:
    def __init__(self, where: str, indent: int, word: str, arg: str, opts: dict, line: str) -> None:
        self.where, self.indent, self.word, self.arg, self.opts, self.line = where, indent, word, arg, opts, line
        self.children: list[Item] = []
        self.parent: Item | None = None
        self.ref = "n" + where.split()[-1]

    def __repr__(self) -> str:
        return f"<{self.word} {self.arg} @{self.where}>"


def read_items(text: str, chk: Problems) -> list[Item]:
    """Indented plan lines -> a tree of Items (top-level list). Tabs count as 4 spaces."""
    roots: list[Item] = []
    stack: list[Item] = []
    for n, raw in enumerate(text.splitlines(), 1):
        raw = raw.replace("\t", "    ").rstrip()
        body = raw.lstrip()
        indent = len(raw) - len(body)
        body = re.sub(r"^(?:[-*]|\d+[.)])\s+", "", body)
        if not body or body.startswith("#") or body.startswith("//"):
            continue
        where = f"line {n}"
        head = body.split(" ")[0].lower()
        if head in ("step", "steps", "set"):
            opts, rest = {}, body
        else:
            opts, rest = settings(" " + body)
            rest = rest.strip()
        word, _, arg = rest.partition(" ")
        word = word.lower()
        word = ALIASES.get(word, word)
        item = Item(where, indent, word, arg.strip(), opts, body)
        if word == "text" and head in ("heading", "title") and "style" not in opts:
            item.opts["style"] = "h2" if head == "heading" else "title"
        while stack and stack[-1].indent >= indent:
            stack.pop()
        if stack:
            parent = stack[-1]
            if parent.word not in CONTAINERS:
                chk.add(where, f'this line is indented under "{parent.word}" (line {parent.where.split()[-1]}), '
                               f"which can't hold other lines; only {', '.join(CONTAINERS[:-2])} can. "
                               "Unindent it, or put both in a row/column")
            item.parent = parent
            parent.children.append(item)
        else:
            roots.append(item)
        stack.append(item)
    return roots


# ---------- compiling ----------

class Plan:
    """Plan lines -> FigCraft steps (one run), collecting every problem."""

    def __init__(self, text: str, base: Base | None, chk: Problems) -> None:
        self.chk, self.base = chk, base or Base()
        self.cat = catalog()
        self.props = self.cat["props"]
        self.steps: list[dict] = []
        self.roots = read_items(text, chk)
        self.colors: dict[str, dict] = {}  # name -> {light, dark, where}
        self.styles: dict[str, dict] = {}
        self.components: dict[str, dict] = {}  # name -> {ref, props {name: set(values)}, where}
        self.screens: dict[str, Item] = {}
        self.named: dict[str, str] = {}  # layer name -> ref, for $NAME and go=
        self.named_word: dict[str, str] = {}
        self.links: list[tuple[Item, str]] = []
        self.font = "Inter"
        self.template = None
        self.top_refs: list[str] = []  # screens and frames made at the top, for pictures
        self.holder = None
        self.id_where: dict = {}
        self.dark = False
        self.reads: list[Path] = []  # existing files the raw steps read (guarded as inputs)

    # ----- values -----

    def color(self, v, where: str, key: str):
        """A paint for fill/color/stroke: '#rrggbb', '#rrggbbaa', {$var: token}, or None for none."""
        if v is None:
            return None
        s = str(v).strip()
        if s.lower() in COLOR_NAMES:
            return COLOR_NAMES[s.lower()]
        if re.fullmatch(r"#[0-9a-fA-F]{3}", s):
            return "#" + "".join(c * 2 for c in s[1:])
        if re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", s):
            return s.lower()
        if s in self.colors or s in self.base.colors:
            return {"$var": s}
        names = list(self.colors) + list(self.base.colors)
        self.chk.add(where, f'{key}={s} is not a colour: write #rrggbb (or #rrggbbaa, see-through), or a name '
                            f'from a `color NAME #hex` line{did_you_mean(s, names) if names else ""}')
        return False

    def num(self, v, where: str, key: str, low=None, high=None):
        if isinstance(v, str) and v.endswith("%") and key in ("opacity",):
            v = v[:-1]
            try:
                v = float(v) / 100
            except ValueError:
                pass
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            try:
                v = float(v)
            except (TypeError, ValueError):
                self.chk.add(where, f"{key} must be a number, not {json.dumps(v)}")
                return None
        if (low is not None and v < low) or (high is not None and v > high):
            self.chk.add(where, f"{key} must be from {fmt(low)} to {fmt(high)}, not {fmt(v)}")
            return None
        return v

    def nums(self, v, where: str, key: str, counts=(1, 2, 4)):
        parts = [p for p in str(v).replace(" ", ",").split(",") if p]
        try:
            vals = [float(p) for p in parts]
        except ValueError:
            vals = []
        if len(vals) not in counts:
            self.chk.add(where, f"{key}={v}: write {' or '.join({1: 'N', 2: 'V,H', 3: 'A,B,C', 4: 'T,R,B,L'}[c] for c in counts)}"
                                " (numbers, e.g. 16 or 12,24)")
            return None
        return vals

    def padding(self, v, where):
        vals = self.nums(v, where, "padding")
        if vals is None:
            return None
        if len(vals) == 1:
            return vals[0]
        if len(vals) == 2:
            return [vals[0], vals[1], vals[0], vals[1]]
        return vals

    def wh(self, arg: str, where: str, word: str):
        if m := re.fullmatch(r"(\d+(?:\.\d+)?)\s*[xX×]\s*(\d+(?:\.\d+)?)", arg.strip()):
            return float(m.group(1)), float(m.group(2))
        self.chk.add(where, f'{word} needs a size like 200x120, not "{arg}"; usage: {USAGE[word]}')
        return None

    def weight(self, v, where):
        if isinstance(v, (int, float)) and not isinstance(v, bool) and 100 <= v <= 900:
            return int(v)
        w = WEIGHTS.get(str(v).lower().replace("-", "").replace(" ", ""))
        if not w:
            self.chk.add(where, f"weight must be 100-900 or one of: {', '.join(WEIGHTS)} (not {json.dumps(v)})"
                                f"{did_you_mean(str(v), WEIGHTS)}")
        return w

    def fontname(self, v, where):
        fam = font_family(str(v))
        if not fam:
            self.chk.add(where, f'no font "{v}" installed{did_you_mean(str(v), self.cat["fonts"])}; list them: '
                                "figcraft-lite fonts WORD")
        return fam

    def ref(self, item_or_ref) -> dict:
        return {"$ref": item_or_ref.ref if isinstance(item_or_ref, Item) else item_or_ref}

    def add(self, item_where: str, command: str, params: dict, ref: str | None = None) -> dict:
        s = {"_where": item_where, "command": command, "params": params}
        if ref:
            s["as"] = ref
        self.steps.append(s)
        return s

    # ----- inherited text settings -----

    def inherited(self, item: Item, key: str):
        p = item.parent
        while p:
            if key in p.opts:
                return p.opts[key]
            p = p.parent
        return None

    def parent_layout(self, item: Item) -> str | None:
        """'vertical', 'horizontal', 'grid' or None for the frame this item goes into."""
        p = item.parent
        if p is None:
            return None
        if p.word == "inside":
            hit = getattr(p, "target", None)
            return "vertical" if hit and hit.get("layout") else None
        if p.word == "variants":
            return None
        return getattr(p, "layout", None)

    # ----- the pieces every layer shares -----

    def layer_props(self, item: Item, props: dict, kind: str = "box") -> None:
        """name/fill/stroke/radius/opacity/shadow/blur/size/at/rotate/hidden/clip and raw node.set keys."""
        o, w, chk = item.opts, item.where, self.chk
        allowed = SETTINGS.get(item.word) or ()
        for k in o:
            if k not in allowed and k not in self.props and not self.variant_key(item, k):
                hint = did_you_mean(k, list(allowed) + ["fill", "stroke"])
                chk.add(w, f'unknown setting "{k}"{hint} (usage: {USAGE.get(item.word, "")})')
        for k, v in o.items():  # raw FigCraft properties pass through (checked by name above)
            if k in self.props and k not in allowed and not self.variant_key(item, k):
                props[k] = v
        if "name" in o:
            props["name"] = str(o["name"])
        if "fill" in o and kind != "text":
            c = self.color(o["fill"], w, "fill")
            if c is not False:
                props["fill"] = c if c is not None else None
                if c is None:
                    props.pop("fill")
                    props["fills"] = []
        if "gradient" in o:
            stops = [self.color(s, w, "gradient") for s in str(o["gradient"]).split(",")]
            if len(stops) < 2 or any(s is False or s is None or isinstance(s, dict) for s in stops):
                chk.add(w, "gradient=#top,#bottom needs two or more #rrggbb colours, e.g. gradient=#ff7a18,#af002d")
            else:
                props["fills"] = [{"type": "linearGradient", "stops": stops}]
                props.pop("fill", None)
        if "stroke" in o:
            c = self.color(o["stroke"], w, "stroke")
            if c not in (False,):
                props["stroke"] = c
                props["strokeWeight"] = self.num(o.get("thick", 1), w, "thick", 0, 100) or 1
        elif "thick" in o and item.word not in ("line", "divider"):
            chk.add(w, "thick= is the stroke's width: add stroke=#rrggbb too")
        if "radius" in o:
            r = self.nums(o["radius"], w, "radius", (1, 4))
            if r:
                props["cornerRadius"] = r[0] if len(r) == 1 else r
        if "opacity" in o and (v := self.num(o["opacity"], w, "opacity", 0, 1)) is not None:
            props["opacity"] = v
        effects = []
        if "shadow" in o and str(o["shadow"]) not in ("none", "false"):
            key = {"true": "md"}.get(str(o["shadow"]).lower(), str(o["shadow"]).lower())
            if key not in SHADOWS:
                chk.add(w, f"shadow must be one of: sm, md, lg, glow, none (not {json.dumps(o['shadow'])})")
            else:
                off, rad, col = SHADOWS[key]
                if key == "glow":
                    col = (self.color(o.get("fill", "#3366ff"), w, "fill") or "#3366ff")
                    col = col + "aa" if isinstance(col, str) and len(col) == 7 else "#3366ffaa"
                effects.append({"type": "dropShadow", "color": col, "offset": off, "radius": rad})
        if "blur" in o and (v := self.num(o["blur"], w, "blur", 0, 250)) is not None:
            effects.append({"type": "layerBlur", "radius": v})
        if "backdrop" in o and (v := self.num(o["backdrop"], w, "backdrop", 0, 250)) is not None:
            effects.append({"type": "backgroundBlur", "radius": v})
        if effects:
            props["effects"] = effects
        if "rotate" in o and (v := self.num(o["rotate"], w, "rotate", -360, 360)) is not None:
            props["rotation"] = v
        if o.get("hidden") is True:
            props["visible"] = False
        if "clip" in o:
            props["clip"] = o["clip"] is True
        self.sizing(item, props, kind)
        self.position(item, props)

    def variant_key(self, item: Item, k: str) -> bool:
        if item.word == "variant":
            return k not in SETTINGS["variant"] and k not in self.props
        if item.word == "use":
            comp = self.components.get(getattr(item, "comp", "")) or self.base.components.get(
                getattr(item, "comp", ""))
            return bool(comp) and k in comp["props"]
        return False

    def sizing(self, item: Item, props: dict, kind: str) -> None:
        o, w = item.opts, item.where
        lay = self.parent_layout(item)
        for key, axis in (("width", "H"), ("height", "V")):
            v = o.get(key, getattr(item, "default_" + key, None))
            if v is None:
                continue
            if v == "fill":
                if not lay and item.parent is not None:
                    self.chk.add(w, f"{key}=fill needs a parent with auto layout (row, column, grid, card, screen); "
                                    f"give a number instead")
                elif item.parent is None:
                    self.chk.add(w, f"{key}=fill only works inside a row, column, grid, card or screen")
                else:
                    props["sizing" + axis] = "fill"
                    if kind == "text" and key == "width":
                        props["textAutoResize"] = "height"
            elif v == "hug":
                props["sizing" + axis] = "hug"
            else:
                n = self.num(v, w, key, 0, 100000)
                if n is not None:
                    props[key] = n
                    if kind in ("box", "text"):
                        props["sizing" + axis] = "fixed"
                    if kind == "text" and key == "width":
                        props["textAutoResize"] = "height"

    def position(self, item: Item, props: dict) -> None:
        o, w = item.opts, item.where
        if "at" in o:
            xy = self.nums(o["at"], w, "at", (2,))
            if xy:
                props["x"], props["y"] = xy
                if self.parent_layout(item):
                    props["absolute"] = True

    def known_size(self, item: Item | None):
        """(w, h) of a frame whose size the plan states (screens, frames with width/height numbers)."""
        if item is None:
            return None
        if hasattr(item, "size") and item.size:
            return item.size
        wv, hv = item.opts.get("width"), item.opts.get("height")
        if isinstance(wv, (int, float)) and isinstance(hv, (int, float)):
            return wv, hv
        return None

    def node(self, item: Item, params: dict, ref: str | None = None) -> dict:
        """A node.create step for item, inside its parent, with pin= wrapped in an overlay frame."""
        parent = self.parent_param(item)
        if "pin" in item.opts:
            corner = str(item.opts["pin"]).lower()
            size = self.known_size(item.parent)
            if corner not in PINS:
                self.chk.add(item.where, f"pin must be one of: {', '.join(PINS)} (not {json.dumps(item.opts['pin'])})"
                                         f"{did_you_mean(corner, PINS)}")
            elif not size:
                self.chk.add(item.where, "pin= needs a parent whose size is known: a screen, or a frame with "
                                         "width= and height= numbers")
            else:
                main, cross = PINS[corner]
                margin = self.num(item.opts.get("margin", 16), item.where, "margin", 0, 2000) or 0
                pin_ref = item.ref + "pin"
                pprops = {"fills": [], "layout": "horizontal", "mainAlign": main, "crossAlign": cross,
                          "padding": margin, "clip": False, "x": 0, "y": 0}
                if self.parent_layout(item):
                    pprops["absolute"] = True
                self.add(item.where, "node.create", {"type": "frame", "name": f"pin {corner}", "parent": parent,
                                                     "width": size[0], "height": size[1], "props": pprops,
                                                     "select": False}, pin_ref)
                parent = self.ref(pin_ref)
        elif "margin" in item.opts:
            self.chk.add(item.where, "margin= goes with pin= (space from the edge); inside rows use gap/padding")
        p = dict(params)
        if parent is not None:
            p["parent"] = parent
        p["select"] = False
        return self.add(item.where, "node.create", p, ref or item.ref)

    def parent_param(self, item: Item):
        p = item.parent
        while p is not None and p.word == "variants":
            p = p.parent
        if p is None:
            return self.ref(self.holder) if item.word in ("component", "variants", "variant") and self.holder else None
        if p.word == "inside":
            hit = getattr(p, "target", None)
            return hit["id"] if hit else None
        return self.ref(p)

    # ----- compiling a plan -----

    def compile(self) -> None:
        roots = self.roots
        # 1. definitions first: template, font, colours, text styles
        for it in roots:
            if it.word == "template":
                self.def_template(it, it is roots[0])
        for it in roots:
            if it.word == "font":
                self.no_children(it)
                if fam := self.fontname(it.arg, it.where):
                    self.font = fam
            elif it.word == "color":
                self.def_color(it)
        if self.colors:
            self.emit_colors()
        for it in roots:
            if it.word == "textstyle":
                self.def_textstyle(it)
        # names first, so go= and use can point forward
        for it in roots:
            if it.word == "screen":
                name = it.arg or f"Screen {len(self.screens) + 1}"
                if name in self.screens:
                    self.chk.add(it.where, f'there is already a screen "{name}" ({self.screens[name].where}): '
                                           "give each screen its own name")
                self.screens[name] = it
        self.collect_names(roots)
        # 2. components (into a holder frame below the screens)
        comps = [it for it in roots if it.word in ("component", "variants")]
        if comps:
            heights = [screen_size(it.opts.get("size", "iphone")) or (0, 0) for it in roots if it.word == "screen"]
            y = max([self.base.bottom] + [h for _, h in heights]) + 160 if heights or self.base.bottom else 0
            self.holder = "components"
            self.add("components", "node.create", {"type": "frame", "name": "Components", "x": 0, "y": y,
                                                   "select": False,
                                                   "props": {"layout": "horizontal", "wrap": False, "gap": 48,
                                                             "padding": 48, "fill": "#f4f5f7", "sizingH": "hug",
                                                             "sizingV": "hug", "crossAlign": "min"}}, "components")
            self.top_refs.append("components")
        for it in comps:
            self.emit(it)
        # 3. everything else, in plan order
        x = self.base.right + 100 if self.base.right else 0
        for it in roots:
            if it.word in ("template", "font", "color", "textstyle", "component", "variants"):
                continue
            if it.word in ("screen", "frame") or (it.word in CONTAINERS and it.word not in ("inside",)):
                it.x = x
                self.emit(it)
                size = getattr(it, "size", None) or self.known_size(it)
                x += (size[0] if size else 400) + 100
            else:
                self.emit(it)
        # 4. prototype links, once every screen exists
        self.emit_links()

    def collect_names(self, items: list[Item]) -> None:
        for it in items:
            if it.word == "component" and it.arg:
                self.components[it.arg] = {"ref": it.ref, "props": {}, "where": it.where, "texts": []}
                self.named[it.arg] = it.ref
            elif it.word == "variants" and it.arg:
                props: dict = {}
                for v in it.children:
                    if v.word == "variant":
                        for k, val in v.opts.items():
                            if k not in SETTINGS["variant"] and k not in self.props:
                                props.setdefault(k, set()).add(str(val))
                self.components[it.arg] = {"ref": "set" + it.ref, "props": props, "where": it.where, "texts": []}
                self.named[it.arg] = "set" + it.ref
            elif it.word == "screen":
                self.named[it.arg or ""] = it.ref
            if "name" in it.opts:
                self.named[str(it.opts["name"])] = it.ref
                self.named_word[str(it.opts["name"])] = it.word
            self.collect_names(it.children)

    def no_children(self, it: Item) -> None:
        if it.children:
            self.chk.add(it.children[0].where, f'"{it.word}" lines hold nothing: unindent this line')

    def def_template(self, it: Item, first: bool) -> None:
        tid = slug(it.arg).replace("-", "-")
        tmpls = self.cat["templates"]
        if not first:
            self.chk.add(it.where, "template NAME must be the plan's first line")
        elif tid not in tmpls:
            self.chk.add(it.where, f'no template "{it.arg}"{did_you_mean(it.arg, tmpls)}; list them: '
                                   "figcraft-lite templates")
        else:
            self.template = tid

    def def_color(self, it: Item) -> None:
        self.no_children(it)
        name, _, val = it.arg.partition(" ")
        self.chk.keys(it.opts, ("dark",), it.where, USAGE["color"])
        if not name or not val:
            self.chk.add(it.where, f"usage: {USAGE['color']}")
            return
        if not re.fullmatch(r"[A-Za-z][\w/-]*", name):
            self.chk.add(it.where, f'colour name "{name}": use letters, digits, - and / (e.g. primary, text/muted)')
            return
        light = self.color(val.strip(), it.where, name)
        dark = self.color(it.opts["dark"], it.where, "dark") if "dark" in it.opts else None
        if isinstance(light, dict) or light is None or isinstance(dark, dict):
            self.chk.add(it.where, f"color {name} needs a #rrggbb value (not another name or none)")
            return
        if light is not False and dark is not False:
            self.colors[name] = {"light": light, "dark": dark, "where": it.where}
            self.dark = self.dark or dark is not None

    def emit_colors(self) -> None:
        col = "Colors"
        if col not in self.base.collections:
            self.add("colours", "variable.createCollection",
                     {"name": col, **({"modes": ["Light", "Dark"]} if self.dark else {})})
        elif self.dark:
            self.add("colours", "variable.addMode", {"collection": col, "name": "Dark"})
        for name, c in self.colors.items():
            if name in self.base.colors:
                self.add(c["where"], "variable.set", {"variable": name, "value": c["light"]})
                continue
            if self.dark:
                vals = {"Light": c["light"], "Dark": c["dark"] or c["light"]}
                if col in self.base.collections:
                    vals = {"Mode 1": c["light"], "Dark": c["dark"] or c["light"]}
                self.add(c["where"], "variable.create", {"collection": col, "name": name, "type": "color",
                                                        "values": vals})
            else:
                self.add(c["where"], "variable.create", {"collection": col, "name": name, "type": "color",
                                                        "value": c["light"]})

    def def_textstyle(self, it: Item) -> None:
        self.no_children(it)
        self.chk.keys(it.opts, SETTINGS["textstyle"], it.where, USAGE["textstyle"])
        if not it.arg:
            self.chk.add(it.where, f"usage: {USAGE['textstyle']}")
            return
        fam = self.fontname(it.opts["font"], it.where) if "font" in it.opts else self.font
        val = {"fontFamily": fam or self.font}
        if "size" in it.opts and (s := self.num(it.opts["size"], it.where, "size", 1, 2000)) is not None:
            val["fontSize"] = s
        if "weight" in it.opts and (wt := self.weight(it.opts["weight"], it.where)):
            faces = font_faces(val["fontFamily"])
            names = [f for f in FACES[wt] if f in faces] or [f for f in faces if f.replace(" ", "").lower() ==
                                                             FACES[wt][0].replace(" ", "").lower()]
            if faces and not names:
                self.chk.add(it.where, f'{val["fontFamily"]} has no {FACES[wt][0]} face; it has: {", ".join(faces)}')
            val["fontStyle"] = names[0] if names else FACES[wt][0]
        if "line" in it.opts:
            val["lineHeight"] = self.line_value(it.opts["line"], it.where)
        if "spacing" in it.opts:
            val["letterSpacing"] = self.spacing_value(it.opts["spacing"], it.where)
        self.styles[it.arg] = val
        self.add(it.where, "style.create", {"type": "text", "name": it.arg, "value": val})

    def line_value(self, v, where):
        s = str(v)
        if s == "auto" or re.fullmatch(r"\d+(\.\d+)?%", s):
            return s
        n = self.num(v, where, "line", 0, 1000)
        return n

    def spacing_value(self, v, where):
        s = str(v)
        if re.fullmatch(r"-?\d+(\.\d+)?%", s):
            return s
        return self.num(v, where, "spacing", -100, 100)

    # ----- one line and its children -----

    def emit(self, it: Item) -> None:
        w = it.word
        fn = getattr(self, "w_" + w, None)
        if w in ("template", "font", "color", "textstyle"):
            self.chk.add(it.where, f'"{w}" lines go at the top of the plan, not inside a {it.parent.word}')
            return
        if fn is None:
            if w in HINTS:
                self.chk.add(it.where, f'"{w}" is not a plan word: {HINTS[w]}')
            else:
                words = sorted(set(USAGE) | set(ALIASES))
                self.chk.add(it.where, f'"{w}" is not a plan word{did_you_mean(w, words)}. Words: '
                                       f'{", ".join(k for k in USAGE)}')
            return
        if it.parent is None and w not in ("screen", "frame", "row", "column", "grid", "card", "component",
                                           "variants", "inside", "set", "delete", "step", "use") \
                and w in LEAVES_WITH_PROPS:
            self.chk.add(it.where, f'"{w}" must be inside a screen (indent it under a `screen NAME` line), or '
                                   "under `inside LAYER` with --on DOC")
            return
        fn(it)
        if w in ("text", "button", "input", "toggle", "checkbox", "badge", "avatar", "icon", "image", "rect",
                 "circle", "ellipse", "star", "polygon", "line", "path", "divider", "spacer", "bar", "chart",
                 "use", "frame", "row", "column", "grid", "card", "screen", "component", "variant"):
            if "go" in it.opts:
                self.links.append((it, str(it.opts["go"])))
            elif "transition" in it.opts:
                self.chk.add(it.where, "transition= goes with go=SCREEN")

    def children(self, it: Item) -> None:
        for c in it.children:
            self.emit(c)

    def box(self, it: Item, layout: str | None, defaults: dict, ntype: str = "frame", extra: dict | None = None):
        """A frame (or component) with auto layout and its children."""
        o, w = it.opts, it.where
        lay = {"row": "horizontal", "column": "vertical", "grid": "grid", "none": None,
               "horizontal": "horizontal", "vertical": "vertical"}
        if "layout" in o:
            if str(o["layout"]) not in lay:
                self.chk.add(w, f"layout must be row, column, grid or none (not {json.dumps(o['layout'])})")
            else:
                layout = lay[str(o["layout"])]
        it.layout = layout
        props: dict = {}
        if layout:
            props["layout"] = layout
        merged = {**defaults, **{k: v for k, v in o.items()}}
        if "fill" not in o and "gradient" not in o:
            if defaults.get("fill"):
                props["fill"] = defaults["fill"]
            else:
                props["fills"] = []
        if layout:
            if "padding" in merged and (pad := self.padding(merged["padding"], w)) is not None:
                props["padding"] = pad
            if "gap" in merged and (g := self.num(merged["gap"], w, "gap", -1000, 1000)) is not None:
                props["gap"] = g
                if layout == "grid" or o.get("wrap") is True:
                    props["crossGap"] = g
            if "justify" in merged:
                j = str(merged["justify"])
                if j not in JUSTIFY:
                    self.chk.add(w, f"justify must be one of: {', '.join(JUSTIFY)} (not {json.dumps(j)})"
                                    f"{did_you_mean(j, JUSTIFY)}")
                else:
                    props["mainAlign"] = JUSTIFY[j]
            if "align" in merged:
                a = str(merged["align"])
                if a not in ALIGN:
                    self.chk.add(w, f"align must be one of: {', '.join(ALIGN)} (not {json.dumps(a)})"
                                    f"{did_you_mean(a, ALIGN)}")
                else:
                    props["crossAlign"] = ALIGN[a]
            if o.get("wrap") is True:
                props["wrap"] = True
            if layout == "grid":
                cols = self.num(merged.get("cols", 2), w, "cols", 1, 100)
                props["gridColumns"] = int(cols or 2)
                if "rows" in o and (r := self.num(o["rows"], w, "rows", 1, 100)):
                    props["gridRows"] = int(r)
                else:
                    kids = len([c for c in it.children])
                    props["gridRows"] = max(1, -(-kids // int(cols or 2)))
                props["rowTracks"] = ["auto"] * props["gridRows"]
                wv = o.get("width", getattr(it, "default_width", defaults.get("default_width")))
                if wv is None or wv == "hug":  # a hugging grid: columns as wide as what they hold
                    props["columnTracks"] = ["auto"] * props["gridColumns"]
        else:
            for k in ("padding", "gap", "justify", "align", "wrap", "cols", "rows"):
                if k in o:
                    self.chk.add(w, f"{k}= needs auto layout: use row/column/grid, or layout=column on this line")
        if "clip" not in o and it.word not in ("screen", "frame"):
            props["clip"] = False  # rows, columns and cards show their children's shadows
        if "radius" not in o and "radius" in defaults:
            props["cornerRadius"] = defaults["radius"]
        if "shadow" not in o and defaults.get("shadow"):
            off, rad, col = SHADOWS[defaults["shadow"]]
            props["effects"] = [{"type": "dropShadow", "color": col, "offset": off, "radius": rad}]
        for k in ("default_width", "default_height"):
            if k in defaults:
                setattr(it, k, defaults[k])
        self.layer_props(it, props)
        if "color" in o and self.color(o["color"], w, "color") is False:
            pass
        if "font" in o:
            self.fontname(o["font"], w)
        params = {"type": ntype, "name": (extra or {}).pop("name", None) or o.get("name") or it.arg or
                  it.word.capitalize(), "props": props}
        params.update(extra or {})
        if "width" in props:
            params["width"] = props.pop("width")
        if "height" in props:
            params["height"] = props.pop("height")
        self.node(it, params)
        if "mode" in o:
            if str(o["mode"]).lower() not in ("dark", "light"):
                self.chk.add(w, "mode must be dark or light")
            elif not self.dark:
                self.chk.add(w, "mode=dark needs colours with dark= values (color NAME #light dark=#dark)")
            else:
                self.add(w, "variable.setMode", {"ids": [self.ref(it)], "collection": "Colors",
                                                 "mode": "Dark" if str(o["mode"]).lower() == "dark" else
                                                 ("Light" if "Colors" not in self.base.collections else "Mode 1")})
        self.children(it)

    def stretch(self, it: Item) -> dict:
        """CSS-like default: blocks in a column (or screen) take its width, when that width is set."""
        return {"default_width": "fill"} if self.parent_layout(it) == "vertical" and self.definite(it.parent) else {}

    def definite(self, it: Item | None) -> bool:
        """Is this frame's width set (a screen, a number, or fill inside a set width)? A hugging frame's
        width comes from its children, so a child that fills it would collapse to nothing."""
        if it is None:
            return False
        if it.word in ("screen", "inside"):
            return True
        w = it.opts.get("width", getattr(it, "default_width", None))
        if isinstance(w, (int, float)) and not isinstance(w, bool):
            return True
        return w == "fill" and self.definite(it.parent)

    def w_screen(self, it: Item) -> None:
        if it.parent is not None:
            self.chk.add(it.where, "a screen can't go inside another line: unindent it (use frame/column inside)")
            return
        size = screen_size(it.opts.get("size", "iphone"))
        if not size:
            names = list(SIZES) + [slug(n) for n in self.cat["presets"]]
            self.chk.add(it.where, f'size={it.opts.get("size")}: not a size{did_you_mean(slug(str(it.opts.get("size"))), names)}'
                                   "; write WxH (e.g. 1280x720) or a word from: figcraft-lite sizes")
            size = (393, 852)
        it.size = size
        self.top_refs.append(it.ref)
        lay = {"layout": "vertical"}
        o = it.opts
        defaults = {"padding": 24, "gap": 16, "fill": "#ffffff"}
        if str(o.get("layout", "")) == "none":
            defaults = {"fill": "#ffffff"}
        self.box(it, "vertical" if lay else None, defaults,
                 extra={"x": getattr(it, "x", 0), "y": 0, "width": size[0], "height": size[1],
                        "name": it.arg or f"Screen {len(self.top_refs)}"})
        for k in ("width", "height"):
            if k in o:
                self.chk.add(it.where, f"{k}= on a screen: use size=WxH instead")

    def w_frame(self, it: Item) -> None:
        size = None
        if it.arg:
            size = self.wh(it.arg, it.where, "frame")
            if size:
                it.opts.setdefault("width", size[0])
                it.opts.setdefault("height", size[1])
        lay = None
        if not (isinstance(it.opts.get("width"), (int, float)) and isinstance(it.opts.get("height"), (int, float))) \
                and "layout" not in it.opts:
            self.chk.add(it.where, "frame needs a size (frame 300x200) or a layout (or use row/column, which hug "
                                   "what they hold)")
        extra = {}
        if it.parent is None:
            top = self.base.right + 100 if self.base.right else 0
            extra = {"x": getattr(it, "x", top), "y": 0}
            self.top_refs.append(it.ref)
        self.box(it, lay, {}, extra=extra)

    def w_row(self, it: Item) -> None:
        self.top(it)
        spread = str(it.opts.get("justify", "start")) != "start"  # between/center/end need room to spread in
        self.box(it, "horizontal", {"gap": 12, "align": "center", **(self.stretch(it) if spread else {})},
                 extra=self.top_xy(it))

    def w_column(self, it: Item) -> None:
        self.top(it)
        self.box(it, "vertical", {"gap": 12, **self.stretch(it)}, extra=self.top_xy(it))

    def w_grid(self, it: Item) -> None:
        self.top(it)
        self.box(it, "grid", {"gap": 12, **self.stretch(it)}, extra=self.top_xy(it))

    def w_card(self, it: Item) -> None:
        self.top(it)
        d = {"padding": 16, "gap": 8, "fill": "#ffffff", "radius": 16, "shadow": "md"}
        if self.parent_layout(it) and self.definite(it.parent):
            d["default_width"] = "fill"
        self.box(it, "vertical", d, extra=self.top_xy(it))

    def top(self, it: Item) -> None:
        if it.parent is None:
            self.top_refs.append(it.ref)

    def top_xy(self, it: Item) -> dict:
        return {"x": getattr(it, "x", 0), "y": 0} if it.parent is None else {}

    def w_component(self, it: Item) -> None:
        if it.parent is not None and it.parent.word != "inside":
            self.chk.add(it.where, "a component goes at the top of the plan (not indented); place copies with "
                                   f"`use {it.arg or 'NAME'}`")
            return
        if not it.arg:
            self.chk.add(it.where, f"usage: {USAGE['component']}")
        self.box(it, "horizontal", {"gap": 8, "align": "center"}, ntype="component")

    def w_variants(self, it: Item) -> None:
        if it.parent is not None:
            self.chk.add(it.where, "variants go at the top of the plan (not indented)")
            return
        kids = [c for c in it.children if c.word == "variant"]
        for c in it.children:
            if c.word != "variant":
                self.chk.add(c.where, f'only `variant PROP=VALUE` lines go directly under variants (not "{c.word}"); '
                                      "indent the layers under each variant")
        if not it.arg or len(kids) < 2:
            self.chk.add(it.where, f"variants NAME needs two or more `variant PROP=VALUE` lines under it; "
                                   f"usage: {USAGE['variants']}")
            return
        for c in kids:
            self.emit(c)
        self.add(it.where, "component.combineVariants", {"ids": [self.ref(c) for c in kids]}, "set" + it.ref)
        self.add(it.where, "node.set", {"ids": [self.ref("set" + it.ref)], "props": {"name": it.arg}})

    def w_variant(self, it: Item) -> None:
        if it.parent is None or it.parent.word != "variants":
            self.chk.add(it.where, "variant lines go under `variants NAME` (indented)")
            return
        vprops = {k: v for k, v in it.opts.items() if k not in SETTINGS["variant"] and k not in self.props}
        if not vprops:
            self.chk.add(it.where, f"say what this variant is, e.g. variant state=hover; usage: {USAGE['variant']}")
        name = ", ".join(f"{k}={v}" for k, v in vprops.items())
        self.box(it, "horizontal", {"gap": 8, "align": "center"}, ntype="component", extra={"name": name})

    def w_inside(self, it: Item) -> None:
        if it.parent is not None:
            self.chk.add(it.where, "inside LAYER goes at the top of the plan (not indented)")
            return
        it.target = self.base.find(it.arg, it.where, self.chk) if self.base.layers else None
        if not self.base.layers:
            self.chk.add(it.where, "inside LAYER needs a document to add to: make PLAN OUT --on DOC")
        self.children(it)

    # ----- leaves -----

    def text_props(self, it: Item, props: dict) -> None:
        o, w = it.opts, it.where
        color = o.get("color", self.inherited(it, "color"))
        if color is not None and (c := self.color(color, w, "color")) is not False:
            props["fill"] = c if c is not None else None
            if c is None:
                props.pop("fill")
                props["fills"] = []
        font = o.get("font", self.inherited(it, "font"))
        props["fontFamily"] = (self.fontname(font, w) if font is not None else None) or self.font
        style = o.get("style")
        size, weight = None, None
        if style is not None:
            st = str(style)
            if st in self.styles or st in self.base.styles:
                it.style = st
            elif st.lower() in QUICK_STYLES:
                size, weight = QUICK_STYLES[st.lower()]
            else:
                names = list(self.styles) + list(self.base.styles) + list(QUICK_STYLES)
                self.chk.add(w, f'style={st}: no text style of that name{did_you_mean(st, names)} (quick styles: '
                                f'{", ".join(QUICK_STYLES)}; or define one: textstyle {st} size= weight=)')
        if "size" in o:
            size = self.num(o["size"], w, "size", 1, 2000)
        if "weight" in o:
            weight = self.weight(o["weight"], w)
        if size or not getattr(it, "style", None):
            props["fontSize"] = size or 16  # FigCraft's own default is 12, too small for screens
        if weight:
            props["fontWeight"] = weight
        if "align" in o:
            a = str(o["align"])
            if a not in TEXT_ALIGN:
                self.chk.add(w, f"align must be left, center, right or justify (not {json.dumps(a)})")
            else:
                props["textAlign"] = TEXT_ALIGN[a]
        if "line" in o:
            props["lineHeight"] = self.line_value(o["line"], w)
        if "spacing" in o:
            props["letterSpacing"] = self.spacing_value(o["spacing"], w)
        if "case" in o:
            cs = str(o["case"]).lower()
            if cs not in CASES:
                self.chk.add(w, f"case must be one of: {', '.join(CASES)}")
            else:
                props["textCase"] = CASES[cs]
        if o.get("underline") is True:
            props["textDecoration"] = "underline"
        if o.get("strike") is True:
            props["textDecoration"] = "strikethrough"
        if "lines" in o and (n := self.num(o["lines"], w, "lines", 1, 1000)):
            props["maxLines"] = int(n)  # hugging text stops at N lines, ending in "..."

    def w_text(self, it: Item) -> None:
        self.no_children(it)
        if not it.arg:
            self.chk.add(it.where, f"what does the text say? usage: {USAGE['text']}")
        text = it.arg.replace("\\n", "\n")
        props: dict = {}
        if len(text) > 30 and "width" not in it.opts and self.parent_layout(it) == "vertical" \
                and self.definite(it.parent):
            it.default_width = "fill"  # long text in a column wraps to its width
        self.text_props(it, props)
        self.layer_props(it, props, kind="text")
        if has_emoji(text) and isinstance(props.get("fontSize"), (int, float)) and props["fontSize"] > EMOJI_MAX:
            self.chk.add(it.where, f"FigCraft draws an emoji cut off above {EMOJI_MAX} px: use size={EMOJI_MAX} or "
                                   "less for this line (a bigger picture: image FILE)")
        params = {"type": "text", "text": text, "props": props}
        if "name" in props:
            params["name"] = props.pop("name")
        if "width" in props:
            params["width"] = props.pop("width")
        if "height" in props:
            params["height"] = props.pop("height")
        self.node(it, params)
        if getattr(it, "style", None):
            self.add(it.where, "style.apply", {"ids": [self.ref(it)], "style": it.style})

    def label(self, text: str, size: float, weight: int, color, font: str | None = None, extra: dict | None = None):
        p = {"fontSize": size, "fontWeight": weight, "fontFamily": font or self.font}
        if color is not None:
            p["fill"] = color
        p.update(extra or {})
        return {"type": "text", "text": text, "name": text[:40] or "Label", "props": p}

    def icon_tree(self, name: str, size: float, color, where: str):
        """A line icon (a frame holding a vector) or an emoji (a text), as a node.create child."""
        if name in ICONS:
            k = size / 24
            col = color if color is not None else "#111111"
            return {"type": "frame", "name": f"icon {name}", "width": size, "height": size,
                    "props": {"fills": [], "clip": False},
                    "children": [{"type": "vector", "x": 0, "y": 0, "name": name, "path": scale_path(ICONS[name], k),
                                  "props": {"fills": [], "stroke": col, "strokeWeight": round(max(1.0, 2 * k), 2),
                                            "strokeCap": "round", "strokeJoin": "round"}}]}
        if name and not name.isascii():
            if size * 0.85 > EMOJI_MAX:
                self.chk.add(where, f"FigCraft draws an emoji cut off above {EMOJI_MAX} px: use size="
                                    f"{int(EMOJI_MAX / 0.85)} or less for this icon")
            return {"type": "text", "text": name, "name": "icon", "props": {"fontSize": size * 0.85}}
        self.chk.add(where, f'no icon "{name}"{did_you_mean(name, ICONS)}; list them: figcraft-lite icons '
                            "(or use an emoji: icon 🔥)")
        return None

    def w_icon(self, it: Item) -> None:
        self.no_children(it)
        size = self.num(it.opts.get("size", 24), it.where, "size", 4, 2000) or 24
        color = it.opts.get("color", self.inherited(it, "color"))
        col = self.color(color, it.where, "color") if color is not None else None
        tree = self.icon_tree(it.arg.strip(), size, col if col is not False else None, it.where)
        props: dict = {}
        self.layer_props(it, props)
        if tree:
            tree["props"].update(props)
            self.node(it, {k: v for k, v in tree.items()})

    def w_button(self, it: Item) -> None:
        self.no_children(it)
        o, w = it.opts, it.where
        style = str(o.get("style", "solid"))
        if style not in ("solid", "outline", "ghost"):
            self.chk.add(w, "style must be solid, outline or ghost")
        primary = {"$var": "primary"} if ("primary" in self.colors or "primary" in self.base.colors) else "#3366ff"
        fill = self.color(o["fill"], w, "fill") if "fill" in o else primary
        on = self.color(o["color"], w, "color") if "color" in o else ("#ffffff" if style == "solid" else fill)
        size = self.num(o.get("size", 16), w, "size", 6, 400) or 16
        weight = self.weight(o.get("weight", "semibold"), w) or 600
        font = self.fontname(o["font"], w) if "font" in o else (
            self.fontname(self.inherited(it, "font"), w) if self.inherited(it, "font") else self.font)
        pad = self.padding(o.get("padding", f"{round(size * 0.75)},{round(size * 1.25)}"), w)
        props = {"layout": "horizontal", "mainAlign": "center", "crossAlign": "center", "padding": pad,
                 "gap": self.num(o.get("gap", 8), w, "gap", 0, 500) or 8, "sizingH": "hug", "sizingV": "hug",
                 "cornerRadius": 12, "clip": False}
        if style == "solid":
            props["fill"] = fill
        else:
            props["fills"] = []
            if style == "outline":
                props["stroke"], props["strokeWeight"] = fill, 1
        clean = {k: v for k, v in o.items() if k not in ("fill", "color", "style", "icon", "size", "weight", "font",
                                                         "padding", "gap")}
        it.opts = clean
        self.layer_props(it, props)
        it.opts = o
        if "fill" in o and style == "solid":
            props["fill"] = fill
        kids = []
        if "icon" in o and (tr := self.icon_tree(str(o["icon"]), size * 1.25, on, w)):
            kids.append(tr)
        if it.arg:
            kids.append(self.label(it.arg, size, weight, on, font))
        params = {"type": "frame", "name": o.get("name") or f"Button {it.arg}".strip(), "props": props,
                  "children": kids}
        for k in ("width", "height"):
            if k in props:
                params[k] = props.pop(k)
        props.pop("name", None)
        self.node(it, params)

    def w_input(self, it: Item) -> None:
        self.no_children(it)
        o, w = it.opts, it.where
        font = self.fontname(o["font"], w) if "font" in o else self.font
        size = self.num(o.get("size", 16), w, "size", 6, 200) or 16
        color = self.color(o["color"], w, "color") if "color" in o else "#101828"
        field = {"layout": "horizontal", "crossAlign": "center", "gap": 8, "padding": [12, 16, 12, 16],
                 "fill": "#ffffff", "stroke": "#d0d5dd", "strokeWeight": 1, "cornerRadius": 8, "sizingV": "hug"}
        kids = []
        if "icon" in o and (tr := self.icon_tree(str(o["icon"]), size * 1.25, "#667085", w)):
            kids.append(tr)
        value = o.get("value")
        kids.append(self.label(str(value) if value is not None else it.arg or "", size, 400,
                               color if value is not None else "#667085", font,
                               {"sizingH": "fill", "textAutoResize": "height"}))
        it.default_width = "fill" if self.parent_layout(it) and self.definite(it.parent) else 280
        rest = {k: v for k, v in o.items() if k not in ("label", "value", "icon", "color", "size", "font")}
        saved, it.opts = it.opts, rest
        props: dict = {}
        self.layer_props(it, props)
        it.opts = saved
        if "label" in o:
            outer = {"layout": "vertical", "gap": 8, "fills": [], "sizingV": "hug", "clip": False, **props}
            field["sizingH"] = "fill"
            tree = {"type": "frame", "name": o.get("name") or f"Field {o['label']}", "props": outer,
                    "children": [self.label(str(o["label"]), 14, 500, "#344054", font),
                                 {"type": "frame", "name": "Input", "props": field, "children": kids}]}
        else:
            field.update(props)
            tree = {"type": "frame", "name": o.get("name") or f"Input {it.arg}".strip(), "props": field,
                    "children": kids}
        p = tree["props"]
        p.pop("name", None)
        for k in ("width", "height"):
            if k in p:
                tree[k] = p.pop(k)
        self.node(it, tree)

    def w_toggle(self, it: Item) -> None:
        self.no_children(it)
        on = it.arg.strip().lower() in ("on", "true", "yes", "1", "")
        if it.arg.strip().lower() not in ("on", "off", "true", "false", "yes", "no", "1", "0", ""):
            self.chk.add(it.where, f"usage: {USAGE['toggle']}")
        col = self.color(it.opts["color"], it.where, "color") if "color" in it.opts else (
            {"$var": "primary"} if "primary" in self.colors else "#3366ff")
        props = {"layout": "horizontal", "mainAlign": "max" if on else "min", "crossAlign": "center", "padding": 2,
                 "cornerRadius": 12, "fill": col if on else "#d0d5dd"}
        rest = {k: v for k, v in it.opts.items() if k != "color"}
        saved, it.opts = it.opts, rest
        self.layer_props(it, props)
        it.opts = saved
        self.node(it, {"type": "frame", "name": props.pop("name", "Toggle"), "width": 44, "height": 24,
                       "props": props, "children": [{"type": "ellipse", "width": 20, "height": 20, "name": "knob",
                                                     "props": {"fill": "#ffffff"}}]})

    def w_checkbox(self, it: Item) -> None:
        self.no_children(it)
        o = it.opts
        checked = o.get("checked") is True
        col = self.color(o["color"], it.where, "color") if "color" in o else (
            {"$var": "primary"} if "primary" in self.colors else "#3366ff")
        box = {"type": "frame", "name": "box", "width": 20, "height": 20,
               "props": {"cornerRadius": 4, "layout": "horizontal", "mainAlign": "center", "crossAlign": "center",
                         **({"fill": col} if checked else {"fills": [], "stroke": "#98a2b3", "strokeWeight": 1.5})},
               "children": [self.icon_tree("check", 14, "#ffffff", it.where)] if checked else []}
        size = self.num(o.get("size", 16), it.where, "size", 6, 200) or 16
        kids = [box] + ([self.label(it.arg, size, 400, self.inh_color(it), self.font)] if it.arg else [])
        props = {"layout": "horizontal", "gap": 8, "crossAlign": "center", "fills": [], "clip": False}
        rest = {k: v for k, v in o.items() if k not in ("checked", "color", "size", "font")}
        saved, it.opts = it.opts, rest
        self.layer_props(it, props)
        it.opts = saved
        self.node(it, {"type": "frame", "name": props.pop("name", f"Checkbox {it.arg}".strip()), "props": props,
                       "children": kids})

    def inh_color(self, it: Item):
        c = self.inherited(it, "color")
        if c is None:
            return None
        c = self.color(c, it.where, "color")
        return c if c is not False else None

    def w_badge(self, it: Item) -> None:
        self.no_children(it)
        o = it.opts
        fill = self.color(o["fill"], it.where, "fill") if "fill" in o else "#eef4ff"
        col = self.color(o["color"], it.where, "color") if "color" in o else "#3538cd"
        size = self.num(o.get("size", 12), it.where, "size", 6, 200) or 12
        pad = self.padding(o.get("padding", f"{round(size / 3)},{round(size * 0.8)}"), it.where)
        props = {"layout": "horizontal", "crossAlign": "center", "padding": pad, "cornerRadius": 999,
                 **({"fill": fill} if fill else {"fills": []})}
        rest = {k: v for k, v in o.items() if k not in ("fill", "color", "size", "padding", "font")}
        saved, it.opts = it.opts, rest
        self.layer_props(it, props)
        it.opts = saved
        self.node(it, {"type": "frame", "name": props.pop("name", f"Badge {it.arg}"), "props": props,
                       "children": [self.label(it.arg, size, 600, col, self.font)]})

    def w_avatar(self, it: Item) -> None:
        self.no_children(it)
        o = it.opts
        size = self.num(o.get("size", 40), it.where, "size", 8, 2000) or 40
        props = {"cornerRadius": size / 2, "layout": "horizontal", "mainAlign": "center", "crossAlign": "center",
                 "fill": self.color(o.get("fill", "#d1e0ff"), it.where, "fill") or "#d1e0ff", "clip": True}
        rest = {k: v for k, v in o.items() if k not in ("size", "fill", "color")}
        saved, it.opts = it.opts, rest
        self.layer_props(it, props)
        it.opts = saved
        arg = it.arg.strip()
        path = None
        if re.search(r"\.(png|jpe?g|webp|gif|bmp)$", arg, re.I):
            try:
                path = resolve(arg, self.plan_dir, "avatar")
            except Failed as e:
                self.chk.add(it.where, str(e))
        name = props.pop("name", f"Avatar {arg}".strip() if not path else "Avatar")
        if path:
            self.node(it, {"type": "frame", "name": name, "width": size, "height": size, "props": props})
            self.add(it.where, "image.place", {"path": str(path), "target": self.ref(it), "mode": "fill"})
            return
        col = self.color(o["color"], it.where, "color") if "color" in o else "#1849a9"
        self.node(it, {"type": "frame", "name": name, "width": size, "height": size, "props": props,
                       "children": [self.label(arg[:3].upper() or "?", round(size * 0.4), 600, col, self.font)]})

    def w_image(self, it: Item) -> None:
        self.no_children(it)
        o, w = it.opts, it.where
        parts = it.arg.split()
        size = None
        if parts and re.fullmatch(r"\d+(\.\d+)?[xX×]\d+(\.\d+)?", parts[-1]):
            size = self.wh(parts[-1], w, "image")
            parts = parts[:-1]
        fit = str(o.get("fit", "fill"))
        if fit not in ("fill", "fit", "crop", "tile"):
            self.chk.add(w, "fit must be fill, fit, crop or tile")
        rest = {k: v for k, v in o.items() if k != "fit"}
        saved, it.opts = it.opts, rest
        if size:
            it.opts.setdefault("width", size[0])
            it.opts.setdefault("height", size[1])
        props: dict = {}
        self.layer_props(it, props)
        it.opts = saved
        if not parts:  # a wireframe placeholder: grey box with a picture icon
            if not size and not ("width" in o and "height" in o):
                self.chk.add(w, f"image needs a FILE or a size; usage: {USAGE['image']}")
            pw = props.get("width", size[0] if size else 200)
            ph = props.get("height", size[1] if size else 120)
            props = {"fill": "#e4e7ec", "layout": "horizontal", "mainAlign": "center", "crossAlign": "center",
                     **props}
            icon = self.icon_tree("image", max(16, min(pw, ph) / 4), "#98a2b3", w)
            params = {"type": "frame", "name": props.pop("name", "Image"), "props": props, "children": [icon]}
            params["width"], params["height"] = props.pop("width", pw), props.pop("height", ph)
            self.node(it, params)
            return
        try:
            path = resolve(" ".join(parts), self.plan_dir, "image")
        except Failed as e:
            self.chk.add(w, str(e))
            return
        if path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"):
            self.chk.add(w, f"image takes .png .jpg .webp .gif .bmp .tif, not {path.suffix}")
        frame = {"type": "frame", "name": props.pop("name", path.stem), "props": {"fills": [], **props}}
        for k in ("width", "height"):
            if k in props:
                frame[k] = frame["props"].pop(k)
        if "width" not in frame and "sizingH" not in frame["props"]:
            frame["width"] = 240
        if "height" not in frame and "sizingV" not in frame["props"]:
            frame["height"] = 160
        frame["props"].pop("width", None)
        frame["props"].pop("height", None)
        self.node(it, frame)
        self.add(w, "image.place", {"path": str(path), "target": self.ref(it), "mode": fit})

    def shape(self, it: Item, ntype: str, w_: float, h_: float, extra_props: dict | None = None) -> None:
        self.no_children(it)
        props = dict(extra_props or {})
        if "fill" not in it.opts and "gradient" not in it.opts and ntype not in ("line",):
            props["fill"] = "#d0d5dd"
        self.layer_props(it, props)
        params = {"type": ntype, "name": props.pop("name", ntype.capitalize()), "width": props.pop("width", w_),
                  "height": props.pop("height", h_), "props": props}
        self.node(it, params)

    def w_rect(self, it: Item) -> None:
        size = self.wh(it.arg, it.where, "rect") if it.arg else (100, 100)
        if size:
            self.shape(it, "rectangle", *size)

    def w_ellipse(self, it: Item) -> None:
        size = self.wh(it.arg, it.where, "ellipse") if it.arg else (100, 100)
        if size:
            self.shape(it, "ellipse", *size)

    def w_circle(self, it: Item) -> None:
        d = self.num(it.arg or 48, it.where, "circle", 1, 100000)
        if d:
            self.shape(it, "ellipse", d, d)

    def w_star(self, it: Item) -> None:
        d = self.num(it.arg or 48, it.where, "star", 1, 100000)
        pts = self.num(it.opts.get("points", 5), it.where, "points", 3, 60)
        inner = self.num(it.opts.get("inner", 0.4), it.where, "inner", 0.05, 1)
        if d and pts:
            it.opts = {k: v for k, v in it.opts.items() if k not in ("points", "inner")}
            self.shape(it, "star", d, d, {"pointCount": int(pts), "innerRadius": inner or 0.4})

    def w_polygon(self, it: Item) -> None:
        d = self.num(it.arg or 48, it.where, "polygon", 1, 100000)
        sides = self.num(it.opts.get("sides", 6), it.where, "sides", 3, 60)
        if d and sides:
            it.opts = {k: v for k, v in it.opts.items() if k != "sides"}
            self.shape(it, "polygon", d, d, {"pointCount": int(sides)})

    def w_line(self, it: Item) -> None:
        self.no_children(it)
        length = self.num(it.arg or 100, it.where, "line", 1, 100000) or 100
        o = it.opts
        col = self.color(o.get("stroke", o.get("color", "#98a2b3")), it.where, "stroke") or "#98a2b3"
        props = {"stroke": col, "strokeWeight": self.num(o.get("thick", 1), it.where, "thick", 0.1, 200) or 1}
        rest = {k: v for k, v in o.items() if k not in ("stroke", "color", "thick")}
        saved, it.opts = it.opts, rest
        self.layer_props(it, props)
        it.opts = saved
        self.node(it, {"type": "line", "name": props.pop("name", "Line"), "width": length, "props": props})

    def w_divider(self, it: Item) -> None:
        self.no_children(it)
        o = it.opts
        col = self.color(o.get("color", o.get("fill", "#e4e7ec")), it.where, "color") or "#e4e7ec"
        thick = self.num(o.get("thick", 1), it.where, "thick", 0.5, 100) or 1
        lay = self.parent_layout(it)
        props = {"fill": col}
        if lay == "horizontal":  # FigCraft offers no fill across a wrapping row
            it.default_height = None if it.parent and it.parent.opts.get("wrap") is True else "fill"
            w_, h_ = thick, 24
        else:
            it.default_width = "fill" if lay and self.definite(it.parent) else None
            w_, h_ = 200, thick
        rest = {k: v for k, v in o.items() if k not in ("color", "fill", "thick")}
        saved, it.opts = it.opts, rest
        self.layer_props(it, props)
        it.opts = saved
        self.node(it, {"type": "rectangle", "name": props.pop("name", "Divider"), "width": props.pop("width", w_),
                       "height": props.pop("height", h_), "props": props})

    def w_spacer(self, it: Item) -> None:
        self.no_children(it)
        lay = self.parent_layout(it)
        if not lay:
            self.chk.add(it.where, "spacer goes inside a row, column or screen")
            return
        props = {"fills": []}
        if it.arg:
            n = self.num(it.arg, it.where, "spacer", 0, 10000) or 0
            w_, h_ = (n, 1) if lay == "horizontal" else (1, n)
        else:
            w_, h_ = 1, 1
            props["sizingH" if lay == "horizontal" else "sizingV"] = "fill"
        self.node(it, {"type": "frame", "name": it.opts.get("name", "Spacer"), "width": w_, "height": h_,
                       "props": props})

    def w_bar(self, it: Item) -> None:
        self.no_children(it)
        o, w = it.opts, it.where
        s = it.arg.strip()
        val = None
        try:
            val = float(s[:-1]) / 100 if s.endswith("%") else float(s)
        except ValueError:
            self.chk.add(w, f"bar needs a value 0-1 or a percent (bar 0.7, bar 70%); usage: {USAGE['bar']}")
        if val is not None and not 0 <= val <= 1:
            self.chk.add(w, f"bar {s}: the value must be from 0 to 1 (or 0% to 100%)")
            val = None
        fill = self.color(o["fill"], w, "fill") if "fill" in o else (
            {"$var": "primary"} if "primary" in self.colors else "#3366ff")
        track = self.color(o.get("track", "#e4e7ec"), w, "track")
        h = o.get("height", 8)
        hn = self.num(h, w, "height", 1, 1000) or 8
        if "width" not in o:
            it.default_width = "fill" if self.parent_layout(it) and self.definite(it.parent) else None
        props = {"layout": "grid", "gridColumns": 2, "gridRows": 1, "gap": 0, "cornerRadius": hn / 2, "clip": True,
                 **({"fill": track} if track else {"fills": []})}
        rest = {k: v for k, v in o.items() if k not in ("fill", "track")}
        saved, it.opts = it.opts, rest
        it.opts.setdefault("height", hn)
        self.layer_props(it, props)
        it.opts = saved
        if val is None:
            return
        a, b = round(val * 1000), round((1 - val) * 1000)
        props["columnTracks"] = [f"{max(a, 0.001)}fr", f"{max(b, 0.001)}fr"]
        width = props.pop("width", None if props.get("sizingH") == "fill" else 200)
        params = {"type": "frame", "name": props.pop("name", f"Bar {s}"), "height": props.pop("height", hn),
                  "props": props,
                  "children": [{"type": "rectangle", "name": "value", "width": 10, "height": hn,
                                "props": {"fill": fill, "cornerRadius": hn / 2, "sizingH": "fill",
                                          "sizingV": "fill"}}] if val > 0 else []}
        if width is not None:
            params["width"] = width
        self.node(it, params)

    def w_chart(self, it: Item) -> None:
        self.no_children(it)
        o, w = it.opts, it.where
        kind, _, vals = it.arg.partition(" ")
        try:
            values = [float(v) for v in vals.replace(" ", "").split(",") if v]
        except ValueError:
            values = []
        if kind not in ("bar", "line") or len(values) < 2:
            self.chk.add(w, f"usage: {USAGE['chart']}")
            return
        cw = self.num(o.get("width", 320), w, "width", 20, 10000) or 320
        ch = self.num(o.get("height", 160), w, "height", 20, 10000) or 160
        fill = self.color(o["fill"], w, "fill") if "fill" in o else (
            {"$var": "primary"} if "primary" in self.colors else "#3366ff")
        top = max(values) or 1
        rest = {k: v for k, v in o.items() if k not in ("fill", "width", "height", "gap", "color")}
        saved, it.opts = it.opts, rest
        props: dict = {"fills": []}
        self.layer_props(it, props)
        it.opts = saved
        if kind == "bar":
            gap = self.num(o.get("gap", 8), w, "gap", 0, 500) or 0
            props.update(layout="horizontal", crossAlign="max", gap=gap)
            bw = max(1.0, (cw - gap * (len(values) - 1)) / len(values))
            kids = [{"type": "rectangle", "name": f"bar {fmt(v)}", "width": round(bw, 2),
                     "height": max(1, round(ch * v / top, 2)), "props": {"fill": fill, "cornerRadius": [4, 4, 0, 0],
                                                                        "sizingH": "fill"}} for v in values]
        else:
            low = min(values)
            span = (top - low) or 1
            pts = [(round(i * cw / (len(values) - 1), 2), round(ch - (v - low) / span * (ch - 4) - 2, 2))
                   for i, v in enumerate(values)]
            path = "M" + " L".join(f"{x} {y}" for x, y in pts)
            col = fill if isinstance(fill, str) else "#3366ff"
            kids = [{"type": "vector", "name": "line", "x": 0, "y": 0, "path": path,
                     "props": {"fills": [], "stroke": col, "strokeWeight": 3, "strokeCap": "round",
                               "strokeJoin": "round"}}]
        self.node(it, {"type": "frame", "name": props.pop("name", f"Chart {kind}"), "width": cw, "height": ch,
                       "props": props, "children": kids})

    def w_path(self, it: Item) -> None:
        self.no_children(it)
        d = it.arg.strip()
        if not re.match(r"^[Mm]\s*-?\d", d):
            self.chk.add(it.where, f"path needs SVG path data starting with M; usage: {USAGE['path']}")
            return
        props: dict = {}
        if "fill" not in it.opts and "stroke" not in it.opts:
            props["stroke"], props["strokeWeight"] = "#111111", 2
            props["fills"] = []
        self.layer_props(it, props)
        self.node(it, {"type": "vector", "name": props.pop("name", "Path"), "path": d, "props": props})

    def w_use(self, it: Item) -> None:
        self.no_children(it)
        words = it.arg.split()
        comp_name, text = None, None
        names = list(self.components) + list(self.base.components)
        for n in range(len(words), 0, -1):
            cand = " ".join(words[:n])
            if cand in self.components or cand in self.base.components:
                comp_name, text = cand, " ".join(words[n:]) or None
                break
        if not comp_name:
            self.chk.add(it.where, f'no component "{words[0] if words else ""}"{did_you_mean(it.arg, names)}; '
                                   "define it with `component NAME` (or `variants NAME`) at the top of the plan")
            return
        it.comp = comp_name
        text = it.opts.get("text", text)
        if comp_name in self.components:
            comp = self.components[comp_name]
            target = self.ref(comp["ref"])
            if int(comp["where"].split()[-1]) > int(it.where.split()[-1]) and False:
                pass
        else:
            comp = self.base.components[comp_name]
            target = comp["id"]
        vprops = {}
        for k, v in it.opts.items():
            if k in comp["props"]:
                if comp["props"][k] and str(v) not in comp["props"][k]:
                    self.chk.add(it.where, f'{comp_name} has no {k}={v}; its {k} values: '
                                           f'{", ".join(sorted(comp["props"][k]))}')
                vprops[k] = str(v)
        props: dict = {}
        rest = {k: v for k, v in it.opts.items() if k != "text"}
        saved, it.opts = it.opts, rest
        self.layer_props(it, props)
        it.opts = saved
        params = {"component": target}
        parent = self.parent_param(it)
        if parent is not None:
            params["parent"] = parent
        if "pin" in it.opts:  # reuse node()'s overlay: make the pin frame, then put the instance in it
            self.node(it, {"type": "frame", "name": "_pin_probe"}, ref=it.ref + "probe")
            self.steps.pop()
            params["parent"] = self.ref(it.ref + "pin")
        self.add(it.where, "instance.create", params, it.ref)
        if vprops:
            self.add(it.where, "instance.setProperties", {"ids": [self.ref(it)], "properties": vprops})
        if text is not None:
            self.add(it.where, "node.find", {"root": self.ref(it), "type": "text", "limit": 1}, it.ref + "t")
            self.add(it.where, "text.set", {"id": {"$ref": it.ref + "t", "field": "ids/0"}, "text": str(text)})
        if props:
            self.add(it.where, "node.set", {"ids": [self.ref(it)], "props": props})

    # ----- editing the --on document -----

    def w_set(self, it: Item) -> None:
        """Change layers by name: of the --on document or template, or named in this plan."""
        self.no_children(it)
        opts, rest = settings(" " + it.line.partition(" ")[2])
        name = rest.strip().strip('"')
        every = opts.pop("all", False) is True
        if not opts:
            self.chk.add(it.where, f"say what to change; usage: {USAGE['set']}")
            return
        targets = []  # (id or ref, type, parent has auto layout)
        if name in self.named:
            word = self.named_word.get(name, "frame")
            targets = [(self.ref(self.named[name]), "TEXT" if word == "text" else "FRAME", True)]
        elif self.base.layers:
            if every and self.base.layers.get(name):
                seen = set()
                for h in self.base.layers[name]:
                    if h["id"] not in seen:
                        seen.add(h["id"])
                        targets.append((h["id"], h["type"], h.get("in_layout", False)))
            elif hit := self.base.find(name, it.where, self.chk):
                targets = [(hit["id"], hit["type"], hit.get("in_layout", False))]
        else:
            self.chk.add(it.where, f'no layer "{name}" (set changes a layer of the --on document, a template, or '
                                   "one named with name= in this plan)")
        if not targets:
            return
        is_text = all(t == "TEXT" for _, t, _ in targets)
        text = opts.pop("text", None)
        allowed = (set(TEXTS) if is_text else set(LAYER)) | self.props
        for k in list(opts):
            if k not in allowed:
                self.chk.add(it.where, f'unknown setting "{k}"{did_you_mean(k, allowed)} for set (usage: '
                                       f"{USAGE['set']}; a text takes {', '.join(TEXTS)})")
                opts.pop(k)
        fake = Item(it.where, 0, "text" if is_text else "frame", name, dict(opts), it.line)
        holder = Item(it.where, 0, "inside", "", {}, "")
        holder.target = {"layout": all(lay for _, _, lay in targets)}
        fake.parent = holder
        props: dict = {}
        if is_text:
            tp: dict = {}
            self.text_props(fake, tp)
            keep = {"color": ("fill", "fills"), "font": ("fontFamily",), "size": ("fontSize",),
                    "weight": ("fontWeight",), "align": ("textAlign",), "line": ("lineHeight",),
                    "spacing": ("letterSpacing",), "case": ("textCase",), "underline": ("textDecoration",),
                    "strike": ("textDecoration",), "lines": ("maxLines",),
                    "style": ("fontSize", "fontWeight")}
            for k, keys in keep.items():
                if k in opts:
                    props.update({kk: tp[kk] for kk in keys if kk in tp})
            fake.opts = {k: v for k, v in opts.items() if k not in keep}
        self.layer_props(fake, props, kind="text" if is_text else "box")
        ids = [t for t, _, _ in targets]
        if text is not None:
            for i, (tid, typ, _) in enumerate(targets):
                if typ == "TEXT":
                    self.add(it.where, "text.set", {"id": tid, "text": str(text)})
                else:  # a button, card or instance: its first text
                    ref = f"{it.ref}t{i}"
                    self.add(it.where, "node.find", {"root": tid, "type": "text", "limit": 1}, ref)
                    self.add(it.where, "text.set", {"id": {"$ref": ref, "field": "ids/0"}, "text": str(text)})
        if getattr(fake, "style", None):
            self.add(it.where, "style.apply", {"ids": ids, "style": fake.style})
        if props:
            self.add(it.where, "node.set", {"ids": ids, "props": props})
        if "go" in opts:
            for tid in ids:
                link = Item(it.where, 0, "set", name, {k: opts[k] for k in ("transition",) if k in opts}, "")
                link.target = tid
                self.links.append((link, str(opts["go"])))

    def w_delete(self, it: Item) -> None:
        self.no_children(it)
        name = it.arg.strip().strip('"')
        if name in self.named:
            self.add(it.where, "edit.delete", {"ids": [self.ref(self.named[name])]})
        elif hit := (self.base.find(name, it.where, self.chk) if self.base.layers else None):
            self.add(it.where, "edit.delete", {"ids": [hit["id"]]})
        elif not self.base.layers:
            self.chk.add(it.where, f'no layer "{name}" to delete (delete works on the --on document or a template)')

    def w_step(self, it: Item) -> None:
        self.no_children(it)
        s = parse_step(it.where, it.line.partition(" ")[2], self.chk)
        if not s:
            return
        check_step(s, self.cat["commands"], self.chk, REFUSE, REFUSE_MSG, self.reads)
        if s["id"] == "node.set" and isinstance(s["params"].get("props"), dict):
            for k in s["params"]["props"]:
                if k not in self.props:
                    self.chk.add(it.where, f'node.set has no property "{k}"{did_you_mean(k, self.props)}')
        params = self.swap_names(s["params"], it.where)
        self.add(it.where, s["id"], params)

    def swap_names(self, v, where):
        """$NAME in a step's values -> the layer (a plan name, then a layer of the --on document)."""
        if isinstance(v, dict):
            return {k: self.swap_names(x, where) for k, x in v.items()}
        if isinstance(v, list):
            return [self.swap_names(x, where) for x in v]
        if isinstance(v, str) and re.fullmatch(r"\[\s*\$[^\]]*\]", v):  # ids=[$Card,$Title]
            return [self.swap_names(x.strip(), where) for x in v.strip("[] ").split(",")]
        if isinstance(v, str) and v.startswith("$") and len(v) > 1 and not v.startswith("$ref"):
            name = v[1:]
            if name in self.named:
                return self.ref(self.named[name])
            if self.base.layers.get(name):
                hit = self.base.find(name, where, self.chk)
                return hit["id"] if hit else v
            self.chk.add(where, f'{v}: no layer named "{name}" (name layers with name=, or screens by their name)'
                                f"{did_you_mean(name, list(self.named) + list(self.base.layers))}")
        return v

    # ----- prototype links -----

    def emit_links(self) -> None:
        if not self.links:
            return
        first = None
        for it, dest in self.links:
            target = getattr(it, "target", None) or self.ref(it)
            p = {"id": target, "trigger": {"type": "onClick"}}
            if dest == "back":
                p["action"] = {"type": "back"}
            elif re.match(r"https?://", dest):
                p["action"] = {"type": "openUrl", "url": dest}
            elif dest in self.screens:
                p["dest"] = self.ref(self.screens[dest])
                first = first or next(iter(self.screens.values()))
            elif self.base.layers.get(dest):
                hit = self.base.find(dest, it.where, self.chk)
                if hit:
                    p["dest"] = hit["id"]
            else:
                self.chk.add(it.where, f'go={dest}: no screen "{dest}"{did_you_mean(dest, list(self.screens) + list(self.base.layers))}'
                                       " (go=SCREEN, go=back or go=https://...)")
                continue
            t = str(it.opts.get("transition", "dissolve")) if it.opts else "dissolve"
            if t not in TRANSITIONS:
                self.chk.add(it.where, f"transition must be one of: {', '.join(TRANSITIONS)}{did_you_mean(t, TRANSITIONS)}")
                continue
            p["transition"] = TRANSITIONS[t]
            if t != "instant":
                p["durationMs"] = 300
                p["easing"] = "easeOut"
            self.add(it.where, "proto.interaction.add", p)
        if first is not None:
            self.add("links", "proto.flow.add", {"start": self.ref(first), "name": "Flow 1"})


# ---------- raw steps ----------

def writing_params(doc) -> dict[str, str]:
    """Params a command's doc says it writes files with: `dir? (export each copy there as ...)`,
    `path? (write the preview there as a PNG)`, `dir? (folder to write into; ...)` -> {name: that note}."""
    got = {}
    for m in re.finditer(r"(\w+)\??\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)", doc if isinstance(doc, str) else ""):
        note = m.group(2)
        if re.search(r"(?i)\b(write|export)\b[^|;]*\bthere\b|\bfolder to write into\b", note):
            got[m.group(1)] = re.split(r"[;,] (?:e\.g\.|other|else|without)", note)[0].strip()
    return got


def check_step(s: dict, commands: dict, chk: Problems, refuse, refuse_msg: str, reads: list | None = None,
               ) -> None:
    """One raw step: its id and params (lite.check_steps), refused when it would write a file: a param its
    doc says writes there (data.fill dir=, component.playground path=, which FigCraft writes even without
    a file ending), then lite's step_files() judgement. Existing files a reading step names go into reads."""
    ident, params = s["id"], s["params"]
    doc = commands.get(ident)
    if isinstance(params, dict) and not any(ident == r or ident.startswith(r + ".") for r in refuse):
        for k, note in writing_params(doc).items():
            if params.get(k) not in (None, "", False):
                chk.add(s["_where"], f'leave out {k}= of "{ident}": FigCraft would write files there ({note}); '
                                     "only OUT is saved, and no other file is changed")
                return
    check_steps([s], commands, chk, refuse=refuse, refuse_msg=refuse_msg, lookup="figcraft-lite commands WORD",
                inputs=reads if reads is not None else [], refuse_writes=False if ident in IN_APP else None,
                base=Path.cwd())  # FigCraft opens a raw step's relative path from the working folder


# ---------- running a plan ----------

def load_plan(plan: str, on: str | None, chk: Problems) -> Plan:
    text, base_dir = read_plan_text(plan, words=set(USAGE) | set(ALIASES))
    base = Base()
    start: list[dict] = []
    args: list[str] = []
    first = next((ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")), "")
    if on:
        try:
            doc = resolve(on, Path.cwd(), "--on")
        except Failed as e:
            fail(str(e))
        if doc.suffix.lower() not in READS:
            fail(f"--on takes {' '.join(READS)}, not {doc.suffix}")
        args = ["--in", str(doc)]
    elif first.lower().startswith("template "):
        tid = slug(first.split(" ", 1)[1])
        if tid in catalog()["templates"]:
            start = [{"command": "file.newFromTemplate", "params": {"template": tid}}]
    if args or start:
        try:
            base.load(start, args)
        except Failed as e:
            fail(f"FigCraft could not read {on or 'the template'}: {e}")
    p = Plan.__new__(Plan)
    p.plan_dir = base_dir
    Plan.__init__(p, text, base, chk)
    p.on_args = args
    if args:  # the files it opens, for the wording of a raw step's refusal
        p.reads.extend(f.resolve() for f in doc_inputs(Path(args[1])))
    if "\n" not in plan and os.path.isfile(Path(plan).expanduser()):
        p.reads.append(Path(plan).expanduser().resolve())
    p.compile()
    if not p.steps and not p.template and not chk.items:
        chk.add("plan", "the plan makes nothing: start with `screen NAME size=iphone` and indent lines under it")
    if p.template:
        p.steps.insert(0, {"_where": "line 1", "command": "file.newFromTemplate", "params": {"template": p.template}})
    return p


def doc_inputs(doc: Path) -> list[Path]:
    """A document the tool opens, and for a REST .json the variables file FigCraft reads beside it
    (`<name>.variables.json`, else `variables.json`: their colours show up in `tokens`)."""
    doc = Path(doc)
    if doc.suffix.lower() != ".json":
        return [doc]
    return [doc, doc.with_name(doc.stem + ".variables.json"), doc.with_name("variables.json")]


def plan_inputs(plan: str, p: Plan) -> list[Path]:
    """Every file a make run reads: the plan file, --on (and its variables files), and each path its steps
    open (image, avatar, raw step lines, a `variables` path); none of them may be an OUT."""
    got = [Path(plan).expanduser()] if "\n" not in plan and os.path.isfile(Path(plan).expanduser()) else []
    if p.on_args:
        got += doc_inputs(Path(p.on_args[1]))

    def walk(v, key=""):
        if isinstance(v, dict):
            for k, x in v.items():
                walk(x, k)
        elif isinstance(v, list):
            for x in v:
                walk(x, key)
        elif isinstance(v, str) and v and (key in ("path", "paths", "file", "src", "source") or
                                           key == "variables" and not v.lstrip().startswith(("{", "["))):
            q = Path(v).expanduser()
            # image/avatar paths are already absolute; FigCraft opens a raw step's relative path from the
            # working folder (where the app runs), so that is the file it reads; next to the plan is kept too
            got.extend([q] if q.is_absolute() else [Path.cwd() / q, p.plan_dir / q])

    for st in p.steps:
        walk(st.get("params"))
    return got + p.reads  # and what lite's step check found the raw steps read


def map_ids(res: list[dict], steps: list[dict]) -> dict:
    """Layer id -> the plan line that made it (children of a button etc. count as their line)."""
    out: dict = {}

    def walk(r, where):
        if isinstance(r, dict):
            if isinstance(r.get("id"), int):
                out.setdefault(r["id"], where)
            for c in r.get("children") or []:
                walk(c, where)

    for s, r in zip(steps, res):
        if s["command"] in ("node.create", "instance.create", "image.place") and r.get("ok"):
            walk(r.get("result"), s["_where"])
    return out


def walk_nodes(nodes, depth=0):
    for n in nodes or []:
        yield n, depth
        yield from walk_nodes(n.get("children"), depth + 1)


def off_frame(ctx: dict, where: dict, tops: set) -> list[str]:
    """Layers that stick out of their top-level frame (cut off in pictures): one note per layer."""
    notes = []
    for top in ctx.get("nodes", []):
        if tops and top["id"] not in tops:
            continue
        tb = (top.get("derived") or {}).get("absoluteBounds")
        if not tb or top["type"] in ("COMPONENT_SET",):
            continue

        def check(n):
            b = (n.get("derived") or {}).get("absoluteBounds")
            if b and n.get("name", "").startswith("pin "):
                for c in n.get("children") or []:
                    check(c)
                return
            if b and (n.get("explicit") or {}).get("visible", True) is not False:
                sides = []
                for side, d in (("left", tb["x"] - b["x"]), ("top", tb["y"] - b["y"]),
                                ("right", b["x"] + b["width"] - tb["x"] - tb["width"]),
                                ("bottom", b["y"] + b["height"] - tb["y"] - tb["height"])):
                    if d > 1.5:
                        sides.append(f"{side} edge by {fmt(round(d))} px")
                if sides:
                    label = n.get("name", "")
                    txt = (n.get("explicit") or {}).get("characters")
                    what = f'"{txt[:40]}"' if txt else f'{n["type"].lower()} "{label}"'
                    at = where.get(n["id"])
                    fix = "add width=fill so it wraps, or make it smaller" if txt else \
                        "make it smaller, use width=fill, or wrap=true on its row"
                    notes.append(f"{at + ': ' if at else ''}{what} runs past {top['name']}'s "
                                 f"{' and '.join(sides)} (cut off): {fix}")
                    return
            for c in n.get("children") or []:
                check(c)

        for c in top.get("children") or []:
            check(c)
    return notes


def out_targets(outs: list[str], inputs: list[Path]) -> list[tuple[str, Path]]:
    """(kind, path) for each OUT: 'doc', 'pic' or 'dir'; checked before anything runs. Whether one already
    exists is guard()'s job, once every file the job writes and every file it reads is known."""
    got = []
    seen = set()
    for o in outs:
        is_dir = o.endswith("/") or Path(o).expanduser().is_dir()
        dst = Path(o).expanduser().resolve()
        if dst in inputs:
            fail("OUT is one of the input files: pick a new name, inputs are never overwritten")
        if dst in seen:
            fail(f"{dst} is named twice")
        seen.add(dst)
        if not (dst.parent.is_dir() or (is_dir and dst.parent.is_dir())):
            fail(f"no such folder: {dst.parent}")
        if not in_sandbox(dst):
            fail(f"{dst.parent} is outside your home folder and /tmp, where FigCraft can't write")
        if is_dir:
            got.append(("dir", dst))
            continue
        if dst.suffix.lower() not in OUT_KINDS:
            fail(f"can't save {dst.suffix or 'a file without an ending'}: use {' '.join(OUT_KINDS)}, "
                 "or a folder name ending in /")
        got.append(("doc" if dst.suffix.lower() in DOC_KINDS else "pic", dst))
    if sum(1 for k, d in got if d.suffix.lower() == ".json") > 1:
        fail("only one .json OUT per run")
    return got


def parse_scales(s: str) -> list[float]:
    try:
        vals = [float(v.rstrip("x")) for v in str(s).split(",")]
    except ValueError:
        fail(f"--scale {s}? write a number (2) or a list for a folder (1,2,3)")
    if not all(0 < v <= 16 for v in vals):
        fail("--scale must be above 0 and at most 16")
    return vals


def frame_files(ids: list, names: dict, scales: list[float], as_kind: str) -> tuple[list, list[str]]:
    """(id, scale, file name) for each picture a folder OUT gets, and notes. Two screens whose names make the
    same file ("Home Page", "Home-Page") get -2, -3... so neither replaces the other."""
    files, notes, owner = [], [], {}  # lower-case file name -> the screen saved under it
    sizes = scales if FORMAT.get("." + as_kind) not in ("svg", "pdf") else [1]
    for i, ident in enumerate(ids):
        shown = names.get(json.dumps(ident), f"frame-{i + 1}")
        want = re.sub(r"[^\w.-]+", "-", shown).strip("-") or f"frame-{i + 1}"
        base, n = want, 1
        while base.lower() in owner:
            n += 1
            base = f"{want}-{n}"
        if base != want:
            notes.append(f'"{owner[want.lower()]}" and "{shown}" both make {want}.{as_kind}: '
                         f'"{shown}" is saved as {base}.{as_kind} (rename a screen to choose)')
        owner[base.lower()] = shown
        for sc in sizes:
            files.append((ident, sc, base + ("" if len(scales) == 1 or sc == 1 else f"@{fmt(sc)}x") + "." + as_kind))
    return files, notes


def guard(targets, ids: list, names: dict, scales: list[float], as_kind: str, inputs) -> list[str]:
    """Before anything is written: every file the job writes (each OUT, each picture in a folder OUT) is
    checked against every file it reads and against what already exists. Returns notes for the user."""
    files, notes = frame_files(ids, names, scales, as_kind)
    writes, seen = [], {}
    for kind, dst in targets:
        writes.append(dst)  # a folder OUT that already holds files is the user's, as a file is
        for d in ([dst / f for _, _, f in files] if kind == "dir" else [dst]):
            if d in seen:
                fail(f"{d} would be written twice ({seen[d]} and {dst}): give the OUTs different names")
            seen[d] = dst
            writes.append(d)
    guard_outputs(writes, inputs)
    return notes


def export_steps(targets, tmp: Path, ids: list, names: dict, scales: list[float], as_kind: str) -> tuple[list, list]:
    """Steps that write every OUT into tmp (moved into place after success), and (tmp, final, kind) moves."""
    steps, moves = [], []
    files, _ = frame_files(ids, names, scales, as_kind)
    for kind, dst in targets:
        if kind == "dir":
            dst_fmt = FORMAT.get("." + as_kind)
            for ident, sc, fname in files:
                t = tmp / f"{len(moves)}-{fname}"
                steps.append({"_where": "saving", "command": "file.export",
                              "params": {"ids": [ident], "format": dst_fmt, "scale": sc, "path": str(t)}})
                moves.append((t, dst / fname, "pic"))
            continue
        ext = dst.suffix.lower()
        (tmp / str(len(moves))).mkdir()
        t = tmp / str(len(moves)) / dst.name  # the saved document takes its name from the file's
        if ext == ".figcraft":
            steps.append({"_where": "saving", "command": "file.saveAs", "params": {"path": str(t)}})
        elif ext in (".fig", ".penpot"):
            steps.append({"_where": "saving", "command": "file.export",
                          "params": {"format": ext[1:], "path": str(t)}})
        elif ext == ".json":
            moves.append((None, dst, "json"))
            continue
        else:
            p = {"ids": ids, "format": FORMAT[ext], "path": str(t)}
            if ext not in (".svg", ".pdf"):
                p["scale"] = scales[0]
            steps.append({"_where": "saving", "command": "file.export", "params": p})
        moves.append((t, dst, kind))
    return steps, moves


def png_size(p: Path) -> tuple[int, int]:
    d = p.read_bytes()[:32]
    if d[:8] == b"\x89PNG\r\n\x1a\n":
        return int.from_bytes(d[16:20], "big"), int.from_bytes(d[20:24], "big")
    return 0, 0


def facts(dst: Path, kind: str, info: dict) -> str:
    ext = dst.suffix.lower()
    kb = max(1, dst.stat().st_size // 1024) if dst.exists() else 0
    if ext == ".png":
        w, h = png_size(dst)
        return f"{w}x{h} px, {kb} KB"
    if ext == ".pdf":
        n = len(re.findall(rb"/Type\s*/Page[^s]", dst.read_bytes()))
        return f"{n} page{'s' * (n != 1)}, {kb} KB"
    if ext in DOC_KINDS:
        layers = f", {info['layers']} layers" if isinstance(info.get("layers"), int) else ""
        return f"{info.get('frames', 0)} frame(s){layers}, {kb} KB"
    return f"{kb} KB"


def cmd_make(plan: str, outs: list[str], on: str | None, scale: str, only: str | None, as_kind: str) -> None:
    inputs = []
    if on:
        try:
            inputs.append(resolve(on, Path.cwd(), "--on"))
        except Failed as e:
            fail(str(e))
    targets = out_targets(outs, inputs)
    scales = parse_scales(scale)
    if len(scales) > 1 and any(k != "dir" for k, _ in targets):
        fail("several --scale values need a folder OUT (ending in /): one file per frame and scale")
    if as_kind not in ("png", "jpg", "webp", "svg", "pdf"):
        fail("--as takes png, jpg, webp, svg or pdf")
    chk = Problems()
    p = load_plan(plan, on, chk)
    ids = [{"$ref": r} for r in p.top_refs if r != "components"] or [{"$ref": r} for r in p.top_refs]
    names = {}
    for r in p.top_refs:
        it = next((i for i in walk_items(p.roots) if i.ref == r), None)
        names[json.dumps({"$ref": r})] = "Components" if r == "components" else (
            (it.arg or it.opts.get("name") or r) if it else r)
    if only:  # the Components frame too: pictures leave it out, --only Components shows it
        pick = [i for r in p.top_refs for i in [{"$ref": r}] if names.get(json.dumps(i)) == only]
        if not pick and p.base.layers.get(re.sub(r"#\d+$", "", only)):
            hit = p.base.find(only, "--only", chk)  # says so when the name is several layers
            if hit:
                pick = [hit["id"]]
                names[json.dumps(hit["id"])] = only
        elif not pick:
            chk.add("--only", f'no screen "{only}"'
                              f'{did_you_mean(only, list(names.values()) + [h["path"] for h in base_tops(p)])}')
        ids = pick
    if p.base.layers and not only:  # an edit of a document: its frames, then the new ones
        tops = [h for h in base_tops(p) if h["type"] in ("FRAME", "COMPONENT", "COMPONENT_SET", "SECTION")]
        for h in tops:
            names[json.dumps(h["id"])] = h["path"]
        ids = [h["id"] for h in tops] + [i for i in ids if i != {"$ref": "components"}]
    if not ids and not only and any(k != "doc" for k, _ in targets):
        chk.add("plan", "nothing to picture: the plan has no screen (add `screen NAME size=...`)")
    report(chk)
    notes = guard(targets, ids, names, scales, as_kind, inputs + plan_inputs(plan, p))
    STATE.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="out-", dir=STATE))
    try:
        save, moves = export_steps(targets, tmp, ids, names, scales, as_kind)
        tops = list(range(0))
        steps = p.steps + [{"_where": "checking", "command": "inspect.designContext",
                            "params": {"scope": "page", "depth": 64, "maxNodes": 20000}},
                           {"_where": "checking", "command": "design.audit",
                            "params": {"scope": "page", "preset": "accessibility"}}] + save
        jout = next((d for t, d, k in moves if k == "json"), None)
        args = list(p.on_args)
        if jout:
            args += ["--out", str(tmp / "out.json")]
        res = run_script(steps, args)
        for i, r in enumerate(res):
            if r.get("ok") is False:
                s = steps[r.get("step", i)] if isinstance(r.get("step", i), int) and r.get("step", i) < len(steps) \
                    else {"_where": "?"}
                err = re.sub(r"^invalid parameters for `[^`]+`: step \d+: ", "", str(r.get("error")))
                print(f"FAILED at {s['_where']}: {s.get('command', '')}: {err}")
                print("nothing was saved; fix that line and run again.")
                sys.exit(1)
        if len(res) < len(steps):
            fail("FigCraft stopped early; nothing was saved")
        where = map_ids(res, steps)
        ctx = res[len(p.steps)]["result"]
        audit = res[len(p.steps) + 1]["result"]
        top_ids = {i for r in p.top_refs for s, x in zip(steps, res) if s.get("as") == r for i in [x["result"]["id"]]}
        layers = sum(1 for _ in walk_nodes(ctx.get("nodes")))
        info = {"frames": len(ctx.get("nodes", [])), "layers": layers}
        for t, d, k in moves:
            if k == "json":
                t = tmp / "out.json"
            if not t.exists() and k != "dir":
                fail(f"FigCraft reported success but did not write {d.name}")
            d.parent.mkdir(parents=True, exist_ok=True)
            if d.exists() and not REPLACE and k != "pic":
                fail(f"{d} already exists: pick a new name (or add --replace to replace it)")
            shutil.move(str(t), str(d))
        for kind, dst in targets:
            if kind == "dir":
                made = sorted(dd for t, dd, k in moves if dd.parent == dst)
                print(f"saved {dst}/ ({len(made)} files: {', '.join(m.name for m in made[:8])}"
                      f"{' ...' if len(made) > 8 else ''})")
            else:
                print(f"saved {dst} ({facts(dst, kind, info)})")
        notes = [n for n in notes if any(k == "dir" for k, _ in targets)] + off_frame(ctx, where, top_ids)
        for f in (audit or {}).get("findings", [])[:8]:
            at = where.get(f.get("node"))
            notes.append(f"{at + ': ' if at else ''}{f.get('message')} ({f.get('path', '')})")
        for n in notes[:12]:
            print("warning: " + n)
        if len(notes) > 12:
            print(f"warning: ... and {len(notes) - 12} more (figcraft-lite audit OUT.figcraft)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def walk_items(items):
    for it in items:
        yield it
        yield from walk_items(it.children)


def base_tops(p: Plan) -> list[dict]:
    return [h[0] for name, h in p.base.layers.items() if h and "/" not in h[0]["path"] and h[0]["path"] == name]


def cmd_check(plan: str, on: str | None) -> None:
    chk = Problems()
    p = load_plan(plan, on, chk)
    report(chk, then="run")
    print(f"ok: {len(p.steps)} step(s), {len([r for r in p.top_refs if r != 'components'])} screen(s), "
          f"{len(p.components)} component(s); nothing wrong found")


# ---------- reading designs ----------

def doc_in(path: str) -> Path:
    try:
        p = resolve(path, Path.cwd(), "DOC")
    except Failed as e:
        fail(str(e))
    if p.suffix.lower() not in READS:
        fail(f"FigCraft opens {' '.join(READS)}, not {p.suffix or 'a file without an ending'}")
    return p


def doc_info(p: Path) -> dict:
    try:
        return APP.json("info", str(p), "--json")
    except Failed as e:
        fail(f"FigCraft could not read {p.name}: {e}")


def page_steps(info: dict, page: str | None) -> list[dict]:
    if not page:
        return []
    for pg in info.get("pages", []):
        if pg["name"] == page:
            return [{"command": "page.select", "params": {"id": pg["id"]}}]
    fail(f'no page "{page}"{did_you_mean(page, [pg["name"] for pg in info.get("pages", [])])}')


def page_frames(info: dict, page: str | None) -> list[dict]:
    pages = info.get("pages", [])
    if page:
        pages = [pg for pg in pages if pg["name"] == page]
    return pages[0].get("frames", []) if pages else []


def cmd_info(path: str) -> None:
    p = doc_in(path)
    info = doc_info(p)
    res = run_script([{"command": "inspect.designContext", "params": {"scope": "page", "depth": 1}},
                      {"command": "variable.list", "params": {}}, {"command": "style.list", "params": {}}],
                     ["--in", str(p)])
    ctx = res[0]["result"] if res[0].get("ok") else {}
    var = res[1]["result"] if res[1].get("ok") else {}
    styles = res[2]["result"] if res[2].get("ok") else []
    print(f"{p.name}: {info.get('name')}, {info.get('nodes')} layers, {len(info.get('pages', []))} page(s), "
          f"{info.get('images', 0)} image(s)")
    for pg in info.get("pages", []):
        print(f'page "{pg["name"]}": {pg.get("topLevel", 0)} frame(s)')
        for f in pg.get("frames", [])[:40]:
            print(f'  {f["name"]}  {f["type"].lower()}  {fmt(f["width"])}x{fmt(f["height"])}')
    comps = ctx.get("components") or {}
    if comps:
        print("components: " + ", ".join(
            c["name"] + (" (" + "; ".join(f"{pp['name']}={'|'.join(pp.get('options') or [])}"
                                          for pp in c.get("properties", []) if pp.get("type") == "variant") + ")"
                         if any(pp.get("type") == "variant" for pp in c.get("properties", [])) else "")
            for c in comps.values()))
    if var.get("variables"):
        cols = {c["id"]: c for c in var.get("collections", [])}
        out = []
        for v in var["variables"][:40]:
            vals = list(v.get("values", {}).values())
            val = vals[0].get("value") if vals else None
            if isinstance(val, dict) and "r" in val:
                val = "#%02x%02x%02x" % tuple(round(val[c] * 255) for c in "rgb")
            out.append(f'{v["name"]}={val}')
        print(f"variables ({', '.join(c['name'] for c in cols.values())}): " + ", ".join(out))
    ts = [s for s in styles if s.get("type") == "text"]
    if ts:
        print("text styles: " + ", ".join(
            f'{s["name"]} ({s["style"].get("font_family")} {fmt(s["style"].get("font_size", 0))} '
            f'{s["style"].get("font_style")})' for s in ts))
    ps = [s["name"] for s in styles if s.get("type") != "text"]
    if ps:
        print("other styles: " + ", ".join(ps))
    fonts = ctx.get("fonts") or []
    if fonts:
        print("fonts: " + ", ".join(f'{f["family"]}{"" if f.get("installed") else " (MISSING)"}' for f in fonts))
    for m in info.get("missingFonts", []):
        print(f'warning: font {m.get("family")} is not installed; FigCraft draws a stand-in')
    for n in info.get("notes", [])[:12]:
        print(f"note: {n}")


def paint_str(fills) -> str:
    if not fills:
        return ""
    f = fills[0] if isinstance(fills, list) else fills
    if not isinstance(f, dict):
        return str(f)
    if f.get("type") == "solid":
        op = f.get("opacity", 1)
        return str(f.get("color", "")).lower() + (f" {round(op * 100)}%" if op < 0.995 else "")
    if f.get("type") == "image":
        return "image"
    if "Gradient" in str(f.get("type")) or "gradient" in str(f.get("type")):
        return "gradient " + ">".join(stop_hex(s) for s in f.get("stops", [])[:3])
    return str(f.get("type"))


EMOJI_MAX = 108  # FigCraft 0.19.0 draws colour emoji cut to a sliver above 109 px


def has_emoji(text: str) -> bool:
    return any(ord(c) >= 0x1F000 or 0x2600 <= ord(c) <= 0x27BF for c in text)


def stop_hex(s) -> str:
    c = s.get("color", s) if isinstance(s, dict) else s
    if isinstance(c, dict) and "r" in c:
        return "#%02x%02x%02x" % tuple(round(c[k] * 255) for k in "rgb")
    return str(c).lower()


SETS: dict = {}  # variant id -> "Set (prop=value)", filled by cmd_tree


def node_line(n: dict) -> str:
    e, d = n.get("explicit") or {}, n.get("derived") or {}
    b = d.get("absoluteBounds") or {}
    w, h = d.get("width", e.get("width", b.get("width", 0))), d.get("height", e.get("height", b.get("height", 0)))
    x, y = d.get("x", e.get("x", 0)), d.get("y", e.get("y", 0))
    t = n["type"].lower()
    parts = []
    if t == "text":
        txt = str(e.get("characters", "")).replace("\n", " / ")
        parts.append(f'text "{txt[:60]}{"..." if len(txt) > 60 else ""}"')
        if n.get("name") and n["name"] != txt:  # set/delete find a layer by its name
            parts.append(f'(name "{n["name"]}")')
        parts.append(f'{fmt(w)}x{fmt(h)} at {fmt(x)},{fmt(y)}')
        parts.append(f'{e.get("fontFamily", "")} {fmt(e.get("fontSize", 0))} {e.get("fontStyle", "")}'.strip())
        if c := paint_str(e.get("fills")):
            parts.append(c)
        if (n.get("tokens") or {}).get("style.text"):
            parts.append(f'style {n["tokens"]["style.text"]["name"]}')
    else:
        label = t if t != "frame" else "frame"
        if t == "instance":
            label = f'instance of {SETS.get(e.get("mainComponent"), e.get("mainComponentName", "?"))}'
        parts.append(f'{label} "{n.get("name", "")}"')
        parts.append(f'{fmt(w)}x{fmt(h)} at {fmt(x)},{fmt(y)}')
        if c := paint_str(e.get("fills")):
            parts.append("fill " + c)
        if e.get("strokes"):
            parts.append("stroke " + paint_str(e.get("strokes")))
        if e.get("cornerRadius"):
            parts.append(f'radius {e["cornerRadius"]}')
        lay = e.get("layout") or {}
        if lay.get("mode") not in (None, "none"):
            pad = lay.get("padding")
            pad = fmt(pad[0]) if isinstance(pad, list) and len(set(pad)) == 1 else \
                ",".join(fmt(v) for v in pad) if isinstance(pad, list) else pad
            mode = {"vertical": "column", "horizontal": "row"}.get(lay["mode"], lay["mode"])
            parts.append(f'{mode} gap {fmt(lay.get("gap", 0))} padding {pad}')
        if any(ef.get("type") == "dropShadow" for ef in e.get("effects") or [] if isinstance(ef, dict)):
            parts.append("shadow")
    toks = [f'{k}={v.get("name")}' for k, v in (n.get("tokens") or {}).items() if k in ("fill", "stroke")]
    if toks:
        parts.append("tokens " + " ".join(toks))
    if e.get("visible") is False:
        parts.append("HIDDEN")
    if e.get("interactions"):
        parts.append("click → prototype link")
    return "  ".join(p for p in parts if p)


def cmd_tree(path: str, name: str | None, page: str | None, depth: int) -> None:
    p = doc_in(path)
    info = doc_info(p)
    steps = page_steps(info, page) + [{"command": "inspect.designContext",
                                       "params": {"scope": "page", "depth": 64, "maxNodes": 20000}}]
    res = run_script(steps, ["--in", str(p)])
    if res[-1].get("ok") is False:
        fail(res[-1].get("error"))
    nodes = res[-1]["result"].get("nodes", [])
    for n, _ in walk_nodes(nodes):
        if n["type"] == "COMPONENT_SET":
            for v in n.get("children") or []:
                SETS[v["id"]] = f'{n["name"]} ({v["name"]})'
    if name:
        found = [n for n, _ in walk_nodes(nodes) if n.get("name") == name]
        if not found:
            names = [n.get("name", "") for n, _ in walk_nodes(nodes)]
            fail(f'no layer "{name}"{did_you_mean(name, names)}; run tree without a name to see them all')
        nodes = found[:1]
    shown = 0
    for n, dep in walk_nodes(nodes):
        if dep > depth:
            continue
        print("  " * dep + node_line(n))
        shown += 1
        if shown >= 400:
            print("... (more: give a frame name, or --depth 3)")
            break


def render_frames(p: Path, names: list[str], page: str | None, info: dict) -> list[tuple[str, int, int, list]]:
    frames = page_frames(info, page)
    if names:
        missing = [n for n in names if n not in [f["name"] for f in frames]]
        if missing:
            fail(f'no frame "{missing[0]}"{did_you_mean(missing[0], [f["name"] for f in frames])}')
        frames = [f for f in frames if f["name"] in names]
    if not frames:
        fail("no frames on that page to look at")
    out = []
    with tempfile.TemporaryDirectory(dir=STATE_TMP()) as t:
        steps = page_steps(info, page)
        for i, f in enumerate(frames[:24]):
            sc = min(1.0, 480 / max(f["width"], f["height"], 1))
            steps.append({"command": "file.export", "params": {"ids": [f["id"]], "format": "png", "scale": sc,
                                                                "path": f"{t}/{i}.png"}})
        res = run_script(steps, ["--in", str(p)])
        if any(r.get("ok") is False for r in res):
            fail(next(r.get("error") for r in res if r.get("ok") is False))
        for i, f in enumerate(frames[:24]):
            w, h, px = decode_png(Path(f"{t}/{i}.png").read_bytes())
            out.append((f'{f["name"]} ({fmt(f["width"])}x{fmt(f["height"])})', w, h, px))
    return out


def cmd_look(path: str, names: list[str], page: str | None) -> None:
    p = doc_in(path)
    if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
        if p.suffix.lower() == ".png":
            w, h, px = decode_png(p.read_bytes())
            describe(f"{p.name} ({w}x{h})", w, h, px)
            return
    info = doc_info(p)
    for label, w, h, px in render_frames(p, names, page, info):
        describe(label, w, h, px)


def STATE_TMP() -> str:
    d = STATE / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def cmd_audit(path: str, strict: bool) -> None:
    p = doc_in(path)
    res = run_script([{"command": "design.audit", "params": {"scope": "document",
                                                             "preset": "strict" if strict else "recommended"}},
                      {"command": "design.audit", "params": {"scope": "document", "preset": "accessibility"}}],
                     ["--in", str(p)])
    if any(r.get("ok") is False for r in res):
        fail(next(r.get("error") for r in res if r.get("ok") is False))
    seen, rows = set(), []
    for r in res:
        for f in r["result"].get("findings", []):
            key = (f.get("rule"), f.get("node"))
            if key not in seen:
                seen.add(key)
                rows.append(f)
    a = res[0]["result"]
    order = {"high": 0, "medium": 1, "low": 2}
    rows.sort(key=lambda f: order.get(f.get("severity"), 3))
    print(f"{p.name}: score {fmt(a.get('score', 0))}/100, {len(rows)} finding(s)")
    for f in rows[:40]:
        print(f"  {f.get('severity')}: {f.get('message')}  ({f.get('path')})")
    if len(rows) > 40:
        print(f"  ... and {len(rows) - 40} more")


def cmd_export(path: str, out: str, scale: str, only: str | None, as_kind: str, page: str | None) -> None:
    p = doc_in(path)
    targets = out_targets([out], [p])
    scales = parse_scales(scale)
    if len(scales) > 1 and targets[0][0] != "dir":
        fail("several --scale values need a folder OUT (ending in /)")
    if as_kind not in ("png", "jpg", "webp", "svg", "pdf"):
        fail("--as takes png, jpg, webp, svg or pdf")
    info = doc_info(p)
    frames = page_frames(info, page)
    if only:
        pick = [f for f in frames if f["name"] == only]
        if not pick:
            fail(f'no frame "{only}"{did_you_mean(only, [f["name"] for f in frames])}; list them: figcraft-lite info DOC')
        frames = pick
    parts = [f for f in frames if f["name"] == "Components"]
    if parts and len(frames) > 1 and targets[0][0] != "doc":  # the parts sheet make adds below the screens
        frames = [f for f in frames if f["name"] != "Components"]
    if not frames and targets[0][0] != "doc":
        fail("no frames on that page to export")
    ids = [f["id"] for f in frames]
    names = {json.dumps(f["id"]): f["name"] for f in frames}
    notes = guard(targets, ids, names, scales, as_kind, doc_inputs(p))
    tmp = Path(tempfile.mkdtemp(prefix="out-", dir=STATE_TMP()))
    try:
        save, moves = export_steps(targets, tmp, ids, names, scales, as_kind)
        args = ["--in", str(p)]
        if any(k == "json" for _, _, k in moves):
            args += ["--out", str(tmp / "out.json")]
        res = run_script(page_steps(info, page) + save, args)
        if any(r.get("ok") is False for r in res):
            fail(next(r.get("error") for r in res if r.get("ok") is False) + "; nothing was saved")
        for t, d, k in moves:
            t = tmp / "out.json" if k == "json" else t
            if not t.exists():
                fail(f"FigCraft did not write {d.name}")
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(t), str(d))
        kind, dst = targets[0]
        if kind == "dir":
            made = sorted(d for _, d, _ in moves)
            print(f"saved {dst}/ ({len(made)} files: {', '.join(m.name for m in made[:8])}{' ...' if len(made) > 8 else ''})")
            for n in notes:
                print("warning: " + n)
        else:
            print(f"saved {dst} ({facts(dst, kind, {'frames': len(frames), 'layers': info.get('nodes', 0)})})")
        for r in res:
            for wn in (r.get("result") or {}).get("warnings", []) if isinstance(r.get("result"), dict) else []:
                print(f"warning: {wn if isinstance(wn, str) else json.dumps(wn)[:200]}")
        if parts and not only and targets[0][0] != "doc":
            print("(the Components frame was left out; --only Components saves it)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cmd_code(path: str, name: str, out: str) -> None:
    p = doc_in(path)
    dst = Path(out).expanduser().resolve()
    lang = CODE.get(dst.suffix.lower())
    if not lang:
        fail(f"code OUT ending: {' '.join(CODE)}")
    if not dst.parent.is_dir():
        fail(f"no such folder: {dst.parent}")
    guard_outputs([dst], doc_inputs(p))
    info = doc_info(p)
    res = run_script([{"command": "inspect.designContext", "params": {"scope": "page", "depth": 64,
                                                                     "maxNodes": 20000}}], ["--in", str(p)])
    nodes = [n for n, _ in walk_nodes(res[0]["result"].get("nodes", []))]
    hit = [n for n in nodes if n.get("name") == name]
    if not hit:
        fail(f'no layer "{name}"{did_you_mean(name, [n.get("name", "") for n in nodes])}')
    res = run_script([{"command": "inspect.code", "params": {"id": hit[0]["id"], "language": lang}}], ["--in", str(p)])
    if res[0].get("ok") is False:
        fail(res[0].get("error"))
    r = res[0]["result"]
    code = r.get("code") if isinstance(r, dict) else r
    if isinstance(code, list):
        code = "\n\n".join(c.get("code", "") if isinstance(c, dict) else str(c) for c in code)
    dst.write_text(str(code))
    print(f"saved {dst} ({lang}, {len(str(code).splitlines())} lines)")
    _ = info


def cmd_tokens(path: str, out: str) -> None:
    p = doc_in(path)
    dst = Path(out).expanduser().resolve()
    fmt_ = TOKENS.get(dst.suffix.lower())
    if not fmt_:
        fail("tokens OUT ending: .css .json .dart")
    if not dst.parent.is_dir():
        fail(f"no such folder: {dst.parent}")
    guard_outputs([dst], doc_inputs(p))
    res = run_script([{"command": "variable.export", "params": {"format": fmt_}}], ["--in", str(p)])
    if res[0].get("ok") is False:
        fail(res[0].get("error") + " (the design needs colours: `color NAME #hex` lines in its plan)")
    r = res[0]["result"]
    text = r if isinstance(r, str) else r.get("data") or r.get("text") or r.get("css") or json.dumps(r, indent=2)
    if not isinstance(text, str):
        text = json.dumps(text, indent=2)
    dst.write_text(text)
    print(f"saved {dst} ({fmt_}, {len(text.splitlines())} lines)")


# ---------- lookups ----------

def cmd_sizes() -> None:
    print("size words (screen size=WORD), or size=WxH:")
    items = list(SIZES.items())
    for i in range(0, len(items), 4):
        print("  " + "   ".join(f"{k} {w}x{h}" for k, (w, h) in items[i:i + 4]))
    print("FigCraft presets (size=NAME, any case, - for spaces):")
    for name, (w, h) in catalog()["presets"].items():
        print(f"  {slug(name)}  {w}x{h}")


def cmd_icons() -> None:
    names = sorted(ICONS)
    print(f"{len(names)} line icons (icon NAME size=24 color=#hex; or any emoji: icon 🔥):")
    for i in range(0, len(names), 8):
        print("  " + ", ".join(names[i:i + 8]))


def cmd_fonts(word: str | None) -> None:
    fonts = [f for f in catalog()["fonts"] if not word or word.lower() in f.lower()]
    if not fonts:
        fail(f'no font matches "{word}"; run fonts with no word to list all')
    print(f"{len(fonts)} font families (font NAME / font=NAME):")
    for i in range(0, len(fonts), 5):
        print("  " + ", ".join(fonts[i:i + 5]))


def cmd_templates() -> None:
    print("templates (plan's first line: template NAME; then set/inside lines change it):")
    for t in catalog()["templates"].values():
        print(f'  {t["id"]:15} {t["size"]:16} {t["description"]}')
    print("see one: figcraft-lite make 'template mobile-app' /tmp/t.figcraft, then tree /tmp/t.figcraft")


def cmd_commands(word: str | None) -> None:
    cmds = catalog()["commands"]
    ids = [c for c in cmds if not word or word.lower() in c.lower()]
    if not ids:
        fail(f'no command matches "{word}"{did_you_mean(word or "", cmds)}')
    for c in ids:
        print(c)


def cmd_params(ident: str) -> None:
    cmds = catalog()["commands"]
    if ident not in cmds:
        fail(f'no command "{ident}"{did_you_mean(ident, cmds)}; list them: figcraft-lite commands WORD')
    print(f"{ident} {cmds[ident]}")


# ---------- the open app ----------

def ctl_dir() -> Path:
    return STATE / "control"


def live_state() -> dict:
    try:
        return json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("the app is not started: run figcraft-lite start")


class Live:
    """FigCraft's control channel: JSON lines on 127.0.0.1; the app writes the token, sent once."""

    def __init__(self) -> None:
        st = live_state()
        try:
            token = (ctl_dir() / f"{st['port']}.token").read_text().strip()
        except OSError:
            fail("the app's token file is gone: run figcraft-lite quit, then start")
        try:
            self.sock = socket.create_connection(("127.0.0.1", st["port"]), timeout=600)
        except OSError:
            fail("the app is not running: run figcraft-lite start")
        self.file = self.sock.makefile("r", encoding="utf-8")
        self.n = 0
        self.call("window.list", {}, token)

    def call(self, method: str, params: dict, token: str | None = None):
        self.n += 1
        msg = {"id": self.n, "method": method, "params": params}
        if token:
            msg["token"] = token
        self.sock.sendall((json.dumps(msg) + "\n").encode())
        line = self.file.readline()
        if not line:
            fail("the app closed the connection")
        r = json.loads(line)
        if r.get("ok") is False:
            raise Failed(str(r.get("error")))
        return r.get("result")

    def run(self, command: str, params: dict):
        return self.call("engine.execute", {"command": command, "params": params})


def cmd_start(doc: str | None, port: int) -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
        socket.create_connection(("127.0.0.1", st["port"]), timeout=1).close()
        print(f"already running on port {st['port']}")
        return
    except (OSError, ValueError, KeyError):
        pass
    extra = [str(doc_in(doc))] if doc else []
    if Control_port_open(port):
        fail(f"port {port} is busy: pick another with --port N")
    ctl_dir().mkdir(parents=True, exist_ok=True)
    log = open(STATE / "app.log", "w")
    # The app writes its own token into FIGCRAFT_CONTROL_DIR (our state folder); nothing secret goes in argv.
    run = APP.launch("--control", str(port), *extra, gui=True, env={"FIGCRAFT_CONTROL_DIR": str(ctl_dir())})
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            **detached())
    for _ in range(90):
        if Control_port_open(port) and (ctl_dir() / f"{port}.token").exists():
            (STATE / "state.json").write_text(json.dumps({"port": port, "pid": proc.pid}))
            if not doc:
                try:
                    Live().run("file.new", {})
                except Failed:
                    pass
            print(f"FigCraft is open, remote control on port {port}")
            return
        APP.stopped(proc, STATE / "app.log")  # a native app that died at once
        time.sleep(0.5)
    fail(f"FigCraft did not start in 45 s; see {STATE / 'app.log'}")


def Control_port_open(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return True
    except OSError:
        return False


def live_base(lv: Live) -> Base:
    base = Base()
    try:
        ctx = lv.run("inspect.designContext", {"scope": "page", "depth": 64, "maxNodes": 20000})
        var = lv.run("variable.list", {})
    except Failed:
        lv.run("file.new", {})
        return base
    for n in ctx.get("nodes", []):
        b = (n.get("derived") or {}).get("absoluteBounds") or {}
        base.right = max(base.right, b.get("x", 0) + b.get("width", 0))
        base.bottom = max(base.bottom, b.get("y", 0) + b.get("height", 0))
        base.walk(n, "")
    for cid, c in (ctx.get("components") or {}).items():
        props = {pp["name"]: pp.get("options") or [] for pp in c.get("properties", []) if pp.get("type") == "variant"}
        base.components.setdefault(c["name"], {"id": int(cid), "props": props})
    base.colors = {v["name"] for v in var.get("variables", [])}
    base.collections = {c["name"] for c in var.get("collections", [])}
    base.styles = {s["name"] for s in (ctx.get("styles") or {}).values() if s.get("type") == "text"}
    return base


def cmd_show(plan: str) -> None:
    lv = Live()
    base = live_base(lv)
    text, base_dir = read_plan_text(plan, words=set(USAGE) | set(ALIASES))
    chk = Problems()
    p = Plan.__new__(Plan)
    p.plan_dir = base_dir
    Plan.__init__(p, text, base, chk)
    p.compile()
    if p.template:
        chk.add("line 1", "template works with make, not show (it opens a new file)")
    report(chk, then="changed")
    cmds = [{"command": s["command"], "params": s["params"], **({"as": s["as"]} if "as" in s else {})}
            for s in p.steps]
    try:
        r = lv.run("command.batch", {"label": "figcraft-lite plan", "commands": cmds})
    except Failed as e:
        m = re.search(r"step (\d+)", str(e))
        at = p.steps[int(m.group(1))]["_where"] if m and int(m.group(1)) < len(p.steps) else "?"
        fail(f"FAILED at {at}: {e}; the open design was not changed")
    print(f"ok: {len(cmds)} step(s) applied to the open design (one undo step)")
    _ = r


def cmd_do(ident: str, rest: list[str]) -> None:
    chk = Problems()
    s = parse_step("do", " ".join([ident, *rest]), chk)
    if s and any(s["id"] == r for r in LIVE_SAVES):
        chk.add("do", f'leave out "{s["id"]}": save the open design with: figcraft-lite save OUT')
    elif s:
        check_step(s, catalog()["commands"], chk, ("collab",), "sharing is never automatic")
    report(chk, then="run")
    try:
        r = Live().run(s["id"], s["params"])
    except Failed as e:
        fail(str(e))
    print(json.dumps(r)[:2000])


def cmd_save(out: str) -> None:
    targets = out_targets([out], [])
    kind, dst = targets[0]
    lv = Live()
    try:
        ctx = lv.run("inspect.designContext", {"scope": "page", "depth": 1})
        ids = [n["id"] for n in ctx.get("nodes", []) if n["type"] in ("FRAME", "COMPONENT", "COMPONENT_SET",
                                                                       "SECTION")]
        names = {json.dumps(n["id"]): n["name"] for n in ctx.get("nodes", [])}
        notes = guard(targets, ids, names, [1.0], "png", [])
        tmp = Path(tempfile.mkdtemp(prefix="out-", dir=STATE_TMP()))
        save, moves = export_steps(targets, tmp, ids, names, [1.0], "png")
        if any(k == "json" for _, _, k in moves):
            fail("the open app saves .figcraft .fig .penpot and pictures; for .json use make or export")
        for s in save:
            lv.run(s["command"], s["params"])
        for t, d, k in moves:
            shutil.move(str(t), str(d))
        shutil.rmtree(tmp, ignore_errors=True)
    except Failed as e:
        fail(str(e))
    print(f"saved {dst} ({facts(dst, kind, {'frames': len(ids), 'layers': '?'})})")
    for n in notes if kind == "dir" else []:
        print("warning: " + n)


def cmd_quit() -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("no app was started by figcraft-lite")
    try:
        end_process(st["pid"])
    except (ProcessLookupError, KeyError, PermissionError):
        pass
    (STATE / "state.json").unlink(missing_ok=True)
    print("closed")


# ---------- main ----------

def take(args: list[str], flag: str, default=None, need_value=True):
    if flag not in args:
        return default
    i = args.index(flag)
    if not need_value:
        del args[i]
        return True
    if i + 1 >= len(args):
        fail(f"{flag} needs a value")
    v = args[i + 1]
    del args[i:i + 2]
    return v


def main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return
    cmd, args = argv[0], argv[1:]
    need = {"make": 2, "check": 1, "export": 2, "info": 1, "tree": 1, "look": 1, "audit": 1, "code": 3, "tokens": 2,
            "sizes": 0, "icons": 0, "fonts": 0, "templates": 0, "commands": 0, "params": 1, "start": 0, "show": 1,
            "do": 1, "save": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run figcraft-lite with no arguments for help')
    on = take(args, "--on")
    scale = take(args, "--scale", "1")
    only = take(args, "--only")
    as_kind = take(args, "--as", "png")
    page = take(args, "--page")
    depth = take(args, "--depth", "99")
    strict = take(args, "--strict", False, need_value=False)
    port = take(args, "--port", str(LIVE_PORT))
    if not str(port).isdigit() or not str(depth).isdigit():
        fail("--port and --depth need whole numbers")
    flags = [a for a in args if a.startswith("--")]
    if flags:
        fail(f"unknown option {flags[0]}; run figcraft-lite with no arguments for help")
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run figcraft-lite with no arguments for help")
    if cmd == "make":
        args = plan_and_out(args, plan_first=True)  # either order works
    try:
        {"make": lambda: cmd_make(args[0], args[1:], on, scale, only, as_kind),
         "check": lambda: cmd_check(args[0], on),
         "export": lambda: cmd_export(args[0], args[1], scale, only, as_kind, page),
         "info": lambda: cmd_info(args[0]),
         "tree": lambda: cmd_tree(args[0], args[1] if len(args) > 1 else None, page, int(depth)),
         "look": lambda: cmd_look(args[0], args[1:], page), "audit": lambda: cmd_audit(args[0], bool(strict)),
         "code": lambda: cmd_code(*args[:3]), "tokens": lambda: cmd_tokens(*args[:2]),
         "sizes": cmd_sizes, "icons": cmd_icons, "fonts": lambda: cmd_fonts(args[0] if args else None),
         "templates": cmd_templates, "commands": lambda: cmd_commands(args[0] if args else None),
         "params": lambda: cmd_params(args[0]), "start": lambda: cmd_start(args[0] if args else None, int(port)),
         "show": lambda: cmd_show(args[0]), "do": lambda: cmd_do(args[0], args[1:]),
         "save": lambda: cmd_save(args[0]), "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
