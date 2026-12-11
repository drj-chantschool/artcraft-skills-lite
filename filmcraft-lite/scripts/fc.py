#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a filmcraft/
# app: FilmCraft 0.21.0 (1d72183db)
"""fc.py: make videos with FilmCraft (ArtCraft's video editor) from a short plan.

Built for small models: the model writes a plan (which clips, which part of each,
music, text), this tool builds it in FilmCraft and saves the result. Every
subcommand prints a few plain lines and exits 0 on success, 1 on failure. Needs only
Python 3.11+ and FilmCraft, installed any way (the Flatpak `ai.storyteller.filmcraft`, the
AppImage, a package or the .tar.gz; lite.py, next to this file, finds it). Run `fc.py help`.
"""
from __future__ import annotations

import base64
import difflib
import json
import os
import queue
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import zlib
from collections import deque
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lite  # noqa: E402  (only its App and in_sandbox: fc.py keeps its own messages and MCP client)

# Whichever install is here (2026-12-03, the owner: "i dont know why it wouldn't be supportive of more
# than one install method"): lite.App finds the Flatpak, an AppImage, a package or a .tar.gz.
APP = lite.App("ai.storyteller.filmcraft", "filmcraft-cli")
HOME = Path.home()
TICKS = 254016000000  # FilmCraft time units per second
# Where the open app's port and token live (tests point it elsewhere, so they never touch the user's app).
STATE_DIR = Path(os.environ.get("FILMCRAFT_LITE_STATE") or HOME / ".cache" / "filmcraft-lite")
STATE = STATE_DIR / "state.json"
TOKEN = STATE_DIR / "control.token"
DEFAULT_PORT = 7879
# `--replace` anywhere on the command line (main() takes it off) lets OUT replace an existing file.
# Without it an existing OUT is refused; an input is refused even with it.
REPLACE = False
# Seconds one export may take in the headless app before it is stopped (other calls get 900).
EXPORT_TIMEOUT = 3600

# Output file extension -> export preset (see `filmcraft-cli export --list-presets`).
PRESETS = {
    ".mp4": "Match Source – Adaptive Medium Bitrate",
    ".mov": "Apple ProRes 422",
    ".aif": "AIFF 48 kHz 16-bit",
    ".mp3": "MP3 48 kHz 320 kbps",
    ".wav": "Waveform Audio 48 kHz 16-bit",
    ".m4a": "AAC Audio 48 kHz 320 kbps",
    ".flac": "FLAC 48 kHz 24-bit",
}

HELP = """fc.py: FilmCraft video editing from the command line.

Look at media (video, sound, picture, or a .fcproj project)
  info FILE                    length, picture size, frame rate, sound (a project: its clips)
  look FILE SECONDS [...]      colours of the frame at each time: brightness, a 3x3 grid
  frame FILE SECONDS OUT.png   save the frame at that time as a picture
  sheet FILE OUT.png [COUNT]   a contact sheet: COUNT frames (12) spread over the video
  scenes FILE [FROM TO]        where the shots change (cut times in seconds)

Make a video without a window (preferred)
  make PLAN OUT                build the plan and save OUT: .mp4 .mov .gif .mp3 .wav .m4a
                               .flac .aif, or .fcproj (a project to open in the app)
  export PROJECT.fcproj OUT    save a project (e.g. made in the app) as a video or sound

Look things up
  effects WORD                 effects and transitions containing WORD; an exact name
                               lists its settings, ranges and choices
  looks                        colour looks for "grade"
  voices                       voices for "voice"
  fonts [WORD]                 fonts for text and subtitles
  find WORD                    command ids containing WORD (for "step" lines)
  params ID                    the parameters of one command

In the open app (when the user wants to watch)
  start                        launch FilmCraft with remote control on
  show PLAN                    build the plan in the open app (a new project)
  clips                        the open timeline: every clip and transition with its id
  do ID ['JSON']               run one command there (ids from clips)
  shot OUT.png                 screenshot of the window
  save OUT.fcproj              save the project
  quit                         close FilmCraft (unsaved work is lost)

PLAN is a text file (or the text in single quotes), one thing per line, times in
seconds, settings as key=value at the end of the line:
  clip ~/Videos/a.mkv from=10 to=15 zoom=100-130
  clip ~/Pictures/b.jpg seconds=3
  transition flash after=1
  effect Gaussian Blur on=2 blurriness=0-30
  grade warm
  overlay ~/Pictures/logo.png where=top-right size=15
  music ~/Music/song.mp3 volume=-8 duck=true
  voice Welcome back at=1
  text Hello there at=0 for=3 in=typewriter
  subtitles ~/Videos/a.srt
Every line is checked before anything runs. (A JSON object plan works too.)

OUT is never one of the inputs (a project's own footage counts). An OUT that already
exists is refused; add --replace (anywhere on the line) to replace your own earlier output.
"""


class Failed(Exception):
    pass


def fail(msg: str) -> None:
    print(f"error: {msg}")
    sys.exit(1)


def secs(ticks: int | float) -> float:
    return ticks / TICKS


def fmt(s: float) -> str:
    return f"{s:.2f}".rstrip("0").rstrip(".") if s != int(s) else f"{int(s)}"


def cli(*args: str) -> str:
    """One headless filmcraft-cli call; its stdout, or fail with its last error line."""
    run = APP.launch(*args)
    try:
        proc = subprocess.run(run.argv, env=run.env, capture_output=True, text=True, timeout=900)
    except FileNotFoundError:
        fail(f"can't run {run.argv[0]}: {APP.missing()}")
    if proc.returncode != 0:
        check_installed(proc.stderr)
        err = (proc.stderr or proc.stdout).strip().splitlines()
        fail((err[-1] if err else f"filmcraft-cli exited {proc.returncode}").removeprefix("error: "))
    return proc.stdout


def check_installed(stderr: str) -> None:
    APP.check_installed(stderr)  # the Flatpak removed since it was found: says what to install


# ---------- engines: the same commands, headless or in the open app ----------

