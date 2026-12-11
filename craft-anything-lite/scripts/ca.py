#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a craft-anything/
# app: Craft Anything 0.6.1 (48a9c5a60)
"""craft-anything-lite: study your own files, game builds and programs with Craft Anything, from plan lines.

A plan is lines like `triage ~/Games/MyGame/game.pck`, `list`, `extract only=.png`, `strings find=version`;
`make` checks every line (words, files, settings, raw tool names and params against Craft Anything's own
tool list) before anything runs, then ONE Craft Anything process (its MCP server) does the whole plan, and
OUT's ending decides what is saved: a report (.md .html .txt), the evidence bundle (.json), or a folder
of extracted files (a name without an ending). Run with no arguments for help. Standard library only;
lite.py sits next to this file.

Craft Anything starts in Clean room, which reads nothing inside a file; the plan line `deep` turns on its
Deep mode for this one run (it reads inside files), and `allow-run` lets it run a program. Both are the
user's decision, so SKILL.md says to write them only for files the user owns or may inspect.
"""
from __future__ import annotations

import difflib
import hashlib
import html
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import wave
import zlib
from pathlib import Path, PurePosixPath, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lite import WINDOWS, abs_path  # noqa: E402
from lite import plan_and_out  # noqa: E402
from lite import (REPLACE, App, Failed, Mcp, Problems, decode_png, did_you_mean, fail, guard_outputs,  # noqa: E402
                  parse_step, plan_lines, read_plan_text, report, resolve, settings, step_files)
from lite import in_sandbox  # noqa: E402

APP = App("ai.storyteller.craft-anything", "craft-anything-cli")
STATE = Path(os.environ.get("CRAFT_ANYTHING_LITE_STATE") or Path.home() / ".cache" / "craft-anything-lite")
REPORTS = (".md", ".html", ".htm", ".txt")
ENDINGS = REPORTS + (".json",)
MARK = ".craft-anything-lite"  # in every folder this tool makes, so --replace only ever clears its own
SHOW = 8      # fact lines per step on screen; the report keeps up to ROWS
ROWS = 200

# ---------------------------------------------------------------- what a file is (its first bytes)

PROGRAM, ZIP, FOLDER, PACKED, SQLITE, TEXT = "program", "zip", "folder", "packed", "sqlite", "text"
UNITY, PAK, UTOC, PICTURE, SOUND, MODEL, OTHER = "unity", "pak", "utoc", "picture", "sound", "model", "other"
WASM, PYC, WEIGHTS, PCAP, PLIST, FONT, ARCHIVE = "wasm", "pyc", "weights", "pcap", "plist", "font", "archive"

ELF_MACHINES = {3: "x86 (32-bit)", 62: "x86_64", 40: "ARM (32-bit)", 183: "arm64", 243: "RISC-V", 8: "MIPS"}
ZIP_NAMES = {".apk": "an Android app (APK)", ".jar": "a Java archive (JAR)", ".ipa": "an iPhone app (IPA)",
             ".aab": "an Android app bundle", ".docx": "a Word document", ".xlsx": "an Excel workbook",
             ".pptx": "a PowerPoint deck", ".epub": "an e-book", ".love": "a LÖVE game", ".unitypackage":
             "a Unity package", ".whl": "a Python wheel", ".pk3": "a game data pack", ".pk4": "a game data pack",
             ".asar": "an Electron archive"}


