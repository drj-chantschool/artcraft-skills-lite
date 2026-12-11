#!/usr/bin/env python3
# upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a soundcraft/
# app: SoundCraft 0.21.0 (8e700934f)
"""soundcraft-lite: audio and music with SoundCraft (ArtCraft's Audition / Logic) from plain plan lines.

A plan is lines like `clip voice.wav from=2 to=30`, `music song.mp3 duck=-12`, `notes lead C4 E4 G4`,
`effect room_reverb on=voice mix=20`; `make` checks every line against SoundCraft's own lists, builds it
in one headless SoundCraft (MCP over stdio) and saves OUT. Run with no arguments for help.
Standard library only; lite.py sits next to this file.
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
from lite import (REPLACE, App, Failed, Mcp, Problems, check_steps, command_doc, did_you_mean, fail,  # noqa: E402
                  fmt, guard_outputs, out_path, parse_step, plan_lines, read_plan_text, report, resolve, settings,
                  WAV_BLOCK, wav_levels)
from lite import step_files as lite_step_files  # noqa: E402

APP = App("ai.storyteller.soundcraft", "soundcraft-cli")
STATE = Path(os.environ.get("SOUNDCRAFT_LITE_STATE") or Path.home() / ".cache" / "soundcraft-lite")
LIVE_PORT = 7813  # not the app's usual 7979, so the user's own open SoundCraft is never driven
PPQ = 960  # SoundCraft's MIDI ticks per quarter note (measured; its docs' 480 is an eighth)
NATIVE = {".wav": "wav", ".aif": "aiff", ".aiff": "aiff", ".flac": "flac"}
VIA_FFMPEG = (".mp3", ".ogg", ".m4a", ".opus")
KINDS = tuple(NATIVE) + VIA_FFMPEG + (".scraft",)
WAVES = {"sine": 0, "square": 1, "saw": 2, "triangle": 3}
NOISES = {"white": 4, "pink": 5}
INSTRUMENTS = {"synth": "subtractive_synth", "drums": "drum_synth", "sampler": "sampler"}
DRUMS = {"kick": 36, "rim": 37, "snare": 38, "clap": 39, "hat": 42, "pedalhat": 44, "openhat": 46, "lowtom": 41,
         "tom": 45, "hightom": 50, "crash": 49, "ride": 51}
NOTE = re.compile(r"([A-G])([#b]?)([0-8])$")  # capital letter, # or b, octave 0-8 (C4 = middle C)
LENGTH = re.compile(r"(\d+)(?:/(\d+))?([.t]?)$")  # 1/8, 1/4. dotted, 1/8t triplet, 1, 2
DENOMINATORS = (1, 2, 4, 8, 16, 32, 64)
RESERVED = ("main", "master")
PLAN_REFUSE = ("file.bounce_mix", "file.bounce_stems", "session.save", "session.save_as", "file.export")
# `step`/`do` commands that write or read files at their path params: what they write is guarded like OUT (never
# an input, an existing file only with --replace), what they read counts as an input.
STEP_WRITES = {"session.save": ("path",), "session.save_as": ("path",), "session.save_copy": ("path",),
               "session.save_template": ("path",), "file.bounce_mix": ("path",), "file.bounce_stems": ("dir",),
               "file.export_midi": ("path",), "file.export_session_text": ("path",), "file.export_clips": ("dir",),
               "file.export_selected_tracks_as_session": ("path",), "file.export_sibelius": ("path",),
               "file.send_to_sibelius": ("path",), "file.print_score": ("path",), "file.export_clip_groups": ("path",),
               "track.save_preset": ("path",)}
# Every STEP_WRITES command needs its path (or dir) as a step: the docs' "required" is not always enforced
# (file.export_sibelius {path, tracks?} wrote /tmp/Untitled.musicxml without one), so the tool never relies on it.
# Where they write without one (measured, SoundCraft 0.21.0): a file the guard can't see.
NO_PATH = {"file.print_score": "an .svg in /tmp named after the session",
           "file.send_to_sibelius": "a .musicxml in /tmp named after the session",
           "file.export_sibelius": "a .musicxml in /tmp named after the session",
           "session.save": "the open session's own file"}
# the one writing command that writes nothing without its path (measured: it returns the text instead)
PATH_OPTIONAL = ("file.export_session_text",)
STEP_EXT = {"session.save": ".scraft", "session.save_as": ".scraft", "session.save_copy": ".scraft",
            "session.save_template": ".scraft", "file.bounce_mix": ".wav", "file.export_midi": ".mid",
            "file.export_session_text": ".txt", "file.export_selected_tracks_as_session": ".scraft",
            "file.export_sibelius": ".musicxml", "file.send_to_sibelius": ".musicxml", "file.print_score": ".svg",
            "file.export_clip_groups": ".scgrp", "track.save_preset": ".json"}  # for the examples in messages
STEP_READS = {"session.open": ("path",), "file.import_audio": ("path", "paths"), "file.import_midi": ("path",),
              "file.import_video": ("path",), "file.import_clip_groups": ("path",), "file.preview_aaf": ("path",),
              "track.load_preset": ("path",), "mix.sampler_load": ("path",), "file.import_session_data": ("path",)}

# Settings each line word takes (anything else is reported with the word's usage).
SETTINGS = {
    "clip": {"from", "to", "at", "track", "volume", "fade-in", "fade-out", "loop", "pitch", "reverse"},
    "music": {"from", "to", "at", "track", "volume", "fade-in", "fade-out", "loop", "fill", "pitch", "duck", "under"},
    "silence": {"track"}, "tempo": set(), "rate": set(), "bits": set(), "normalize": set(), "loudness": set(),
    "bars": set(),
    "tone": {"seconds", "wave", "level", "at", "track", "fade-in", "fade-out"},
    "noise": {"seconds", "color", "level", "at", "track", "fade-in", "fade-out"},
    "synth": {"instrument", "volume", "file", "duck", "under"},  # plus the instrument's own settings
    "notes": {"length", "at", "velocity", "repeat"},
    "drums": {"step", "at", "repeat"},  # plus kick= snare= hat= ...
    "effect": {"on"},  # plus the effect's own settings
    "track": {"volume", "pan", "mute", "duck", "under"},
}
USAGE = {
    "clip": "clip FILE [from=S] [to=S] [at=S] [track=NAME] [volume=dB] [fade-in=S] [fade-out=S] [loop=N] "
            "[pitch=SEMITONES] [reverse=true]",
    "music": "music FILE [from=] [to=] [at=0] [volume=-12] [duck=-12] [under=TRACK] [loop=N | fill=true] "
             "[fade-in=] [fade-out=]",
    "silence": "silence SECONDS [track=NAME]   (a gap: what follows starts that much later on every track, or on NAME)",
    "tempo": "tempo BPM   (once, before notes/drums)",
    "rate": "rate 44100|48000|96000   (sample rate; default 48000)",
    "bits": "bits 16|24|32f   (the saved file's bit depth; default 16)",
    "normalize": "normalize   (loudest peak to -0.1 dB when saving)",
    "loudness": "loudness LUFS   (e.g. loudness -14 for streaming, -16 podcasts)",
    "tone": "tone HZ seconds=S [wave=sine|square|saw|triangle] [level=-12] [at=S] [track=sfx]",
    "noise": "noise seconds=S [color=white|pink] [level=-18] [at=S] [track=sfx]",
    "synth": "synth NAME [instrument=synth|drums|sampler] [file=SAMPLE] [volume=dB] [duck=-N under=TRACK] "
             "[SETTING=VALUE ...]",
    "notes": "notes NAME C4 E4 G4:1/4 - C5+E5 ... [length=1/8] [at=S] [velocity=100] [repeat=N]   "
             "(notes C0-B8, lengths 1 1/2 1/4 1/8 1/16 1/32, dotted 1/4. or triplet 1/8t)",
    "drums": "drums NAME kick=x...x... snare=....x... hat=x.x.x.x. [step=1/16] [repeat=N] [at=S]",
    "effect": "effect NAME on=TRACK|all|master [SETTING=VALUE ...]   (names: soundcraft-lite effects)",
    "track": "track NAME [volume=dB] [pan=-1..1] [mute=true] [duck=-N under=TRACK]",
    "bars": "bars N   (the saved file is exactly N bars of 4 beats at the tempo: a seamless loop)",
    "step": "step ID key=value ...   (any SoundCraft command: soundcraft-lite commands WORD)",
}

HELP = """soundcraft-lite: audio and music with SoundCraft (ArtCraft's Audition / Logic), checked before anything runs.

  make PLAN OUT          build the PLAN (a file, or the lines in quotes) and save OUT
                         (.wav .flac .aif, .scraft session; .mp3 .ogg .m4a need ffmpeg)
  check PLAN             report every mistake in a PLAN without running it
  info FILE              length, rate, channels of an audio file (or a .scraft summary)
  levels FILE [N]        loudness (LUFS), peak, and N time slices (default 12): where it is loud or quiet
  effects [NAME]         the effects (plug-ins); a NAME lists its settings, ranges and choices
  instruments            synth, drums, sampler and their settings; drum names
  commands [WORD]        list SoundCraft's commands (for `step` lines)
  params ID              one command's parameters
  start [FILE.scraft] [--no-audio]   open SoundCraft with remote control (its own window and settings)
  show PLAN              build a PLAN into the open session (no saving)
  do ID [key=value ...]  run one command in the open app
  save OUT               save the open session's mix (.wav .flac .aif) or session (.scraft)
  quit                   close the app that start opened

Plan lines (one per line; # comments ok):
  clip ~/voice.wav from=2 to=30 fade-out=1      music ~/song.mp3 volume=-10 duck=-12
  tempo 100                                      synth lead
  notes lead C4 E4 G4 C5 length=1/8 repeat=2     drums beat kick=x...x... snare=....x... hat=xxxxxxxx
  tone 880 seconds=0.15 wave=square              effect room_reverb on=lead mix=25
  track lead volume=-6 pan=-0.3                  loudness -14
  step ID key=value      (any SoundCraft command; see: commands WORD)
Exit status 0 on success, 1 on any problem (the message says what to do next)."""


def sec(x: float) -> dict:
    return {"seconds": round(float(x), 6)}


# ---------- what SoundCraft offers ----------

_CAT: dict = {}


def catalog() -> dict:
    if not _CAT:
        out = APP.cli("run", "--cmd", "engine.plugins={}")
        text = out[out.index("["):] if "[" in out else "[]"
        _CAT["plugins"] = {p["id"]: p for p in json.loads(text)}
        _CAT["commands"] = {c["id"]: c.get("params") for c in APP.json("commands", "--json")}
    return _CAT


def plugin_id(name: str, instrument: bool | None = None) -> str | None:
    plugs = catalog()["plugins"]
    low = name.lower().replace(" ", "_").replace("-", "_")
    for pid, p in plugs.items():
        if instrument is not None and p["instrument"] != instrument:
            continue
        if low in (pid, p["name"].lower().replace(" ", "_").replace("-", "_")):
            return pid
    return None


def plugin_values(pid: str, opts: dict, where: str, chk: Problems, usage: str) -> dict:
    """The plug-in's own settings: numbers in range, choices by name (or index)."""
    params = {p["id"]: p for p in catalog()["plugins"][pid]["params"]}
    out = {}
    for k, v in opts.items():
        if k not in params:
            chk.add(where, f'{pid} has no setting "{k}"{did_you_mean(k, params)} '
                           f"(its settings: {', '.join(params)}; see: soundcraft-lite effects {pid})")
            continue
        p = params[k]
        if p.get("choices"):
            names = {c.lower(): i for i, c in enumerate(p["choices"])}
            if isinstance(v, str) and v.lower() in names:
                out[k] = names[v.lower()]
                continue
            if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < len(p["choices"]):
                out[k] = int(v)
                continue
            chk.add(where, f'{k} must be one of: {", ".join(p["choices"])} (not {json.dumps(v)})'
                           f"{did_you_mean(str(v), p['choices'])}")
            continue
        if isinstance(v, bool) and p["max"] == 1 and p["min"] == 0:
            v = int(v)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            chk.add(where, f"{k} must be a number from {fmt(p['min'])} to {fmt(p['max'])}, not {json.dumps(v)}")
        elif not p["min"] <= v <= p["max"]:
            chk.add(where, f"{k} must be from {fmt(p['min'])} to {fmt(p['max'])}, not {fmt(v)}")
        else:
            out[k] = v
    return out


def file_info(path: Path) -> dict:
    try:
        return APP.json("info", str(path), "--compact")
    except Failed as e:
        raise Failed(f"{path.name} is not audio SoundCraft can read ({e})")


# ---------- the plan ----------

def number(v, where, what, chk, low=None, high=None, default=None):
    if v is None:
        return default
    if isinstance(v, str) and re.fullmatch(r"\d+:[0-5]?\d(\.\d+)?", v):
        m, s = v.split(":")
        v = int(m) * 60 + float(s)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        chk.add(where, f"{what} must be a number, not {json.dumps(v)}")
        return default
    if (low is not None and v < low) or (high is not None and v > high):
        lo = fmt(low) if low is not None else "-"
        hi = fmt(high) if high is not None else "any"
        chk.add(where, f"{what} must be from {lo} to {hi}, not {fmt(v)}")
        return default
    return v


def note_length(s: str, where: str, chk: Problems) -> int | None:
    """1/8 -> ticks; 1/4. dotted; 1 a whole note; 2 two whole notes."""
    m = LENGTH.fullmatch(str(s))
    if not m or int(m.group(1)) == 0 or (m.group(2) and int(m.group(2)) not in DENOMINATORS):
        chk.add(where, f'note length "{s}"? lengths are 1 (whole), 1/2, 1/4 (a beat), 1/8, 1/16, 1/32, '
                       "2 (two whole notes); add . for dotted (1/4.) or t for a triplet (1/8t = a third of a beat)")
        return None
    whole = int(m.group(1)) / (int(m.group(2)) if m.group(2) else 1)
    ticks = 4 * PPQ * whole * {".": 1.5, "t": 2 / 3, "": 1}[m.group(3)]
    return int(round(ticks))


def pitch_of(s: str) -> int | str:
    """A MIDI pitch, or why the token is not a note."""
    if s.isdigit():
        return int(s) if int(s) <= 127 else f"{s}: MIDI numbers go 0-127"
    m = NOTE.fullmatch(s)
    if not m:
        if re.fullmatch(r"[a-g][#b]?-?\d+", s):
            return f"{s}: write the note letter as a capital ({s[0].upper() + s[1:]})"
        if re.fullmatch(r"[A-G][#b]?-?\d+", s):
            return f"{s}: octaves go 0 to 8 (C4 is middle C)"
        return f"{s}: not a note"
    base = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[m.group(1)]
    return 12 * (int(m.group(3)) + 1) + base + {"#": 1, "b": -1, "": 0}[m.group(2)]  # Cb4 = B3, B#3 = C4


def parse_notes(tokens: list[str], default_len: int, where: str, chk: Problems):
    """C4 E4:1/4 - C4+E4+G4 60 -> [(start_tick, [pitches], length_tick)], total ticks."""
    out, t, bad = [], 0, []
    for tok in tokens:
        body, _, length = tok.partition(":")
        ticks = note_length(length, where, chk) if length else default_len
        ticks = ticks or default_len
        if body in ("-", "r", "rest", "."):
            t += ticks
            continue
        pitches = [pitch_of(p) for p in body.split("+")]
        bad += [p for p in pitches if isinstance(p, str)]
        out.append((t, [p for p in pitches if isinstance(p, int)], ticks))
        t += ticks
    if bad:
        chk.add(where, "; ".join(bad) + ". Notes: C4, F#3, Bb2 (capital letter, # or b, octave 0-8), 60 (MIDI), "
                       "- (rest), C4+E4+G4 (chord), C4:1/4 (with a length)")
    return out, t


def parse_drums(opts: dict, where: str, chk: Problems):
    """kick=x...x... -> [(step, pitch, velocity)], steps."""
    hits, steps = [], 0
    for name, pat in opts.items():
        if name not in DRUMS:
            chk.add(where, f'no drum "{name}"{did_you_mean(name, DRUMS)} (drums: {", ".join(DRUMS)})')
            continue
        pat = str(pat).replace("|", "")
        if not re.fullmatch(r"[xXo.\-]+", pat):
            chk.add(where, f'{name}={pat}: a pattern is x (hit), X (loud), o (soft), . or - (rest), | (ignored)')
            continue
        steps = max(steps, len(pat))
        for i, ch in enumerate(pat):
            if ch in "xXo":
                hits.append((i, DRUMS[name], {"x": 100, "X": 127, "o": 60}[ch]))
    if not hits and not chk.items:
        chk.add(where, f"no hits: {USAGE['drums']}")
    return hits, steps


def head_and_rest(line: str):
    # fade-in= and fadein= are both accepted
    line = re.sub(r"(\s)fade[-_](in|out)=", r"\1fade\2=", line)
    opts, rest = settings(" " + line)
    opts = {{"fadein": "fade-in", "fadeout": "fade-out"}.get(k, k): v for k, v in opts.items()}
    rest = rest.strip()
    head, _, arg = rest.partition(" ")
    return head.lower(), arg.strip(), opts


def prepare(text: str, base: Path, chk: Problems, live: bool = False) -> dict:
    """Plan text -> a spec; every problem goes into chk."""
    spec = {"rate": 48000, "bits": 16, "tempo": None, "normalize": False, "loudness": None, "items": [],
            "synths": {}, "effects": [], "tracks": [], "steps": [], "files": {}, "ducks": [], "bars": None}
    singles = {}
    for where, line in plan_lines(text):
        word, arg, opts = head_and_rest(line)
        if word in ("step", "steps"):
            s = parse_step(where, line.partition(" ")[2], chk)
            if s:
                spec["steps"].append(s)
            continue
        if word not in USAGE:
            chk.add(where, f'"{word}" is not a plan word{did_you_mean(word, USAGE)}. '
                           f"Words: {', '.join(USAGE)}")
            continue
        own = SETTINGS[word]
        if word not in ("synth", "drums", "effect"):
            chk.keys(opts, own, where, USAGE[word])
        if word in ("tempo", "rate", "bits", "normalize", "loudness", "bars"):
            if word in singles:
                chk.add(where, f"{word} is already set at {singles[word]}: keep one")
            singles[word] = where
        if word == "tempo":
            spec["tempo"] = number(_num(arg), where, "tempo", chk, 20, 400)
        elif word == "rate":
            if arg not in ("44100", "48000", "88200", "96000"):
                chk.add(where, f"usage: {USAGE['rate']}")
            else:
                spec["rate"] = int(arg)
        elif word == "bits":
            if arg not in ("16", "24", "32f"):
                chk.add(where, f"usage: {USAGE['bits']}")
            else:
                spec["bits"] = arg if arg == "32f" else int(arg)
        elif word == "normalize":
            spec["normalize"] = True
        elif word == "loudness":
            spec["loudness"] = number(_num(arg), where, "loudness", chk, -40, -5)
        elif word == "bars":
            spec["bars"] = number(_num(arg), where, "bars", chk, 0.25, 1000)
        elif word in ("clip", "music"):
            item = media_item(word, where, arg, opts, base, chk, spec)
            if item:
                spec["items"].append(item)
                if item["duck"] is not None:
                    spec["ducks"].append({"where": where, "track": item["track"], "duck": item["duck"],
                                          "under": item["under"], "volume": item["volume"]})
        elif word == "silence":
            s = number(_num(arg), where, "silence", chk, 0.01, 3600)
            if s:
                spec["items"].append({"kind": "silence", "where": where, "seconds": s,
                                      "track": str(opts["track"]) if opts.get("track") is not None else None})
        elif word in ("tone", "noise"):
            spec["items"].append(generator_item(word, where, arg, opts, chk))
        elif word == "synth":
            synth_item(where, arg, opts, base, chk, spec)
        elif word in ("notes", "drums"):
            midi_item(word, where, arg, opts, chk, spec)
        elif word == "effect":
            on = opts.pop("on", None)
            pid = plugin_id(arg, instrument=False) if arg else None
            if not arg:
                chk.add(where, f"which effect? usage: {USAGE['effect']}")
            elif not pid:
                names = [p for p, v in catalog()["plugins"].items() if not v["instrument"]]
                chk.add(where, f'no effect "{arg}"{did_you_mean(arg, names)}; list them: soundcraft-lite effects'
                               + (" (its settings are checked once the name is right)" if opts else ""))
            if not on:
                chk.add(where, f"say which track: on=NAME, on=all or on=master; usage: {USAGE['effect']}")
            if pid:
                spec["effects"].append({"where": where, "plugin": pid, "on": str(on or ""),
                                        "params": plugin_values(pid, opts, where, chk, USAGE["effect"])})
        elif word == "track":
            if not arg:
                chk.add(where, f"which track? usage: {USAGE['track']}")
            t = {"where": where, "name": arg}
            if "volume" in opts:
                t["volume"] = number(opts["volume"], where, "volume", chk, -144, 12)
            if "pan" in opts:
                t["pan"] = number(opts["pan"], where, "pan", chk, -1, 1)
            if "mute" in opts:
                t["mute"] = chk.flag(opts, "mute", where)
            spec["tracks"].append(t)
            add_duck(spec, where, arg, opts, chk, t.get("volume"))
    check_layout(spec, chk, live)
    check_steps(spec["steps"], catalog()["commands"], chk, refuse=PLAN_REFUSE,
                refuse_msg="OUT's ending decides how it is saved", lookup="soundcraft-lite commands WORD",
                refuse_writes=False)  # step_files() guards what a known writing step writes as an output
    check_step_writes(spec["steps"], chk, plan_inputs(spec, steps=False), skip=PLAN_REFUSE)
    return spec


def check_step_writes(steps: list[dict], chk: Problems, inputs: list[Path], skip=()) -> None:
    """Steps that write a file the guard can't check: a known writing command (STEP_WRITES) without its path,
    or any other command lite.step_files() says writes or changes a file (its name, its description, or a
    path= it names). A known writing command with its path is guarded like OUT (guard)."""
    cmds = catalog()["commands"]
    for s in steps:
        ident, where = s["id"], s["_where"]
        if ident not in cmds or any(ident == r for r in skip):
            continue  # reported by check_steps
        params = s["params"] if isinstance(s["params"], dict) else {}
        if ident in STEP_WRITES:
            # only a file name can be guarded: SoundCraft treats any other value (5, [x.svg], {}) as no path at
            # all and, for the NO_PATH commands, writes its default file instead (measured: /tmp/Untitled.svg)
            bad = [k for k in STEP_WRITES[ident] if k in params and not file_name(params[k])]
            if bad:
                k = bad[0]
                what = "folder" if k == "dir" else "file"
                msg = (f"{k}= must be one {what} name, such as {k}=~/Music/out{STEP_EXT.get(ident, '')}, "
                       f"not {json.dumps(params[k])}")
                if ident in NO_PATH:
                    msg += f": with anything else SoundCraft writes {NO_PATH[ident]}, a file the tool can't check"
                chk.add(where, msg)
            elif ident not in PATH_OPTIONAL and not any(file_name(params.get(k)) for k in STEP_WRITES[ident]):
                k = STEP_WRITES[ident][0]
                if ident in NO_PATH:
                    chk.add(where, f'leave out "{ident}" or give it {k}=FILE: without one SoundCraft writes '
                                   f"{NO_PATH[ident]}, a file the tool can't check")
                elif k == "dir":
                    chk.add(where, f'leave out "{ident}" or give it dir=FOLDER (such as dir=~/Music/out): it writes '
                                   "files, and only a folder the tool checked is written into")
                else:
                    chk.add(where, f'leave out "{ident}" or give it {k}=FILE (such as {k}=~/Music/out'
                                   f'{STEP_EXT.get(ident, "")}): it writes a file, and only a file the tool checked '
                                   "is written")
            continue
        if ident in STEP_READS:
            continue
        why = lite_step_files(ident, params, command_doc(cmds[ident]), inputs).writes
        if why:
            chk.add(where, f'leave out "{ident}": {why}; only OUT and the path= of a known writing step '
                           "(soundcraft-lite gotchas: file.export_midi path=...) are written")


def file_name(v) -> bool:
    """A value a step's path param can be guarded as: a non-blank string."""
    return isinstance(v, str) and bool(v.strip())


def _num(s: str):
    try:
        return float(s)
    except ValueError:
        return s


def media_item(word, where, arg, opts, base, chk, spec):
    if not arg:
        chk.add(where, f"which file? usage: {USAGE[word]}")
        return None
    try:
        path = resolve(arg.strip('"'), base, word)
    except Failed as e:
        chk.add(where, str(e))
        return None
    if str(path) not in spec["files"]:
        try:
            spec["files"][str(path)] = file_info(path)
        except Failed as e:
            chk.add(where, str(e))
            return None
    length = spec["files"][str(path)]["seconds"]
    item = {"kind": word, "where": where, "path": str(path), "length": length,
            "track": str(opts.get("track") or ("music" if word == "music" else "clips"))}
    item["from"] = number(opts.get("from"), where, "from", chk, 0, length, 0)
    item["to"] = number(opts.get("to"), where, "to", chk, 0, length, length)
    if item["from"] is not None and item["to"] is not None and item["to"] <= item["from"]:
        chk.add(where, f"to= must be after from= (the file is {fmt(length)} s long)")
    item["at"] = number(opts.get("at"), where, "at", chk, 0, 36000, 0 if word == "music" else None)
    item["volume"] = number(opts.get("volume"), where, "volume", chk, -60, 24)
    item["fade_in"] = number(opts.get("fade-in"), where, "fade-in", chk, 0, 600)
    item["fade_out"] = number(opts.get("fade-out"), where, "fade-out", chk, 0, 600)
    item["loop"] = number(opts.get("loop"), where, "loop", chk, 1, 1000)
    item["pitch"] = number(opts.get("pitch"), where, "pitch", chk, -24, 24)
    item["reverse"] = chk.flag(opts, "reverse", where)
    item["fill"] = chk.flag(opts, "fill", where)
    item["duck"] = number(opts.get("duck"), where, "duck", chk, -60, -1)
    item["under"] = opts.get("under")
    if item["loop"] and item["fill"]:
        chk.add(where, "use loop=N or fill=true, not both")
    check_fades(item, (item["to"] or 0) - (item["from"] or 0), where, chk)
    return item


def check_fades(item, length, where, chk):
    fi, fo = item.get("fade_in") or 0, item.get("fade_out") or 0
    if length and length > 0 and (fi or fo) and fi + fo > length + 1e-6:
        chk.add(where, f"the fades ({fmt(fi)} s in + {fmt(fo)} s out) are longer than the sound ({fmt(round(length, 3))} s): "
                       "shorten them")


def generator_item(word, where, arg, opts, chk):
    item = {"kind": word, "where": where, "track": str(opts.get("track") or "sfx"),
            "seconds": number(opts.get("seconds"), where, "seconds", chk, 0.01, 600),
            "at": number(opts.get("at"), where, "at", chk, 0, 36000),
            "level": number(opts.get("level"), where, "level", chk, -96, 0, -12 if word == "tone" else -18),
            "fade_in": number(opts.get("fade-in"), where, "fade-in", chk, 0, 60),
            "fade_out": number(opts.get("fade-out"), where, "fade-out", chk, 0, 60)}
    if item["seconds"] is None and "seconds" not in opts:
        chk.add(where, f"how long? usage: {USAGE[word]}")
    check_fades(item, item["seconds"], where, chk)
    if word == "tone":
        item["freq"] = number(_num(arg), where, "the frequency", chk, 20, 20000) if arg else None
        if not arg:
            chk.add(where, f"which pitch, in Hz? usage: {USAGE['tone']}")
        wave = str(opts.get("wave", "sine"))
        if wave not in WAVES:
            chk.add(where, f'wave must be one of: {", ".join(WAVES)} (not "{wave}"){did_you_mean(wave, WAVES)}')
        item["wave"] = WAVES.get(wave, 0)
    else:
        if arg:
            chk.add(where, f'"{arg}"? usage: {USAGE["noise"]}')
        color = str(opts.get("color", "white"))
        if color not in NOISES:
            chk.add(where, f'color must be white or pink (not "{color}")')
        item["wave"] = NOISES.get(color, 4)
        item["freq"] = 1000
    return item


def synth_item(where, arg, opts, base, chk, spec):
    name = arg.strip()
    if not name or " " in name:
        chk.add(where, f"name the instrument track with one word; usage: {USAGE['synth']}")
        return
    if name.lower() in RESERVED:
        chk.add(where, f'"{name}" is a name SoundCraft keeps for itself: pick another track name')
    if name in spec["synths"]:
        chk.add(where, f'synth "{name}" is already made at {spec["synths"][name]["where"]}')
        return
    inst = str(opts.pop("instrument", "synth"))
    pid = INSTRUMENTS.get(inst) or plugin_id(inst, instrument=True)
    if not pid:
        chk.add(where, f'no instrument "{inst}"{did_you_mean(inst, INSTRUMENTS)} (instruments: synth, drums, sampler)')
        return
    vol = number(opts.pop("volume", None), where, "volume", chk, -144, 12)
    add_duck(spec, where, name, opts, chk, vol)
    opts.pop("duck", None), opts.pop("under", None)
    sample = opts.pop("file", None)
    s = {"where": where, "plugin": pid, "volume": vol, "file": None, "cursor": 0.0}
    if pid == "sampler":
        if not sample:
            chk.add(where, "a sampler plays a sound file: add file=SOUND.wav")
        else:
            try:
                s["file"] = str(resolve(str(sample), base, "file"))
            except Failed as e:
                chk.add(where, str(e))
    elif sample:
        chk.add(where, "file= is only for instrument=sampler")
    s["params"] = plugin_values(pid, opts, where, chk, USAGE["synth"])
    spec["synths"][name] = s


def add_duck(spec, where, track, opts, chk, volume):
    """duck=-N [under=TRACK] on a synth or track line: that track quieter wherever the others play."""
    if "duck" not in opts:
        if "under" in opts:
            chk.add(where, "under= goes with duck=-N (how many dB quieter)")
        return
    d = number(opts.get("duck"), where, "duck", chk, -60, -1)
    if d is not None and track:
        spec["ducks"].append({"where": where, "track": track, "duck": d, "under": opts.get("under"),
                              "volume": volume})


def midi_item(word, where, arg, opts, chk, spec):
    name, _, rest = arg.partition(" ")
    if not name:
        chk.add(where, f"usage: {USAGE[word]}")
        return
    if name not in spec["synths"]:
        hint = did_you_mean(name, spec["synths"]) if spec["synths"] else ""
        chk.add(where, f'no synth "{name}" yet{hint}: add a line `synth {name}'
                       f'{" instrument=drums" if word == "drums" else ""}` above this one')
    item = {"kind": word, "where": where, "track": name,
            "at": number(opts.pop("at", None), where, "at", chk, 0, 36000),
            "repeat": int(number(opts.pop("repeat", None), where, "repeat", chk, 1, 256, 1) or 1)}
    if word == "notes":
        default = note_length(opts.get("length", "1/8"), where, chk) or PPQ // 2
        item["velocity"] = int(number(opts.get("velocity"), where, "velocity", chk, 1, 127, 100) or 100)
        item["notes"], item["ticks"] = parse_notes(rest.split(), default, where, chk)
        if not rest.split():
            chk.add(where, f"which notes? usage: {USAGE['notes']}")
    else:
        step = note_length(opts.pop("step", "1/16"), where, chk) or PPQ // 4
        if rest:
            chk.add(where, f'"{rest}"? patterns go in settings; usage: {USAGE["drums"]}')
        hits, steps = parse_drums(opts, where, chk)
        item["velocity"] = 100
        item["notes"] = [(i * step, [p], max(step // 2, 60), v) for i, p, v in hits]
        item["ticks"] = steps * step
    spec["items"].append(item)


def check_layout(spec, chk, live=False):
    """Track names: no clash between kinds, no reserved names; duck/under/effect/track targets exist."""
    kinds = {}
    for it in spec["items"]:
        if it["kind"] in ("notes", "drums", "silence"):
            continue
        t = it["track"]
        if t.lower() in RESERVED:
            chk.add(it["where"], f'"{t}" is a name SoundCraft keeps for itself: pick another track name')
        k = "generated" if it["kind"] in ("tone", "noise") else "audio"
        if t in spec["synths"]:
            chk.add(it["where"], f'track "{t}" is a synth: give this line another track=')
        kinds.setdefault(t, k)
    names = set(kinds) | set(spec["synths"])
    for it in spec["items"]:
        if it["kind"] == "silence" and it["track"] is not None and it["track"] not in names and not live:
            chk.add(it["where"], f'silence: no track "{it["track"]}"{did_you_mean(it["track"], names)} '
                                 f'(tracks: {", ".join(sorted(names)) or "none yet"})')
    for d in spec["ducks"]:
        if d["track"] not in names and not live:
            chk.add(d["where"], f'duck: no track "{d["track"]}"{did_you_mean(d["track"], names)}')
        if d["under"] is not None and str(d["under"]) == d["track"]:
            chk.add(d["where"], "under= must name another track (the one to duck under)")
    for it in spec["items"]:
        if it.get("under") and str(it["under"]) not in names and not live:
            chk.add(it["where"], f'under={it["under"]}: no such track{did_you_mean(str(it["under"]), names)} '
                                 f'(tracks: {", ".join(sorted(names))})')
        if it.get("under") and it.get("duck") is None:
            chk.add(it["where"], "under= goes with duck=-N (how many dB quieter)")
    for e in spec["effects"]:
        if e["on"] and e["on"] not in ("all", "master") and e["on"] not in names and not live:
            chk.add(e["where"], f'on={e["on"]}: no such track{did_you_mean(e["on"], names)} '
                                f'(tracks: {", ".join(sorted(names)) or "none yet"}, or all, master)')
    for t in spec["tracks"]:
        if t["name"] and t["name"] not in names and not live:
            chk.add(t["where"], f'no track "{t["name"]}"{did_you_mean(t["name"], names)} '
                                f'(tracks: {", ".join(sorted(names)) or "none yet"})')
    if not spec["items"] and not live:
        chk.add("plan", "nothing to play: add a clip, music, tone, noise, notes or drums line")


# ---------- the engines ----------

class Engine:
    """SoundCraft through its MCP server: in-process (headless) or bridged to the open app (--connect)."""

    def __init__(self, port: int | None = None) -> None:
        args = ["mcp"] + (["--connect", str(port)] if port else [])
        self.mcp = Mcp(APP.launch(*args), APP)
        self.scratch: list[Path] = []  # folders the app writes into, removed once it has stopped

    def run(self, ident: str, params: dict, where: str = ""):
        try:
            return self.mcp.tool_json("execute", {"command": ident, "params": params})
        except Failed as e:
            print(f"FAILED at {where or ident}: {e}")
            print("nothing was saved; fix that line and run again.")
            sys.exit(1)

    def close(self, kill: bool = False) -> None:
        """End the server, then remove its scratch folders. kill=True (the job failed or was stopped) ends it
        at once: given time, a headless app finishes the bounce it is in and writes the file after all."""
        try:
            if kill:
                self.mcp.proc.kill()
            else:
                self.mcp.proc.stdin.close()
            self.mcp.proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            self.mcp.proc.kill()
            self.mcp.proc.wait()
        for d in self.scratch:
            shutil.rmtree(d, True)


class Build:
    def __init__(self, eng: Engine, spec: dict) -> None:
        self.eng, self.spec, self.rate = eng, spec, spec["rate"]
        self.tracks: dict[str, int] = {}   # name -> id
        self.cursor: dict[str, float] = {}  # name -> end of the last thing placed (s)
        self.floor = 0.0                    # where a track not used yet starts: the silence lines so far
        self.ranges: dict[str, list] = {}   # name -> [(start, end)] of audio placed
        self.slots: dict[str, int] = {}
        self.master: int | None = None
        self.ducked: list = []  # (track, [[start, end], ...]) for the duck report

    def run(self, ident, params, where=""):
        return self.eng.run(ident, params, where)

    def tid(self, name: str, where: str = "") -> int:
        if name not in self.tracks:
            fail(f'{where or "plan"}: no track "{name}"{did_you_mean(name, self.tracks)} '
                 f'(tracks: {", ".join(self.tracks) or "none"})')
        return self.tracks[name]

    def adopt(self, session: dict) -> None:
        """An open session's tracks: plan lines naming them add to them, after what is already there."""
        rate = session.get("sample_rate") or self.rate
        self.rate = rate
        for t in session.get("tracks", []):
            if t["kind"] == "master":
                self.master = t["id"]
                continue
            self.tracks[t["name"]] = t["id"]
            self.cursor[t["name"]] = max([0.0] + [c["end"] / rate for c in t.get("clips", [])])
            self.slots[t["id"]] = len(t.get("inserts") or [])

    def track(self, name: str, kind: str = "audio", where: str = "", instrument: str | None = None) -> int:
        if name not in self.tracks:
            p = {"kind": kind, "name": name}
            if kind == "audio":
                p["format"] = "stereo"
            if instrument:
                p["instrument"] = instrument
            self.tracks[name] = self.run("track.new", p, where)["tracks"][0]
            self.cursor.setdefault(name, self.floor)
        return self.tracks[name]

    def start(self, name: str) -> float:
        """Where the next unplaced thing on a track goes: after its last one (or the silences so far)."""
        return self.cursor.get(name, self.floor)

    def silence(self, it: dict) -> None:
        """A gap: on the named track, or on every track (and on those not used yet)."""
        if it["track"] is not None:
            self.cursor[it["track"]] = self.start(it["track"]) + it["seconds"]
            return
        self.floor += it["seconds"]
        for name in self.cursor:
            self.cursor[name] += it["seconds"]

    def build(self) -> None:
        sp = self.spec
        if sp["tempo"]:
            self.run("event.tempo", {"bpm": sp["tempo"]}, "tempo")
        for name, s in sp["synths"].items():
            tid = self.track(name, "instrument", s["where"], s["plugin"])
            if s["file"]:
                self.run("mix.sampler_load", {"track": tid, "path": s["file"]}, s["where"])
            if s["params"]:
                self.run("mix.instrument", {"track": tid, "plugin": s["plugin"], "params": s["params"]}, s["where"])
            if s["volume"] is not None:
                self.run("mix.volume", {"tracks": [tid], "db": s["volume"]}, s["where"])
        music = [it for it in sp["items"] if it["kind"] == "music"]
        for it in sp["items"]:
            if it["kind"] in ("clip",):
                self.media(it)
            elif it["kind"] == "silence":
                self.silence(it)
            elif it["kind"] in ("tone", "noise"):
                self.generate(it)
            elif it["kind"] in ("notes", "drums"):
                self.midi(it)
        for it in music:  # after everything else, so fill=true knows the end
            self.media(it)
        for e in sp["effects"]:
            self.effect(e)
        for t in sp["tracks"]:
            self.track_settings(t)
        for d in sp["ducks"]:  # after the faders: ducking writes levels relative to them
            self.duck(d)
        for s in sp["steps"]:
            self.run(s["id"], s["params"], s["_where"])

    def end(self) -> float:
        """Where the saved file ends: exactly `bars` bars, or the last sound plus any reverb/echo tail."""
        if self.spec.get("bars"):
            return self.spec["bars"] * 4 * 60 / (self.spec.get("tempo") or 120)
        return max([self.floor] + list(self.cursor.values())) + self.tail()

    def tail(self) -> float:
        plugs, t = catalog()["plugins"], 0.0
        for e in self.spec.get("effects", []):
            p = plugs.get(e["plugin"], {})
            dflt = {q["id"]: q["default"] for q in p.get("params", [])}
            val = {**dflt, **e["params"]}
            if p.get("category") == "Reverb":
                t = max(t, val.get("decay", 1.5) + val.get("pre_delay", 0) / 1000)
            elif p.get("category") in ("Delay",) or e["plugin"] == "mod_delay":
                fb = abs(val.get("feedback", 30)) / 100
                t = max(t, min(6.0, val.get("time", 250) / 1000 * (1 + 4 * fb)))
        return round(t, 3)

    def media(self, it: dict) -> None:
        w = it["where"]
        tid = self.track(it["track"], "audio", w)
        pos = it["at"] if it["at"] is not None else self.start(it["track"])
        r = self.run("file.import_audio", {"path": it["path"], "track": tid, "new_tracks": False, "at": sec(pos)}, w)
        clip = r["imported"][0]["clip"]
        length = it["to"] - it["from"]
        if it["from"] > 0 or it["to"] < it["length"]:
            self.run("edit.trim_clip", {"clip": clip, "start": sec(pos + it["from"]), "end": sec(pos + it["to"])}, w)
            if it["from"] > 0:
                self.run("edit.move_clips", {"clips": [clip], "to": sec(pos)}, w)
        if it["pitch"]:
            self.run("audiosuite.process", {"process": "pitch_shift", "params": {"semitones": it["pitch"]},
                                            "clips": [clip]}, w)
        if it["reverse"]:
            self.run("audiosuite.process", {"process": "reverse", "clips": [clip]}, w)
        if it["kind"] == "clip" and it["volume"] is not None:
            self.run("clip.gain", {"clips": [clip], "db": it["volume"]}, w)
        if it["kind"] == "music" and it["volume"] is not None:
            self.run("mix.volume", {"tracks": [tid], "db": it["volume"]}, w)
        count = int(it["loop"] or 1)
        if it["fill"]:
            other = max([0.0] + [v for k, v in self.cursor.items() if k != it["track"]])
            count = max(1, -(-int((other - pos) * 1000) // int(length * 1000)))
            if count > 1:
                self.run("clip.loop", {"clips": [clip], "length": int(round((other - pos) * self.rate))}, w)
            end = max(pos + length, other)
        else:
            if count > 1:
                self.run("clip.loop", {"clips": [clip], "count": count}, w)
            end = pos + length * count
        if count > 1:
            self.loop_fades(tid, pos, end, it, w)
        else:
            self.fades(clip, it, w)
        self.cursor[it["track"]] = max(self.cursor.get(it["track"], 0.0), end)
        self.ranges.setdefault(it["track"], []).append((pos, end))

    def fades(self, clip, it, w, sides=("in", "out")):
        for side in sides:
            key = "fade_" + side
            if it.get(key):  # linear: the level falls evenly over the whole fade
                self.run("edit.fades_create", {"clip": clip, "side": side, "length": int(it[key] * self.rate),
                                               "shape": "linear"}, w)

    def pieces(self, tid: int, pos: float, end: float) -> list[dict]:
        """The clips on a track between pos and end (s), in order: a looped clip is its copies, side by side."""
        inspect = self.run("session.inspect", {"detail": "summary"}, "loop")
        clips = next((t.get("clips") or [] for t in inspect.get("tracks", []) if t["id"] == tid), [])
        lo, hi = round(pos * self.rate) - 1, round(end * self.rate) + 1
        return sorted((c for c in clips if c["start"] >= lo and c["end"] <= hi), key=lambda c: c["start"])

    def loop_fades(self, tid: int, pos: float, end: float, it: dict, w: str) -> None:
        """Fades on a looped clip go on the whole sound, not on each repeat: the fade-in on the first copy,
        the fade-out on the last. A last copy cut short (fill=true) and shorter than the fade-out is first
        joined to the copy before it (edit.consolidate), so the fade runs its whole length."""
        if not (it.get("fade_in") or it.get("fade_out")):
            return
        got = self.pieces(tid, pos, end)
        if not got:
            fail(f"{w}: the looped clip is not on its track (SoundCraft moved it?)")
        last = got[-1]
        if it.get("fade_out") and last["end"] - last["start"] < it["fade_out"] * self.rate and len(got) > 1:
            self.run("edit.consolidate", {"tracks": [tid], "start": sec(got[-2]["start"] / self.rate),
                                          "end": sec(last["end"] / self.rate)}, w)
            got = self.pieces(tid, pos, end)
        self.fades(got[0]["id"], it, w, ("in",))
        self.fades(got[-1]["id"], it, w, ("out",))

    def generate(self, it: dict) -> None:
        w = it["where"]
        tid = self.track(it["track"], "audio", w)
        pos = it["at"] if it["at"] is not None else self.start(it["track"])
        r = self.run("audiosuite.process", {"process": "signal_generator", "tracks": [tid], "start": sec(pos),
                                            "end": sec(pos + it["seconds"]),
                                            "params": {"waveform": it["wave"], "freq": it["freq"],
                                                       "level": it["level"]}}, w)
        clips = r.get("clips") or []
        if clips:
            self.fades(clips[0], it, w)
        self.cursor[it["track"]] = max(self.cursor.get(it["track"], 0.0), pos + it["seconds"])
        self.ranges.setdefault(it["track"], []).append((pos, pos + it["seconds"]))

    def midi(self, it: dict) -> None:
        w, name = it["where"], it["track"]
        tid = self.tracks[name]
        bpm = self.spec["tempo"] or 120
        tick = 60 / bpm / PPQ
        pos = it["at"] if it["at"] is not None else self.start(name)
        total = it["ticks"] * it["repeat"]
        r = self.run("midi.new_clip", {"track": tid, "start": sec(pos), "length": sec(max(total, 1) * tick)}, w)
        clip = r["clip"]
        for k in range(it["repeat"]):
            for n in it["notes"]:
                start, pitches, length = n[0], n[1], n[2]
                vel = n[3] if len(n) > 3 else it["velocity"]
                for p in pitches:
                    self.run("midi.note_add", {"clip": clip, "pitch": p, "start_ticks": start + k * it["ticks"],
                                               "length_ticks": length, "velocity": vel}, w)
        self.cursor[name] = max(self.cursor.get(name, 0.0), pos + total * tick)
        self.ranges.setdefault(name, []).append((pos, pos + total * tick))

    def duck(self, it: dict) -> None:
        """A track quieter by `duck` dB wherever the other tracks (or `under`) play. SoundCraft's automation is
        an absolute level, so it is the track's own level (its volume=, or a track line's) plus `duck`."""
        w = it["where"]
        base = next((t["volume"] for t in reversed(self.spec["tracks"])
                     if t["name"] == it["track"] and t.get("volume") is not None), None)
        if base is None:
            base = it["volume"] if it["volume"] is not None else \
                (self.spec["synths"].get(it["track"]) or {}).get("volume") or 0.0
        unders = [str(it["under"])] if it["under"] else [t for t in self.ranges if t != it["track"]]
        spans = sorted(r for t in unders for r in self.ranges.get(t, []))
        merged = []
        for s, e in spans:
            s, e = max(0.0, s - 0.15), e + 0.15
            if merged and s <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        tid = self.tid(it["track"], w)
        for s, e in merged:
            self.run("automation.write_range", {"track": tid, "param": "volume", "start": sec(s), "end": sec(e),
                                                "value": base + it["duck"]}, w)
        self.ducked.append((it["track"], merged))

    def target_tracks(self, on: str) -> list[int]:
        if on == "master":
            return [self.master_track()]
        if on == "all":
            return list(self.tracks.values())
        return [self.tid(on)]

    def master_track(self) -> int:
        if self.master is None:
            self.master = self.run("track.new", {"kind": "master", "name": "Master"}, "master")["tracks"][0]
        return self.master

    def effect(self, e: dict) -> None:
        for tid in self.target_tracks(e["on"]):
            slot = self.slots.get(tid, 0)
            if slot > 9:
                fail(f"{e['where']}: a track holds at most 10 effects")
            self.run("mix.insert", {"track": tid, "slot": slot, "plugin": e["plugin"], "params": e["params"]},
                     e["where"])
            self.slots[tid] = slot + 1

    def track_settings(self, t: dict) -> None:
        tid, w = self.tid(t["name"], t["where"]), t["where"]
        if t.get("volume") is not None:
            self.run("mix.volume", {"tracks": [tid], "db": t["volume"]}, w)
        if t.get("pan") is not None:
            p = t["pan"]
            left, right = (-1.0, 1 + 2 * p) if p <= 0 else (-1 + 2 * p, 1.0)
            for idx, val in ((0, left), (1, right)):  # stereo balance: both channels move toward the side
                self.run("mix.pan", {"tracks": [tid], "pan": round(val, 3), "index": idx}, w)
        if t.get("mute") is not None:
            self.run("mix.mute", {"tracks": [tid], "value": t["mute"]}, w)


# ---------- make ----------

def load(plan: str, live: bool = False) -> dict:
    text, base = read_plan_text(plan, words=set(USAGE) | {"step"})
    chk = Problems()
    spec = prepare(text, base, chk, live)
    report(chk)
    return spec


def bounce(build: Build, dst: Path, spec: dict, normalize: bool) -> dict:
    fmt_ = NATIVE.get(dst.suffix.lower(), "wav")
    p = {"path": str(dst), "format": fmt_, "bit_depth": spec["bits"], "end": sec(build.end())}
    if normalize:
        p["normalize"] = True
    return build.run("file.bounce_mix", p, "saving")


def save_mix(build: Build, dst: Path, spec: dict) -> None:
    """Bounce (two passes for a loudness target), convert if needed, report what was saved."""
    if dst.suffix.lower() == ".scraft":  # an existing one got here only through guard() and --replace
        build.run("session.save_as", {"path": str(dst), "replace": REPLACE and dst.exists()}, "saving")
        if not dst.exists():
            fail(f"SoundCraft reported success but {dst} is not there")
        print(f"saved {dst} (a SoundCraft session; open it with soundcraft-lite start {dst})")
        return
    if dst.suffix.lower() in VIA_FFMPEG and not shutil.which("ffmpeg"):
        fail(f"SoundCraft saves .wav .flac .aif only, and ffmpeg (needed for {dst.suffix}) is not installed: "
             "save .wav or .flac instead")
    # SoundCraft bounces only into a scratch folder of ours, never beside OUT: a bounce it is still writing
    # when the job fails or is stopped (Ctrl-C, a time limit) can land only there. The finished file is moved
    # (or ffmpeg writes) to a hidden name beside OUT, renamed to OUT on success and removed on every failure:
    # nothing half-written is left in the user's folder.
    tmpdir = Path(tempfile.mkdtemp(dir=state_tmp()))
    build.eng.scratch.append(tmpdir)
    hidden = dst.with_name("." + dst.name + ".part" + dst.suffix)
    try:
        native = dst.suffix.lower() in NATIVE
        part = tmpdir / ("mix" + (dst.suffix if native else ".wav"))
        res = bounce(build, part, spec, spec["normalize"])
        if spec["loudness"] is not None:
            res = reach_loudness(build, part, spec, res)
        if not part.exists():
            fail(f"SoundCraft reported success but {part} is not there")
        if native:
            try:
                part.replace(hidden)
            except OSError:  # another file system (the cache and OUT's folder): copy
                shutil.copyfile(part, hidden)
        else:
            r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(part), str(hidden)], capture_output=True,
                               text=True)
            if r.returncode or not hidden.exists():
                fail(f"ffmpeg could not write {dst.name}: {(r.stderr.strip().splitlines() or ['?'])[-1]}")
        hidden.replace(dst)
    finally:
        shutil.rmtree(tmpdir, True)
        hidden.unlink(missing_ok=True)
    loud = f"loudness {res['lufs']:.1f} LUFS" if res["lufs"] > -100 else "too short to measure loudness (normal for short sounds)"
    if dst.suffix.lower() in VIA_FFMPEG:
        loud += f", measured before {dst.suffix} encoding, which can move it a few tenths"
    print(f"saved {dst} ({fmt(round(res['seconds'], 2))} s, peak {res['peak_db']:.1f} dB, {loud})")
    if res["peak_db"] < -60:
        print("warning: the mix is silent or nearly so; check the plan's volumes and that clips landed")
    elif res.get("true_peak_db", res["peak_db"]) > -0.05 and not spec["normalize"]:
        print(f"warning: the true peak is {res.get('true_peak_db', res['peak_db']):.1f} dB, so it may distort when "
              "played or encoded: lower the volumes or the loudness target, or add "
              "`effect maximizer on=master ceiling=-2`")


def reach_loudness(build: Build, part: Path, spec: dict, res: dict) -> dict:
    """Turn the master up or down to the LUFS target. When that would push peaks past -1 dB, a maximizer
    on the master raises the loudness instead (its threshold, a few passes), keeping peaks at -1 dB."""
    target = spec["loudness"]
    if res["lufs"] < -70:
        fail("the mix is silent, so it has no loudness to adjust: check the plan's clips and volumes")
    delta = target - res["lufs"]
    master = build.master_track()
    slot = build.slots.get(master, 0)
    if res.get("true_peak_db", res["peak_db"]) + delta <= -1 and delta <= 24:
        # a Gain plug-in, not the fader: the fader stops at +12 dB
        build.run("mix.insert", {"track": master, "slot": slot, "plugin": "gain", "params": {"gain": round(delta, 2)}},
                  "loudness")
        build.slots[master] = slot + 1
        return bounce(build, part, spec, False)
    build.run("mix.insert", {"track": master, "slot": slot, "plugin": "maximizer",
                             "params": {"threshold": 0, "ceiling": -1.5}}, "loudness")
    build.slots[master] = slot + 1
    threshold = 0.0
    for _ in range(5):
        threshold = max(-30.0, min(0.0, threshold - (target - res["lufs"])))
        build.run("mix.insert_params", {"track": master, "slot": slot, "params": {"threshold": round(threshold, 2)}},
                  "loudness")
        res = bounce(build, part, spec, False)
        if abs(res["lufs"] - target) < 0.3 or threshold <= -30:
            break
    print(f"ok  peaks held at -1.5 dB by a maximizer on the master (threshold {fmt(round(threshold, 1))} dB) "
          "to reach the loudness")
    if abs(res["lufs"] - target) >= 0.5:
        print(f"warning: reached {res['lufs']:.1f} LUFS, not {fmt(target)}: the mix can't get that loud cleanly")
    return res


def state_tmp() -> str:
    d = STATE / "tmp"
    d.mkdir(parents=True, exist_ok=True)
    return str(d)


def step_files(steps: list[dict]) -> tuple[list[Path], list[Path]]:
    """The files step lines read and write (STEP_READS, STEP_WRITES), relative names from here. Those params
    become the absolute files (SoundCraft doesn't expand ~), so the app writes exactly what the guard checked."""
    reads, writes = [], []
    for s in steps:
        params = s.get("params") or {}
        if s["id"] not in STEP_READS and s["id"] not in STEP_WRITES and isinstance(params, dict):
            # any other command that reads files (lite.step_files): the existing ones it names are inputs too
            doc = command_doc(catalog()["commands"].get(s["id"]))
            reads.extend(f for f in lite_step_files(s["id"], params, doc).reads if f not in reads)
            continue
        for table, into in ((STEP_READS, reads), (STEP_WRITES, writes)):
            for key in table.get(s["id"], ()):
                v = params.get(key)
                files = [Path(f).expanduser().resolve() if isinstance(f, str) and f else f
                         for f in (v if isinstance(v, list) else [v] if v else [])]
                into.extend(f for f in files if isinstance(f, Path))
                if files:
                    files = [str(f) if isinstance(f, Path) else f for f in files]
                    params[key] = files if isinstance(v, list) else files[0]
    return reads, writes


def plan_inputs(spec: dict, steps: bool = True) -> list[Path]:
    """Every file the plan reads: clips, music, sampler sounds, and (steps=True) what step lines import."""
    return [Path(p) for p in spec["files"]] + [Path(s["file"]) for s in spec["synths"].values() if s["file"]] + \
        (step_files(spec["steps"])[0] if steps else [])


def guard(targets: list, inputs: list[Path], steps: list[dict] = ()) -> None:
    """Every file this job writes (OUT and what step lines write), checked against every file it reads before
    anything is written. A folder a step writes into (export_clips, bounce_stems) may not hold an input."""
    reads, writes = step_files(list(steps))
    ins = [*inputs, *reads]
    guard_outputs([*targets, *writes], ins)
    for w in writes:
        if w.is_dir() and any(w in Path(i).resolve().parents for i in ins):
            fail(f"{w} holds input files: write into another folder, inputs are never overwritten")


def cmd_make(plan: str, out: str) -> None:
    spec = load(plan)
    guard([Path(out)], plan_inputs(spec), spec["steps"])
    dst = out_path(out, plan_inputs(spec), KINDS)
    eng, done = Engine(), False
    try:
        eng.run("session.new", {"sample_rate": spec["rate"]}, "rate")
        b = Build(eng, spec)
        b.build()
        save_mix(b, dst, spec)
        done = True
        for track, regions in b.ducked:
            duck_report(b, track, regions)
    finally:
        eng.close(kill=not done)


def span_db(path: Path, spans: list) -> float | None:
    """RMS level (dBFS) of a 16-bit WAV over [(start, end)] seconds, every channel's samples counted; None when
    the spans hold no samples. Only the spans are read, WAV_BLOCK frames at a time: a long mix costs little."""
    import array
    import math
    import operator
    import wave
    total, count = 0, 0
    with wave.open(str(path), "rb") as f:
        rate, ch, width, n = f.getframerate(), f.getnchannels(), f.getsampwidth(), f.getnframes()
        if width != 2:
            raise Failed(f"{path.name}: the duck check reads 16-bit WAV, not {8 * width}-bit")
        for a, b in spans:
            lo, hi = max(0, int(a * rate)), min(n, int(b * rate))
            if lo >= hi:
                continue
            f.setpos(lo)
            left = hi - lo
            while left > 0:
                raw = f.readframes(min(left, WAV_BLOCK))
                if not raw:
                    break
                got = array.array("h")
                got.frombytes(raw[:len(raw) - len(raw) % 2])
                if sys.byteorder == "big":
                    got.byteswap()
                total += sum(map(operator.mul, got, got))
                count += len(got)
                left -= len(raw) // (ch * width)
    if not count:
        return None
    r = math.sqrt(total / count) / 2 ** (8 * width - 1)
    return 20 * math.log10(r) if r > 0 else -120.0


def duck_report(b: Build, track: str, regions: list) -> None:
    """Prove the ducking: the ducked track alone, its level inside the duck regions and outside them."""
    if not regions:
        print(f"warning: {track} was not ducked anywhere: nothing else plays at the same time")
        return
    tid = b.tracks[track]
    plays = sorted(b.ranges.get(track, []))
    inside = [(max(s, p0), min(e, p1)) for s, e in regions for p0, p1 in plays if min(e, p1) > max(s, p0)]
    outside, cuts = [], sorted(regions)
    for p0, p1 in plays:
        t = p0
        for s, e in cuts:
            if e <= t or s >= p1:
                continue
            if s > t:
                outside.append((t, s))
            t = max(t, e)
        if t < p1:
            outside.append((t, p1))
    with tempfile.TemporaryDirectory(dir=state_tmp()) as tmp:
        wav = Path(tmp) / "solo.wav"
        b.run("mix.solo", {"tracks": [tid], "value": True, "exclusive": True}, "duck check")
        b.run("file.bounce_mix", {"path": str(wav), "format": "wav", "bit_depth": 16, "end": sec(b.end())},
              "duck check")
        b.run("mix.clear_solos", {}, "duck check")
        din = span_db(wav, [(s + 0.2, e - 0.2) for s, e in inside if e - s > 0.5] or inside)
        dout = span_db(wav, [(s + 0.2, e - 0.2) for s, e in outside if e - s > 0.5] or outside)
    where = ", ".join(f"{fmt(round(s, 2))}-{fmt(round(e, 2))} s" for s, e in regions[:6])
    more = f" and {len(regions) - 6} more" if len(regions) > 6 else ""
    if din is None or dout is None:
        print(f"ok  {track} ducked at {where}{more}")
        return
    print(f"ok  {track} ducked at {where}{more}: {track} alone is {dout:.1f} dB outside, {din:.1f} dB inside "
          f"({dout - din:.1f} dB down)")


def cmd_check(plan: str) -> None:
    spec = load(plan)
    n = len(spec["items"]) + len(spec["effects"]) + len(spec["steps"])
    print(f"ok: {n} line(s) to build, nothing wrong found")


# ---------- looking at sound ----------

def cmd_info(path: str) -> None:
    try:
        p = resolve(path, Path.cwd(), "FILE")
    except Failed as e:
        fail(str(e))
    if p.suffix.lower() == ".scraft":
        print(APP.cli("info", str(p)).strip())
        return
    try:
        d = file_info(p)
    except Failed as e:
        fail(str(e))
    print(f"{p.name}: {fmt(round(d['seconds'], 2))} s, {d['sample_rate']} Hz, {d['channels']} channel(s), "
          f"{d['format']} {d.get('sample_format', '')}".rstrip())


def cmd_levels(path: str, n: int) -> None:
    try:
        p = resolve(path, Path.cwd(), "FILE")
        file_info(p)
    except Failed as e:
        fail(str(e))
    with tempfile.TemporaryDirectory(dir=state_tmp()) as t:
        wav = Path(t) / "l.wav"
        eng = Engine()
        try:
            eng.run("session.new", {"sample_rate": 48000})
            eng.run("file.import_audio", {"path": str(p)})
            res = eng.run("file.bounce_mix", {"path": str(wav), "format": "wav", "bit_depth": 16})
        finally:
            eng.close()
        lv = wav_levels(wav, n)
    loud = f"loudness {res['lufs']:.1f} LUFS" if res["lufs"] > -100 else "too short to measure loudness"
    print(f"{p.name}: {fmt(round(lv['seconds'], 2))} s, {loud}, "
          f"peak {lv['peak_db']:.1f} dB, average {lv['rms_db']:.1f} dB")
    step = lv["seconds"] / n
    for i, db in enumerate(lv["slices_db"]):
        bar = "#" * max(0, int((db + 60) / 2.5))
        label = "silent" if db < -70 else f"{db:6.1f} dB"
        print(f"  {fmt(round(i * step, 2)):>6}-{fmt(round((i + 1) * step, 2)):<6} s  {label:>9}  {bar}")


# ---------- lookups ----------

def cmd_effects(name: str | None) -> None:
    plugs = catalog()["plugins"]
    if not name:
        groups: dict = {}
        for pid, p in plugs.items():
            if not p["instrument"]:
                groups.setdefault(p["category"], []).append(pid)
        print("effects (effect NAME on=TRACK|all|master SETTING=VALUE):")
        for g, ids in groups.items():
            print(f"  {g}: {', '.join(ids)}")
        print("settings of one: soundcraft-lite effects NAME")
        return
    pid = plugin_id(name)
    if not pid:
        fail(f'no effect "{name}"{did_you_mean(name, plugs)}; list them: soundcraft-lite effects')
    describe_plugin(pid)


def describe_plugin(pid: str) -> None:
    p = catalog()["plugins"][pid]
    print(f"{pid} ({p['name']}, {p['category']}{', instrument' if p['instrument'] else ''}):")
    for q in p["params"]:
        if q.get("choices"):
            print(f"  {q['id']}: one of {', '.join(q['choices'])} (default {q['choices'][int(q['default'])]})")
        else:
            unit = f" {q['unit']}" if q.get("unit") and q["unit"] not in ("Linear", "Choice") else ""
            print(f"  {q['id']}: {fmt(round(q['min'], 3))} to {fmt(round(q['max'], 3))}{unit}, "
                  f"default {fmt(round(q['default'], 3))}")


def cmd_instruments() -> None:
    for word, pid in INSTRUMENTS.items():
        print(f"instrument={word}:")
        describe_plugin(pid)
    print("drums: " + ", ".join(f"{k}" for k in DRUMS) + "   (drums NAME kick=x...x... snare=....x...)")
    print("notes: C4 (middle C), F#3, Bb2, 60 (MIDI), - (rest), C4+E4+G4 (chord), C4:1/4 (length)")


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

def live_state() -> dict:
    try:
        return json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("the app is not started: run soundcraft-lite start")


def write_state(port: int, pid: int, opened: list[Path]) -> None:
    """The started app: its port, its PID (quit) and the files it has open (save never writes over them)."""
    (STATE / "state.json").write_text(json.dumps({"port": port, "pid": pid, "open": [str(p) for p in opened]}))


def opened() -> list[Path]:
    """The files the started app opened: the start FILE and what show/do lines imported."""
    try:
        return [Path(p) for p in json.loads((STATE / "state.json").read_text()).get("open", [])]
    except (OSError, ValueError, AttributeError):
        return []


def remember(paths: list[Path]) -> None:
    """Add files the open app now reads (a show/do line that imports) to its state."""
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        return
    st["open"] = list(dict.fromkeys([*st.get("open", []), *map(str, paths)]))
    (STATE / "state.json").write_text(json.dumps(st))


def session_inputs(inspect: dict) -> list[Path]:
    """The open session's own file and its sources (relative ones sit beside the session) from session.inspect."""
    path = inspect.get("path")
    base = Path(path).parent if path else None
    out = [Path(path)] if path else []
    for src in inspect.get("sources") or []:
        p = Path(src.get("path") or "")
        if p.is_absolute():
            out.append(p)
        elif base and str(p) not in ("", "."):
            out.append(base / p)
    return out


def live_engine() -> Engine:
    st = live_state()
    try:
        socket.create_connection(("127.0.0.1", st["port"]), timeout=2).close()
    except OSError:
        fail("the app is not running (closed?): run soundcraft-lite start")
    return Engine(st["port"])


def cmd_start(file: str | None, port: int, quiet: bool) -> None:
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
    run = APP.launch("--control", str(port), *(["--no-audio"] if quiet else []), *extra, gui=True,
                     env={"SOUNDCRAFT_CONFIG_DIR": str(STATE / "config")})  # any install's window (2026-12-03)
    proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            **detached())
    for _ in range(90):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            write_state(port, proc.pid, [Path(f) for f in extra])
            print(f"SoundCraft is open, remote control on port {port}")
            return
        except OSError:
            APP.stopped(proc, STATE / "app.log")  # a native app that died at once
            time.sleep(0.5)
    fail(f"SoundCraft did not start in 45 s; see {STATE / 'app.log'}")


def cmd_show(plan: str) -> None:
    spec = load(plan, live=True)
    guard([], [*opened(), *plan_inputs(spec)], spec["steps"])
    eng = live_engine()
    try:
        inspect = eng.run("session.inspect", {"detail": "summary"})
        # what step lines write: never the open session's file or a sound it plays, checked before any line runs
        guard([], [*opened(), *session_inputs(inspect), *plan_inputs(spec)], spec["steps"])
        remember(plan_inputs(spec))
        if spec["rate"] != 48000:
            print("note: rate lines only apply to make (the open session keeps its rate)")
        b = Build(eng, spec)
        b.adopt(inspect)
        b.build()
    finally:
        eng.close()
    print(f"ok: the plan is in the open session ({len(b.tracks)} track(s), {fmt(round(b.end(), 2))} s); "
          "save it with: soundcraft-lite save OUT")


def cmd_do(ident: str, rest: list[str]) -> None:
    chk = Problems()
    s = parse_step("do", " ".join([ident, *rest]), chk)
    if s:
        check_steps([s], catalog()["commands"], chk, lookup="soundcraft-lite commands WORD", refuse_writes=False)
        check_step_writes([s], chk, opened())
    report(chk, then="run")
    guard([], opened(), [s])
    eng = live_engine()
    try:
        if step_files([s])[1]:  # it writes a file: never one the open session reads
            guard([], [*opened(), *session_inputs(eng.run("session.inspect", {"detail": "summary"}))], [s])
        remember(step_files([s])[0])
        print(json.dumps(eng.run(s["id"], s["params"], "do"))[:3000])
    finally:
        eng.close()


def cmd_save(out: str) -> None:
    guard([Path(out)], opened())  # the file start opened: refused before the app is even asked
    dst = out_path(out, opened(), KINDS)
    eng = live_engine()
    try:
        b = Build(eng, {"bits": 16, "normalize": False, "loudness": None, "rate": 48000})
        inspect = eng.run("session.inspect", {"detail": "summary"})
        guard([dst], [*opened(), *session_inputs(inspect)])  # the open session's file and every source it plays
        b.cursor = {"session": inspect.get("length_samples", 0) / inspect.get("sample_rate", 48000)}
        save_mix(b, dst, b.spec)
    finally:
        eng.close()


def cmd_quit() -> None:
    try:
        st = json.loads((STATE / "state.json").read_text())
    except (OSError, ValueError):
        fail("no app was started by soundcraft-lite")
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
    need = {"make": 2, "check": 1, "info": 1, "levels": 1, "effects": 0, "instruments": 0, "commands": 0,
            "params": 1, "start": 0, "show": 1, "do": 1, "save": 1, "quit": 0}
    if cmd not in need:
        fail(f'no command "{cmd}"{did_you_mean(cmd, need)}; run soundcraft-lite with no arguments for help')
    port, quiet = LIVE_PORT, "--no-audio" in args
    args = [a for a in args if a != "--no-audio"]
    if "--port" in args:
        i = args.index("--port")
        if i + 1 >= len(args) or not args[i + 1].isdigit():
            fail("--port needs a number")
        port = int(args[i + 1])
        del args[i:i + 2]
    if len(args) < need[cmd]:
        fail(f"{cmd} needs {need[cmd]} argument(s); run soundcraft-lite with no arguments for help")
    if cmd == "make":
        args = plan_and_out(args, plan_first=True)  # either order works
    for sig in (signal.SIGTERM, *([signal.SIGHUP] if hasattr(signal, "SIGHUP") else [])):  # a time limit's kill runs the clean-ups, as Ctrl-C does
        signal.signal(sig, stopped)
    try:
        if cmd == "levels":
            n = int(args[1]) if len(args) > 1 and args[1].isdigit() else 12
            cmd_levels(args[0], max(1, min(n, 200)))
            return
        {"make": lambda: cmd_make(args[0], args[1]), "check": lambda: cmd_check(args[0]),
         "info": lambda: cmd_info(args[0]), "effects": lambda: cmd_effects(" ".join(args) if args else None),
         "instruments": cmd_instruments, "commands": lambda: cmd_commands(args[0] if args else None),
         "params": lambda: cmd_params(args[0]), "start": lambda: cmd_start(args[0] if args else None, port, quiet),
         "show": lambda: cmd_show(args[0]), "do": lambda: cmd_do(args[0], args[1:]),
         "save": lambda: cmd_save(args[0]), "quit": cmd_quit}[cmd]()
    except Failed as e:
        fail(str(e))
    except KeyboardInterrupt:
        print(f"stopped before {cmd} finished" + (": nothing was saved" if cmd in ("make", "save") else ""))
        sys.exit(1)


def stopped(signum, frame) -> None:
    raise KeyboardInterrupt


if __name__ == "__main__":
    main(sys.argv[1:])