class Headless:
    """filmcraft-cli's MCP server on stdio: one headless FilmCraft for this run.

    Its stderr is read in the background (the last 200 lines kept for messages), so a chatty app never
    blocks on a full pipe while we wait on stdout. Stdout lines that are not the answer we wait for (log
    noise, notifications, other ids) are skipped. A call with no answer in `timeout` seconds (900; an
    export gets EXPORT_TIMEOUT) stops the app and fails plainly, naming the call."""

    def __init__(self, cmd: list[str] | None = None, timeout: float = 900) -> None:
        self.timeout = timeout
        run = lite.Launch(cmd, None) if cmd else APP.launch("mcp")  # cmd: a stand-in server (the tests)
        try:
            self.proc = subprocess.Popen(run.argv, env=run.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True, bufsize=1, errors="replace")
        except FileNotFoundError:
            fail(f"can't run {run.argv[0]}: {APP.missing()}")
        self.n, self.eof = 0, False
        self.err: deque[str] = deque(maxlen=200)
        self.noise: deque[str] = deque(maxlen=50)
        self.lines: queue.Queue = queue.Queue()
        self._err_reader = threading.Thread(target=self._drain, args=(self.proc.stderr, self.err.append), daemon=True)
        self._err_reader.start()
        threading.Thread(target=self._drain, args=(self.proc.stdout, self.lines.put, True), daemon=True).start()
        self.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                "clientInfo": {"name": "filmcraft-lite", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _drain(self, stream, put, mark_end: bool = False) -> None:
        try:
            for line in stream:
                put(line.rstrip("\n"))
        except (OSError, ValueError):
            pass
        if mark_end:
            self.lines.put(None)

    def send(self, msg: dict) -> None:
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def stopped(self) -> None:
        self._err_reader.join(timeout=2)
        err = "\n".join(self.err)
        check_installed(err)
        last = next((ln.strip() for ln in reversed(self.err) if ln.strip()), "no message")
        said = f"; its last output: {self.noise[-1]}" if self.noise else ""
        fail(f"filmcraft-cli stopped: {last}{said}")

    def rpc(self, method: str, params: dict, timeout: float | None = None) -> dict:
        self.n += 1
        wait = timeout or self.timeout
        deadline = time.monotonic() + wait
        try:
            self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        except (BrokenPipeError, OSError, ValueError):
            self.eof = True
        while not self.eof:
            try:
                line = self.lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                self.eof = True
                self.proc.kill()
                try:
                    self.proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
                what = (f"{params.get('arguments', {}).get('id') or params.get('name')}"
                        if method == "tools/call" else method)
                fail(f"FilmCraft gave no answer to {what} in {fmt(wait)} s, so it was stopped and nothing more "
                     "was done: try a shorter video or fewer steps")
            if line is None:
                self.eof = True
                break
            try:
                reply = json.loads(line)
            except ValueError:
                reply = None
            if not isinstance(reply, dict) or reply.get("id") != self.n:
                if line.strip() and not isinstance(reply, dict):
                    self.noise.append(line.strip()[:300])
                continue
            if "error" in reply:
                err = reply["error"]
                raise Failed(err.get("message", str(err)) if isinstance(err, dict) else str(err))
            return reply.get("result") or {}
        self.stopped()

    def tool(self, name: str, args: dict, timeout: float | None = None) -> dict:
        res = self.rpc("tools/call", {"name": name, "arguments": args}, timeout)
        text = "\n".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
        if res.get("isError"):
            raise Failed(text.strip().removeprefix("error: ") or "failed")
        res["text"] = text
        return res

    def run(self, cmd: str, params: dict | None = None):
        text = self.tool("command_run", {"id": cmd, "params": params or {}},
                         EXPORT_TIMEOUT if cmd == "file.exportMedia" else None)["text"]
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text

    def render(self, seconds: float, max_side: int) -> bytes:
        res = self.tool("render_frame", {"seconds": seconds, "max_side": max_side})
        for c in res.get("content", []):
            if c.get("type") == "image":
                return base64.b64decode(c["data"])
        raise Failed("no frame came back")


class Live:
    """The running app's control channel (JSON lines on 127.0.0.1, token on every line)."""

    def __init__(self) -> None:
        try:
            port = json.loads(STATE.read_text())["port"]
            self.token = TOKEN.read_text().strip()
        except (OSError, ValueError, KeyError):
            fail("FilmCraft is not started: run fc.py start")
        try:
            self.sock = socket.create_connection(("127.0.0.1", port), timeout=600)
        except OSError:
            fail("FilmCraft is not running: run fc.py start")
        self.file = self.sock.makefile("r", encoding="utf-8")
        self.n = 0

    def call(self, method: str, params: dict) -> dict:
        self.n += 1
        self.sock.sendall((json.dumps({"id": self.n, "token": self.token, "method": method,
                                       "params": params}) + "\n").encode())
        line = self.file.readline()
        if not line:
            fail("FilmCraft closed the connection")
        return json.loads(line)

    def run(self, cmd: str, params: dict | None = None):
        if cmd.startswith(("ui.", "app.", "perf.")):
            reply = self.call(cmd, params or {})
        else:
            reply = self.call("engine.execute", {"command": cmd, "params": params or {}})
        if not reply.get("ok"):
            err = reply.get("error")
            raise Failed(err.get("message", json.dumps(err)) if isinstance(err, dict) else str(err))
        return reply.get("result")


# ---------- reading media ----------

def resolve(name: str, base: Path, what: str) -> Path:
    p = Path(os.path.expanduser(name))
    if not p.is_absolute():  # next to the plan file, else from the current folder
        p = (base / p) if (base / p).exists() or not (Path.cwd() / p).exists() else Path.cwd() / p
    p = p.resolve()
    if not p.exists():
        raise Failed(f"{what}: no such file: {p}")
    if not lite.in_sandbox(p):  # only the Flatpak is limited to home and /tmp
        raise Failed(f"{what}: {p} is outside your home folder and /tmp, which FilmCraft can't read: "
                     "copy it into your home folder")
    return p


def is_project(p: Path) -> bool:
    return p.suffix.lower() == ".fcproj"


def kinds(eng) -> dict[int, tuple[str, float]]:
    """item -> (video|still|sound, length in seconds), as FilmCraft sees the imported files."""
    names = {"Still Image": "still", "Audio": "sound"}
    return {c["item"]: (names.get(c["type"], "video"), secs(c.get("duration") or 0))
            for c in eng.run("project.inspect", {})["root"]["children"]}


def cmd_info(path: str) -> None:
    try:
        p = resolve(path, Path.cwd(), "info")
    except Failed as e:
        fail(str(e))
    if is_project(p):
        eng = Headless()
        try:
            eng.run("file.open", {"path": str(p)})
            describe_project(eng)
        except Failed as e:
            fail(str(e))
        return
    m = json.loads(cli("--compact", "probe", str(p)))
    v, a = m.get("video"), m.get("audio_streams") or []
    sound = (f"sound {a[0]['codec']} {a[0]['channels']} channel(s) {a[0]['sample_rate']} Hz" if a else "no sound")
    if m.get("kind") == "Still" and v:
        print(f"picture, {v['width']}x{v['height']}")
    elif v:
        fr = v["frame_rate"]
        rate = "" if m.get("container") == "GIF" else f"{fmt(round(fr['num'] / fr['den'], 3))} fps, "  # GIF rates misread
        print(f"video, {length(secs(m['duration']))}, {v['width']}x{v['height']}, {rate}{sound}")
    else:
        print(f"sound only, {length(secs(m['duration']))}, {sound.removeprefix('sound ')}")


def length(s: float) -> str:
    """12.5 s, or 2599.38 s (43:19) when it's long."""
    return f"{fmt(round(s, 2))} s" + (f" ({int(s // 60)}:{int(s % 60):02d})" if s >= 60 else "")


BUILTIN = {"motion", "opacity", "time_remap", "volume", "channel_volume", "panner", "graphic_text"}


def describe_project(eng) -> None:
    """The timeline with clip ids, so `do` commands can name clips: one line per clip and transition."""
    seq = eng.run("sequence.inspect", {})
    if not seq:
        print("project with no sequence")
        return
    st = seq["settings"]
    fr = st["frame_rate"]
    print(f"sequence {seq['name']!r}: {fmt(round(secs(seq['duration']), 2))} s, {st['width']}x{st['height']}, "
          f"{fmt(round(fr['num'] / fr['den'], 3))} fps")
    for tr in seq["video"] + seq["audio"]:
        track = tr["name"].replace("Video ", "V").replace("Audio ", "A")
        for it in tr["items"]:
            extra = [f"speed {fmt(round(it['speed'] * 100, 1))}%" if it.get("speed", 1) != 1 else "",
                     "reversed" if it.get("reverse") else "",
                     "effects: " + ", ".join(e["effect"] for e in it["effects"] if e["effect"] not in BUILTIN)
                     if any(e["effect"] not in BUILTIN for e in it["effects"]) else ""]
            extra = "; ".join(x for x in extra if x)
            print(f"  {track} clip {it['clip']}: {it['name'][:40]}  {fmt(round(secs(it['start']), 2))}-"
                  f"{fmt(round(secs(it['end']), 2))} s" + (f"  ({extra})" if extra else ""))
        for t in tr.get("transitions") or []:
            print(f"  {track} transition {t['id']}: {t['effect']} "
                  f"{'start' if t['from'] is None else t['from']} -> {'end' if t['to'] is None else t['to']}")


def open_for_frames(eng, p: Path) -> float:
    """Make p the active sequence; return its length in seconds (0 for a still)."""
    if is_project(p):
        eng.run("file.open", {"path": str(p)})
    else:
        eng.run("file.newProject", {"name": "look"})
        item = eng.run("file.import", {"paths": [str(p)]})["items"][0]
        kind = kinds(eng)[item][0]
        if kind == "sound":
            raise Failed("a sound file has no pictures")
        eng.run("file.newSequence", {"name": "look", "fromItem": item})
        if kind == "still":
            return 0.0
    seq = eng.run("sequence.inspect", {})
    if not seq or not seq["duration"]:
        raise Failed("nothing to show: the sequence is empty")
    return secs(seq["duration"])


def frame_time(t: str, length: float) -> float:
    try:
        s = float(t)
    except ValueError:
        raise Failed(f"{t!r} is not a time in seconds")
    if length and not 0 <= s < length:
        raise Failed(f"{fmt(s)} s is outside the video (0 to {fmt(round(length, 2))} s)")
    return s


def cmd_look(path: str, times: list[str]) -> None:
    eng = Headless()
    try:
        p = resolve(path, Path.cwd(), "look")
        length = open_for_frames(eng, p)
        for t in times:
            s = frame_time(t, length)
            w, h, px = decode_png(eng.render(s, 192))
            describe_frame(f"{fmt(s)} s", w, h, px)
    except Failed as e:
        fail(str(e))


def describe_frame(label: str, w: int, h: int, px: list) -> None:
    lum = [0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2] for p in px]
    bright = sum(lum) / len(lum) / 2.55
    mean = [sum(p[i] for p in px) / len(px) for i in range(3)]
    note = "  (black)" if bright < 3 else "  (white)" if bright > 97 else ""
    print(f"{label}: brightness {bright:.0f}%, average colour {hexcol(mean)}{note}")
    rows = []
    for gy in range(3):
        row = []
        for gx in range(3):
            cell = [px[y * w + x] for y in range(gy * h // 3, (gy + 1) * h // 3)
                    for x in range(gx * w // 3, (gx + 1) * w // 3)]
            row.append(hexcol([sum(c[i] for c in cell) / len(cell) for i in range(3)]))
        rows.append("  " + "  ".join(row))
    print("\n".join(rows))


def hexcol(c) -> str:
    return "#%02x%02x%02x" % tuple(int(round(v)) for v in c[:3])


def cmd_frame(path: str, t: str, out: str) -> None:
    dst = out_path(out, app_writes=False)
    if dst.suffix.lower() != ".png":
        fail("OUT must end in .png")
    eng = Headless()
    try:
        p = resolve(path, Path.cwd(), "frame")
        length = open_for_frames(eng, p)
        guard_outputs([dst], [p, *(project_media(eng, p) if is_project(p) else [])])
        s = frame_time(t, length)
        st = eng.run("sequence.inspect", {})["settings"]
        dst.write_bytes(eng.render(s, max(st["width"], st["height"])))
    except Failed as e:
        fail(str(e))
    print(f"saved {dst}")


def decode_png(data: bytes) -> tuple[int, int, list[tuple[int, int, int]]]:
    """Enough PNG for FilmCraft's frames: 8-bit grey/RGB/RGBA, not interlaced."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise Failed("the frame is not a PNG")
    pos, idat, w = 8, b"", 0
    while pos < len(data):
        n = int.from_bytes(data[pos:pos + 4], "big")
        kind, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, ctype, interlace = (int.from_bytes(body[0:4], "big"), int.from_bytes(body[4:8], "big"),
                                             body[8], body[9], body[12])
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    chans = {0: 1, 2: 3, 4: 2, 6: 4}.get(ctype)
    if not w or depth != 8 or interlace or not chans:
        raise Failed("unexpected PNG format for a frame")
    raw, stride = zlib.decompress(idat), w * chans
    prev, out = bytearray(stride), []
    for y in range(h):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - chans] if i >= chans else 0
            b, c = prev[i], prev[i - chans] if i >= chans else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        prev = line
        for x in range(w):
            p = line[x * chans:(x + 1) * chans]
            out.append((p[0], p[0], p[0]) if chans < 3 else (p[0], p[1], p[2]))
    return w, h, out


# ---------- the plan ----------
#
# A plan is lines, one thing per line (JSON is accepted too, for programs):
#   size 1080x1920
#   clip ~/Videos/a.mkv from=10 to=15 fit=fill zoom=100-130 reverse=true
#   clip ~/Pictures/b.jpg seconds=3
#   transition Flash after=1 for=0.3
#   effect Gaussian Blur on=2 blurriness=0-40
#   grade warm
#   overlay ~/Pictures/logo.png where=top-right size=15
#   music ~/Music/song.mp3 from=20 volume=-8 duck=true
#   voice Welcome to the island at=1
#   text Hello there at=0 for=3 where=bottom in=typewriter
#   subtitles ~/Videos/a.srt
#   step effects.apply {"clips": ["$clip1"], "effect": "Black & White"}
# Settings are key=value at the end of a line; a value with spaces goes in "quotes".

SETTINGS = {
    "clip": {"from", "to", "seconds", "speed", "volume", "mute", "fit", "reverse", "freeze", "zoom", "pan",
             "rotate", "flip"},
    "music": {"from", "at", "volume", "fade", "duck"},
    "text": {"at", "for", "where", "size", "color", "font", "box", "in", "out"},
    "overlay": {"from", "to", "at", "for", "where", "size", "opacity", "key", "blend", "volume", "rotate"},
    "voice": {"at", "voice", "pace", "pitch", "volume"},
    "subtitles": {"size", "color", "where", "box", "font"},
    "grade": {"on"},
}
LISTS = {"clip": "clips", "music": "music", "text": "text", "step": "steps", "effect": "effects",
         "transition": "transitions", "grade": "grades", "overlay": "overlays", "voice": "voices",
         "subtitles": "subtitles"}
SINGLE = {"size", "fps", "dissolve", "fade", "loudness", "quality"}
ALIASES = {"clips": "clip", "video": "clip", "picture": "clip", "image": "clip", "photo": "clip",
           "song": "music", "audio": "music", "sound": "music", "title": "text", "caption": "text",
           "steps": "step", "command": "step", "crossfade": "dissolve", "transitions": "transition",
           "effects": "effect", "filter": "effect", "fx": "effect", "look": "grade", "lut": "grade",
           "colour": "grade", "color": "grade", "overlays": "overlay", "pip": "overlay", "logo": "overlay",
           "watermark": "overlay", "narration": "voice", "narrate": "voice", "say": "voice", "tts": "voice",
           "voiceover": "voice", "subtitle": "subtitles", "subs": "subtitles", "srt": "subtitles",
           "captions": "subtitles"}
WORDS = ["clip", "music", "text", "step", "effect", "transition", "grade", "overlay", "voice", "subtitles",
         *sorted(SINGLE)]
KV = re.compile(r'\s([A-Za-z_]+)=("(?:[^"\\]|\\.)*"|\S+)\s*$')
OUT_KINDS = ".mp4 .mov .gif .mp3 .wav .m4a .flac .aif or .fcproj"
# Short look names (shared with photocraft-lite) -> FilmCraft colour presets; full preset names work too.
LOOKS = {"warm": "Golden Dusk", "cool": "Steel Blue", "vintage": "Warm Negative", "fade": "Faded Print",
         "bw": "Neutral Mono", "noir": "Hard Mono", "sepia": "Sepia Tone", "vivid": "Boost Vibrance",
         "teal-orange": "Teal Shadows, Warm Skin"}
# Short transition names -> FilmCraft's; any transition name from `fc.py effects WORD` works too.
TRANSITIONS = {"dissolve": "Cross Dissolve", "fade": "Cross Dissolve", "black": "Dip to Black",
               "white": "Dip to White", "flash": "Flash", "typewriter": "Typewriter", "pop": "Pop Motion",
               "zoom": "Cross Zoom", "glitch": "Glitch", "wipe": "Linear Wipe", "slide": "Slide", "push": "Push",
               "whip": "Whip", "spin": "Spin Motion", "blur": "Blur Dissolve"}
PLACES = {"top-left": (0, 0), "top": (1, 0), "top-right": (2, 0), "left": (0, 1), "middle": (1, 1),
          "right": (2, 1), "bottom-left": (0, 2), "bottom": (1, 2), "bottom-right": (2, 2), "full": None}
KEYS = {"green": "#00b140", "blue": "#0047bb"}  # key=black / key=white are blend modes: Screen / Multiply
QUALITY = {"high": "Match Source – Adaptive High Bitrate", "medium": "Match Source – Adaptive Medium Bitrate",
           "low": "Match Source – Adaptive Low Bitrate"}
PITCHES = {"extralow": "extraLow", "extra-low": "extraLow", "low": "low", "default": "default", "normal": "default",
           "high": "high", "extrahigh": "extraHigh", "extra-high": "extraHigh"}
RANGE = re.compile(r"(-?\d+(?:\.\d+)?)-(-?\d+(?:\.\d+)?)")  # 100-150: animate from 100 to 150
NARRATION = STATE_DIR / "narration"
USAGE = {
    "clip": "clip FILE from=S to=S | seconds=S (pictures)  speed= volume= mute= fit=fit|fill|blur|none "
            "reverse= freeze=S zoom=A-B pan=left|right|up|down rotate= flip=horizontal|vertical",
    "music": "music FILE from=S at=S volume=DB fade=S duck=true",
    "text": "text WORDS at=S for=S where=top|middle|bottom size= color=#rrggbb font= box=true in=ANIM out=ANIM",
    "overlay": "overlay FILE at=S for=S from=S to=S where=top-right|... size=PERCENT opacity= key=green|blue|black|white "
               "blend= volume= rotate=",
    "voice": "voice WORDS at=S voice=basic-female|basic-male pace=0.5..2 pitch=low|high|... volume=DB",
    "subtitles": "subtitles FILE.srt size= color= where=top|middle|bottom box=true font=",
    "grade": "grade LOOK on=all|1|1,3  (looks: warm cool vintage fade bw noir sepia vivid teal-orange)",
    "effect": "effect NAME on=all|2|text1|music1 SETTING=VALUE SETTING=FROM-TO (fc.py effects NAME lists them) "
              "area=X,Y,W,H shape=rectangle|ellipse follow=true invert=true",
    "transition": "transition NAME after=all|1|1,3 for=S SETTING=VALUE",
}


class Problems:
    """Everything wrong with a plan, gathered so one run reports it all."""

    def __init__(self) -> None:
        self.items: list[str] = []

    def add(self, where: str, msg: str) -> None:
        self.items.append(f"{where}: {msg}")

    def number(self, d: dict, key: str, where: str, default=None, low=None, high=None):
        v = d.get(key, default)
        if v is None:
            return None
        if isinstance(v, str) and re.fullmatch(r"\d+(:[0-5]?\d){1,2}(\.\d+)?", v):  # 20:00 or 1:02:03.5
            parts = v.split(":")
            v = sum(float(x) * 60 ** k for k, x in enumerate(reversed(parts)))
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            unit = " of seconds" if key in ("from", "to", "seconds", "at", "for", "fade", "dissolve", "freeze") else ""
            self.add(where, f'{key} must be a number{unit}, not {json.dumps(v)}')
            return default
        if low is not None and v < low:
            self.add(where, f"{key} must be at least {fmt(low)}")
            return default
        if high is not None and v > high:
            self.add(where, f"{key} must be at most {fmt(high)}")
            return default
        return v

    def flag(self, d: dict, key: str, where: str) -> bool:
        v = d.get(key, False)
        if not isinstance(v, bool):
            self.add(where, f"{key} must be true or false")
            return False
        return v

    def choice(self, d: dict, key: str, where: str, options, default=None):
        v = d.get(key, default)
        if v is None or v in options:
            return v
        self.add(where, f'{key} must be one of: {", ".join(options)} (not {json.dumps(v)})'
                        f'{did_you_mean(str(v), options)}')
        return default

    def color(self, d: dict, key: str, where: str, default=None):
        v = d.get(key, default)
        if v is None or (isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v)):
            return v
        self.add(where, f'{key} must look like #ffcc00, not {json.dumps(v)}')
        return default

    def keys(self, d: dict, allowed: set, where: str, usage: str = "") -> None:
        for k in sorted(set(d) - allowed):
            self.add(where, f'unknown setting "{k}"{did_you_mean(k, allowed)} '
                            + (f"(usage: {usage})" if usage else
                               f'(settings here: {", ".join(sorted(allowed)) or "none"})'))


def did_you_mean(word: str, choices) -> str:
    choices = list(choices)
    low = {c.lower(): c for c in choices}
    near = difflib.get_close_matches(word.lower(), list(low), n=1, cutoff=0.6)
    if not near:
        near = [c for c in low if c.startswith(word.lower()) or word.lower() in c][:1]
    return f'; did you mean "{low[near[0]]}"?' if near else ""


def value(v: str):
    """key=value values: JSON when it parses (3.5, true, "a b", [1]), else the text itself."""
    try:
        return json.loads(v)
    except json.JSONDecodeError:
        return v


def unquote(s: str) -> str:
    s = s.strip()
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'" else s


def parse_lines(text: str, chk: Problems) -> dict:
    plan: dict = {k: [] for k in LISTS.values()}
    for n, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"^\s*(?:[-*]|\d+[.)])\s+", "", raw).strip()  # tolerate list bullets
        if not line or line.startswith("#"):
            continue
        where = f"line {n}"
        word, _, rest = line.partition(" ")
        word = ALIASES.get(word.lower(), word.lower())
        if word in ("export", "save", "output", "render"):
            chk.add(where, f'leave out "{word}": the name you give make (OUT.mp4, OUT.gif, ...) decides how it '
                           "is saved")
            continue
        if word not in WORDS:
            chk.add(where, f'"{word}" is not a plan word{did_you_mean(word, WORDS)} '
                           f'(plan words: {", ".join(WORDS)})')
            continue
        if word in SINGLE:
            if word in plan:
                chk.add(where, f"{word} is given twice")
            plan[word] = value(rest.strip()) if word not in ("size", "quality") else rest.strip()
            continue
        if word == "step":
            ident, _, params = rest.strip().partition(" ")
            params = params.strip()
            if params.startswith("{"):
                try:
                    p = json.loads(params)
                except json.JSONDecodeError as e:
                    chk.add(where, f"the step's {{...}} is not valid JSON ({e.msg} at column {e.colno}): rewrite it")
                    continue
            else:
                p, left = settings(" " + params)
                if left.strip():
                    chk.add(where, f'"{left.strip()}" is not key=value: write params as key=value or one {{...}}')
                    continue
            plan["steps"].append({"_where": where, "id": ident, "params": p})
            continue
        opts, head = settings(" " + rest)
        head = unquote(head)
        if not head:
            need = {"text": "the words to show", "voice": "the words to say", "effect": "an effect name",
                    "transition": "a transition name", "grade": "a look name (warm, cool, bw, ...)"}
            chk.add(where, f"{word} needs {need.get(word, 'a file')} after it (usage: {USAGE.get(word, word)})")
            continue
        key = {"text": "text", "voice": "text", "effect": "name", "transition": "name", "grade": "name"}.get(word, "file")
        if m := re.search(r"(?:^|\s)([A-Za-z_]+)=\S+", head):
            if m.group(1) in SETTINGS.get(word, ()) or word not in ("text", "voice"):
                chk.add(where, f'"{m.group(0).strip()}..." is in the middle of the line, so it was not read as a '
                               "setting: settings go at the end, and a value with spaces needs quotes "
                               f'(font="Comic Sans")')
        plan[LISTS[word]].append({"_where": where, key: head, **opts})
    return plan


def settings(s: str) -> tuple[dict, str]:
    """Peel key=value settings off the end of a line; return them and what is left."""
    opts = {}
    while m := KV.search(s):
        opts.setdefault(m.group(1), value(m.group(2)))
        s = s[:m.start()]
    return opts, s


def read_plan(arg: str) -> tuple[dict, Path, Problems]:
    chk = Problems()
    p = Path(arg).expanduser()
    if arg.lstrip().startswith("{") or "\n" in arg or not os.path.isfile(p):
        text, base = arg, Path.cwd()
        if not arg.lstrip().startswith("{") and "\n" not in arg and arg.partition(" ")[0].lower() not in (
                *WORDS, *ALIASES):
            fail(f"can't read the plan: no such file: {p.resolve()}")
    else:
        try:
            text, base = p.read_text(), p.resolve().parent
        except (OSError, UnicodeDecodeError) as e:
            fail(f"can't read the plan: {e}")
    if text.lstrip().startswith("{"):
        try:
            plan = json.loads(text)
        except json.JSONDecodeError as e:
            fail(f"the plan is not valid JSON (line {e.lineno}, column {e.colno}: {e.msg}). Rewrite it; "
                 "a plan in lines (see help) has no brackets to get wrong. Never write code to repair a plan.")
        if not isinstance(plan, dict):
            fail('a JSON plan must be an object: {"clips": [...]}')
        for k in LISTS.values():
            plan[k] = as_list(plan.get(k, []))
        for k in LISTS.values():
            if k != "steps":
                plan[k] = [dict(e, _where=f"{k}[{i}]") if isinstance(e, dict) else e
                           for i, e in enumerate(plan[k], 1)]
        plan["steps"] = [json_step(s, i, chk) for i, s in enumerate(plan["steps"], 1)]
        chk.keys(plan, {*LISTS.values(), *SINGLE, "export"}, "plan")
    else:
        plan = parse_lines(text, chk)
    return plan, base, chk


def json_step(s, i: int, chk: Problems) -> dict:
    where = f"steps[{i}]"
    if isinstance(s, str):
        s = [s, {}]
    if not (isinstance(s, list) and 1 <= len(s) <= 2 and isinstance(s[0], str)
            and isinstance(s[1] if len(s) == 2 else {}, dict)):
        chk.add(where, f"is not [command, params]: {json.dumps(s)[:80]}")
        return {"_where": where, "id": None, "params": {}}
    return {"_where": where, "id": s[0], "params": s[1] if len(s) == 2 else {}}


def as_list(v) -> list:
    return v if isinstance(v, list) else [v]


def entries(plan: dict, kind: str, chk: Problems):
    """The plan's dict entries of one list, each with its settings checked against SETTINGS."""
    for e in plan[LISTS[kind]]:
        if not isinstance(e, dict):
            chk.add(kind, f"must be an object {{...}}, not {json.dumps(e)[:60]}")
            continue
        if kind in SETTINGS:
            chk.keys({k: v for k, v in e.items() if k not in ("_where", "file", "text", "name")},
                     SETTINGS[kind], e["_where"], USAGE.get(kind, ""))
        yield e


def media(e: dict, base: Path, where: str, chk: Problems) -> Path | None:
    if not isinstance(e.get("file"), str):
        chk.add(where, 'needs a "file"')
        return None
    try:
        path = resolve(e["file"], base, where)
    except Failed as err:
        chk.items.append(str(err))
        return None
    if is_project(path):
        chk.add(where, "a .fcproj can't be used here: export it to .mp4 first")
        return None
    return path


def ramp(d: dict, key: str, where: str, chk: Problems, low: float, high: float):
    """A number, or "A-B" (animate from A to B over the clip): returns (A, B) or None."""
    v = d.get(key)
    if v is None:
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        a = b = float(v)
    elif isinstance(v, str) and (m := RANGE.fullmatch(v)):
        a, b = float(m.group(1)), float(m.group(2))
    else:
        chk.add(where, f'{key} must be a number or FROM-TO like 100-150, not {json.dumps(v)}')
        return None
    if not (low <= a <= high and low <= b <= high):
        chk.add(where, f"{key} must be between {fmt(low)} and {fmt(high)}")
        return None
    return a, b


def prepare(plan: dict, base: Path, chk: Problems) -> dict:
    """Check everything that needs no FilmCraft; return the plan with defaults filled in."""
    spec = {k: [] for k in ("clips", "music", "text", "overlays", "voices", "subtitles", "grades", "effects",
                            "transitions")}
    spec["steps"] = [e for e in plan["steps"] if e["id"]]
    spec["export"] = plan.get("export", {})
    spec["base"], spec["step_reads"] = base, []  # step_reads: existing files that raw steps read
    size = plan.get("size")
    spec["size"] = None
    if size is not None:
        try:
            w, h = size if isinstance(size, list) else [int(v) for v in str(size).lower().split("x")]
            spec["size"] = (int(w), int(h))
        except ValueError:
            chk.add("size", f'must look like 1280x720, not {json.dumps(size)}')
    spec["fps"] = chk.number(plan, "fps", "fps", None, 1)
    spec["dissolve"] = chk.number(plan, "dissolve", "dissolve", 0, 0)
    spec["fade"] = chk.number(plan, "fade", "fade", 0, 0)
    spec["loudness"] = chk.number(plan, "loudness", "loudness", None, -40, -5)
    spec["quality"] = chk.choice(plan, "quality", "quality", list(QUALITY), None)
    if not isinstance(spec["export"], dict):
        chk.add("export", 'must be an object, e.g. {"preset": "YouTube 1080p Full HD"}')
        spec["export"] = {}
    if not plan["clips"]:
        chk.add("plan", "has no clips: add a line like  clip ~/Videos/a.mp4 from=0 to=5")
    n = chk.number
    for e in entries(plan, "clip", chk):
        where = e["_where"]
        path = media(e, base, where, chk)
        if e.get("fit") == "smart":
            chk.add(where, "fit=smart is not available: FilmCraft 0.21.0's Auto Reframe letterboxes the picture; "
                           "use fit=fill (crop the middle; add pan=left or pan=right to move) or fit=blur")
            e = {k: v for k, v in e.items() if k != "fit"}
        fit = chk.choice(e, "fit", where, ["fit", "fill", "blur", "none"], "fit")
        c = {"where": where, "path": path, "from": n(e, "from", where, None, 0), "to": n(e, "to", where, None, 0),
             "seconds": n(e, "seconds", where, None, 0.04), "speed": n(e, "speed", where, 100, 1, 10000),
             "volume": n(e, "volume", where), "mute": chk.flag(e, "mute", where), "fit": fit,
             "reverse": chk.flag(e, "reverse", where), "freeze": n(e, "freeze", where, 0, 0),
             "zoom": ramp(e, "zoom", where, chk, 10, 1000), "pan": chk.choice(e, "pan", where, ["left", "right", "up", "down"]),
             "rotate": n(e, "rotate", where), "flip": chk.choice(e, "flip", where, ["horizontal", "vertical"])}
        if c["fit"] == "blur" and c["freeze"]:
            chk.add(where, "freeze can't go with fit=blur: pick one")
        if c["pan"] and c["fit"] == "blur":
            chk.add(where, "pan can't go with fit=blur: use fit=fill")
        if path:
            spec["clips"].append(c)
    for e in entries(plan, "music", chk):
        where = e["_where"]
        if path := media(e, base, where, chk):
            spec["music"].append({"where": where, "path": path, "from": n(e, "from", where, 0, 0),
                                  "at": n(e, "at", where, 0, 0), "volume": n(e, "volume", where),
                                  "fade": n(e, "fade", where, 1, 0), "duck": chk.flag(e, "duck", where)})
    for e in entries(plan, "overlay", chk):
        where = e["_where"]
        key = e.get("key")
        if key is not None and key not in (*KEYS, "black", "white") and not (
                isinstance(key, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", key)):
            chk.add(where, f'key must be green, blue, black, white or a colour like #00ff00, not {json.dumps(key)}')
            key = None
        o = {"where": where, "path": media(e, base, where, chk), "from": n(e, "from", where, None, 0),
             "to": n(e, "to", where, None, 0), "at": n(e, "at", where, 0, 0), "for": n(e, "for", where, None, 0.04),
             "pos": chk.choice(e, "where", where, list(PLACES), "top-right"),
             "size": n(e, "size", where, None, 1, 400), "opacity": n(e, "opacity", where, None, 0, 100),
             "key": key, "blend": e.get("blend"), "volume": n(e, "volume", where), "rotate": n(e, "rotate", where)}
        if o["size"] is None:
            o["size"] = 100 if o["pos"] == "full" else 30
        if o["path"]:
            spec["overlays"].append(o)
    for e in entries(plan, "text", chk):
        where = e["_where"]
        if not isinstance(e.get("text"), str) or not e["text"].strip():
            chk.add(where, "needs the words to show")
            continue
        spec["text"].append({"where": where, "text": e["text"], "at": n(e, "at", where, 0, 0),
                             "for": n(e, "for", where, 3, 0.04),
                             "pos": chk.choice(e, "where", where, ["top", "middle", "bottom"], "bottom"),
                             "size": n(e, "size", where, None, 4), "color": chk.color(e, "color", where, "#ffffff"),
                             "font": e.get("font"), "box": chk.flag(e, "box", where),
                             "in": e.get("in"), "out": e.get("out")})
    for e in entries(plan, "voice", chk):
        where = e["_where"]
        if not isinstance(e.get("text"), str) or not e["text"].strip():
            chk.add(where, "needs the words to say")
            continue
        pitch = e.get("pitch", "default")
        if str(pitch).lower() not in PITCHES:
            chk.add(where, f'pitch must be extra-low, low, default, high or extra-high, not {json.dumps(pitch)}')
            pitch = "default"
        spec["voices"].append({"where": where, "text": e["text"], "at": n(e, "at", where, 0, 0),
                               "voice": e.get("voice"), "pace": n(e, "pace", where, None, 0.5, 2),
                               "pitch": PITCHES[str(pitch).lower()], "volume": n(e, "volume", where)})
    for e in entries(plan, "subtitles", chk):
        where = e["_where"]
        path = media(e, base, where, chk)
        if path and path.suffix.lower() not in (".srt", ".vtt", ".scc", ".mcc", ".stl", ".ttml", ".dfxp"):
            chk.add(where, f"{path.name} is not a subtitle file: use an .srt (or .vtt)")
            path = None
        s = {"where": where, "path": path, "size": n(e, "size", where, None, 4),
             "color": chk.color(e, "color", where), "font": e.get("font"), "box": e.get("box"),
             "pos": chk.choice(e, "where", where, ["top", "middle", "bottom"], None)}
        if s["box"] is not None and not isinstance(s["box"], bool):
            chk.add(where, "box must be true or false")
        if path:
            spec["subtitles"].append(s)
    if len(spec["subtitles"]) > 1:
        chk.add(spec["subtitles"][1]["where"], "only one subtitles line: join the files into one")
    counts = {"clip": len(plan["clips"]), "text": len(plan["text"]), "overlay": len(plan["overlays"]),
              "music": len(plan["music"]), "voice": len(plan["voices"])}
    for e in entries(plan, "grade", chk):
        if isinstance(e.get("name"), str):
            spec["grades"].append({"where": e["_where"], "name": e["name"].strip(),
                                   "on": targets(e.get("on", "all"), counts, e["_where"], chk)})
    for e in entries(plan, "effect", chk):
        where = e["_where"]
        if isinstance(e.get("name"), str):
            params = {k: v for k, v in e.items() if k not in ("_where", "name", "on", *AREA_KEYS)}
            spec["effects"].append({"where": where, "name": e["name"].strip(), "params": params,
                                    "on": targets(e.get("on", "all"), counts, where, chk),
                                    "area": area(e, where, chk), "shape": chk.choice(e, "shape", where,
                                                                                     ["rectangle", "ellipse"], "rectangle"),
                                    "follow": chk.flag(e, "follow", where), "invert": chk.flag(e, "invert", where)})
            if not spec["effects"][-1]["area"] and any(k in e for k in ("shape", "follow", "invert")):
                chk.add(where, "shape, follow and invert need an area=X,Y,W,H (the part of the picture)")
    for e in entries(plan, "transition", chk):
        where = e["_where"]
        if not isinstance(e.get("name"), str):
            continue
        after = e.get("after", "all")
        joins = list(range(1, counts["clip"]))
        if counts["clip"] < 2:
            chk.add(where, "a transition goes between two clips, and the plan has one: use fade for a start or end")
        elif after != "all":
            got = []
            for tok in (after if isinstance(after, list) else str(after).replace(" ", "").split(",")):
                if not str(tok).isdigit() or not 1 <= int(tok) < counts["clip"]:
                    chk.add(where, f"after must be all or clip numbers 1 to {counts['clip'] - 1} (the clip line "
                                   f"the transition follows), not {json.dumps(tok)}")
                    continue
                got.append(int(tok))
            joins = got
        params = {k: v for k, v in e.items() if k not in ("_where", "name", "after", "for")}
        spec["transitions"].append({"where": where, "name": e["name"].strip(), "after": joins, "params": params,
                                    "for": n(e, "for", where, 0.5, 0.04)})
    return spec


AREA_KEYS = ("area", "shape", "follow", "invert")


def area(e: dict, where: str, chk: Problems) -> tuple[float, ...] | None:
    """area=X,Y,W,H: a part of the picture in pixels, from its top-left corner."""
    v = e.get("area")
    if v is None:
        return None
    try:
        nums = tuple(float(x) for x in (v if isinstance(v, list) else str(v).split(",")))
        if len(nums) != 4 or nums[2] <= 0 or nums[3] <= 0:
            raise ValueError
        return nums
    except (TypeError, ValueError):
        chk.add(where, f"area must be X,Y,W,H in pixels (left, top, width, height), like area=100,50,200,240; "
                       f"not {json.dumps(v)}")
        return None


def targets(v, counts: dict, where: str, chk: Problems) -> list[tuple[str, int]]:
    """on=all, on=2, on=1,3, on=text1, on=overlay2, on=music1, on=voice1 -> [(kind, number)]."""
    if v == "all":
        return [("clip", i) for i in range(1, counts["clip"] + 1)]
    out = []
    for tok in (v if isinstance(v, list) else str(v).replace(" ", "").split(",")):
        m = re.fullmatch(r"(clip|text|overlay|music|voice)?(\d+)", str(tok).lower())
        if not m:
            chk.add(where, f"on must be all, clip numbers (on=2 or on=1,3), or text1, overlay1, music1, voice1; "
                           f"not {json.dumps(tok)}")
            continue
        kind, num = m.group(1) or "clip", int(m.group(2))
        if not 1 <= num <= counts[kind]:
            chk.add(where, f"on={tok}: the plan has {counts[kind]} {kind} line(s)")
            continue
        out.append((kind, num))
    return out


# ---------- what FilmCraft has: effects, looks, voices, fonts (fetched once, when a plan needs them) ----------

_CACHE: dict = {}


def catalog() -> list[dict]:
    if "fx" not in _CACHE:
        _CACHE["fx"] = [e for e in json.loads(cli("--compact", "exec", "effects.list", "detail=true"))
                        if "legacy" not in e["name"].lower()]
    return _CACHE["fx"]


def find_effect(name: str, kinds: tuple[str, ...]) -> tuple[dict | None, str]:
    """An effect or transition by name or id, of one of these kinds; else (None, a did-you-mean hint)."""
    pool = [e for e in catalog() if e["kind"] in kinds]
    low = name.lower()
    for e in pool:
        if low in (e["name"].lower(), e["id"]):
            return e, ""
    return None, did_you_mean(name, [e["name"] for e in pool])


def presets() -> list[str]:
    if "looks" not in _CACHE:
        _CACHE["looks"] = [p["name"] for p in json.loads(cli("--compact", "exec", "lumetri.presets"))["presets"]]
    return _CACHE["looks"]


def voices() -> dict:
    if "voices" not in _CACHE:
        _CACHE["voices"] = json.loads(cli("--compact", "exec", "tts.voices"))
    return _CACHE["voices"]


def fonts() -> dict[str, list[str]]:
    if "fonts" not in _CACHE:
        _CACHE["fonts"] = {f["family"]: f["styles"] for f in json.loads(cli("--compact", "exec", "fonts.list"))}
    return _CACHE["fonts"]


def check_param(info: dict, key: str, v, where: str, chk: Problems, label: str):
    """A setting of an effect, checked against FilmCraft's description of it; returns the value to send,
    or ("ramp", a, b) for an animated number."""
    t, lo, hi = info.get("type"), info.get("min"), info.get("max")
    bad = lambda what, hint="": chk.add(where, f"{label} {key} must be {what}, not {json.dumps(v)}{hint}")  # noqa: E731
    if t in ("float", "angle", "int"):
        if isinstance(v, str) and (m := RANGE.fullmatch(v)) and info.get("animatable"):
            vals, out = [float(m.group(1)), float(m.group(2))], ("ramp", float(m.group(1)), float(m.group(2)))
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            vals, out = [v], v
        else:
            return bad("a number" + (" or FROM-TO like 0-20 (animated)" if info.get("animatable") else ""))
        if any((lo is not None and x < lo) or (hi is not None and x > hi) for x in vals):
            return bad(f"between {fmt(lo)} and {fmt(hi)}")
        return out
    if t == "choice":
        opts = info.get("options") or []
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < len(opts):
            return v
        for i, o in enumerate(opts):
            if str(v).lower() == o.lower():
                return o
        return bad("one of: " + ", ".join(opts), did_you_mean(str(v), opts))
    if t == "color":
        return v if isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", v) else bad(
            "a colour like #ff8800")
    if t == "bool":
        return v if isinstance(v, bool) else bad("true or false")
    if t == "point":
        ok = isinstance(v, list) and len(v) == 2 and all(isinstance(x, (int, float)) for x in v)
        return v if ok else bad("a point [x,y] in pixels")
    return v


def check_effect_params(fx: dict, params: dict, where: str, chk: Problems) -> dict:
    info = {p["id"]: p for p in fx.get("paramInfo") or []}
    out = {}
    for k, v in params.items():
        if k not in info:
            chk.add(where, f'{fx["name"]} has no setting "{k}"{did_you_mean(k, info)} '
                           f'(its settings: {", ".join(info) or "none"}; see: fc.py effects "{fx["name"]}")')
            continue
        got = check_param(info[k], k, v, where, chk, fx["name"])
        if got is not None:
            out[k] = got
    return out


def check_media(eng, spec: dict, chk: Problems) -> dict:
    """Import the files and check the plan against them (lengths, kinds) and FilmCraft's lists."""
    files: dict[Path, int] = {}
    for e in spec["clips"] + spec["music"] + spec["overlays"]:
        files.setdefault(e["path"], 0)
    eng.run("file.newProject", {"name": "filmcraft-lite"})
    if files:
        res = eng.run("file.import", {"paths": [str(p) for p in files]})
        for err in res.get("errors") or []:
            chk.add("import", str(err))
        for p, item in zip(files, res.get("items") or []):
            files[p] = item
    info = kinds(eng)
    total = 0.0
    for c in spec["clips"]:
        item = files.get(c["path"])
        if item not in info:
            continue
        c["item"], (c["kind"], length) = item, info[item]
        where, name = c["where"], c["path"].name
        if c["kind"] == "sound":
            chk.add(where, f"{name} is sound only: use it as music")
            continue
        if c["kind"] == "still":
            if c["from"] is not None or c["to"] is not None:
                chk.add(where, "a picture has no from/to: give seconds=N (how long it shows)")
            if c["speed"] != 100 or c["reverse"]:
                chk.add(where, "a picture has no speed or reverse: change seconds")
            c["start"], c["dur"] = 0.0, c["seconds"] or 3
        else:
            c["start"], c["dur"] = span(c, length, where, name, chk)
        total += c["dur"] * 100 / c["speed"] + c["freeze"]
    for o in spec["overlays"]:
        item = files.get(o["path"])
        if item not in info:
            continue
        o["item"], (o["kind"], length) = item, info[item]
        if o["kind"] == "sound":
            chk.add(o["where"], f"{o['path'].name} is sound only: use it as music")
            continue
        if total and o["at"] >= total:
            chk.add(o["where"], f'at {fmt(o["at"])} is past the end of the video (about {fmt(round(total, 1))} s)')
        if o["kind"] == "still":
            o["start"], o["dur"] = 0.0, o["for"] or max(0.04, total - o["at"])
        else:
            o["seconds"] = o["for"]
            o["start"], o["dur"] = span(o, length, o["where"], o["path"].name, chk)
    for m in spec["music"]:
        item = files.get(m["path"])
        if item not in info:
            continue
        m["item"], length = item, info[item][1]
        if m["from"] >= length:
            chk.add(m["where"], f'from {fmt(m["from"])} is past the end of {m["path"].name} '
                                f"({fmt(round(length, 2))} s)")
        if total and m["at"] >= total:
            chk.add(m["where"], f'at {fmt(m["at"])} is past the end of the video (about {fmt(round(total, 1))} s)')
    for x in spec["text"] + spec["voices"]:
        if total and x["at"] >= total:
            chk.add(x["where"], f'at {fmt(x["at"])} is past the end of the video (about {fmt(round(total, 1))} s)')
    check_names(spec, chk)
    if spec["steps"]:
        check_steps(spec, chk, spec["step_reads"], spec["base"])
    return files


def span(c: dict, length: float, where: str, name: str, chk: Problems) -> tuple[float, float]:
    """(start, duration) in the source for from/to/seconds, checked against its length."""
    start = c["from"] or 0
    end = c["to"] if c["to"] is not None else (start + c["seconds"] if c.get("seconds") else length)
    if end > length + 0.01:
        chk.add(where, f'{"to" if c["to"] is not None else "from + seconds"} {fmt(end)} is past the end of '
                       f"{name} ({fmt(round(length, 2))} s)")
    elif end <= start:
        chk.add(where, "to must be bigger than from")
    return start, max(0.04, min(end, length) - start)


def check_names(spec: dict, chk: Problems) -> None:
    """Effect, transition, look, voice and font names, and effect settings, against FilmCraft's lists."""
    video, audio = ("Video",), ("Audio",)
    for e in spec["effects"]:
        fx, hint = find_effect(e["name"], video + audio)
        if not fx:
            chk.add(e["where"], f'no effect "{e["name"]}"{hint or "; look one up with: fc.py effects WORD"}')
            continue
        e["fx"], e["values"] = fx, check_effect_params(fx, e["params"], e["where"], chk)
        e["audio"] = fx["kind"] == "Audio"
        if e["area"] and (e["audio"] or any(k not in ("clip", "overlay") for k, _ in e["on"])):
            chk.add(e["where"], "area works on the picture of clips and overlays only")
        for kind, num in e["on"]:
            if e["audio"] and kind in ("text", "overlay"):
                chk.add(e["where"], f'{fx["name"]} is a sound effect: on= takes clips, music or voice lines')
            if not e["audio"] and kind in ("music", "voice"):
                chk.add(e["where"], f'{fx["name"]} is a picture effect: on= takes clips, text or overlay lines')
            if e["audio"] and kind == "clip" and spec["clips"][num - 1]["mute"]:
                chk.add(e["where"], f"clip {num} is muted: it has no sound for {fx['name']}")
    for t in spec["transitions"]:
        fx, hint = find_effect(TRANSITIONS.get(t["name"].lower(), t["name"]), ("VideoTransition",))
        if not fx:
            chk.add(t["where"], f'no transition "{t["name"]}"{hint or "; look one up with: fc.py effects WORD"}')
            continue
        t["fx"], t["values"] = fx, check_effect_params(fx, t["params"], t["where"], chk)
    for x in spec["text"]:
        for edge in ("in", "out"):
            if x[edge] is None:
                continue
            fx, hint = find_effect(TRANSITIONS.get(str(x[edge]).lower(), str(x[edge])), ("VideoTransition",))
            if not fx:
                chk.add(x["where"], f'{edge}={x[edge]}: no such animation{hint} (try typewriter, pop, fade, '
                                    "or any transition from fc.py effects WORD)")
            x[edge + "_fx"] = fx
    looks = {**LOOKS, **({p.lower(): p for p in presets()} if spec["grades"] else {})}
    for g in spec["grades"]:
        g["preset"] = looks.get(g["name"].lower())
        if not g["preset"]:
            chk.add(g["where"], f'no look "{g["name"]}"{did_you_mean(g["name"], [*LOOKS, *presets()])} '
                                f'(looks: {", ".join(LOOKS)}; more with: fc.py looks)')
        for kind, _ in g["on"]:
            if kind not in ("clip", "overlay"):
                chk.add(g["where"], "grade colours clips and overlays: on= takes clip or overlay numbers")
    blends = [p for p in (find_effect("Opacity", video)[0] or {}).get("paramInfo", []) if p["id"] == "blend"]
    for o in spec["overlays"]:
        if o["blend"] is not None and blends:
            o["blend"] = check_param(blends[0], "blend", o["blend"], o["where"], chk, "overlay")
    if spec["voices"]:
        vs = {v["id"]: v for v in voices()["voices"]}
        for v in spec["voices"]:
            vid = v["voice"] or voices()["defaultVoice"]
            if vid not in vs:
                chk.add(v["where"], f'no voice "{vid}"{did_you_mean(vid, vs)} (voices: fc.py voices)')
            elif not vs[vid].get("installed"):
                chk.add(v["where"], f'voice "{vid}" is not downloaded: use basic-female or basic-male '
                                    "(fc.py voices lists them)")
            v["voice"] = vid
    for x in spec["text"] + spec["subtitles"]:
        if x.get("font") and x["font"] not in fonts():
            chk.add(x["where"], f'no font "{x["font"]}"{did_you_mean(x["font"], fonts())} (fonts: fc.py fonts)')


# ---------- raw steps that write files ----------
# A copy of shared/lite.py's step_files() (fc.py stands alone; keep the two in step). FilmCraft's
# command list gives each command a one-line signature such as {"path":str,"items":[id]?}: that is the doc.

# Command ids are read word by word: parts split on . : /, each part on _ - and camelCase
# (file.export.quickExportAsPng -> [file] [export] [quick export as png]). The verb is the first word
# of the last part.
STRONG_WRITES = {"export", "exports", "dump", "backup", "serialize"}       # anywhere in the last part
VERB_WRITES = {"publish", "package"}                                       # as the verb only
AMBIGUOUS = {"save", "bounce", "render", "print", "write"}                 # judged by context (see step_files)
# after save/bounce/render/print in the same part: it surely makes a file
TO_FILE = {"as", "copy", "a", "to", "bytes", "version", "frame", "frames", "all", "metadata", "template", "file",
           "files", "pdf", "png", "jpg", "jpeg", "image", "images", "movie", "video", "booklet",
           "sidecar", "sidecars", "disk", "mix", "stems", "audio"}
# where a save/bounce/render keeps its result inside the app (presets, templates, tracks...), when such a
# word comes before the verb (brush.presets.save, track.bounce) or right after it (savePreset)
IN_APP = {"preset", "presets", "template", "templates", "style", "styles", "swatch", "swatches", "workspace",
          "workspaces", "snapshot", "snapshots", "brush", "brushes", "track", "tracks", "selection", "state",
          "states", "bookmark", "bookmarks", "favorite", "favorites", "shortcut", "shortcuts", "layout", "layouts",
          "view", "views", "palette", "palettes", "macro", "macros", "keymap", "preview", "previews", "thumbnail",
          "thumbnails", "clip", "clips", "region", "regions", "cache", "lane", "lanes"}
FILE_AREAS = {"file", "files", "document", "doc", "project", "workbook", "package", "session", "drawing",
              "presentation", "deck", "app", "catalog", "library", "disk"}
# a last part that asks or sets, never writes: export.presets, file.export_formats, export.set, export.add
# (a layer's export settings), getExportPath
QUERIES = {"get", "list", "set", "describe", "inspect", "show", "query", "cancel", "clear", "reset", "estimate",
           "validate", "can", "is", "has", "choose", "pick", "toggle", "enable", "disable", "open", "close",
           "add", "update", "remove", "delete", "check"}
QUERY_ENDS = {"status", "settings", "options", "formats", "format", "info", "list", "presets", "profiles",
              "defaults", "history", "progress", "capabilities", "schema", "path", "paths", "folder", "dir",
              "name", "names", "size", "types", "kinds", "queue", "jobs", "help", "templates", "imports",
              "preferences"}
# an earlier part that holds preferences: pref.autoSave, script.settings.save set options, write no file
PREFS = {"pref", "prefs", "preference", "preferences", "settings", "setting", "config"}
# a word of the last part that reads files (import, place, insertPicture, styles.copyFrom), or asks
READ_VERBS = {"import", "imports", "open", "load", "read", "place", "insert", "inspect", "browse", "relink", "scan",
              "probe", "add", "link", "attach", "embed", "from", "replace", "change", "apply", "bind", "reuse",
              "get", "list", "describe", "show", "query", "find", "check", "estimate", "validate", "compare", "info"}
# a doc sentence that says the command writes a file: "writes a .lccurve JSON file", "replaces an existing
# output", "(writes the contents there)", "saves it to disk"
WRITE_DOC = re.compile(
    r"\b(?:writes|saves|exports|dumps|renders|bounces|overwrites)\s(?!\s*(?:nothing|no\b))"
    r"[^.;→\n]{0,60}?"
    r"(?:\bfiles?\b(?!')|\bfolders?\b(?!')|\bsidecars?\b|\bdisk\b|\bthere\b|\bpath\b|(?<![\w.])\.[a-z][a-z0-9]{1,7}\b"
    r"|\b(?:PDF|PNG|JPE?G|TIFF?|DNG|JSON|CSV|SVG|MP4|WAV|ZIP|XML|HTML)\b)"
    r"|\breplaces? an existing (?:output|file)"
    r"|\b(?:creates?|moves?|renames?|deletes?|trash(?:es)?|removes?)\s[^.;→\n]{0,60}?(?<!stay )\bon disk\b(?!\s+stay)",
    re.I)
READ_DOC = re.compile(r"\b(?:read|import|open|place|load|inspect|link|embed|relink)(?:s|ing|ed)?\b", re.I)
# params that name a file or folder: path, paths, file, filename, out, output, dest, target, dir, xxxPath...
PATH_KEYS = re.compile(r"(?:^|_)(?:paths?|files?|filenames?|out|outputs?|dest|destination|targets?|folders?|"
                       r"dirs?|directory)$|[a-z](?:Paths?|Files?|Filename|Dir|Directory|Folder|Output|Dest|Destination)$")
FILE_KEYS = re.compile(r"(?:^|_)(?:files?|filenames?|out|outputs?|dest|destination)$|[a-z](?:Files?|Filename|Output)$")
MEDIA = ("png", "jpg", "jpeg", "gif", "webp", "tif", "tiff", "bmp", "psd", "svg", "pdf", "json", "txt", "md", "csv",
         "tsv", "xml", "html", "mp4", "mov", "mkv", "webm", "wav", "mp3", "flac", "ogg", "m4a", "aif", "aiff", "mid",
         "midi", "zip", "docx", "xlsx", "pptx", "odt", "ods", "odp", "epub", "glb", "gltf", "obj", "stl", "fbx",
         "exr", "hdr", "dng", "avif", "jxl", "cube", "xmp", "ttf", "otf", "dxf", "dwg", "lut", "icc", "gpl", "lrtemplate")


class StepFiles(NamedTuple):
    writes: str | None   # why the step may write or change a file (None: it doesn't, as far as can be told)
    reads: list          # existing files it reads, resolved Paths: guard them like inputs


def _words(part: str) -> list[str]:
    """quickExportAsPng -> [quick, export, as, png]; export_png -> [export, png]; PDFExport -> [pdf, export]."""
    out = []
    for chunk in re.split(r"[_\-\s]+", part):
        out += re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", chunk)
    return [w.lower() for w in out]


def _writer_verb(ident: str, doc: str = "") -> str | None:
    """The part of a command id that says it writes a file, as written (keyword.export -> "export",
    file.saveACopy -> "saveACopy", file.export.artboardsToPdf -> "export"), or None. See step_files."""
    raw = [x for x in re.split(r"[.:/]", ident) if x]
    parts = [_words(x) for x in raw]
    if not parts or not parts[-1]:
        return None
    if len(parts) == 1 and len(parts[0]) > 1 and parts[0][0] not in AMBIGUOUS | STRONG_WRITES | VERB_WRITES:
        parts = [parts[0][:1], parts[0][1:]]           # doc_export_text: the first word names the area
        raw = [raw[0], raw[0]]
    last, before = parts[-1], [w for p in parts[:-1] for w in p]
    if last[0] in QUERIES or last[-1] in QUERY_ENDS:
        return None
    if any(w in STRONG_WRITES for w in last):
        return raw[-1]
    if last[0] in VERB_WRITES and not any(x in PREFS for x in before):
        return raw[-1]
    names = set(re.findall(r'"([A-Za-z_]\w*)"\s*:', doc)) if doc.strip()[:1] == "{" else None
    if doc.strip().startswith("{}"):
        names = set()

    def kept_in_app(area: list[str]) -> bool:
        """No file-ish word before the verb, a known parameter list with no file parameter, and a doc
        that doesn't say it writes one: kept in the app (keyword.saveSet {name}, automation.write_range)."""
        return not any(x in FILE_AREAS for x in area) and names is not None and \
            not any(PATH_KEYS.search(n) for n in names) and not WRITE_DOC.search(doc)

    # one lowercase word (CAD's saveas, qsave, exportpdf, tableexport, wblock)
    if len(last) == 1 and (m := re.search(r"export|saveas|savecopy|^q?save$|wblock$", last[0])) and \
            last[0] not in STRONG_WRITES | AMBIGUOUS and not kept_in_app(before):
        return raw[-1].lstrip("-")
    for i, w in enumerate(last):
        if w not in AMBIGUOUS or (i and w in ("print", "render", "write")):
            continue
        nxt = last[i + 1] if i + 1 < len(last) else None
        area = before + last[:i]
        if any(x in PREFS for x in before):
            continue
        if nxt in TO_FILE and nxt != "template" and w != "write":
            return raw[-1]
        if kept_in_app(area):
            continue
        if nxt == "template":
            return raw[-1]
        if nxt in IN_APP or (nxt and w == "print"):
            continue
        # bare (or another word after it): in the app when an in-app word is the object (after the last
        # file-ish word: document.presets.save, file.export.presets.save), else a file
        cut = max((k for k, x in enumerate(area) if x in FILE_AREAS), default=-1)
        if not any(x in IN_APP for x in area[cut + 1:]):
            return raw[-1]
    # export (or saveAs) in an earlier part: file.export.artboardsToPdf, unless an in-app word follows it
    for k, p in enumerate(parts[:-1]):
        if any(w in STRONG_WRITES for w in p):
            later = [w for q in parts[k + 1:] for w in q]
            if not any(w in IN_APP for w in later):
                return raw[k]
    return None


def _looks_like_path(key: str, v, doc: str, base: Path) -> bool:
    """Is this param value a file name? A /, ~ or ./ start, a known file ending (.png, .json...), a/b whose
    folder a exists, or (for file=, out=... keys, or when the doc speaks of files) any short ending.
    transform/position, Frame 1/Circle and layer.opacity are not."""
    if not isinstance(v, str) or not v.strip() or "\n" in v:
        return False
    if lite.path_start(v):
        return True
    end = re.search(r"(?<=[^.\s/])\.([A-Za-z][A-Za-z0-9]{0,11})$", v)
    if end and end.group(1).lower() in MEDIA:
        return True
    if lite.path_sep_in(v):
        try:
            return (base / v).parent.is_dir()
        except (OSError, ValueError):
            return True
    if end and " " not in v:
        return bool(FILE_KEYS.search(key) or re.search(r"\bfiles?\b|(?<![\w.])\.%s\b" % re.escape(end.group(1)),
                                                       doc, re.I))
    return False


def step_files(ident: str, params, doc=None, inputs=(), base: Path | None = None) -> StepFiles:
    """What a raw `step ID key=value` does to files, judged conservatively (a guess errs toward writes).

    ident: the command id. params: its params (a dict; anything else is not looked into). doc: the
    command's description or prose signature from the app's own command list (a str), or None.
    inputs: the plan's input files (paths or str): only used to word the reason. base: the folder
    relative paths are read from (default: the current folder).

    `writes` is a plain reason (no line number, no "leave out") when the step may write or change a file:
    1. its id says so (words split on . _ - and camelCase; the verb is the first word of the last part):
       - export/dump/backup/serialize anywhere in the last part (keyword.export, file.export_png,
         layer.quickExportAsPng), or the verb write/publish/package/archive/bake;
       - export in an earlier part (file.export.artboardsToPdf), unless an in-app word follows it;
       - save/bounce/render (and print as the verb) followed by As/Copy/To/File/Pdf/Template/Mix...
         (saveAs, saveACopy, file.saveTemplate, printPdf, file.bounce_mix), or bare, unless an in-app word
         (preset(s), template(s), style, swatch, workspace, track, selection, view...) is its object:
         before it and after any file-ish word (brush.presets.save, document.presets.save,
         print.template.save, track.bounce), or right after it (savePreset, saveSelection);
       - never when the last part asks or sets (get/list/set/describe..., or ends in status, settings,
         options, formats, presets, path...: export.presets, file.export_formats, print.set);
    2. else, for a command that doesn't read files, its doc says it writes, saves, exports, renders or
       overwrites a file/folder/.ext/JSON/PDF/sidecar/path/"there", or "replaces an existing output";
    3. else a path-like param (path, paths, file, filename, out, output, dest, destination, target(s),
       folder, dir, directory, xxxPath, xxx_file...; the value must look like a file name: a / ~ or ./
       start, a known file ending, a/b with an existing folder a, or any ending for file=/out=... keys)
       names a file and the command is not a reading one: a missing file would be written, an existing
       one (an input or not) might be changed. A reading command (a verb import/open/load/read/place/
       insert/inspect/browse/relink/scan/probe/add/link/attach/embed/from, or a doc that says it reads/
       imports/opens/places/loads/inspects/links/embeds) may name existing files: they come back in
       `reads`, so the tool guards them as inputs; a missing one is left for the app to report.
    `writes` is None when nothing above holds. In-app preset/template saves with no file param pass."""
    p = params if isinstance(params, dict) else {}
    doc = doc if isinstance(doc, str) else ""
    if verb := _writer_verb(ident, doc):
        return StepFiles(f'it writes files (its name says "{verb}")', [])
    words = [w for x in re.split(r"[.:/]", ident) for w in _words(x)]
    last = _words(re.split(r"[.:/]", ident)[-1])
    reading = any(w in READ_VERBS for w in last) or any(w in ("import", "imports") for w in words) or \
        (len(last) == 1 and bool(re.search(r"import|load|attach|insert|open", last[0])))
    if not reading and (m := WRITE_DOC.search(doc)):
        said = re.split(r"\s*(?:→|->|;|\n|\.\s)", doc[m.start():])[0].strip()[:100]
        return StepFiles(f'it writes files (its description: "{said}")', [])
    reading = reading or bool(READ_DOC.search(doc))
    base = base or Path.cwd()
    ins = []
    for i in inputs or ():
        try:
            ins.append(Path(os.path.expanduser(str(i))).resolve())
        except (OSError, RuntimeError, ValueError):
            pass
    reads: list[Path] = []
    for key in sorted(p):
        if not PATH_KEYS.search(key):
            continue
        for v in (p[key] if isinstance(p[key], list) else [p[key]]):
            if not _looks_like_path(key, v, doc, base):
                continue
            try:
                f = Path(os.path.expanduser(v))
                f = (f if f.is_absolute() else base / f).resolve()
                there = f.exists()
            except (ValueError, OSError, RuntimeError) as e:  # a NUL in the name, a symlink loop...
                return StepFiles(f"{key}={v!r} is not a usable file name ({e})", [])
            if reading:
                if there and f not in reads:
                    reads.append(f)
            elif not there:
                return StepFiles(f"{key}={v} names a file that doesn't exist yet, so the step would write it", [])
            elif f in ins or any(i.exists() and os.path.samefile(f, i) for i in ins):
                return StepFiles(f"{key}={v} is one of the input files, and this step (not one that reads files) "
                                 "might change it", [])
            else:
                return StepFiles(f"{key}={v} is a file this plan doesn't read, and the step might change it", [])
    return StepFiles(None, reads)


def step_writes(ident: str, params, doc=None, inputs=(), base: Path | None = None) -> str | None:
    """Why a raw step may write a file, or None: step_files(...).writes (see there for the rules)."""
    return step_files(ident, params, doc, inputs, base).writes


# FilmCraft 0.21.0 commands the word rules above misjudge, read from `filmcraft-cli commands --json`:
# these write files whatever their params say (export.queue.add reads as "add"; tts.create and the rest
# write into a folder of their own when none is given)...
FC_WRITES = {
    "export.queue.add": "it queues an export to a file (start=true writes it)",
    "file.projectManager": "it copies or transcodes the media into another folder",
    "media.createProxies": "it writes proxy files",
    "clip.extractAudio": "it writes the clips' sound as new files",
    "audio.voiceover.stop": "it writes the recording to a file",
    "tts.create": "it writes the narration to a file (use a voice line instead)",
}
# ...these write a file when this param is given at all ("narration" counts, not only "a/b.wav")...
FC_WRITE_PARAMS = {"tts.preview": "path", "graphics.template.thumbnail": "path", "lumetri.presetThumbnails": "path",
                   "media.makeOffline": "deleteFiles"}
# ...these only read the files they name (a LUT, a template to install, a folder to look in)...
FC_READS = {"lumetri.setLook", "lumetri.setInputLut", "graphics.template.install", "media.reconnectFullRes",
            "media.search", "mediaBrowser.navigate", "mediaBrowser.select", "mediaBrowser.favorite"}
# ...and these keep what they save inside the app (a view preset, an arrangement in a bin, preview audio).
FC_IN_APP = {"project.viewPreset.saveAs", "project.freeform.saveArrangement", "sequence.renderAudio"}


def fc_step_files(ident: str, params, doc=None, inputs=(), base: Path | None = None) -> StepFiles:
    """step_files() with FilmCraft's own exceptions (FC_WRITES, FC_WRITE_PARAMS, FC_READS, FC_IN_APP)."""
    p = params if isinstance(params, dict) else {}
    if ident in FC_WRITES:
        return StepFiles(FC_WRITES[ident], [])
    key = FC_WRITE_PARAMS.get(ident)
    if key and p.get(key) not in (None, False, ""):
        what = "deletes the media files on disk" if key == "deleteFiles" else "is where it writes a file"
        return StepFiles(f"{key}={json.dumps(p[key]) if not isinstance(p[key], str) else p[key]} {what}", [])
    if ident in FC_IN_APP:
        return StepFiles(None, [])
    if ident in FC_READS:
        doc = (doc or "") + " (reads it)"
    return step_files(ident, p, doc, inputs, base)


def check_steps(spec: dict, chk: Problems, inputs: list | None = None, base: Path | None = None) -> None:
    """Each raw step: its id and param names against FilmCraft's command list, its $names, and the files it
    touches: a step that may write or change a file is refused (fc_step_files); the existing files a reading
    step names are added to `inputs`."""
    inputs = [] if inputs is None else inputs
    cmds = {c["id"]: c for c in json.loads(cli("commands", "--json"))}
    names = ({f"$clip{i}" for i in range(1, len(spec["clips"]) + 1)}
             | {f"$audio{i}" for i, c in enumerate(spec["clips"], 1) if c.get("kind") == "video" and not c["mute"]}
             | {f"$music{i}" for i in range(1, len(spec["music"]) + 1)}
             | {f"$text{i}" for i in range(1, len(spec["text"]) + 1)}
             | {f"$overlay{i}" for i in range(1, len(spec["overlays"]) + 1)}
             | {f"$voice{i}" for i in range(1, len(spec["voices"]) + 1)})
    for s in spec["steps"]:
        where, ident = s["_where"], s["id"]
        if ident not in cmds:
            hint = did_you_mean(ident, cmds)
            if any(w in ident.lower() for w in ("export", "save", "render")):
                hint = "; the name you give make (OUT.mp4, ...) decides how it is saved: leave this step out"
            chk.add(where, f'no command "{ident}"{hint or "; look it up with: fc.py find WORD"}')
            continue
        files = fc_step_files(ident, s["params"], cmds[ident].get("params"), inputs, base)
        if files.writes:
            chk.add(where, f'leave out "{ident}": {files.writes}; only OUT is saved, and no other file is changed')
            continue
        inputs.extend(f for f in files.reads if f not in inputs)
        allowed = set(re.findall(r'"([A-Za-z_]\w*)"\s*:', cmds[ident].get("params") or ""))
        if allowed and isinstance(s["params"], dict):
            for k in sorted(set(s["params"]) - allowed):
                chk.add(where, f'{ident} has no parameter "{k}"{did_you_mean(k, allowed)} '
                               f"(see: fc.py params {ident})")
        for ref in sorted(set(re.findall(r"\$[a-z]+\d+", json.dumps(s["params"])))):
            if ref not in names:
                chk.add(where, f"{ref} is not a name here; there are {', '.join(sorted(names)) or 'none'}")


def report(chk: Problems, then: str) -> None:
    if chk.items:
        print(f"FAILED: {len(chk.items)} problem(s) in the plan:")
        line = lambda p: int(m.group(1)) if (m := re.match(r"line (\d+):", p)) else 0  # noqa: E731
        for p in sorted(chk.items, key=line):
            print("  " + p)
        print(f"nothing was {then}; fix these in the plan file and run again. Never write code to repair a plan.")
        sys.exit(1)


def say(msg: str) -> None:
    print("ok  " + msg)


class Build:
    """Builds a checked plan as the active sequence, keeping every clip id it makes."""

    def __init__(self, eng, spec: dict) -> None:
        self.eng, self.spec = eng, spec
        self.ids: dict[str, int] = {}       # $clip1 ... for steps
        self.parts: dict[tuple, dict] = {}  # ("clip", 1) -> {"video": [ids], "audio": [ids]}
        self.spans: dict[tuple, tuple] = {}  # ("clip", 1) -> (start, end) on the timeline, seconds
        self.geom: dict[int, tuple] = {}     # clip id -> (scale %, [x, y] centre, source w, source h) at its start

    def run(self, cmd: str, params: dict, where: str):
        try:
            return self.eng.run(cmd, params)
        except Failed as e:
            raise Failed(f"{where}: {e}")

    def build(self) -> None:
        spec = self.spec
        self.sequence()
        blur = any(c["fit"] == "blur" for c in spec["clips"])
        self.fg_track = "V2" if blur else None
        first_over = 3 if blur else 2
        self.over_tracks = [f"V{first_over + i}" for i in range(len(spec["overlays"]))]
        text_tracks = self.text_tracks(first_over + len(spec["overlays"]))
        self.music_tracks = [f"A{2 + i}" for i in range(len(spec["music"]))]
        self.voice_tracks = [f"A{2 + len(spec['music']) + i}" for i in range(len(spec["voices"]))]
        need_v, need_a = max(3, first_over - 1 + len(spec["overlays"]) + max(text_tracks or [0]) + 1), \
            1 + len(spec["music"]) + len(spec["voices"])
        if need_v > 3 or need_a > 3:
            self.run("sequence.addTracks", {"video": max(0, need_v - 3), "audio": max(0, need_a - 3)}, "tracks")
        self.clips()
        self.joins()
        self.overlays()
        self.music()
        self.voices()
        self.duck()
        self.texts(text_tracks)
        self.grades()
        self.effects()
        self.subtitles()
        self.steps()

    def sequence(self) -> None:
        spec = self.spec
        w, h = spec["size"] or (None, None)
        fps = spec["fps"]
        first = next((c for c in spec["clips"] if c["kind"] == "video"), None)
        if first and (w is None or fps is None):
            props = self.eng.run("file.mediaPropertiesFile", {"path": str(first["path"])}).get("video") or {}
            w, h = (w, h) if w else (props.get("width"), props.get("height"))
            rate = props.get("frameRate") or 0
            fps = fps or (rate if 10 <= rate <= 120 else None)  # a GIF can claim 1 fps
        self.w, self.h, self.fps = w or 1920, h or 1080, fps or 30
        self.eng.run("file.newSequence", {"name": "Main", "width": self.w, "height": self.h, "fps": self.fps})
        say(f"sequence {self.w}x{self.h}, {fmt(self.fps)} fps")

    def text_tracks(self, first: int) -> list[int]:
        """A video track for each text line (0-based index, as graphics.newText wants), reusing a track once
        the text on it has ended, so overlapping texts stack instead of replacing each other."""
        ends: list[float] = []
        out = []
        for x in self.spec["text"]:
            free = next((i for i, e in enumerate(ends) if e <= x["at"] + 1e-6), None)
            if free is None:
                ends.append(0)
                free = len(ends) - 1
            ends[free] = x["at"] + x["for"]
            out.append(first - 1 + free)
        return out

    def size_of(self, path: Path) -> tuple[int, int]:
        v = self.eng.run("file.mediaPropertiesFile", {"path": str(path)}).get("video") or {}
        return v.get("width") or self.w, v.get("height") or self.h

    def frame(self) -> float:
        return 1 / self.fps

    def key(self, clip: int, effect, param: str, a, b, start: float, end: float, where: str) -> None:
        """A parameter: fixed (a == b) or animated from a at start to b at end (timeline seconds)."""
        if a == b:
            self.run("effects.setParam", {"clip": clip, "effect": effect, "param": param, "value": a}, where)
            return
        for t, v in ((start, a), (max(start, end - self.frame()), b)):
            self.run("effects.setParam", {"clip": clip, "effect": effect, "param": param, "value": v,
                                          "time": round(t * TICKS), "keyframe": True}, where)

    def place(self, c: dict, track: str, t: float, audio: bool) -> list[int]:
        params = {"item": c["item"], "track": track, "seconds": round(t, 6), "duration": {"seconds": c["dur"]},
                  "audio": audio}
        if c["kind"] != "still":
            params["sourceIn"] = {"seconds": c["start"]}
        return self.run("timeline.place", params, c["where"])["clips"]

    def clips(self) -> None:
        spec, t = self.spec, 0.0
        self.placed = []
        for i, c in enumerate(spec["clips"], 1):
            where = c["where"]
            got = self.place(c, "V1", t, not c["mute"])
            vid, aud = got[0], got[1] if len(got) > 1 else None
            fg = self.place(c, self.fg_track, t, False)[0] if c["fit"] == "blur" else None
            mode = {"fit": "clip.fitToFrame", "fill": "clip.fillFrame", "blur": "clip.fillFrame"}.get(c["fit"])
            base = 100.0
            if mode:
                base = self.run(mode, {"clips": [vid]}, where)["clips"][0]["scale"]
            if fg:
                self.run("clip.fitToFrame", {"clips": [fg]}, where)
                self.run("effects.apply", {"clips": [vid], "effect": "Gaussian Blur"}, where)
                self.run("effects.setParam", {"clip": vid, "effect": "gaussian_blur", "param": "blurriness",
                                              "value": round(max(self.w, self.h) / 20)}, where)
                self.run("effects.apply", {"clips": [vid], "effect": "Brightness & Contrast"}, where)
                self.run("effects.setParam", {"clip": vid, "effect": "brightness_contrast", "param": "brightness",
                                              "value": -25}, where)
            if c["speed"] != 100 or c["reverse"]:
                self.run("clip.speedDuration", {"clips": [vid] + ([fg] if fg else []), "speed": c["speed"],
                                                "reverse": c["reverse"], "ripple": True}, where)
            if aud and c["volume"] is not None:
                self.run("clip.audioGain", {"clips": [aud], "mode": "set", "db": c["volume"]}, where)
            end = clip_end(self.eng, vid)
            main = fg or vid
            if fg:
                base = self.run("clip.fitToFrame", {"clips": [fg]}, where)["clips"][0]["scale"]
            sw, sh = self.size_of(c["path"])
            self.geom[main] = (base, [self.w / 2, self.h / 2], sw, sh)
            if c["zoom"] or c["pan"]:
                self.geom[main] = self.motion(c, main, base, t, end)
            if c["rotate"]:
                self.run("effects.setParam", {"clip": main, "effect": "motion", "param": "rotation",
                                              "value": c["rotate"]}, where)
            if c["flip"]:
                self.run("effects.apply", {"clips": [main], "effect": f"{c['flip'].title()} Flip"}, where)
            vids = [vid] + ([fg] if fg else [])
            if c["freeze"]:
                hold = self.run("clip.insertFrameHoldSegment", {"clip": vid, "time": round((end - self.frame()) * TICKS),
                                                                 "seconds": c["freeze"]}, where)
                vids.append(hold["clip"])
                self.geom[hold["clip"]] = self.geom[main]
                end = clip_end(self.eng, hold["clip"])
            self.ids[f"$clip{i}"] = main
            if aud:
                self.ids[f"$audio{i}"] = aud
            self.parts[("clip", i)] = {"video": vids, "audio": [aud] if aud else [], "main": main}
            self.spans[("clip", i)] = (t, end)
            extras = [f"{'reversed' if c['reverse'] else ''}", f"frozen {fmt(c['freeze'])} s" if c["freeze"] else "",
                      "no sound" if c["mute"] else "", "fit=blur" if c["fit"] == "blur" else ""]
            extras = ", ".join(x for x in extras if x)
            say(f"{where} {c['path'].name}"
                + ("" if c["kind"] == "still" else f" {fmt(round(c['start'], 3))}-{fmt(round(c['start'] + c['dur'], 3))} s")
                + f" -> {fmt(round(t, 3))}-{fmt(round(end, 3))} s" + (f" ({extras})" if extras else ""))
            self.placed.append((vid, aud, fg, c))
            t = end
        self.total = t

    def motion(self, c: dict, clip: int, base: float, start: float, end: float) -> tuple:
        """zoom (percent of the fitted size, maybe animated) and pan (move across the zoomed picture);
        returns the clip's geometry at its start."""
        za, zb = c["zoom"] or (120.0, 120.0)
        self.key(clip, "motion", "scale", base * za / 100, base * zb / 100, start, end, c["where"])
        sw, sh = self.size_of(c["path"])
        if not c["pan"]:
            return base * za / 100, [self.w / 2, self.h / 2], sw, sh
        cx, cy = self.w / 2, self.h / 2

        def edge(z: float, sign: int) -> list[float]:
            """Where the picture's centre goes at zoom z to show one edge of it (sign -1: its left/top)."""
            mx = max(0.0, (sw * base / 100 * z / 100 - self.w) / 2)
            my = max(0.0, (sh * base / 100 * z / 100 - self.h) / 2)
            return [cx - sign * mx, cy] if c["pan"] in ("left", "right") else [cx, cy - sign * my]
        # pan=right: the view travels right, so it starts on the picture's left edge (and down: from the top)
        first = 1 if c["pan"] in ("left", "up") else -1
        a, b = edge(za, first), edge(zb, -first)
        if a == b:
            print(f"warning: {c['where']}: pan has no room to move: add zoom=130")
            return base * za / 100, a, sw, sh
        self.key(clip, "motion", "position", a, b, start, end, c["where"])
        return base * za / 100, a, sw, sh

    def joins(self) -> None:
        spec, fps = self.spec, self.fps
        chosen: dict[int, dict] = {}
        if spec["dissolve"]:
            for j in range(1, len(self.placed)):
                chosen[j] = {"name": "Cross Dissolve", "for": spec["dissolve"], "values": {}, "where": "dissolve"}
        for tr in spec["transitions"]:
            for j in tr["after"]:
                chosen[j] = {"name": tr["fx"]["name"], "for": tr["for"], "values": tr["values"], "where": tr["where"]}
        for j, tr in sorted(chosen.items()):
            vid, _, fg, _ = self.placed[j - 1]
            nfg = self.placed[j][2]
            params = {"effect": tr["name"], "frames": max(1, round(tr["for"] * fps)), "edge": "out",
                      "align": "center"}
            if tr["values"]:
                params["params"] = tr["values"]
            self.run("sequence.applyVideoTransition", {"clip": vid, **params}, tr["where"])
            if fg and nfg:
                self.run("sequence.applyVideoTransition", {"clip": fg, **params}, tr["where"])
        for tr in spec["transitions"]:
            say(f"{tr['where']} {tr['fx']['name']} {fmt(tr['for'])} s after clip(s) "
                f"{', '.join(map(str, tr['after'])) or 'none'}")
        if spec["dissolve"] and len(self.placed) > 1:
            say(f"dissolve {fmt(spec['dissolve'])} s between clips")
        if spec["fade"]:
            frames = max(1, round(spec["fade"] * fps))
            for (vid, aud, fg, _), edge in ((self.placed[0], "in"), (self.placed[-1], "out")):
                for v in [vid] + ([fg] if fg else []):
                    self.run("sequence.applyVideoTransition", {"clip": v, "effect": "Dip to Black", "frames": frames,
                                                               "edge": edge}, "fade")
                if aud:
                    self.run("sequence.applyAudioTransition", {"clip": aud, "effect": "Constant Power",
                                                               "frames": frames, "edge": edge}, "fade")
            say(f"fade from black and to black, {fmt(spec['fade'])} s")

    def overlays(self) -> None:
        for i, (o, track) in enumerate(zip(self.spec["overlays"], self.over_tracks), 1):
            where = o["where"]
            dur = min(o["dur"], self.total - o["at"])
            got = self.place(dict(o, dur=dur), track, o["at"], o["volume"] is not None)
            vid, aud = got[0], got[1] if len(got) > 1 else None
            # size: percent of the picture's width, but never taller than the picture
            sw, sh = self.size_of(o["path"])
            scale = 100 * min(self.w * o["size"] / 100 / sw, self.h / sh)
            self.run("effects.setParam", {"clip": vid, "effect": "motion", "param": "scale", "value": scale}, where)
            ow, oh = sw * scale / 100, sh * scale / 100
            cell = PLACES[o["pos"]]
            if cell:
                m = min(self.w, self.h) * 0.04
                xs = (m + ow / 2, self.w / 2, self.w - m - ow / 2)
                ys = (m + oh / 2, self.h / 2, self.h - m - oh / 2)
                self.run("effects.setParam", {"clip": vid, "effect": "motion", "param": "position",
                                              "value": [round(xs[cell[0]], 1), round(ys[cell[1]], 1)]}, where)
            if o["rotate"]:
                self.run("effects.setParam", {"clip": vid, "effect": "motion", "param": "rotation",
                                              "value": o["rotate"]}, where)
            if o["key"] in ("black", "white"):
                o["blend"] = o["blend"] or ("Screen" if o["key"] == "black" else "Multiply")
            elif o["key"]:
                self.run("effects.apply", {"clips": [vid], "effect": "Ultra Key"}, where)
                self.run("effects.setParam", {"clip": vid, "effect": "ultra_key", "param": "key_color",
                                              "value": KEYS.get(o["key"], o["key"])}, where)
            if o["opacity"] is not None:
                self.run("effects.setParam", {"clip": vid, "effect": "opacity", "param": "opacity",
                                              "value": o["opacity"]}, where)
            if o["blend"]:
                self.run("effects.setParam", {"clip": vid, "effect": "opacity", "param": "blend",
                                              "value": o["blend"]}, where)
            if aud is not None:
                self.run("clip.audioGain", {"clips": [aud], "mode": "set", "db": o["volume"]}, where)
            self.geom[vid] = (scale, [round(xs[cell[0]], 1), round(ys[cell[1]], 1)] if cell else
                              [self.w / 2, self.h / 2], sw, sh)
            self.ids[f"$overlay{i}"] = vid
            self.parts[("overlay", i)] = {"video": [vid], "audio": [aud] if aud else [], "main": vid}
            self.spans[("overlay", i)] = (o["at"], o["at"] + dur)
            say(f"{where} {o['path'].name} {fmt(round(o['at'], 3))}-{fmt(round(o['at'] + dur, 3))} s, {o['pos']}, "
                f"{fmt(round(ow))}x{fmt(round(oh))}" + (f", key {o['key']}" if o["key"] else ""))

    def music(self) -> None:
        for i, (m, track) in enumerate(zip(self.spec["music"], self.music_tracks), 1):
            dur = min(secs_of(self.eng, m["item"]) - m["from"], self.total - m["at"])
            got = self.run("timeline.place", {"item": m["item"], "track": track, "seconds": m["at"],
                                              "sourceIn": {"seconds": m["from"]}, "duration": {"seconds": dur},
                                              "video": False}, m["where"])["clips"]
            self.ids[f"$music{i}"] = got[0]
            self.parts[("music", i)] = {"video": [], "audio": got, "main": got[0]}
            self.spans[("music", i)] = (m["at"], m["at"] + dur)
            if m["volume"] is not None:
                self.run("clip.audioGain", {"clips": got, "mode": "set", "db": m["volume"]}, m["where"])
            if m["fade"]:
                self.run("sequence.applyAudioTransition", {"clip": got[0], "effect": "Constant Power",
                                                           "frames": max(1, round(m["fade"] * self.fps)),
                                                           "edge": "out"}, m["where"])
            say(f"{m['where']} {m['path'].name} {fmt(round(m['from'], 3))}-{fmt(round(m['from'] + dur, 3))} s -> "
                f"{fmt(round(m['at'], 3))}-{fmt(round(m['at'] + dur, 3))} s")

    def voices(self) -> None:
        if self.spec["voices"]:
            NARRATION.mkdir(parents=True, exist_ok=True)
        for i, (v, track) in enumerate(zip(self.spec["voices"], self.voice_tracks), 1):
            params = {"text": v["text"], "voice": v["voice"], "pitch": v["pitch"], "time": round(v["at"] * TICKS),
                      "track": track, "dir": str(NARRATION)}
            if v["pace"]:
                params["pace"] = v["pace"]
            got = self.run("tts.create", params, v["where"])
            end = v["at"] + secs(got["duration"])
            if v["volume"] is not None:
                self.run("clip.audioGain", {"clips": [got["clip"]], "mode": "set", "db": v["volume"]}, v["where"])
            self.ids[f"$voice{i}"] = got["clip"]
            self.parts[("voice", i)] = {"video": [], "audio": [got["clip"]], "main": got["clip"]}
            self.spans[("voice", i)] = (v["at"], end)
            say(f"{v['where']} voice {v['voice']} {v['text'][:40]!r} {fmt(round(v['at'], 2))}-{fmt(round(end, 2))} s"
                + (" (runs past the end of the video: it is cut there)" if end > self.total + 0.05 else ""))

    def duck(self) -> None:
        ducked = [self.parts[("music", i)]["main"] for i, m in enumerate(self.spec["music"], 1) if m["duck"]]
        if not ducked:
            return
        speech = [self.parts[("voice", i)]["main"] for i in range(1, len(self.spec["voices"]) + 1)]
        speech += [a for (_, a, _, c) in self.placed if a]
        if not speech:
            print("warning: duck=true but nothing speaks (no voice lines, every clip muted): the music stays as is")
            return
        self.run("essentialSound.setType", {"clips": speech, "type": "dialogue"}, "duck")
        self.run("essentialSound.setType", {"clips": ducked, "type": "music"}, "duck")
        got = self.run("essentialSound.generateDucking", {"clips": ducked}, "duck")
        regions = sum(len(c.get("regions") or []) for c in got.get("clips", []))
        say(f"music ducked under speech: {regions} quieter part(s)")

    def texts(self, tracks: list[int]) -> None:
        w, h = self.w, self.h
        for i, (x, track) in enumerate(zip(self.spec["text"], tracks), 1):
            dur = min(x["for"], self.total - x["at"])
            asked = size = x["size"] or round(min(w, h) / 12)
            new = {"text": x["text"], "size": size, "seconds": dur, "time": round(x["at"] * TICKS), "track": track}
            got = self.run("graphics.newText", new, x["where"])
            # Text doesn't wrap: measure it and shrink it until it fits inside the frame.
            for _ in range(4):
                ys = {"top": h * 0.08 + size, "middle": h / 2 + size * 0.35, "bottom": h * 0.92}
                props = {"size": size, "align": "center", "position": [w / 2, ys[x["pos"]]],
                         "fill_color": x["color"], "font_style": "Bold", "stroke": True,
                         "stroke_width": max(2, round(size / 14)), "stroke_color": "#000000"}
                if x["font"]:
                    props["font"] = x["font"]
                    styles = fonts().get(x["font"], [])
                    props["font_style"] = "Bold" if "Bold" in styles else (styles or ["Regular"])[0]
                if x["box"]:
                    props.update(background=True, stroke=False)
                self.run("graphics.set", {"clip": got["clip"], "layer": 0, "props": props}, x["where"])
                width = text_width(self.eng, got["clip"])
                if width <= w * 0.92 or size <= 8:
                    break
                size = max(8, int(size * w * 0.9 / width))
            for edge in ("in", "out"):
                fx = x.get(edge + "_fx")
                if fx:
                    secs_ = min(dur / 3, 1.0 if fx["id"] == "typewriter" else 0.4)
                    self.run("sequence.applyVideoTransition", {"clip": got["clip"], "effect": fx["name"],
                                                               "frames": max(1, round(secs_ * self.fps)),
                                                               "edge": edge}, x["where"])
            self.ids[f"$text{i}"] = got["clip"]
            self.parts[("text", i)] = {"video": [got["clip"]], "audio": [], "main": got["clip"]}
            self.spans[("text", i)] = (x["at"], x["at"] + dur)
            anim = " ".join(f"{e}={x[e]}" for e in ("in", "out") if x[e])
            say(f"{x['where']} {x['text'][:40]!r} {fmt(round(x['at'], 3))}-{fmt(round(x['at'] + dur, 3))} s, {x['pos']}"
                + (f", {anim}" if anim else "")
                + (f" (size {fmt(asked)} was wider than the picture: made it {size})" if size != asked else ""))

    def grades(self) -> None:
        for g in self.spec["grades"]:
            clips = [v for t in g["on"] for v in self.parts[t]["video"]]
            self.run("lumetri.applyPreset", {"name": g["preset"], "clips": clips}, g["where"])
            say(f"{g['where']} look {g['preset']!r} on {names_of(g['on'])}")

    def effects(self) -> None:
        for e in self.spec["effects"]:
            side = "audio" if e["audio"] else "video"
            notes = []
            for t in e["on"]:
                clips = self.parts[t][side]
                if e["area"]:  # only the clips whose geometry is known: not a blurred background
                    clips = [c for c in clips if c in self.geom]
                for clip in clips:
                    got = self.run("effects.apply", {"clips": [clip], "effect": e["fx"]["name"]}, e["where"])
                    index = got["applied"][0]["index"]
                    start, end = self.spans[t]
                    for k, v in e["values"].items():
                        a, b = (v[1], v[2]) if isinstance(v, tuple) else (v, v)
                        self.key(clip, index, k, a, b, start, end, e["where"])
                    if e["area"]:
                        notes.append(self.mask(e, clip, index))
            say(f"{e['where']} {e['fx']['name']} on {names_of(e['on'])}"
                + "".join(f" {k}={v[1]:g}-{v[2]:g}" if isinstance(v, tuple) else f" {k}={json.dumps(v)}"
                          for k, v in e["values"].items())
                + (f", area {','.join(fmt(x) for x in e['area'])}" if e["area"] else "")
                + "".join(n for n in notes if n))

    def mask(self, e: dict, clip: int, index: int) -> str:
        """Limit an effect to area=X,Y,W,H (picture pixels), maybe inverted, maybe following the subject.
        Masks live in the clip's source pixels, so the area is mapped through the clip's scale and centre."""
        scale, (px, py), sw, sh = self.geom[clip]
        x, y, w, h = e["area"]
        k = scale / 100
        center = [round((x + w / 2 - px) / k + sw / 2, 1), round((y + h / 2 - py) / k + sh / 2, 1)]
        got = self.run("masks.add", {"clip": clip, "effect": index, "shape": e["shape"], "center": center,
                                     "size": [round(w / k, 1), round(h / k, 1)]}, e["where"])
        if e["invert"]:
            self.run("masks.set", {"clip": clip, "effect": index, "mask": got["mask"], "inverted": True}, e["where"])
        if not e["follow"]:
            return ""
        st = self.run("masks.track", {"clip": clip, "effect": index, "mask": got["mask"], "direction": "forward",
                                      "wait": True}, e["where"]).get("status") or {}
        err = (st.get("result") or {}).get("error")
        if err:
            print(f"warning: {e['where']}: follow {err}; the area stays where the tracking stopped. Try a "
                  "bigger area around something with detail (a face, a sign)")
        return f", followed {st.get('done', '?')} of {st.get('total', '?')} frames"

    def subtitles(self) -> None:
        for s in self.spec["subtitles"]:
            got = self.run("captions.import", {"path": str(s["path"])}, s["where"])
            style = {"track": got["track"]}
            size = s["size"] and round(s["size"] * 1080 / self.h, 1)  # FilmCraft sizes subtitles for 1080 lines
            for k, v in (("size", size), ("color", s["color"]), ("font", s["font"]), ("anchor", s["pos"]),
                         ("background", s["box"])):
                if v is not None:
                    style[k] = v
            if len(style) > 1:
                self.run("captions.setStyle", style, s["where"])
            say(f"{s['where']} {s['path'].name}: {got['captions']} subtitle(s), burned into the picture")

    def steps(self) -> None:
        for s in self.spec["steps"]:
            try:
                r = self.eng.run(s["id"], fill(s["params"], self.ids))
            except Failed as e:
                raise Failed(f"{s['_where']} {s['id']}: {e}")
            res = json.dumps(r)
            say(f"{s['_where']} {s['id']}" + ("" if res == "null" else f" {res[:150]}"))


def names_of(on: list[tuple[str, int]]) -> str:
    return ", ".join(f"{k} {n}" for k, n in on)


def build(eng, spec: dict) -> None:
    Build(eng, spec).build()


def text_width(eng, clip: int) -> float:
    """Width in pixels of a text clip's first layer (0 when FilmCraft doesn't say)."""
    layers = (eng.run("graphics.list", {"clip": clip}) or {}).get("layers") or [{}]
    b = layers[0].get("localBounds")
    return (b[2] - b[0]) * layers[0].get("scale", 100) / 100 if b else 0.0


def secs_of(eng, item: int) -> float:
    return kinds(eng)[item][1]


def fill(v, ids: dict):
    """Swap "$clip1" and friends for the ids they stand for (checked before the build)."""
    if isinstance(v, str) and v in ids:
        return ids[v]
    if isinstance(v, list):
        return [fill(x, ids) for x in v]
    if isinstance(v, dict):
        return {k: fill(x, ids) for k, x in v.items()}
    return v


def clip_end(eng, clip: int) -> float:
    seq = eng.run("sequence.inspect", {})
    for tr in seq["video"] + seq["audio"]:
        for it in tr["items"]:
            if it["clip"] == clip:
                return secs(it["end"])
    raise Failed(f"clip {clip} is not in the sequence")


def save_out(eng, dst: Path, extra: dict, spec: dict | None = None) -> None:
    ext = dst.suffix.lower()
    spec = spec or {}
    if ext == ".fcproj":
        eng.run("file.saveAs", {"path": str(dst)})
        print(f"saved {dst}")
        return
    params = {"path": str(dst), "wait": True}
    if ext == ".gif":
        st = eng.run("sequence.inspect", {})["settings"]
        fr = st["frame_rate"]
        params.update(format="gif", scale=min(1.0, 480 / max(st["width"], st["height"])),  # GIFs get big fast
                      fps=min(15.0, fr["num"] / fr["den"]))
    elif ext == ".mp4" and spec.get("quality"):
        params["preset"] = QUALITY[spec["quality"]]
    else:
        params["preset"] = PRESETS[ext]
    if spec.get("subtitles") and ext in (".mp4", ".mov", ".gif"):
        params["burnCaptions"] = True
    if spec.get("loudness") is not None and ext != ".gif":
        params["loudnessLufs"] = spec["loudness"]
    params.update(extra)
    tmp = part_name(dst)
    params["path"] = str(tmp)
    started = time.time()
    try:
        r = eng.run("file.exportMedia", params)
    except BaseException:  # Failed, or the app stopped for taking too long (SystemExit)
        tmp.unlink(missing_ok=True)
        raise
    for w in r.get("warnings") or []:
        print(f"warning: {w}")
    if r.get("offlineMedia"):
        tmp.unlink(missing_ok=True)
        raise Failed(f"export drew missing media: {r['offlineMedia']}")
    res = r.get("result") or {}
    wrote = Path(res.get("path") or tmp)
    if not wrote.exists():
        raise Failed("the export reported success but wrote no file")
    if wrote != tmp:
        wrote.unlink()
        raise Failed(f"FilmCraft renamed the file to {wrote.name}; use an extension it keeps, like .mp4")
    tmp.replace(dst)
    print(f"saved {dst} ({res.get('frames', '?')} frames, {res.get('bytes', dst.stat().st_size) // 1024} KB, "
          f"{time.time() - started:.0f} s to export)")


def out_path(out: str, app_writes: bool = True) -> Path:
    """Where OUT goes (its folder must exist; the FilmCraft Flatpak writes only in home and /tmp, any
    other install wherever you can). It is checked against the inputs and for an existing file by
    guard_outputs(), once the inputs are known."""
    dst = Path(out).expanduser().resolve()
    if not dst.parent.is_dir():
        fail(f"no such folder: {dst.parent}")
    if app_writes and not lite.in_sandbox(dst.parent):
        fail(f"{dst.parent} is outside your home folder and /tmp, where FilmCraft can't write")
    return dst


def part_name(dst: Path) -> Path:
    """The hidden name an export is written to, renamed to OUT on success."""
    return dst.with_name(f".{dst.stem}.part{dst.suffix}")


def same_file(a: Path, b: Path) -> bool:
    return a == b or (a.exists() and b.exists() and os.path.samefile(a, b))


def refuse_inputs(targets, inputs) -> None:
    """No file the job writes may be one it reads, even with --replace."""
    ins = [Path(p).expanduser().resolve() for p in inputs]
    for t in targets:
        t = Path(t).expanduser().resolve()
        if any(same_file(t, i) for i in ins):
            fail(f"{t} is one of the input files: pick a new name, inputs are never overwritten")


def guard_outputs(targets, inputs) -> None:
    """EVERY file a job writes (OUT and an export's hidden .part name), checked before anything is
    written: none may be an input (the plan, its media, a project and the footage it uses), even with
    --replace; then an existing OUT is refused unless --replace."""
    targets = [Path(t).expanduser().resolve() for t in targets]
    refuse_inputs([*targets, *(part_name(t) for t in targets)], inputs)
    for t in targets:
        if (t.is_file() or (t.is_dir() and any(t.iterdir()))) and not REPLACE:
            fail(f"{t} already exists: pick a new name (or add --replace to replace it)")


def project_media(eng, proj: Path | None = None) -> list[Path]:
    """Every file the open project reads: FilmCraft's own list (media and proxies), and, for a project
    file, every path stored in it (relative ones are next to the project)."""
    found: list[Path] = []
    try:
        for m in eng.run("media.status", {}) or []:
            for v in (m.get("path"), (m.get("proxy") or {}).get("path") if isinstance(m.get("proxy"), dict)
                      else m.get("proxy")):
                if isinstance(v, str) and v:
                    found.append(Path(v))
    except Failed:
        pass
    if proj:
        def walk(x, key=""):
            if isinstance(x, dict):
                for k, v in x.items():
                    walk(v, k)
            elif isinstance(x, list):
                for v in x:
                    walk(v, key)
            elif isinstance(x, str) and x and key.lower().endswith("path"):
                p = Path(os.path.expanduser(x))
                found.append(p if p.is_absolute() else proj.parent / p)
        try:
            walk(json.loads(proj.read_text()))
        except (OSError, UnicodeDecodeError, ValueError):
            pass
    return found


def video_out(out: str) -> Path:
    dst = Path(out).expanduser()
    ext = dst.suffix.lower()
    if ext not in PRESETS and ext not in (".gif", ".fcproj"):
        fail(f"can't save {ext or 'a file without an extension'}: use {OUT_KINDS} "
             "(.mov is ProRes, for editing; .mp4 for everything else)")
    return out_path(out)


def plan_file(arg: str) -> list[Path]:
    """The plan itself, when it was given as a file (read_plan's rule)."""
    p = Path(arg).expanduser()
    return [p] if not arg.lstrip().startswith("{") and "\n" not in arg and os.path.isfile(p) else []


def plan_inputs(spec: dict, base: Path) -> list[Path]:
    """Every file the plan reads: its media lines, and any existing file named in a step's settings."""
    found = [e["path"] for k in ("clips", "music", "overlays", "subtitles") for e in spec[k]]

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, str) and v and len(v) < 4096 and not v.startswith("$"):
            p = Path(os.path.expanduser(v))
            for c in ([p] if p.is_absolute() else [base / p, Path.cwd() / p]):
                try:
                    if c.is_file():
                        found.append(c)
                except OSError:
                    pass
    for s in spec["steps"]:
        walk(s["params"])
    return found


def cmd_make(plan_arg: str, out: str) -> None:
    plan, base, chk = read_plan(plan_arg)
    spec = prepare(plan, base, chk)
    dst = video_out(out)
    inputs = [*plan_file(plan_arg), *plan_inputs(spec, base)]
    guard_outputs([dst], inputs)
    eng = Headless()
    check_media(eng, spec, chk)
    report(chk, "saved")
    refuse_inputs([dst, part_name(dst)], spec["step_reads"])  # files the steps read (plan_inputs has most)
    try:
        build(eng, spec)
        refuse_inputs([dst, part_name(dst)], project_media(eng))  # what the built project reads, steps too
        save_out(eng, dst, spec["export"], spec)
    except Failed as e:
        print(f"FAILED: {e}")
        print("nothing was saved; fix the plan and run make again")
        sys.exit(1)


def cmd_export(src: str, out: str) -> None:
    try:
        p = resolve(src, Path.cwd(), "export")
    except Failed as e:
        fail(str(e))
    if not is_project(p):
        fail('export takes a .fcproj project; to cut a video use make with a plan')
    dst = video_out(out)
    eng = Headless()
    try:
        eng.run("file.open", {"path": str(p)})
        guard_outputs([dst], [p, *project_media(eng, p)])  # never the footage the project cuts from
        save_out(eng, dst, {})
    except Failed as e:
        fail(str(e))


# ---------- looking things up ----------

def cmd_find(word: str) -> None:
    cmds = json.loads(cli("commands", "--json"))
    w = word.lower()
    hits = [c for c in cmds if w in c["id"].lower() or w in (c.get("label") or "").lower()]
    if not hits:
        fail(f"no command matches {word!r}; try a shorter word")
    for c in hits[:40]:
        print(f"{c['id']}  ({(c.get('label') or '').rstrip('…')})")
    if len(hits) > 40:
        print(f"... and {len(hits) - 40} more: use a longer word")


def cmd_params(ident: str) -> None:
    for c in json.loads(cli("commands", "--json")):
        if c["id"] == ident:
            print(c["params"])
            return
    fail(f"no command {ident!r}; use: fc.py find WORD")


def cmd_effects(word: str) -> None:
    effects = catalog()
    w = word.lower()
    exact = [e for e in effects if w in (e["name"].lower(), e["id"])]
    if exact:
        for e in exact:
            describe_effect(e)
        return
    hits = [e for e in effects if w in e["name"].lower() or w in e["id"] or w in (e.get("path") or "").lower()]
    if not hits:
        fail(f"no effect matches {word!r}; try a shorter word")
    for e in hits[:40]:
        print(f"{e['name']}  ({KIND_NAMES.get(e['kind'], e['kind'])}; settings: "
              f"{', '.join(p['id'] for p in e.get('paramInfo') or []) or '-'})")
    if len(hits) > 40:
        print(f"... and {len(hits) - 40} more: use a longer word")


KIND_NAMES = {"Video": "video effect", "Audio": "sound effect", "VideoTransition": "video transition",
              "AudioTransition": "sound transition"}


def describe_effect(e: dict) -> None:
    """One effect's settings with types, ranges and choices: what an effect or transition line may set."""
    print(f"{e['name']} ({KIND_NAMES.get(e['kind'], e['kind'])})")
    for p in e.get("paramInfo") or []:
        t = p.get("type")
        if t == "choice":
            what = "one of: " + ", ".join(p.get("options") or [])
        elif t in ("float", "angle", "int"):
            what = f"number {fmt(p['min'])} to {fmt(p['max'])}" if "min" in p and "max" in p else "number"
            what += " (FROM-TO animates it)" if p.get("animatable") else ""
        else:
            what = {"color": "colour #rrggbb", "bool": "true or false", "point": "[x,y] in pixels"}.get(t, t)
        d = list((p.get("default") or {}).values())
        d = d[0] if d else None
        print(f"  {p['id']}: {what}" + (f"; default {json.dumps(d)}" if d is not None and t != "point" else ""))
    if not e.get("paramInfo"):
        print("  (no settings)")


def cmd_looks() -> None:
    print("short names: " + ", ".join(f"{k} ({v})" for k, v in LOOKS.items()))
    for p in json.loads(cli("--compact", "exec", "lumetri.presets"))["presets"]:
        print(f"{p['name']}  ({p['folder']}: {p['description']})")


def cmd_voices() -> None:
    v = voices()
    for x in v["voices"]:
        if x.get("installed"):
            print(f"{x['id']}  ({x['name']}, {x.get('gender', '')}, {x.get('description', '')})")
    missing = [x["id"] for x in v["voices"] if not x.get("installed")]
    if missing:
        print(f"not downloaded ({len(missing)} natural voices): {', '.join(missing)}")
    print("pitch: extra-low, low, default, high, extra-high; pace: 0.5 to 2; [pause 1s] in the words pauses")


def cmd_fonts(word: str | None) -> None:
    hits = [f for f in fonts() if not word or word.lower() in f.lower()]
    if not hits:
        fail(f"no font matches {word!r}; run fc.py fonts to see them all")
    for f in hits:
        print(f"{f}  ({', '.join(fonts()[f])})")


def cmd_scenes(path: str, start: str | None, end: str | None) -> None:
    """Where the shots change: FilmCraft's scene edit detection on the file (or part of it)."""
    eng = Headless()
    try:
        p = resolve(path, Path.cwd(), "scenes")
        eng.run("file.newProject", {"name": "scenes"})
        item = eng.run("file.import", {"paths": [str(p)]})["items"][0]
        kind, length = kinds(eng)[item]
        if kind != "video":
            raise Failed("scenes needs a video")
        a = frame_time(start, length) if start else 0.0
        b = float(end) if end else length
        if not a < b <= length + 0.01:
            raise Failed(f"give FROM and TO inside the video (0 to {fmt(round(length, 2))} s)")
        eng.run("file.newSequence", {"name": "scenes", "fromItem": item})
        clip = eng.run("timeline.place", {"item": item, "track": "V1", "seconds": 0, "sourceIn": {"seconds": a},
                                          "duration": {"seconds": b - a}, "audio": False})["clips"][0]
        got = eng.run("clip.sceneEditDetection", {"clips": [clip], "applyCuts": False,
                                                       "generateMarkers": True, "wait": True})
    except Failed as e:
        fail(str(e))
    cuts = sorted(secs(c) for c in got["clips"][0].get("mediaCuts") or [])
    edges = [a] + [c for c in cuts if a < c < b] + [b]
    print(f"{len(edges) - 1} shot(s) from {fmt(round(a, 2))} to {fmt(round(b, 2))} s:")
    for i in range(len(edges) - 1):
        print(f"  {i + 1}: {fmt(round(edges[i], 2))}-{fmt(round(edges[i + 1], 2))} s "
              f"({fmt(round(edges[i + 1] - edges[i], 2))} s)")


def encode_png(w: int, h: int, px: list) -> bytes:
    rows = b"".join(b"\x00" + bytes(v for p in px[y * w:(y + 1) * w] for v in p) for y in range(h))
    chunk = lambda k, d: len(d).to_bytes(4, "big") + k + d + zlib.crc32(k + d).to_bytes(4, "big")  # noqa: E731
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", w.to_bytes(4, "big") + h.to_bytes(4, "big") + bytes([8, 2, 0, 0, 0]))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def cmd_sheet(path: str, out: str, count: str | None) -> None:
    """A contact sheet: COUNT frames spread over the video, in a grid, left to right, top to bottom."""
    dst = out_path(out, app_writes=False)
    if dst.suffix.lower() != ".png":
        fail("OUT must end in .png")
    if count is not None and not (count.isdigit() and 2 <= int(count) <= 48):
        fail("COUNT must be a number from 2 to 48")
    n = int(count or 12)
    eng = Headless()
    try:
        p = resolve(path, Path.cwd(), "sheet")
        length = open_for_frames(eng, p)
        guard_outputs([dst], [p, *(project_media(eng, p) if is_project(p) else [])])
        if not length:
            raise Failed("a picture has one frame: use frame or look")
        times = [round(length * (i + 0.5) / n, 2) for i in range(n)]
        frames = [decode_png(eng.render(t, 320)) for t in times]
    except Failed as e:
        fail(str(e))
    fw, fh = frames[0][0], frames[0][1]
    cols = 4 if fw >= fh else 6
    rows, gap = -(-n // cols), 4
    W, H = cols * fw + (cols + 1) * gap, rows * fh + (rows + 1) * gap
    px = [(24, 24, 24)] * (W * H)
    for i, (w, h, f) in enumerate(frames):
        x0, y0 = gap + (i % cols) * (fw + gap), gap + (i // cols) * (fh + gap)
        for y in range(min(h, fh)):
            px[(y0 + y) * W + x0:(y0 + y) * W + x0 + min(w, fw)] = f[y * w:y * w + min(w, fw)]
    dst.write_bytes(encode_png(W, H, px))
    print(f"saved {dst} ({cols} across, {rows} down, {W}x{H})")
    for r in range(rows):
        print(f"  row {r + 1}: " + ", ".join(f"{fmt(t)} s" for t in times[r * cols:(r + 1) * cols]))


def cmd_clips() -> None:
    try:
        describe_project(Live())
    except Failed as e:
        fail(str(e))


# ---------- the open app ----------

def port_open(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return True
    except OSError:
        return False


def cmd_start(port: int) -> None:
    try:
        running = json.loads(STATE.read_text())["port"]
    except (OSError, ValueError, KeyError):
        running = None
    if running and port_open(running):
        print(f"already running on port {running}")
        return
    if port_open(port):
        fail(f"port {port} is busy: pick another with --port N")
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    old = os.umask(0o077)
    TOKEN.write_text(secrets.token_hex(32))
    os.umask(old)
    # The token goes through the environment, never the command line.
    run = APP.launch("--control", str(port), "--empty", "--no-recover", gui=True,
                     secret_env={"FILMCRAFT_CONTROL_TOKEN": TOKEN.read_text()})
    log = open(STATE_DIR / "app.log", "w")
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, **lite.detached())
    for _ in range(60):
        if port_open(port):
            STATE.write_text(json.dumps({"port": port}))
            print(f"FilmCraft is running, remote control on port {port}")
            return
        APP.stopped(proc, STATE_DIR / "app.log")  # a native app that died at once
        time.sleep(0.5)
    fail(f"FilmCraft did not start in 30 s; see {STATE_DIR / 'app.log'}")


def cmd_show(plan_arg: str) -> None:
    plan, base, chk = read_plan(plan_arg)
    spec = prepare(plan, base, chk)
    if spec["export"]:
        print('note: "export" is ignored here; save with: fc.py save OUT.fcproj')
    eng = Live()
    check_media(eng, spec, chk)
    report(chk, "built")
    try:
        build(eng, spec)
    except Failed as e:
        print(f"FAILED: {e}")
        print("the steps before it stay in the app; fix the plan and run show again (it starts a new project)")
        sys.exit(1)
    print("built in the open app")


def cmd_do(ident: str, raw: str | None) -> None:
    try:
        params = json.loads(raw) if raw else {}
    except json.JSONDecodeError as e:
        fail(f"params are not JSON: {e}")
    try:
        r = Live().run(ident, params)
    except Failed as e:
        print(f"ERR {ident}: {e}")
        sys.exit(1)
    res = json.dumps(r)
    print(f"ok  {ident}" + ("" if res == "null" else f" {res[:300]}"))


def cmd_shot(out: str) -> None:
    dst = out_path(out)
    try:
        live = Live()
        guard_outputs([dst], project_media(live))
        live.run("ui.screenshot", {"path": str(dst)})
    except Failed as e:
        fail(str(e))
    print(f"saved {dst}")


def cmd_save(out: str) -> None:
    dst = out_path(out)
    if dst.suffix.lower() != ".fcproj":
        fail("save writes a .fcproj project; for a video run: fc.py save X.fcproj, then fc.py export X.fcproj OUT.mp4")
    try:
        live = Live()
        guard_outputs([dst], project_media(live))
        live.run("file.saveAs", {"path": str(dst)})
    except Failed as e:
        fail(str(e))
    print(f"saved {dst}")


def cmd_quit() -> None:
    try:
        Live().run("app.quit", {})
    except (SystemExit, Failed, OSError):
        pass
    STATE.unlink(missing_ok=True)
    print("FilmCraft closed")


def main(argv: list[str]) -> None:
    global REPLACE
    REPLACE = "--replace" in argv or lite.REPLACE  # importing lite already took it off sys.argv
    argv = [a for a in argv if a != "--replace"]
    if not argv or argv[0] in ("help", "-h", "--help"):
        print(HELP)
        return
    cmd, rest = argv[0], argv[1:]
    need = {"info": 1, "frame": 3, "make": 2, "export": 2, "find": 1, "params": 1, "effects": 1, "show": 1,
            "shot": 1, "save": 1, "quit": 0, "looks": 0, "voices": 0, "clips": 0}
    if cmd in need and len(rest) != need[cmd]:
        fail(f"{cmd} takes {need[cmd]} argument(s); see fc.py help")
    if cmd == "info":
        cmd_info(rest[0])
    elif cmd == "look":
        if len(rest) < 2:
            fail("look takes FILE and at least one time in seconds")
        cmd_look(rest[0], rest[1:])
    elif cmd == "frame":
        cmd_frame(*rest)
    elif cmd == "make":
        cmd_make(*rest)
    elif cmd == "export":
        cmd_export(*rest)
    elif cmd == "find":
        cmd_find(rest[0])
    elif cmd == "params":
        cmd_params(rest[0])
    elif cmd == "effects":
        cmd_effects(rest[0])
    elif cmd == "looks":
        cmd_looks()
    elif cmd == "voices":
        cmd_voices()
    elif cmd == "fonts":
        if len(rest) > 1:
            fail("fonts takes at most one WORD")
        cmd_fonts(rest[0] if rest else None)
    elif cmd == "scenes":
        if len(rest) not in (1, 3):
            fail("scenes takes FILE, or FILE FROM TO (seconds)")
        cmd_scenes(rest[0], *(rest[1:] or [None, None]))
    elif cmd == "sheet":
        if len(rest) not in (2, 3):
            fail("sheet takes FILE OUT.png, and optionally how many frames (12)")
        cmd_sheet(rest[0], rest[1], rest[2] if len(rest) == 3 else None)
    elif cmd == "clips":
        cmd_clips()
    elif cmd == "start":
        port = DEFAULT_PORT
        if rest[:1] == ["--port"] and len(rest) == 2 and rest[1].isdigit():
            port = int(rest[1])
        elif rest:
            fail("start takes only --port N")
        cmd_start(port)
    elif cmd == "show":
        cmd_show(rest[0])
    elif cmd == "do":
        if not 1 <= len(rest) <= 2:
            fail("do takes a command id and optional JSON params")
        cmd_do(rest[0], rest[1] if len(rest) == 2 else None)
    elif cmd == "shot":
        cmd_shot(rest[0])
    elif cmd == "save":
        cmd_save(rest[0])
    elif cmd == "quit":
        cmd_quit()
    else:
        fail(f"unknown command {cmd!r}; see fc.py help")


if __name__ == "__main__":
    main(sys.argv[1:])