def size_text(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def sniff(path: Path) -> tuple[str, str, dict]:
    """(kind, description, facts) from a file's first and last bytes."""
    if path.is_dir():
        return FOLDER, "a folder", {}
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
            size = path.stat().st_size
            f.seek(max(0, size - 4096))
            tail = f.read()
    except OSError as e:
        return OTHER, f"unreadable ({e.strerror})", {}
    try:
        return _sniff(path, head, tail, path.suffix.lower(), size)
    except (struct.error, ValueError, IndexError, zlib.error, EOFError, wave.Error, KeyError):
        return OTHER, "a damaged or unusual file", {}


def _sniff(path, head, tail, ext, size):  # noqa: C901 - one table of magic numbers
    if head[:4] == b"\x7fELF":
        bits = 64 if head[4] == 2 else 32
        mach = ELF_MACHINES.get(struct.unpack("<H", head[18:20])[0], "another processor")
        what = "program with a Godot pack inside" if b"GDPC" in tail[-16:] else "program"
        return PROGRAM, f"a Linux {what} (ELF, {mach}, {bits}-bit)", {}
    if head[:2] == b"MZ":
        pe = struct.unpack("<I", head[60:64])[0] if len(head) > 64 else 0
        if head[pe:pe + 4] == b"PE\0\0":
            mach = {0x14c: "x86 (32-bit)", 0x8664: "x86_64", 0xaa64: "arm64"}.get(
                struct.unpack("<H", head[pe + 4:pe + 6])[0], "another processor")
            dll = struct.unpack("<H", head[pe + 22:pe + 24])[0] & 0x2000
            return PROGRAM, f"a Windows {'library (DLL)' if dll else 'program'} (PE, {mach})", {}
        return PROGRAM, "a DOS program", {}
    if head[:4] in (b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe"):
        return PROGRAM, "a macOS/iOS program (Mach-O)", {}
    if head[:4] == b"\xca\xfe\xba\xbe":
        if struct.unpack(">I", head[4:8])[0] < 30:
            return PROGRAM, "a macOS program for several processors (universal Mach-O)", {}
        return OTHER, "a compiled Java class", {}
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return ZIP, ZIP_NAMES.get(ext, "a ZIP archive"), {}
    if ext == ".asar" and head[:4] == b"\x04\0\0\0":
        return ZIP, "an Electron archive (ASAR)", {}
    if head[:16] == b"SQLite format 3\0":
        return SQLITE, "a SQLite database", {}
    if head[:4] == b"GDPC":
        ver, major, minor, patch = struct.unpack("<IIII", head[4:20])
        return PACKED, f"a Godot pack (engine {major}.{minor}.{patch})", {}
    if head[:7] == b"UnityFS" or head[:8] in (b"UnityWeb", b"UnityRaw"):
        return UNITY, "a Unity asset bundle", {}
    if ext in (".assets",) or path.name in ("globalgamemanagers", "mainData") or \
            (path.name.startswith("level") and path.name[5:].isdigit()):
        return UNITY, "a Unity serialized file", {}
    if b"\xe1\x12\x6f\x5a" in tail[-300:]:
        return PAK, "an Unreal Engine .pak archive", {}
    if ext == ".utoc":
        return UTOC, "an Unreal Engine IoStore table (.utoc)", {}
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return PICTURE, "a PNG picture", png_facts(head, path)
    if head[:3] == b"\xff\xd8\xff":
        return PICTURE, "a JPEG picture", jpeg_facts(path)
    if head[:6] in (b"GIF87a", b"GIF89a"):
        w, h = struct.unpack("<HH", head[6:10])
        return PICTURE, "a GIF picture", {"size": f"{w}x{h}"}
    if head[:2] == b"BM" and len(head) > 26:
        w, h = struct.unpack("<ii", head[18:26])
        return PICTURE, "a BMP picture", {"size": f"{w}x{abs(h)}"}
    if head[:4] == b"DDS ":
        h, w = struct.unpack("<II", head[12:20])
        return PICTURE, "a DDS texture", {"size": f"{w}x{h}", "format": head[84:88].decode("latin-1").strip("\0")}
    if head[:4] == b"\xabKTX":
        return PICTURE, "a KTX texture", {}
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return PICTURE, "a WebP picture", {}
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return SOUND, "a WAV sound", wav_facts(path)
    if head[:4] == b"OggS":
        codec = "Opus" if b"OpusHead" in head[:200] else "Vorbis" if b"vorbis" in head[:200] else "Ogg"
        return SOUND, f"an Ogg sound ({codec})", {}
    if head[:4] == b"fLaC":
        return SOUND, "a FLAC sound", {"rate": f"{int.from_bytes(head[18:21], 'big') >> 4} Hz"}
    if head[:3] == b"ID3" or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return SOUND, "an MP3 sound", {"tags": "ID3"} if head[:3] == b"ID3" else {}
    if head[:4] == b"glTF":
        return MODEL, "a glTF binary 3D model (GLB)", glb_facts(head)
    if head[:18] == b"Kaydara FBX Binary":
        return MODEL, "an FBX 3D model", {"FBX version": struct.unpack("<I", head[23:27])[0]}
    if head[:4] == b"\0asm":
        return WASM, "a WebAssembly module", {}
    if head[:4] == b"GGUF":
        return WEIGHTS, "an AI model file (GGUF)", {}
    if ext == ".safetensors" and len(head) > 9 and head[8:9] == b"{":
        return WEIGHTS, "an AI model file (safetensors)", {}
    if head[:4] in (b"\xd4\xc3\xb2\xa1", b"\xa1\xb2\xc3\xd4", b"\x0a\x0d\x0d\x0a", b"\x4d\x3c\xb2\xa1"):
        return PCAP, "a network capture (pcap)", {}
    if head[:8] == b"bplist00" or (head[:5] == b"<?xml" and b"<plist" in head[:300]):
        return PLIST, "an Apple property list", {}
    if ext == ".pyc" and head[2:4] == b"\r\n":
        return PYC, "compiled Python (.pyc)", {}
    if head[:4] in (b"\0\1\0\0", b"OTTO", b"true"):
        return FONT, "a font (TrueType/OpenType)", {}
    if head[:4] in (b"wOFF", b"wOF2"):
        return FONT, "a web font (WOFF)", {}
    if head[:5] == b"%PDF-":
        return OTHER, f"a PDF document (version {head[5:8].decode('latin-1')})", {}
    for magic, name in ((b"\x1f\x8b", "a gzip-compressed file"), (b"BZh", "a bzip2-compressed file"),
                        (b"7z\xbc\xaf", "a 7-Zip archive"), (b"Rar!", "a RAR archive"),
                        (b"\xfd7zXZ", "an xz-compressed file"), (b"\x28\xb5\x2f\xfd", "a zstd-compressed file")):
        if head.startswith(magic):
            return ARCHIVE, name, {}
    if head[257:262] == b"ustar":
        return ARCHIVE, "a tar archive", {}
    if b"\0" not in head[:8192]:
        try:
            text = head[:8192].decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if text is not None:
            return TEXT, text_kind(text, ext), {}
    return OTHER, "a file this tool doesn't recognise", {}


def text_kind(text: str, ext: str) -> str:
    s = text.lstrip()
    if s[:1] in "{[":
        try:
            json.loads(text)
            return "a JSON text file"
        except ValueError:
            pass
    if s.lower().startswith(("<!doctype html", "<html")):
        return "a web page (HTML)"
    if ext == ".obj" and any(ln.startswith(("v ", "f ")) for ln in text.splitlines()[:200]):
        return "a Wavefront OBJ 3D model (text)"
    return {".gltf": "a glTF 3D model (JSON)", ".gd": "a Godot script", ".tscn": "a Godot scene", ".godot":
            "a Godot project file", ".cs": "C# source", ".lua": "Lua source", ".js": "JavaScript", ".py":
            "Python source", ".c": "C source", ".cpp": "C++ source", ".ini": "a settings file", ".cfg":
            "a settings file", ".xml": "an XML file", ".yaml": "a YAML file", ".yml": "a YAML file",
            ".csv": "a CSV table", ".md": "Markdown"}.get(ext, "a text file")


def png_facts(head: bytes, path: Path) -> dict:
    w, h, depth, ctype = struct.unpack(">IIBB", head[16:26])
    facts = {"size": f"{w}x{h}", "colour": {0: "grey", 2: "RGB", 3: "palette", 4: "grey+alpha", 6: "RGBA"}.get(ctype, "?")}
    data = path.read_bytes() if path.stat().st_size < 64 * 1024 * 1024 else head
    pos, meta = 8, {}
    while pos + 8 <= len(data):
        n = int.from_bytes(data[pos:pos + 4], "big")
        typ, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + n]
        if typ == b"tEXt" and b"\0" in body:
            k, v = body.split(b"\0", 1)
            meta[k.decode("latin-1")] = v.decode("latin-1")[:120]
        elif typ == b"iTXt" and b"\0" in body:
            k, rest = body.split(b"\0", 1)
            v = rest[2:].split(b"\0", 2)[-1]
            meta[k.decode("latin-1")] = (zlib.decompress(v) if rest[0] == 1 else v).decode("utf-8", "replace")[:120]
        elif typ == b"eXIf":
            meta["EXIF"] = f"{len(body)} bytes"
        elif typ == b"IEND":
            break
        pos += 12 + n
    if meta:
        facts["metadata"] = "; ".join(f"{k}={v}" for k, v in meta.items())
    return facts


def jpeg_facts(path: Path) -> dict:
    data = path.read_bytes()[:4 * 1024 * 1024]
    facts, pos = {}, 2
    while pos + 9 < len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker, n = data[pos + 1], int.from_bytes(data[pos + 2:pos + 4], "big")
        if marker == 0xE1 and data[pos + 4:pos + 8] == b"Exif":
            facts["metadata"] = f"EXIF ({n} bytes)"
        if marker in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack(">HH", data[pos + 5:pos + 9])
            facts["size"] = f"{w}x{h}"
            break
        pos += 2 + n
    return facts


def wav_facts(path: Path) -> dict:
    try:
        with wave.open(str(path), "rb") as f:
            ch, rate, n, bits = f.getnchannels(), f.getframerate(), f.getnframes(), 8 * f.getsampwidth()
    except (wave.Error, EOFError):
        return {"note": "compressed WAV"}
    return {"length": f"{n / rate:.2f} s", "rate": f"{rate} Hz", "channels": ch, "bits": bits}


def glb_facts(head: bytes) -> dict:
    n = struct.unpack("<I", head[12:16])[0]
    doc = json.loads(head[20:20 + n]) if head[16:20] == b"JSON" and 20 + n <= len(head) else {}
    facts = {"glTF": doc.get("asset", {}).get("version", "?")}
    if doc.get("asset", {}).get("generator"):
        facts["made with"] = doc["asset"]["generator"]
    for key in ("meshes", "materials", "textures", "animations", "nodes"):
        if doc.get(key):
            facts[key] = len(doc[key])
    return facts


def describe(path: Path, with_size: bool = True) -> str:
    """`a PNG picture, 16x16, colour RGB, 80 B`."""
    k, desc, facts = sniff(path)
    bits = [desc] + [str(v) if key == "size" else f"{key} {v}" for key, v in facts.items()]
    if with_size and path.is_file():
        bits.append(size_text(path.stat().st_size))
    elif path.is_dir():
        bits.append(f"{sum(1 for p in path.rglob('*') if p.is_file())} files")
    return ", ".join(bits)


# ---------------------------------------------------------------- the plan's words

LISTABLE = (ZIP, FOLDER, PACKED, PROGRAM, UNITY, PAK, UTOC)
WORDS = {  # word: (what the argument is, allowed settings, kinds it reads (None: any), needs deep)
    "triage": ("FILE", {}, None, True),
    "list": ("FILE", {"find": str, "limit": int}, LISTABLE, True),
    "extract": ("FILE", {"only": str, "into": str}, (ZIP, PACKED, PAK, PROGRAM), True),
    "strings": ("FILE", {"find": str, "limit": int, "min": int}, None, True),
    "imports": ("FILE", {"find": str}, (PROGRAM,), True),
    "exports": ("FILE", {"find": str}, (PROGRAM,), True),
    "sections": ("FILE", {}, (PROGRAM,), True),
    "overview": ("FILE", {}, (PROGRAM,), True),
    "functions": ("FILE", {"find": str, "limit": int}, (PROGRAM,), True),
    "function": ("NAME", {}, (PROGRAM,), True),
    "find": ("TEXT", {}, None, True),
    "engine": ("FOLDER", {}, None, True),
    "site": ("FOLDER", {}, (FOLDER, ZIP), True),
    "sqlite": ("FILE", {"table": str, "limit": int}, (SQLITE,), True),
    "text": ("FILE", {"from": int, "lines": int}, (TEXT,), True),
    "inspect": ("FILE", {}, None, True),
    "diff": ("OLD NEW", {}, None, True),
    "run": ("FILE", {"args": str, "seconds": int}, (PROGRAM,), False),
    "question": ("TEXT", {}, None, False),
    "finding": ("TEXT", {"confidence": str}, None, False),
}
USAGE = {
    "deep": "deep   (its own line, first: lets Craft Anything read inside files; only for files the user owns "
            "or may inspect)",
    "allow-run": "allow-run   (its own line: lets `run` start a program; only the user's own program, after asking)",
    "triage": "triage FILE   (what it is: format, processor, engine hints, picture/sound facts, sha256)",
    "list": "list FILE|FOLDER [find=TEXT] [limit=N]   (what is inside an archive, game pack or folder)",
    "extract": "extract FILE [only=TEXT] [into=SUBFOLDER]   (take the files out into OUT, a folder)",
    "strings": "strings FILE [find=TEXT] [limit=N] [min=LENGTH]   (readable text inside a file)",
    "imports": "imports PROGRAM [find=TEXT]   (libraries and functions it uses)",
    "exports": "exports PROGRAM [find=TEXT]   (functions it offers to others)",
    "sections": "sections PROGRAM   (sections with size, rights and entropy; 7.5+ is packed or compressed)",
    "overview": "overview PROGRAM   (format, compiler, counts, libraries, hardening)",
    "functions": "functions PROGRAM [find=TEXT] [limit=N]   (functions the engine found)",
    "function": "function NAME   (pseudo-C and assembly of one function of the last program named; main, 0x1159)",
    "find": "find TEXT   (that text in the last file named: the strings and the code using them)",
    "engine": "engine FOLDER   (which engine or runtime an installed game or app uses, and its packs)",
    "site": "site FOLDER   (a website's built files: pages, scripts, modules, the addresses it calls)",
    "sqlite": "sqlite FILE [table=NAME] [limit=N]   (tables, columns, row counts and the first rows; table= one table)",
    "text": "text FILE [from=LINE] [lines=N]   (a text file's lines)",
    "inspect": "inspect FILE   (the right reader for its kind: program, database, pack, .pyc, .wasm, plist, pcap...)",
    "diff": "diff OLD NEW   (two builds, archives, folders, pictures, databases or text files)",
    "run": "run PROGRAM [args=--help] [seconds=10]   (needs the allow-run line: what it prints, its exit code)",
    "question": "question TEXT   (the question the report answers)",
    "finding": "finding TEXT [confidence=observed|derived|inferred]   (your conclusion, citing the lines above)",
    "step": "step TOOL key=value ...   (any Craft Anything tool: craft-anything-lite commands WORD)",
}
ALIASES = {"info": "triage", "what": "triage", "identify": "triage", "contents": "list", "ls": "list",
           "unpack": "extract", "unzip": "extract", "libraries": "imports", "symbols": "exports",
           "summary": "overview", "hardening": "overview", "decompile": "function", "pseudocode": "function",
           "disassemble": "function", "search": "find", "grep": "find", "website": "site", "db": "sqlite",
           "database": "sqlite", "read": "text", "cat": "text", "compare": "diff", "brief": "question",
           "note": "finding", "conclusion": "finding", "allow_run": "allow-run", "allowrun": "allow-run"}
HINTS = {
    "report": "the report is OUT: end OUT with .md or .html", "save": "saving is OUT, not a plan line",
    "export": "saving is OUT: .md/.html report, .json evidence, or a folder for extracted files",
    "rebuild": "this tool never rebuilds or clones software (ask the user to use the Craft Anything app)",
    "clone": "this tool never clones software", "chat": "chat sends data to an AI service: ask the user first, "
    "this tool doesn't do it", "ask": "chat sends data to an AI service: this tool doesn't do it",
    "open": "name the file on a word: triage FILE, list FILE, overview FILE...",
    "file": "name the file on a word: triage FILE, list FILE, overview FILE...",
    "clean-room": "Clean room is the default: just leave out the deep line",
    "install": "this tool never installs engines (Ghidra, adb, jadx, frida...)",
}
# Raw tools a plan may never call, with the reason (prefix match).
REFUSED = {
    ("rebuild_", "setup_", "ai_model", "assets_", "build_", "project_", "core_action_approve", "core_person_ask"):
        "it builds, sends data to AI services or changes the user's projects or agent apps: ask the user to do it "
        "in Craft Anything",
    ("engines_install", "engines_app_open", "settings_set", "plugins_add", "plugins_remove", "plugins_refresh"):
        "it installs engines or changes Craft Anything's settings: ask the user",
    ("core_report_write", "core_report_save", "core_evidence_export"):
        "OUT's ending decides what is saved (.md/.html report, .json evidence, a folder)",
    ("core_archive_extract",):
        "it leaves a copy of the archive in a temporary folder outside OUT: use the plan word extract FILE, "
        "which puts the files in OUT",
}
RUNS = ("runtime_walkthrough_record", "runtime_ui_read", "runtime_ui_walkthrough_record", "native_window_capture")
OUTPUT_KEYS = ("output_directory", "output", "output_dir", "folder")
# A param the app describes as the place it writes ("Also save the UI tree ... here", "Where to write it"):
# filled in like OUTPUT_KEYS, a name inside OUT.
WRITES_HERE = re.compile(r"\b(?:save|write)\b[^.]*\bhere\b|\bwhere to (?:write|save)\b|\bto write (?:to|in|into)\b|"
                         r"\b(?:is|are) written there\b|\b(?:file|path|folder) to write\b", re.I)
# Tools lite.step_files' name rule reads as writers that only read: "package" and "exports" here are nouns.
NOT_WRITERS = ("android_package_show", "js_exports_compare")
PATH_KEYS = ("path", "left", "right", "input_path", "left_path", "right_path", "executable", "apk_path",
             "source_path", "older_bundle", "newer_bundle", "manifest", "script_path", "source_map_path",
             "program", "capture_path", "source_paths", "js_glue_files", "additional_paths", "roots",
             "working_directory")
# One call's wait. Extracting a big game pack or a first analysis of a big program runs long, and Craft
# Anything was never cut off before lite.Mcp had a timeout; a call that names its own limit (run's seconds,
# max_seconds, timeout_ms) gets that limit plus WAIT_MORE when it is longer.
WAIT, WAIT_MORE = 4 * 3600, 600
NEED_DEEP = ("{lines} read inside files ({words}), which needs Deep mode: put the line `deep` at the top of the "
             "plan, but only for files the user owns or has permission to inspect (ask them if unsure)")

HELP = """craft-anything-lite: study your own files, game builds, programs and saves with Craft Anything.

  make PLAN OUT          run the PLAN (a file, or the lines in quotes) in one Craft Anything and save OUT:
                         a report (.md .html .txt), the evidence (.json), or a FOLDER (no ending) for
                         extracted files plus report.md; - prints the findings and saves nothing
  check PLAN             report every mistake in a PLAN without running it
  look PATH [PATH...]    what files are, without Craft Anything: kind, picture size, sound length;
                         a folder: its files; a report: its headings and findings (check OUT with this)
  kinds                  which words read which kinds of file
  commands [WORD]        Craft Anything's tools (for step lines); * = needs the deep line
  params TOOL            one tool's parameters, with types, choices and defaults

Plan lines (one per line; FILE left out = the last file named; # comments ok):
  deep                          (first, own line: Deep mode reads inside files; the user's own files only)
  question Which engine and version does my build use?
  triage ~/Games/MyGame/MyGame.x86_64       engine ~/Games/MyGame
  list ~/Games/MyGame/MyGame.pck find=png   extract only=.png          strings find=version
  overview   imports   sections   functions find=save   function main   find Game Over
  sqlite ~/saves/save.db table=players      text ~/notes.txt           diff old.zip new.zip
  site ~/sites/mygame/public                inspect ~/x/thing.pyc      finding It is a Godot 4.2 game
  step TOOL key=value          (any tool; see: commands WORD, params TOOL)
Not done here (ask the user to use the app): chat, rebuild, setup, uninstall, ai, installing engines.
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


# ---------------------------------------------------------------- Craft Anything's own tool list

_TOOLS: dict = {}


def catalog() -> tuple[dict, set]:
    """Every tool ({name: tool with inputSchema, annotations}) and the Clean-room ones. The full list
    comes from a Deep listing: it only lists tools, it opens no file."""
    if not _TOOLS:
        # Keyed by the install (the Flatpak's commit, else the binary's path, size and time: any install,
        # 2026-12-03), so an update lists afresh; APP.stamp() fails saying how to install when none is found.
        key = hashlib.sha256(APP.stamp().encode()).hexdigest()[:16]
        cache = STATE / f"tools-{key}.json"
        try:
            data = json.loads(cache.read_text())
        except (OSError, ValueError):
            data = {}
            for mode in ("--deep", "--clean-room"):  # tools/list only: no file is named or opened
                m = Mcp(APP.launch(mode, "mcp", "--all-tools"), APP)
                try:
                    data[mode] = m.tools()
                finally:
                    m.close(30)
            STATE.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(data))
        _TOOLS["all"] = {t["name"]: t for t in data["--deep"]}
        _TOOLS["clean"] = {t["name"] for t in data["--clean-room"]}
    return _TOOLS["all"], _TOOLS["clean"]


def out_keys(props: dict) -> list[str]:
    """The params a tool writes files at: OUTPUT_KEYS, and string params its schema says it writes there."""
    return [k for k, p in props.items() if k in OUTPUT_KEYS or (
        "string" in prop_info(p, {})[0] and WRITES_HERE.search(p.get("description") or ""))]


def wait_for(args: dict) -> float:
    """How long one call may take: WAIT, or the call's own limit plus WAIT_MORE when that is longer."""
    def num(v):
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0
    own = max(num(args.get("max_seconds")), num(args.get("wait_secs")), num(args.get("timeout_ms")) / 1000,
              num(args.get("duration_ms")) / 1000)
    return max(WAIT, own + WAIT_MORE) if own else WAIT


def tool_name(ident: str) -> str:
    return ident.strip().replace("-", "_")


def schema_of(tool: dict) -> tuple[dict, dict, list]:
    s = tool.get("inputSchema", {})
    return s.get("properties", {}), s.get("$defs", {}), s.get("required", [])


def prop_info(prop: dict, defs: dict) -> tuple[list, list]:
    """(json types, allowed values) of one schema property."""
    if "$ref" in prop:
        prop = {**defs.get(prop["$ref"].split("/")[-1], {}), **{k: v for k, v in prop.items() if k != "$ref"}}
    types = prop.get("type", [])
    types = [types] if isinstance(types, str) else list(types)
    choices = list(prop.get("enum", []))
    for alt in prop.get("oneOf", []) + prop.get("anyOf", []):
        choices += alt.get("enum", []) + ([alt["const"]] if "const" in alt else [])
        if "type" in alt and not alt.get("enum") and "const" not in alt:
            types.append(alt["type"])
    return types, choices


def check_value(name: str, value, prop: dict, defs: dict) -> str | None:
    types, choices = prop_info(prop, defs)
    if choices and value not in choices and value is not None:
        return f'{name} must be one of: {", ".join(map(str, choices))} (not {json.dumps(value)}){did_you_mean(str(value), choices)}'
    py = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict,
          "null": type(None)}
    if types and not choices:
        ok = any(isinstance(value, py[t]) and not (t in ("integer", "number") and isinstance(value, bool))
                 for t in types if t in py)
        if not ok:
            return f"{name} must be {' or '.join(t for t in types if t != 'null')}, not {json.dumps(value)}"
        if isinstance(value, (int, float)) and "minimum" in prop and value < prop["minimum"]:
            return f"{name} must be at least {prop['minimum']}"
    return None


