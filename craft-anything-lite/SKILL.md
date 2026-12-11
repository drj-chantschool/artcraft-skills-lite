---
name: craft-anything-lite
description: Study the user's own files, game builds and programs with Craft Anything (ArtCraft's inspection workbench, any install on Linux or Windows) through one small tool, craft-anything-lite. Use to find out what a file is (format, engine, picture size, sound length, metadata), look inside or extract the user's own archives and game packs (zip, Godot .pck, Unity, Unreal .pak) to get their textures, sounds and models back, inspect their own executables (sections, imports, strings, functions, which compiler or engine), read SQLite saves, study a website's built files, diff two builds, archives, databases or pictures, and write an investigation report (Markdown or HTML) - or when the user mentions Craft Anything.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a craft-anything/
  app: Craft Anything 0.6.1 (48a9c5a60)
---

# Craft Anything (lite)

You study files by writing a PLAN (a few short lines) and running the `craft-anything-lite`
tool in the shell. It prints the findings in plain lines and exits 0 on success, 1 on failure.
If `craft-anything-lite` is not found, run `python3 <this skill's folder>/scripts/ca.py` (`python` on Windows) instead.

## Rules

1. Only inspect what the user owns or has permission to inspect (their own games, builds,
   sites, saves). Never use this to clone or copy someone else's app, game, site or brand, or
   to get around licensing, DRM or protections. If unsure whose a file is, ask.
2. Never overwrite the user's files: save to a new name. The tool refuses an OUT that already
   exists; when you remake your own output after a fix, add `--replace`.
3. Most words read inside files, which needs the line `deep` at the top of the plan (Craft
   Anything's Deep mode; Clean room, the default, reads nothing inside a file). Write `deep`
   only for the user's own files or ones they may inspect. `run` (starting a program) needs
   the line `allow-run`: only for the user's own program, after asking them.
4. Use only `craft-anything-lite`. Do not write your own Python, unzip or strings code.
5. When `make` reports problems, fix those lines in the plan and run it again. Never write a
   program to repair a plan: rewrite the plan.
6. Not done by this tool, ask the user first: `chat`, `rebuild`, `setup`, `uninstall`, `ai`
   (they send data to AI services or change the user's agent apps), installing engines
   (Ghidra, adb, jadx, frida), and websites on the internet (no browser in this install).

## The tool

```
craft-anything-lite make PLAN OUT     run the PLAN (a file, or lines in quotes); save OUT
craft-anything-lite check PLAN        report every mistake without running
craft-anything-lite look PATH...      what files are (no app): kind, picture size, sound
                                      length; a folder's files; a report's headings
craft-anything-lite kinds             which words read which kinds of file
craft-anything-lite commands [WORD] | params TOOL    Craft Anything tools, for step lines
```

OUT decides what is saved: `.md` `.html` `.txt` a report; `.json` the evidence; a name with
no ending (a folder) for extracted files plus `report.md`; `-` prints only, saves nothing.

## The plan

One thing per line, run in order. A word's FILE can be left out: it means the last file
named. Settings are `key=value` at the end of the line. File names need no quotes.

```
deep
question Which engine does my build use, and what changed since 1.2?
engine ~/Games/MyGame
triage ~/Games/MyGame/MyGame.x86_64
strings find=version
diff ~/Games/MyGame-1.2/MyGame.x86_64 ~/Games/MyGame/MyGame.x86_64
finding It is a Godot 4.2 game; 1.3 changed the score code
```

- `triage FILE` what it is; `inspect FILE` the right reader for its kind (.pyc, .wasm,
  plist, pcap, AI model, database...).
- `list FILE|FOLDER [find=TEXT]` what is inside a zip, Godot .pck, Unity file, Unreal .pak
  or folder. `extract FILE [only=TEXT] [into=SUBFOLDER]` takes the files out (OUT must be a
  folder). `engine FOLDER` which engine an installed game uses, and its packs.
- Programs (ELF, Windows .exe/.dll, Mach-O): `overview` (compiler, libraries, hardening),
  `sections`, `imports`, `exports`, `strings [find=]`, `functions [find=]`,
  `function NAME` (pseudo-C), `find TEXT` (the text and the code that uses it).
- `sqlite FILE [table=NAME] [limit=N]` (tables and their first 5 rows; `table=` one table),
  `text FILE [from=] [lines=]`, `site FOLDER` (a website's built files: pages, scripts, the
  addresses it calls).
- `diff OLD NEW`: two builds, archives, folders, databases, text files or PNG pictures. For
  programs it names the changed functions; add `function NAME` lines to see their code.
- `question TEXT` heads the report; `finding TEXT [confidence=derived]` adds your
  conclusion (it cites the lines above it). `run PROGRAM args=--help` (needs allow-run).
- `step TOOL key=value`: any Craft Anything tool (`commands WORD`, `params TOOL`); names
  and params are checked first. A tool's output folder is filled in for you, inside OUT.

More: `references/plan.md` (every word), `references/recipes.md` (tested plans),
`references/gotchas.md` (traps).

## A job, start to finish

1. `craft-anything-lite look FILE` (what it is, no app needed). Confirm the file is the
   user's (rule 1).
2. Write the plan with `deep` first, then `craft-anything-lite check PLAN`.
3. `craft-anything-lite make PLAN OUT`. Read the printed findings: they answer the question.
4. Check the output: `craft-anything-lite look OUT` must list the report's headings (or the
   extracted files with their sizes). If it says "no such file", the job failed: read the
   error, fix the plan, run again. Tell the user what was found, citing the printed lines.

## The open app

Craft Anything has no remote control, so this tool works headless only (no start/show/do).