# ---------------------------------------------------------------- reading and checking a plan

class Plan:
    def __init__(self) -> None:
        self.items: list[dict] = []
        self.deep = self.allow_run = self.has_findings = False
        self.inputs: list[Path] = []


def compile_plan(text: str, base: Path, out_kind: str, chk: Problems) -> Plan:
    """Plan lines -> items, every problem collected. out_kind: report, json, folder or print."""
    plan, current, deep_lines, run_lines, unknown = Plan(), None, [], [], False
    tools, clean = None, None
    for where, line in plan_lines(text):
        head, _, rest = line.partition(" ")
        word = ALIASES.get(head.lower(), head.lower())
        rest = rest.strip()
        if word in ("deep", "allow-run"):
            if rest:
                chk.add(where, f'"{word}" goes on its own line, with nothing after it')
            setattr(plan, "deep" if word == "deep" else "allow_run", True)
            continue
        if word in ("step", "steps"):
            tools, clean = catalog()
            s = parse_step(where, rest, chk)
            if s:
                item = check_step(s, tools, clean, base, out_kind, chk)
                if item:
                    plan.items.append(item)
                    plan.inputs += [f for f in item["files"] if f not in plan.inputs]
                    if item["deep"]:
                        deep_lines.append((where, item["tool"]))
                    if item["runs"]:
                        run_lines.append(where)
            continue
        if word not in WORDS:
            if word in HINTS:
                chk.add(where, f'"{head}" is not a plan word: {HINTS[word]}')
            else:
                dym = suggest(word, list(WORDS) + ["deep", "allow-run", "step"])
                unknown = True
                guess = settings(" " + rest)[1].strip()
                try:  # its file still counts as the last file named, so later lines aren't wrong too
                    current = resolve(guess, base, word) if guess else current
                except Failed:
                    pass
                chk.add(where, f'"{head}" is not a plan word{dym + " " if dym else ". "}'
                               f'Words: {", ".join(WORDS)}, deep, allow-run, step')
            continue
        argname, allowed, kinds, needs_deep = WORDS[word]
        if word in ("question",):
            opts, arg = {}, rest
        elif word == "finding":
            m = re.search(r"\sconfidence=(\S+)\s*$", " " + rest)
            opts, arg = ({"confidence": m.group(1)}, (" " + rest)[:m.start()].strip()) if m else ({}, rest)
        else:
            opts, arg = settings(" " + rest)
            arg = arg.strip()
        bad = set(opts) - set(allowed)
        if bad:
            for k in sorted(bad):
                chk.add(where, f'unknown setting "{k}"{suggest(k, allowed)} (usage: {USAGE[word]})')
        for k, typ in allowed.items():
            if k in opts and typ is int:
                if isinstance(opts[k], bool) or not isinstance(opts[k], int) or opts[k] < (0 if k == "from" else 1):
                    chk.add(where, f"{k} must be a whole number{' of 1 or more' if k != 'from' else ''}, "
                                   f"not {json.dumps(opts[k])}")
            elif k in opts and typ is str:
                opts[k] = str(opts[k])
        if "into" in opts and not inside_out(opts["into"]):
            chk.add(where, f'into= is a folder name inside OUT (e.g. into=textures), not "{opts["into"]}": '
                           "the files go in OUT")
        item = {"_where": where, "word": word, "opts": opts, "arg": arg, "files": []}
        if word == "finding":
            if opts.get("confidence", "inferred") not in ("observed", "derived", "inferred"):
                chk.add(where, f'confidence must be observed, derived or inferred (not "{opts["confidence"]}")')
            if not arg:
                chk.add(where, f"what did you find? usage: {USAGE[word]}")
            elif not plan.items:
                chk.add(where, "a finding cites the lines above it: put it after the lines it is about")
        elif word == "question":
            if not arg:
                chk.add(where, f"usage: {USAGE[word]}")
        elif word == "diff":
            pair = split_pair(arg, base)
            if not pair:
                chk.add(where, f'diff needs two files or folders that exist, not "{arg}"; usage: {USAGE[word]}')
            else:
                item["files"] = list(pair)
                current = pair[1]
        elif argname in ("NAME", "TEXT"):
            if not arg:
                chk.add(where, f"usage: {USAGE[word]}")
            if not current:
                chk.add(where, f"{word} works on the last file named: name it on a line above (e.g. overview FILE)")
            else:
                item["files"] = [current]
        else:
            if arg:
                try:
                    current = resolve(arg, base, word)
                except Failed as e:
                    chk.add(where, str(e))
                    current = None
                    continue
            elif not current:
                chk.add(where, f"which file? usage: {USAGE[word]}")
                continue
            item["files"] = [current]
        if word == "engine" and item["files"] and item["files"][0].is_file():
            item["files"] = [item["files"][0].parent]
        for f in item["files"]:
            if f not in plan.inputs:
                plan.inputs.append(f)
        check_kinds(item, kinds, out_kind, chk)
        if needs_deep:
            deep_lines.append((where, word))
        if word == "run":
            run_lines.append(where)
        plan.items.append(item)
    plan.has_findings = any(i["word"] == "finding" for i in plan.items)
    if deep_lines and not plan.deep:
        chk.add("plan", NEED_DEEP.format(lines="line" + ("s " if len(deep_lines) > 1 else " ") + ", ".join(
            w.removeprefix("line ") for w, _ in deep_lines), words=", ".join(dict.fromkeys(x for _, x in deep_lines))))
    if run_lines and not plan.allow_run:
        chk.add("plan", f'{", ".join(run_lines)} start a program, which needs the line `allow-run`: only for the '
                        "user's own program, and only after asking them")
    if not any(i["word"] not in ("question", "finding") for i in plan.items) and not chk.items:
        chk.add("plan", "nothing to do: add a line such as triage FILE")
    if out_kind == "folder" and not unknown and not any(i["word"] == "extract" or i.get("writes") for i in plan.items):
        chk.add("OUT", "a folder OUT is for extracted files, and no line extracts anything: end OUT with .md "
                       "for a report, or add an extract line")
    return plan


def inside_out(v) -> bool:
    """A name for a file or folder inside OUT (textures, zip/textures), never a path that leaves it."""
    return isinstance(v, str) and bool(v.strip()) and not abs_path(v) \
        and ".." not in PurePosixPath(v).parts and not (WINDOWS and ".." in PureWindowsPath(v).parts)


def suggest(word: str, choices) -> str:
    """did-you-mean, swapped letters first (lsit -> list, not site)."""
    same = [c for c in choices if len(c) == len(word) and sorted(c) == sorted(word.lower())]
    return f'; did you mean "{same[0]}"?' if same else did_you_mean(word, choices)


def split_pair(arg: str, base: Path) -> tuple[Path, Path] | None:
    parts = arg.split(" ")
    for i in range(1, len(parts)):
        a, b = " ".join(parts[:i]), " ".join(parts[i:])
        try:
            return resolve(a, base, "OLD"), resolve(b, base, "NEW")
        except Failed:
            continue
    return None


def check_kinds(item: dict, kinds, out_kind: str, chk: Problems) -> None:
    word, where = item["word"], item["_where"]
    if not item["files"]:
        return
    f = item["files"][0]
    kind, desc, _ = sniff(f)
    item["kind"] = kind
    if word == "extract":
        if out_kind != "folder":
            chk.add(where, "extract writes files: make OUT a folder name with no ending (e.g. ~/Games/extracted)")
        if kind == PAK and "only" not in item["opts"]:
            chk.add(where, "an Unreal .pak needs only=PATH (a file, or a folder ending in /, as list shows it)")
        if kind == FOLDER:
            chk.add(where, f"{f.name} is already a folder: there is nothing to extract")
            return
    if word == "diff":
        k2 = sniff(item["files"][1])[0]
        if item["files"][0] == item["files"][1]:
            chk.add(where, "diff needs two different files")
        item["kind2"] = k2
        return
    if word in ("strings", "find") and kind == FOLDER:
        chk.add(where, f"{f.name} is a folder: use list (find=TEXT) or engine, or name one file in it")
        return
    if word == "text" and kind != TEXT:
        chk.add(where, f"{f.name} is {desc}, not text: use strings (readable text inside any file)")
        return
    if word == "site" and kind not in (FOLDER, ZIP):
        chk.add(where, f"site reads a website's built files: give its folder (or a .zip), not {desc}")
        return
    if kinds and kind not in kinds:
        better = {PICTURE: "triage", SOUND: "triage", MODEL: "triage", ZIP: "list", PACKED: "list", SQLITE: "sqlite",
                  TEXT: "text", FOLDER: "list or engine",
                  ARCHIVE: "triage (Craft Anything doesn't open tar, 7z or rar)"}.get(kind, "triage or inspect")
        reads = "programs (ELF, PE, Mach-O)" if kinds == (PROGRAM,) else ", ".join(kinds)
        chk.add(where, f"{word} reads {reads}, and {f.name} is {desc}: use {better}")


def check_step(s: dict, tools: dict, clean: set, base: Path, out_kind: str, chk: Problems) -> dict | None:
    where, name, params = s["_where"], tool_name(s["id"]), s["params"]
    for prefixes, why in REFUSED.items():
        if any(name.startswith(p) for p in prefixes):
            chk.add(where, f'leave out "{name}": {why}')
            return None
    if name not in tools:
        chk.add(where, f'no tool "{s["id"]}"{did_you_mean(name, tools) or "; look it up with: craft-anything-lite commands WORD"}')
        return None
    tool = tools[name]
    ann = tool.get("annotations", {})
    if ann.get("openWorldHint") and name not in RUNS:
        chk.add(where, f'leave out "{name}": it needs a browser, a device or an outside engine (Ghidra, adb, '
                       "frida...), which this tool never installs")
        return None
    if not isinstance(params, dict):
        chk.add(where, "params must be key=value or one {...}")
        return None
    props, defs, required = schema_of(tool)
    outs = out_keys(props)
    # a tool that writes files somewhere this tool can't point inside OUT is never run (lite.step_files
    # judges by the tool's name and description; Craft Anything 0.6.1 has none, this is for new ones)
    if not outs and name not in NOT_WRITERS and (why := step_files(name, {}, tool.get("description")).writes):
        chk.add(where, f'leave out "{name}": {why}; only OUT is saved, and no other file is changed')
        return None
    item = {"_where": where, "word": "step", "tool": name, "params": dict(params), "files": [],
            "deep": name not in clean, "runs": name in RUNS}
    usage = f"(its parameters: {', '.join(sorted(props)) or 'none'})"
    for k, v in params.items():
        if k not in props:
            chk.add(where, f'{name} has no parameter "{k}"{did_you_mean(k, props)} {usage}')
            continue
        if k in outs:
            if not inside_out(v):
                chk.add(where, f"{k}= is a name inside OUT (e.g. {k}=textures), not a path: the files go in OUT")
            continue
        many = isinstance(v, list) and v and all(isinstance(x, str) for x in v)
        if k in PATH_KEYS and (isinstance(v, str) or many):
            found = []
            for x in (v if many else [v]):
                try:
                    found.append(resolve(x, base, k))
                except Failed as e:
                    chk.add(where, str(e))
            if len(found) == (len(v) if many else 1):
                item["params"][k] = [str(p) for p in found] if many else str(found[0])
                item["files"] += found
            if many and (msg := check_value(k, item["params"][k], props[k], defs)):
                chk.add(where, f"{name}: {msg}")
            continue
        for x in (v if isinstance(v, list) else [v]):  # any other value naming a file is read: an input
            if isinstance(x, str) and abs_path(x):
                try:
                    if (p := Path(os.path.expanduser(x))).exists():
                        item["files"].append(p.resolve())
                except (OSError, ValueError):
                    pass
        if msg := check_value(k, v, props[k], defs):
            chk.add(where, f"{name}: {msg}")
    for k in required:
        if k not in params and k not in outs:
            chk.add(where, f'{name} needs {k}=... {usage}')
    names = [str(params[k]) for k in outs if k in params]
    if len(set(names)) < len(names):
        chk.add(where, f"{' and '.join(k + '=' for k in outs if k in params)} name the same file: give each its own name")
    if outs:
        item["writes"] = outs
        if out_kind != "folder":
            chk.add(where, f"{name} writes files: make OUT a folder name with no ending (they go inside it)")
    return item


# ---------------------------------------------------------------- running a plan in one Craft Anything

class Session:
    def __init__(self, deep: bool, allow_run: bool) -> None:
        flags = ["--deep" if deep else "--clean-room"] + (["--allow-run"] if allow_run else [])
        self.mcp = Mcp(APP.launch(*flags, "mcp", "--all-tools"), APP, timeout=WAIT)
        self.docs: dict[Path, str] = {}

    def call(self, tool: str, args: dict) -> dict:
        args = {k: v for k, v in args.items() if v is not None}
        try:
            res = self.mcp.tool(tool, args, timeout=wait_for(args))
        except Failed as e:
            raise Failed(app_error(str(e))) from None
        try:
            return json.loads(res["text"].split("\nThis result embeds")[0])
        except ValueError:
            return {"summary": res["text"].strip()[:300], "result": {}}

    def doc(self, path: Path) -> str:
        if path not in self.docs:
            self.docs[path] = self.call("core_target_open", {"path": str(path)})["result"]["target_id"]
        return self.docs[path]

    def close(self) -> None:
        try:
            self.mcp.proc.stdin.close()
            self.mcp.proc.wait(30)
        except (OSError, subprocess.TimeoutExpired):
            self.mcp.proc.kill()


def app_error(text: str) -> str:
    try:
        err = json.loads(text)["error"]
    except (ValueError, KeyError, TypeError):
        return text
    msg = err.get("message", text)
    if err.get("remediation"):
        msg += f" ({err['remediation']})"
    return msg


class Rec:
    """One plan line's outcome: what the screen and the report show."""

    def __init__(self, where: str, title: str, ev: dict | None = None, summary: str = "") -> None:
        self.where, self.title, self.ev = where, title, ev or {}
        self.summary = summary or self.ev.get("summary", "")
        self.facts: list[str] = []
        self.block = ""   # a long text (pseudo-C, a text file, a diff), shown in the report
        self.more = 0     # facts left out


def run_plan(plan: Plan, out_kind: str, stage: Path | None) -> tuple[list[Rec], Session]:
    s = Session(plan.deep, plan.allow_run)
    recs: list[Rec] = []
    cited: list[str] = []
    for n, item in enumerate(plan.items):
        try:
            rec = do_item(s, item, stage, len([i for i in plan.items if i["word"] == "extract"]) > 1)
        except Failed as e:
            s.close()
            print(f"FAILED at {item['_where']} ({item['word'] if item['word'] != 'step' else item['tool']}): {e}")
            print("nothing was saved; fix that line and run again.")
            sys.exit(1)
        if rec is None:
            continue
        if item["word"] == "finding":
            ids = cited or [r.ev["id"] for r in recs if r.ev.get("id")][-1:]
            if ids:
                try:
                    s.call("core_finding_record", {"statement": item["arg"], "evidence_ids": ids,
                                                   "confidence": item["opts"].get("confidence", "inferred")})
                except Failed as e:
                    print(f"warning: {item['_where']}: the finding was not recorded: {e}")
            cited = []
        elif rec.ev.get("id"):
            cited.append(rec.ev["id"])
            if plan.has_findings:  # the plan's own finding lines are the findings; else one per line
                recs.append(rec)
                show(rec)
                continue
            conf = rec.ev.get("confidence") if rec.ev.get("confidence") in ("observed", "derived", "inferred") else "observed"
            try:
                s.call("core_finding_record", {"statement": f"{rec.title}: {rec.summary}"[:600],
                                               "evidence_ids": [rec.ev["id"]], "confidence": conf})
            except Failed:
                pass
        recs.append(rec)
        show(rec)
    return recs, s


def show(rec: Rec) -> None:
    print(f"{rec.where}  {rec.title}: {rec.summary}")
    for f in rec.facts[:SHOW]:
        print("    " + f)
    left = len(rec.facts) - SHOW + rec.more
    if left > 0:
        print(f"    ... {left} more (in the report)")
    if rec.block and not rec.facts:
        lines = rec.block.splitlines()
        for ln in lines[:12]:
            print("    | " + ln)
        if len(lines) > 12:
            print(f"    | ... {len(lines) - 12} more lines (in the report)")


def do_item(s: Session, item: dict, stage: Path | None, many_extracts: bool) -> Rec | None:  # noqa: C901
    w, word, o = item["_where"], item["word"], item.get("opts", {})
    f = item["files"][0] if item["files"] else None
    name = f.name if f else ""
    if word == "question":
        s.call("core_brief_write", {"question": item["arg"], "purpose": "studying the user's own files",
                                    "targets": [str(p) for p in item.get("targets", [])]})
        return Rec(w, "question", summary=item["arg"])
    if word == "finding":
        return Rec(w, "finding", summary=item["arg"])
    if word == "triage":
        ev = s.call("core_target_triage", {"path": str(f)})
        r = ev["result"]
        rec = Rec(w, f"triage {name}", ev, r.get("plain_english") or ev.get("summary", ""))
        kind, desc, facts = sniff(f)
        if r.get("kind") == "unknown" and kind != OTHER:
            rec.summary += f" By its bytes it is {desc}."
        for key, v in facts.items():
            rec.facts.append(f"{key}: {v}")
        for key in ("format_name", "architecture", "operating_system"):
            if r.get(key):
                rec.facts.append(f"{key.replace('_', ' ')}: {r[key]}")
        if r.get("libraries"):
            rec.facts.append("libraries: " + ", ".join(r["libraries"][:20]))
        for h in r.get("toolchain_hints", []):
            rec.facts.append(f"{h.get('category', 'hint')}: {h.get('label')} ({h.get('strength', '')}; {h.get('evidence', '')})")
        if r.get("stripped"):
            rec.facts.append("stripped: yes (internal names removed)")
        if f.is_file():
            rec.facts.append(f"size: {size_text(f.stat().st_size)}, sha256 {ev.get('subject', {}).get('sha256', '?')}")
        return rec
    if word == "list":
        return do_list(s, item, f)
    if word == "extract":
        return do_extract(s, item, f, stage, many_extracts)
    if word == "strings":
        return do_strings(s, item, f)
    if word == "imports":
        ev = s.call("native_library_calls_list", {"path": str(f), "contains": o.get("find"), "limit": 1000})
        rec = Rec(w, f"imports {name}", ev)
        r = ev["result"]
        for lib in r.get("libraries", []):
            rec.facts.append(f"library {lib['name']}: {lib.get('imports', '?')} functions")
        rec.facts += [f"{i['name']}" + (f"  ({i['library']})" if i.get("library") else "") for i in r.get("imports", [])]
        return rec
    if word == "exports":
        ev = s.call("native_offered_symbols_list", {"path": str(f), "contains": o.get("find"), "limit": 1000})
        rec = Rec(w, f"exports {name}", ev)
        rec.facts = [e.get("name") or json.dumps(e)[:100] for e in ev["result"].get("exports", [])]
        return rec
    if word == "sections":
        ev = s.call("native_sections_list", {"document": s.doc(f)})
        rec = Rec(w, f"sections {name}", ev)
        for sec in ev["result"].get("sections", []):
            rights = ("r" if sec.get("read") else "-") + ("w" if sec.get("write") else "-") + ("x" if sec.get("exec") else "-")
            ent = sec.get("entropy") or 0
            note = "  (packed or compressed?)" if ent >= 7.5 else ""
            rec.facts.append(f"{sec['name'] or '(no name)':22} {rights}  {size_text(sec.get('size', 0)):>9}  "
                             f"entropy {ent:.1f}{note}")
        return rec
    if word == "overview":
        ev = s.call("core_overview_show", {"document": s.doc(f)})
        r = ev["result"]
        rec = Rec(w, f"overview {name}", ev)
        info = r.get("info", {})
        if info.get("compiler"):
            rec.facts.append(f"compiler: {info['compiler']}")
        if r.get("libraries"):
            rec.facts.append("libraries: " + ", ".join(r["libraries"][:20]))
        c = r.get("counts", {})
        rec.facts.append(f"functions {c.get('functions', '?')}, strings {c.get('strings', '?')}, imports "
                         f"{c.get('imports', '?')}, exports {c.get('exports', '?')}, symbols {c.get('symbols', '?')}")
        m = r.get("mitigations", {})
        if m:
            rec.facts.append("hardening: " + ", ".join(f"{k} {v}" for k, v in m.items() if v is not None))
        rec.facts.append(f"entry point {r.get('entry_point', '?')}, {r.get('section_count', '?')} sections")
        return rec
    if word == "functions":
        lim = o.get("limit", ROWS)
        if o.get("find"):
            ev = s.call("native_functions_search", {"document": s.doc(f), "pattern": o["find"], "limit": lim})
            rows = ev["result"].get("matches", [])
        else:
            ev = s.call("native_functions_list", {"document": s.doc(f), "limit": lim})
            rows = ev["result"].get("functions", [])
        rec = Rec(w, f"functions {name}", ev)
        rec.facts = [f"{x.get('address', '?'):>10}  {x.get('name')}  ({x.get('size', '?')} bytes)" for x in rows]
        return rec
    if word == "function":
        ev = s.call("native_function_study", {"document": s.doc(f), "function": item["arg"]})
        r = ev["result"]
        rec = Rec(w, f"function {item['arg']} in {name}", ev)
        rec.block = (r.get("pseudocode") or "").rstrip()
        asm = "\n".join(f"{a['address']}  {a['text']}" for a in r.get("assembly", [])[:400])
        if asm:
            rec.block += "\n\n// assembly\n" + asm
        rec.facts = []
        if r.get("referenced_strings"):
            rec.summary += " Strings: " + ", ".join(json.dumps(x.get("text", x) if isinstance(x, dict) else x)
                                                     for x in r["referenced_strings"][:5])
        return rec
    if word == "find":
        if item.get("kind") == PROGRAM:
            ev = s.call("core_feature_find", {"document": s.doc(f), "query": item["arg"]})
            r = ev["result"]
            rec = Rec(w, f'find "{item["arg"]}" in {name}', ev)
            for st in r.get("strings", []):
                users = ", ".join(sorted({x.get("function") or x.get("from", "?") for x in st.get("references", [])}))
                rec.facts.append(f"string {st.get('address')}: {json.dumps(st.get('text'))}" + (f"  used by {users}" if users else ""))
            for fn in r.get("functions", []):
                rec.facts.append(f"function {fn.get('name')} at {fn.get('address')}: {'; '.join(fn.get('why', []))}")
            for im in r.get("imports", []):
                rec.facts.append(f"import {im if isinstance(im, str) else im.get('name')}")
            return rec
        ev = s.call("native_bytes_find", {"path": str(f), "text": item["arg"]})
        rec = Rec(w, f'find "{item["arg"]}" in {name}', ev)
        rec.facts = [f"at byte {m.get('file_offset_hex', m.get('file_offset'))} ({m.get('matched')})"
                     for m in ev["result"].get("matches", [])]
        return rec
    if word == "engine":
        ev = s.call("app_folder_explain", {"path": str(f)})
        r = ev["result"]
        rec = Rec(w, f"engine {name}", ev)
        for c in r.get("candidates", []):
            marks = "; ".join(f"{m.get('means')} ({', '.join(m.get('paths', [])[:3])})" for m in c.get("markers", [])[:3])
            rec.facts.append(f"{c.get('title')} - {c.get('strength')}: {marks}")
        if r.get("game"):
            rec.facts.append(f"game: {json.dumps(r['game'])[:300]}")
        ev2 = s.call("game_archives_list", {"path": str(f)})
        rec.facts.append(ev2.get("summary", ""))
        for a in ev2["result"].get("archives", []):
            rec.facts.append(f"pack {a.get('name')}: {a.get('kind')}, {a.get('declared_files', '?')} files, "
                             f"{size_text(a.get('size', 0))} (list it: list {a.get('path')})")
        rec.extra = ev2
        return rec
    if word == "site":
        ev = s.call("js_app_map", {"input_path": str(f), "limit": 500})
        r = ev["result"]
        rec = Rec(w, f"site {name}", ev)
        pages = r.get("entry_points", {}).get("pages", [])
        if pages:
            rec.facts.append("pages: " + ", ".join(pages[:20]))
        if r.get("bundlers"):
            rec.facts.append("bundlers: " + ", ".join(map(str, r["bundlers"])))
        for e in r.get("endpoints", []):
            rec.facts.append(f"calls {e.get('url')} ({e.get('api')}, from {e.get('module')} line {e.get('line')})")
        for m in r.get("modules", []):
            ex = m.get("exports", {}).get("esm", []) + m.get("exports", {}).get("cjs", [])
            rec.facts.append(f"{m.get('kind')} {m.get('path')} ({size_text(m.get('bytes', 0))})"
                             + (f", exports {', '.join(ex[:8])}" if ex else ""))
        return rec
    if word == "sqlite":
        table = o.get("table")
        try:
            ev = s.call("db_sqlite_show", {"path": str(f), "table": table, "limit": o.get("limit", 100)})
        except Failed:
            if not table:
                raise
            ev = s.call("db_sqlite_show", {"path": str(f)})
        r = ev["result"]
        names = [t["name"] for t in r.get("tables", [])]
        if table and table not in names:
            raise Failed(f'no table "{table}" in {name}{suggest(table, names)} (its tables: {", ".join(names)})')
        rec = Rec(w, f"sqlite {name}" + (f" (table {table})" if table else ""), ev)
        for t in r.get("tables", []):
            if table and t["name"] != table:
                continue
            cols = ", ".join(c["name"] + (f" {c['type_name']}" if c.get("type_name") else "") for c in t.get("columns", []))
            rec.facts.append(f"table {t['name']}: {t.get('row_count', '?')} rows ({cols})")
            if table:
                rows = r.get("rows") or {}
            else:  # no table named: the first rows of each table (limit=N, 5 by default)
                rows = s.call("db_sqlite_show", {"path": str(f), "table": t["name"],
                                                 "limit": o.get("limit", 5)})["result"].get("rows") or {}
            rec.facts += ["  " + " | ".join(v if isinstance(v, str) else json.dumps(v) for v in x.get("values", []))
                          for x in rows.get("rows", [])]
        return rec
    if word == "text":
        ev = s.call("core_text_read", {"path": str(f), "offset": o.get("from", 1) - 1 if o.get("from") else 0,
                                       "limit": o.get("lines", 200)})
        rec = Rec(w, f"text {name}", ev)
        rec.block = ev["result"].get("text", "").rstrip()
        return rec
    if word == "inspect":
        return do_inspect(s, item, f)
    if word == "diff":
        return do_diff(s, item)
    if word == "run":
        args = o.get("args", "").split() if o.get("args") else []
        ev = s.call("runtime_walkthrough_record", {"executable": str(f), "arguments": args,
                                                   "timeout_ms": 1000 * o.get("seconds", 10)})
        r = ev["result"]
        rec = Rec(w, f"run {name} {' '.join(args)}".rstrip(), ev)
        lines = r.get("terminal", {}).get("lines", [])
        while lines and not lines[-1].strip():
            lines = lines[:-1]
        rec.block = "\n".join(lines)
        rec.summary += f" Exit code {r.get('exit', {}).get('code')}."
        return rec
    if word == "step":
        return do_step(s, item, stage)
    raise Failed(f"no handler for {word}")


def entries_of(ev: dict) -> list[dict]:
    """The list of members in a listing result, whatever the tool calls it."""
    r = ev.get("result", {})
    for key in ("entries", "files", "objects", "items", "members", "assets"):
        if isinstance(r.get(key), list):
            return r[key]
    for v in r.values():
        if isinstance(v, list) and v and isinstance(v[0], dict):
            return v
    return []


def entry_line(e: dict) -> str:
    path = e.get("path") or e.get("name") or e.get("file") or json.dumps(e)[:80]
    bits = [str(e[k]) for k in ("kind", "type", "class", "compression")
            if e.get(k) and e[k] != "none" and not str(e[k]).startswith("md5")]
    if e.get("path_id") is not None:
        bits.append(f"path_id {e['path_id']}")
    size = e.get("size", e.get("bytes"))
    if isinstance(size, int):
        bits.append(size_text(size))
    return f"{path}  ({', '.join(bits)})" if bits else str(path)


def do_list(s: Session, item: dict, f: Path) -> Rec:
    o, w, kind = item["opts"], item["_where"], item.get("kind")
    find, lim = o.get("find"), o.get("limit", ROWS)
    if kind in (ZIP, FOLDER):
        ev = s.call("core_archive_show", {"path": str(f), "limit": 5000})
        rows = [e for e in entries_of(ev) if e.get("kind") != "directory"]
    elif kind == PAK:
        ev = s.call("game_pak_list", {"path": str(f), "filter": find, "limit": lim})
        rows = entries_of(ev)
    elif kind == UTOC:
        ev = s.call("game_iostore_list", {"path": str(f), "filter": find, "limit": lim})
        rows = entries_of(ev)
    elif kind == UNITY:
        tool = "game_unity_bundle_list" if sniff(f)[1].endswith("bundle") else "game_unity_list"
        ev = s.call(tool, {"path": str(f), "filter": find, "limit": lim})
        rows = entries_of(ev)
    else:
        try:
            ev = s.call("core_packed_files_list", {"path": str(f), "contains": find, "limit": lim})
        except Failed as e:
            if kind == PROGRAM and "doesn't carry files" in str(e):
                return Rec(w, f"list {f.name}", summary="no files are packed inside this program (it is not a "
                                                           "Godot, PyInstaller, .NET, Bun or Node bundle)")
            raise
        rows = entries_of(ev)
    if find and kind in (ZIP, FOLDER):
        rows = [e for e in rows if find.lower() in str(e.get("path", "")).lower()]
    rec = Rec(w, f"list {f.name}" + (f" (find {find})" if find else ""), ev)
    if ev.get("result", {}).get("by_kind"):
        rec.facts.append("by kind: " + ", ".join(f"{k} {v}" for k, v in ev["result"]["by_kind"].items()))
    facts = ev.get("result", {}).get("facts", {})
    if facts.get("engine_version"):
        rec.facts.append(f"engine version {facts['engine_version']}, encrypted files {facts.get('encrypted_files', 0)}")
    rec.facts += [entry_line(e) for e in rows[:lim]]
    rec.more = max(0, len(rows) - lim)
    if find:
        rec.summary += f" {len(rows)} match {json.dumps(find)}."
    return rec


def do_extract(s: Session, item: dict, f: Path, stage: Path, many: bool) -> Rec:
    o, w, kind = item["opts"], item["_where"], item.get("kind")
    only = o.get("only")
    dest = stage / o["into"] if o.get("into") else (stage / f.stem if many else stage)
    dest.mkdir(parents=True, exist_ok=True)
    tmp = stage / f".tmp-{item['_where'].split()[-1]}"
    if kind == ZIP:
        ev = s.call("core_archive_extract", {"path": str(f)})
        src = Path(ev["result"]["output_directory"])
        moved = move_tree(src, dest, only)
        if src.name.startswith("craft-anything-extract-") and src.parent == Path("/tmp"):
            shutil.rmtree(src, ignore_errors=True)
    elif kind == PAK:
        ev = s.call("game_pak_extract", {"path": str(f), "file": only, "output": str(tmp), "limit": 5000})
        moved = move_tree(tmp, dest, None) if tmp.is_dir() else (move_file(tmp, dest / Path(only).name) if tmp.exists() else [])
    else:
        ev = s.call("core_packed_files_unpack", {"path": str(f), "contains": only, "output_directory": str(tmp)})
        (tmp / "manifest.json").unlink(missing_ok=True)
        moved = move_tree(tmp, dest, None)
    shutil.rmtree(tmp, ignore_errors=True)
    rel = dest.relative_to(stage)
    rec = Rec(w, f"extract {f.name}" + (f" (only {only})" if only else ""), ev,
              f"{len(moved)} file(s) into OUT{'/' + str(rel) if str(rel) != '.' else ''}"
              + (f" (only names containing {json.dumps(only)})" if only and kind == ZIP else ""))
    rec.facts = [f"{p.relative_to(stage)}: {describe(p)}" for p in moved]
    rec.moved = moved
    if not moved:
        rec.summary += " - nothing matched" if only else ""
    return rec


def move_file(src: Path, dst: Path) -> list[Path]:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst = dst.with_name(f"{dst.stem}-2{dst.suffix}")
    shutil.move(str(src), str(dst))
    return [dst]


def move_tree(src: Path, dest: Path, only: str | None) -> list[Path]:
    files = [p for p in sorted(src.rglob("*"))
             if p.is_file() and (not only or only.lower() in str(p.relative_to(src)).lower())]
    rels = [p.relative_to(src) for p in files]
    # into=textures and an archive whose files all sit in textures/: don't make textures/textures/
    strip = bool(rels) and all(len(r.parts) > 1 and r.parts[0] == dest.name for r in rels)
    out = []
    for p, r in zip(files, rels):
        out += move_file(p, dest / (Path(*r.parts[1:]) if strip else r))
    return out


def do_strings(s: Session, item: dict, f: Path) -> Rec:
    o, w = item["opts"], item["_where"]
    find, lim = o.get("find"), o.get("limit", ROWS)
    if item.get("kind") == PROGRAM:
        if find:
            ev = s.call("native_strings_find", {"document": s.doc(f), "pattern": find, "limit": lim})
            rows = ev["result"].get("matches", [])
        else:
            ev = s.call("native_strings_browse", {"document": s.doc(f), "limit": lim})
            rows = ev["result"].get("strings", [])
        rec = Rec(w, f"strings {f.name}" + (f" (find {find})" if find else ""), ev)
        for x in rows:
            users = sorted({r.get("function") for r in x.get("references", []) if isinstance(r, dict) and r.get("function")})
            if len(x.get("text", "")) >= o.get("min", 1):
                rec.facts.append(f"{x.get('address', ''):>8}  {json.dumps(x.get('text'))}" + (f"  used by {', '.join(users)}" if users else ""))
        rec.more = max(0, ev["result"].get("total", 0) - len(rows))
        return rec
    if find:
        ev = s.call("native_bytes_find", {"path": str(f), "text": find, "limit": lim})
        rec = Rec(w, f"strings {f.name} (find {find})", ev)
        data = f.read_bytes() if f.is_file() else b""
        for m in ev["result"].get("matches", []):
            at = m.get("file_offset", 0)
            around = re.sub(rb"[^\x20-\x7e]", b".", data[max(0, at - 30):at + 60]).decode()
            rec.facts.append(f"at byte {at}: ...{around}...")
        return rec
    # Not a program: printable runs, read by this tool (Craft Anything lists strings of programs only).
    data = f.read_bytes()[:64 * 1024 * 1024]
    found = [m.group().decode("ascii") for m in re.finditer(rb"[\x20-\x7e]{%d,}" % o.get("min", 6), data)]
    rec = Rec(w, f"strings {f.name}", summary=f"{len(found)} readable strings of {o.get('min', 6)}+ characters "
                                              "(read by craft-anything-lite: Craft Anything lists strings of programs only)")
    rec.facts = [json.dumps(x) for x in list(dict.fromkeys(found))[:lim]]
    rec.more = max(0, len(dict.fromkeys(found)) - lim)
    return rec


INSPECT = {PROGRAM: "core_overview_show", SQLITE: "db_sqlite_show", PACKED: "core_packed_files_list",
           ZIP: "core_archive_show", FOLDER: "app_folder_explain", WASM: "formats_wasm_module_show",
           PYC: "formats_bytecode_show", WEIGHTS: "formats_ai_weights_show", PCAP: "packets_capture_show",
           PLIST: "apple_plist_show", TEXT: "core_text_read", PAK: "game_pak_list", UTOC: "game_iostore_list"}


def do_inspect(s: Session, item: dict, f: Path) -> Rec:
    w, kind = item["_where"], item.get("kind")
    tool = INSPECT.get(kind)
    if f.suffix.lower() == ".apk" and kind == ZIP:
        tool = "android_package_show"
    elif f.suffix.lower() in (".jar", ".war") and kind == ZIP:
        tool = "java_archive_show"
    if not tool:
        ev = s.call("core_target_triage", {"path": str(f)})
        nxt = [n["tool"] for n in ev["result"].get("next_steps", [])]
        tools, _ = catalog()
        tool = next((t for t in nxt if "path" in schema_of(tools.get(t, {}))[0]
                     and t not in ("core_target_open", "native_bytes_show", "native_bytes_find")), None)
        if not tool:
            rec = Rec(w, f"inspect {f.name}", ev, f"{ev.get('summary', '')} By its bytes: {describe(f)}.")
            return rec
    args = {"document": s.doc(f)} if tool == "core_overview_show" else {"path": str(f)}
    ev = s.call(tool, args)
    rec = Rec(w, f"inspect {f.name} ({tool})", ev)
    rec.facts = generic_facts(ev.get("result", {}))
    if kind in (PICTURE, SOUND, MODEL):
        rec.facts.insert(0, describe(f))
    if tool == "core_text_read":
        rec.block, rec.facts = ev["result"].get("text", "").rstrip(), []
    return rec


def generic_facts(r, depth: int = 0) -> list[str]:
    """Readable lines from any result: scalars as `key: value`, lists as their first rows."""
    out = []
    if not isinstance(r, dict):
        return [json.dumps(r)[:200]]
    for k, v in r.items():
        if k in ("path", "params", "sha256") or v in (None, [], {}, ""):
            continue
        if isinstance(v, (str, int, float, bool)):
            out.append(f"{'  ' * depth}{k}: {v}")
        elif isinstance(v, list):
            out.append(f"{'  ' * depth}{k}: {len(v)}")
            for x in v[:25]:
                out.append(f"{'  ' * depth}  - " + (", ".join(f"{a}={json.dumps(b)[:60]}" for a, b in x.items()
                                                                if not isinstance(b, (dict, list)))[:200]
                                                     if isinstance(x, dict) else json.dumps(x)[:200]))
        elif isinstance(v, dict) and depth < 1:
            out.append(f"{k}:")
            out += generic_facts(v, depth + 1)
    return out


def do_diff(s: Session, item: dict) -> Rec:
    a, b = item["files"]
    k1, k2, w = item.get("kind"), item.get("kind2"), item["_where"]
    title = f"diff {a.name} -> {b.name}" if a.name != b.name else \
        f"diff {a.parent.name}/{a.name} -> {b.parent.name}/{b.name}"
    if k1 in (ZIP, FOLDER) and k2 in (ZIP, FOLDER):
        ev = s.call("core_archives_compare", {"left": str(a), "right": str(b), "max_rows": 1000})
        r = ev["result"]
        rec = Rec(w, title, ev)
        for key, sign in (("added", "+"), ("removed", "-"), ("changed", "~"), ("moved", ">")):
            for e in r.get(key, []):
                sz = e.get("size")
                sz = f"{size_text(sz[0])} -> {size_text(sz[1])}" if isinstance(sz, list) else size_text(sz or 0)
                rec.facts.append(f"{sign} {e.get('path') or e.get('to') or e}  ({key}, {sz})")
        return rec
    if k1 == PROGRAM and k2 == PROGRAM:
        ev = s.call("app_builds_line_up", {"left": str(a), "right": str(b), "show": "changed", "limit": 500})
        r = ev["result"]
        rec = Rec(w, title, ev)
        for p in r.get("pairs", []):
            l, rr = p.get("left", {}), p.get("right", {})
            why = f" ({', '.join(p['differences'])} differ)" if p.get("differences") else ""
            rec.facts.append(f"~ {l.get('name')}: {l.get('size')} -> {rr.get('size')} bytes{why}"
                             + (f", renamed to {rr.get('name')}" if p.get("renamed") else ""))
        for side, sign in (("only_left", "-"), ("only_right", "+")):
            for x in r.get(side, []) if isinstance(r.get(side), list) else []:
                rec.facts.append(f"{sign} {x.get('name')}")
        return rec
    if k1 == WASM and k2 == WASM:
        ev = s.call("formats_wasm_compare", {"left_path": str(a), "right_path": str(b)})
        rec = Rec(w, title, ev)
        rec.facts = generic_facts(ev.get("result", {}))
        return rec
    if k1 == SQLITE and k2 == SQLITE:
        e1 = s.call("db_sqlite_show", {"path": str(a)})
        e2 = s.call("db_sqlite_show", {"path": str(b)})
        t1 = {t["name"]: t for t in e1["result"].get("tables", [])}
        t2 = {t["name"]: t for t in e2["result"].get("tables", [])}
        rec = Rec(w, title, e2, f"{len(t1)} -> {len(t2)} tables")
        for n in sorted(set(t1) | set(t2)):
            if n not in t1:
                rec.facts.append(f"+ table {n} ({t2[n].get('row_count')} rows)")
            elif n not in t2:
                rec.facts.append(f"- table {n}")
            else:
                c1 = [c["name"] for c in t1[n].get("columns", [])]
                c2 = [c["name"] for c in t2[n].get("columns", [])]
                if c1 != c2 or t1[n].get("row_count") != t2[n].get("row_count"):
                    rec.facts.append(f"~ table {n}: rows {t1[n].get('row_count')} -> {t2[n].get('row_count')}"
                                     + (f", columns {c1} -> {c2}" if c1 != c2 else ""))
        if not rec.facts:
            rec.summary += "; same tables, columns and row counts"
        return rec
    if k1 == PACKED and k2 == PACKED:
        e1 = s.call("core_packed_files_list", {"path": str(a), "limit": 5000})
        e2 = s.call("core_packed_files_list", {"path": str(b), "limit": 5000})
        m1 = {e["path"]: e for e in entries_of(e1)}
        m2 = {e["path"]: e for e in entries_of(e2)}
        rec = Rec(w, title, e2)
        for p in sorted(set(m1) | set(m2)):
            if p not in m1:
                rec.facts.append(f"+ {p}  ({size_text(m2[p].get('size', 0))})")
            elif p not in m2:
                rec.facts.append(f"- {p}")
            elif (m1[p].get("size"), m1[p].get("kind")) != (m2[p].get("size"), m2[p].get("kind")):
                rec.facts.append(f"~ {p}  ({size_text(m1[p].get('size', 0))} -> {size_text(m2[p].get('size', 0))})")
        rec.summary = f"{len(m1)} -> {len(m2)} files, {len(rec.facts)} differ"
        return rec
    if k1 == TEXT and k2 == TEXT:
        e1 = s.call("core_text_read", {"path": str(a), "limit": 2000})
        e2 = s.call("core_text_read", {"path": str(b), "limit": 2000})
        d = list(difflib.unified_diff(e1["result"].get("text", "").splitlines(), e2["result"].get("text", "").splitlines(),
                                      a.name, b.name, lineterm="", n=1))
        rec = Rec(w, title, e2, f"{sum(1 for x in d if x.startswith('+') and not x.startswith('+++'))} lines added, "
                                f"{sum(1 for x in d if x.startswith('-') and not x.startswith('---'))} removed")
        rec.block = "\n".join(d[:400])
        return rec
    if k1 == PICTURE and k2 == PICTURE and a.suffix.lower() == b.suffix.lower() == ".png":
        return picture_diff(w, title, a, b)
    same = a.is_file() and b.is_file() and a.read_bytes() == b.read_bytes()
    rec = Rec(w, title, summary=("the two files are identical" if same else
                                 f"they differ: {describe(a)} -> {describe(b)}"))
    return rec


def picture_diff(w: str, title: str, a: Path, b: Path) -> Rec:
    try:
        w1, h1, p1 = decode_png(a.read_bytes())
        w2, h2, p2 = decode_png(b.read_bytes())
    except Failed as e:
        return Rec(w, title, summary=f"can't compare the pixels ({e}): {describe(a)} -> {describe(b)}")
    if (w1, h1) != (w2, h2):
        return Rec(w, title, summary=f"different sizes: {w1}x{h1} -> {w2}x{h2}")
    diff = [i for i in range(len(p1)) if max(abs(x - y) for x, y in zip(p1[i], p2[i])) > 8]
    if not diff:
        return Rec(w, title, summary=f"same size ({w1}x{h1}) and the same pixels (within 8 levels)")
    xs, ys = [i % w1 for i in diff], [i // w1 for i in diff]
    mean = sum(sum(abs(x - y) for x, y in zip(p1[i], p2[i])) / 3 for i in diff) / len(diff)
    rec = Rec(w, title, summary=f"{100 * len(diff) / len(p1):.1f}% of the pixels differ (read by craft-anything-lite)")
    rec.facts = [f"changed area: x {min(xs)}-{max(xs)}, y {min(ys)}-{max(ys)} of {w1}x{h1}",
                 f"average change in those pixels: {mean:.0f} of 255"]
    return rec


def do_step(s: Session, item: dict, stage: Path | None) -> Rec:
    params = dict(item["params"])
    keys = item.get("writes") or []
    props = schema_of(catalog()[0][item["tool"]])[0] if keys else {}
    for n, key in enumerate(keys):
        name = params.get(key) or f"line-{item['_where'].split()[-1]}" + (f"-{key}" if n else "")
        target = stage / name
        said = re.search(r"\b(PNG|JSON)\b", props.get(key, {}).get("description") or "")
        if not target.suffix and (said or item["tool"] in ("game_unity_asset_export", "game_unreal_texture_export")):
            target = target.with_suffix("." + (said.group(1).lower() if said else "png"))
        target.parent.mkdir(parents=True, exist_ok=True)
        params[key] = str(target)
    ev = s.call(item["tool"], params)
    rec = Rec(item["_where"], f"step {item['tool']}", ev, ev.get("summary") or "done")
    rec.facts = generic_facts(ev.get("result", {}))
    if keys:
        written = []
        for key in keys:
            t = Path(params[key])
            written += [p for p in t.rglob("*") if p.is_file()] if t.is_dir() else [t] if t.exists() else []
        rec.moved = written
        rec.facts = [f"{p.relative_to(stage)}: {describe(p)}" for p in written] + rec.facts
        rec.summary = rec.summary.replace(str(stage), "OUT")
        rec.facts = [x.replace(str(stage), "OUT") for x in rec.facts]
    return rec


# ---------------------------------------------------------------- the report

def md_details(recs: list[Rec]) -> str:
    out = ["## Details", ""]
    for r in recs:
        if r.title in ("question", "finding"):
            continue
        out += [f"### {r.where}: {r.title}", "", r.summary, ""]
        out += [f"- {x}" for x in r.facts[:ROWS]]
        left = len(r.facts) - ROWS + r.more
        if left > 0:
            out.append(f"- ... {left} more")
        if r.block:
            out += ["", "```", r.block, "```"]
        out.append("")
    return "\n".join(out)


def html_details(recs: list[Rec]) -> str:
    e = html.escape
    out = ["<h2>Details</h2>"]
    for r in recs:
        if r.title in ("question", "finding"):
            continue
        out.append(f'<div class="finding"><h3>{e(r.where)}: {e(r.title)}</h3><p>{e(r.summary)}</p>')
        if r.facts:
            out.append("<ul>" + "".join(f"<li><code>{e(x)}</code></li>" for x in r.facts[:ROWS]) + "</ul>")
        left = len(r.facts) - ROWS + r.more
        if left > 0:
            out.append(f'<p class="muted">... {left} more</p>')
        if r.block:
            out.append(f'<pre style="overflow-x:auto"><code>{e(r.block)}</code></pre>')
        out.append("</div>")
    return "\n".join(out)


def write_report(s: Session, recs: list[Rec], dst: Path, fmt: str) -> None:
    tmp = dst.with_name("." + dst.name + ".part")
    res = s.call("core_report_write", {"format": "html" if fmt == "html" else "markdown", "path": str(tmp)})
    text = tmp.read_text()
    if fmt == "html":
        mark = "<h2>How this was done</h2>"
        details = html_details(recs)
        text = text.replace(mark, details + "\n" + mark, 1) if mark in text else text.replace("</main>", details + "</main>")
    else:
        mark = "## How this was done"
        details = md_details(recs)
        text = text.replace(mark, details + "\n" + mark, 1) if mark in text else text + "\n" + details
    tmp.write_text(text)
    tmp.replace(dst)
    return res


# ---------------------------------------------------------------- commands

def out_kind_of(out: str) -> str:
    if out == "-":
        return "print"
    p = Path(out).expanduser()
    if out.endswith("/") or p.is_dir() or not p.suffix:
        return "folder"
    if p.suffix.lower() == ".json":
        return "json"
    if p.suffix.lower() in REPORTS:
        return "report"
    fail(f"can't save {p.suffix}: end OUT with .md .html .txt (a report) or .json (the evidence), or give a "
         "folder name with no ending (or ending in /) for extracted files")


def out_place(out: str, kind: str, inputs: list[Path]) -> Path | None:
    if kind == "print":
        return None
    dst = Path(out).expanduser().resolve()
    if dst in inputs:
        fail("OUT is one of the input files: pick a new name, inputs are never overwritten")
    if any(dst in p.parents for p in inputs):
        fail(f"OUT {dst} holds an input file: pick a new name, inputs are never overwritten")
    if not dst.parent.is_dir():
        fail(f"no such folder: {dst.parent}")
    if not in_sandbox(dst.parent):
        fail(f"{dst.parent} is outside your home folder and /tmp, where Craft Anything's Flatpak can't write")
    guard_outputs([dst], inputs)  # also a hard link to an input; then an existing OUT needs --replace
    if dst.exists() and REPLACE:
        if kind == "folder" and dst.is_dir() and any(dst.iterdir()) and not (dst / MARK).exists():
            fail(f"{dst} is a folder this tool didn't make: pick a new name (--replace only replaces its own folders)")
        if kind != "folder" and dst.is_dir():
            fail(f"{dst} is a folder: pick a file name ending in .md, .html, .txt or .json")
        if kind == "folder" and dst.is_file():
            fail(f"{dst} is a file: pick a new folder name")
    return dst


def load(plan_arg: str, out_kind: str) -> Plan:
    text, base = read_plan_text(plan_arg, words=set(WORDS) | set(ALIASES) | {"deep", "allow-run", "step"})
    chk = Problems()
    plan = compile_plan(text, base, out_kind, chk)
    report(chk)
    for item in plan.items:  # the brief's targets
        if item["word"] == "question":
            item["targets"] = plan.inputs
    return plan


def new_stage(dst: Path) -> Path:
    """A staging folder next to OUT made for this run only: a name nothing else has, so the cleanup
    never removes a folder this run didn't make."""
    for i in range(1000):
        stage = dst.with_name(f".{dst.name}.{os.getpid()}-{i}.part")
        try:
            stage.mkdir()
            return stage
        except FileExistsError:
            continue
    fail(f"can't make a staging folder next to {dst}: clear the old .{dst.name}.*.part folders there")


def cmd_make(plan_arg: str, out: str) -> None:
    kind = out_kind_of(out)
    plan = load(plan_arg, kind)
    dst = out_place(out, kind, plan.inputs)
    stage = new_stage(dst) if kind == "folder" else None
    try:
        recs, s = run_plan(plan, kind, stage)
        if kind == "print":
            s.close()
            print(f"done: {len(recs)} line(s); nothing saved (OUT was -)")
            return
        if kind == "json":
            res = s.call("core_evidence_export", {"path": str(dst), "overwrite": True})
            s.close()
            print(f"saved {dst} ({res.get('result', {}).get('records', '?')} evidence records, "
                  f"{size_text(dst.stat().st_size)})")
            return
        if kind == "report":
            write_report(s, recs, dst, "html" if dst.suffix.lower() in (".html", ".htm") else "md")
            s.close()
            findings = sum(1 for r in recs if (r.title == "finding" if plan.has_findings else r.ev.get("id")))
            print(f"saved {dst} (report: {len(recs)} line(s), {findings} findings, {size_text(dst.stat().st_size)})")
            return
        name = "report.md" if not (stage / "report.md").exists() else "craft-anything-report.md"
        write_report(s, recs, stage / name, "md")
        s.close()
        (stage / MARK).write_text("made by craft-anything-lite; --replace may replace this folder\n")
        files = [p for p in stage.rglob("*") if p.is_file() and p.name != MARK]
        total = sum(p.stat().st_size for p in files)
        if dst.exists():
            shutil.rmtree(dst)
        stage.rename(dst)
        stage = None
        print(f"saved {dst} ({len(files) - 1} extracted file(s), {size_text(total)}, and {name})")
    finally:
        if stage is not None:
            shutil.rmtree(stage, ignore_errors=True)


def cmd_check(plan_arg: str) -> None:
    text, base = read_plan_text(plan_arg, words=set(WORDS) | set(ALIASES) | {"deep", "allow-run", "step"})
    chk = Problems()
    plan = compile_plan(text, base, "any", chk)
    if any(i["word"] == "extract" or i.get("writes") for i in plan.items):
        chk.items = [p for p in chk.items if "make OUT a folder" not in p]
    report(chk, then="run")
    print(f"ok: {len(plan.items)} line(s) to run, nothing wrong found" + ("" if plan.deep else " (Clean room)")
          + ("; it extracts files, so OUT must be a folder name" if any(i["word"] == "extract" for i in plan.items) else ""))


def cmd_look(paths: list[str]) -> None:
    for a in paths:
        p = Path(a).expanduser().resolve()
        if not p.exists():
            fail(f"no such file: {p}")
        if p.is_dir():
            files = sorted(x for x in p.rglob("*") if x.is_file() and x.name != MARK)
            print(f"{p}: a folder, {len(files)} files, {size_text(sum(x.stat().st_size for x in files))}")
            for x in files[:60]:
                print(f"  {x.relative_to(p)}: {describe(x)}")
            if len(files) > 60:
                print(f"  ... {len(files) - 60} more")
        elif p.suffix.lower() in REPORTS:
            text = p.read_text(errors="replace")
            if p.suffix.lower() in (".html", ".htm"):
                heads = [html.unescape(re.sub("<[^>]+>", "", h)) for h in re.findall(r"<h[123][^>]*>(.*?)</h[123]>", text)]
            else:
                heads = [ln.lstrip("#").strip() for ln in text.splitlines() if ln.startswith("#")]
            details = sum(1 for h in heads if re.match(r"line \d+: ", h))
            print(f"{p}: a report, {size_text(p.stat().st_size)}, {len(heads)} headings, {details} detail sections "
                  f"(one per plan line)")
            for h in heads[:40]:
                print("  " + h)
        else:
            print(f"{p}: {describe(p)}")


def cmd_kinds() -> None:
    print("what each word reads (the kind comes from the file's bytes, not its name):")
    for word, (arg, _, kinds, deep) in WORDS.items():
        print(f"  {word:10} {', '.join(kinds) if kinds else 'any file'}" + ("" if deep else "   (no deep line needed)"))
    print("kinds: program (ELF/PE/Mach-O), zip (zip/apk/jar/ipa/asar), folder, packed (Godot .pck; also programs with "
          "files inside), unity, pak (Unreal), utoc, sqlite, text, picture, sound, model, wasm, pyc, weights (gguf/"
          "safetensors), pcap, plist, font, archive (tar/7z/rar: not opened)")
    print("inspect picks the reader: " + ", ".join(f"{k}={v}" for k, v in INSPECT.items()))


def cmd_commands(word: str | None) -> None:
    tools, clean = catalog()
    names = [n for n in tools if not word or word.lower().replace("-", "_") in n
             or word.lower() in (tools[n].get("description") or "").lower()]
    if not names:
        fail(f'no tool matches "{word}"; run commands with no word to list all {len(tools)}')
    for n in names:
        refused = next((why for pre, why in REFUSED.items() if any(n.startswith(p) for p in pre)), None)
        flag = "x" if refused or (tools[n].get("annotations", {}).get("openWorldHint") and n not in RUNS) else \
            "R" if n in RUNS else "*" if n not in clean else " "
        print(f"{flag} {n:34} {(tools[n].get('description') or '').split('. ')[0][:90]}")
    print("* needs the deep line   R needs the allow-run line   x not allowed in a plan")


def cmd_params(ident: str) -> None:
    tools, clean = catalog()
    name = tool_name(ident)
    if name not in tools:
        fail(f'no tool "{ident}"{did_you_mean(name, tools)}; look it up with: craft-anything-lite commands WORD')
    t = tools[name]
    props, defs, required = schema_of(t)
    print(f"{name}{'' if name in clean else '   (needs the deep line)'}{'   (needs allow-run)' if name in RUNS else ''}")
    print("  " + (t.get("description") or "")[:400])
    for k, p in props.items():
        types, choices = prop_info(p, defs)
        kind = "|".join(map(str, choices)) if choices else "/".join(x for x in types if x != "null") or "any"
        dflt = f", default {json.dumps(p['default'])}" if p.get("default") not in (None, [], "") else ""
        note = " (filled in by the tool: a name inside OUT)" if k in out_keys(props) else ""
        print(f"  {k}{'' if k in required else '?'}: {kind}{dflt}{note} - {(p.get('description') or '')[:140]}")


def main(argv: list[str]) -> None:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(HELP)
        return
    cmd, args = argv[0], argv[1:]
    need = {"make": 2, "check": 1, "look": 1, "kinds": 0, "commands": 0, "params": 1}
    if cmd not in need:
        hint = {"start": "Craft Anything has no remote control: this tool works headless only",
                "show": "Craft Anything has no remote control: use make", "chat": HINTS["chat"],
                "rebuild": HINTS["rebuild"], "triage": 'triage is a plan word: make "deep\ntriage FILE" -'}.get(cmd)
        fail(f'no command "{cmd}"' + (f": {hint}" if hint else did_you_mean(cmd, need))
             + "; run craft-anything-lite with no arguments for help")
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run craft-anything-lite with no arguments for help")
    if cmd == "make":
        args = plan_and_out(args, plan_first=True)  # either order works
    try:
        {"make": lambda: cmd_make(args[0], args[1]), "check": lambda: cmd_check(args[0]),
         "look": lambda: cmd_look(args), "kinds": cmd_kinds,
         "commands": lambda: cmd_commands(args[0] if args else None), "params": lambda: cmd_params(args[0])}[cmd]()
    except Failed as e:
        fail(str(e))


if __name__ == "__main__":
    main(sys.argv[1:])
