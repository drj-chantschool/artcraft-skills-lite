# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Agent skills for ArtCraft's apps, written for **small local models** (the user's Qwen 27B):
short SKILL.md, one wrapper tool per app with plain output, tested recipes. Linux, any
install of the apps (Flatpak, AppImage, .deb/.rpm/Arch package, .tar.gz; macOS untested;
Windows: the release installer's `Program Files\<App>\<app>-cli.exe`, installed by `install.ps1`,
tested with PdfCraft only). The goal is expert-level use of everything the creative apps can do. Skills (tool,
tested version): `photocraft-lite` (pc.py, 0.23.1), `filmcraft-lite` (fc.py, 0.21.0),
`lightcraft-lite` (lc.py, 0.22.0), `effectcraft-lite` (ec.py, 0.26.0), `anicraft-lite`
(ac.py, 0.3.0), `soundcraft-lite` (sc.py, 0.21.0), `texturecraft-lite` (tc.py, 0.6.1),
`materialcraft-lite` (mc.py, 0.4.1), `vectorcraft-lite` (vc.py, 0.25.1), `designcraft-lite`
(dc.py, 0.22.0), `figcraft-lite` (gc.py, 0.19.0), `pdfcraft-lite` (pf.py, 0.23.2),
`wordcraft-lite` (wc.py, 0.19.1), `deckcraft-lite` (kc.py, 0.20.0), `gridcraft-lite` (gr.py,
0.20.0), `cadcraft-lite` (cd.py, 0.21.0), `craft-anything-lite` (ca.py, 0.6.1); each app's
Flatpak is `ai.storyteller.<app>`, its releases `github.com/storytold/<app>`. Scope: every app in ArtCraft's Flatpak remote (the README
table lists them). craft-anything-lite inspects only what the user owns: clean room by
default, `deep`/`allow-run` only as explicit plan lines, and it never runs chat, rebuild,
setup or engine installs. Each is a
slimmed-down cut of the upstream midasmatterhorn/artcraft-skills (MIT, a sibling checkout
at `../artcraft-skills` is the reference for app internals); credit it in the README when
borrowing from it. Provenance lines (Workbench parses them; `tests/test_shared.py` pins
them): `upstream: midasmatterhorn/artcraft-skills@<full sha> <app>/` and `app: <App>
<version> (<9-char source commit>)` (the app's own commit, the one its `v<version>` tag
names on GitHub and `<app>-cli --version` prints where it prints one: the same in every
install, unlike the Flatpak build's commit the lines once held), in SKILL.md frontmatter `metadata`, as `# ` comments
after the tool's shebang, and as `<!-- -->` comments opening each `references/*.md`, the
same in every file of a skill. All skills are based on 3d9d630 (v2.3.0). Re-basing on newer
upstream or re-testing on a new app build means updating them in every file of that skill. Keep the line
format stable: Workbench's `wb upstream drift` parses it (`upstream.declared`); a format change
needs the parser updated too. The README's table is written from these lines by
`python3 shared/readme_table.py` (a new skill needs a line in its `PURPOSE`);
`tests/test_shared.py` fails when the README's table differs.

Conventions every skill follows (other tools, e.g. Workbench, rely on them): folder and
command named `<app>-lite`, SKILL.md well under 8 KB, `scripts/<x>.py` is the tool, it is
installed by `install.sh` (add new skills to its `all_skills` list).

There is no build or lint step. The tools are Python 3.11+, **standard library only**
(no Pillow; `fc.py` decodes PNG frames itself), so keep it that way.

## Making a new `*-lite` skill (the pattern)

1. **Research the app headless first** (`<app>-cli --help`, `commands --json`, run real
   jobs in /tmp, note every trap with its exact error). `../artcraft-skills/<app>/` has the
   internals. Find: the one-process form that chains a whole job (`run --script -`,
   `batch {open,steps,save}`, MCP stdio...), how commands list their params, whether names
   can stand in for returned ids, the live control port/token, and how to verify output.
2. **The tool** `scripts/<x>.py` imports `shared/lite.py` (copied next to it by
   `python3 shared/sync.py`; `tests/test_shared.py` fails on a stale copy). Shape: plan
   lines → `compile`/`prepare` collecting **every** problem in `Problems` (did-you-mean,
   the word's one-line `USAGE`, ranges and names from the app's own lists, `step ID
   key=value` checked by `check_steps`/`prose_params`, export/save steps refused) →
   `report()` → one app process → output by OUT's ending → `saved OUT (facts)`. A runtime
   failure names the plan line (`FAILED at line N`). `make` takes PLAN and OUT in either
   order (`lite.plan_and_out()` in `main`; the older tools document PLAN OUT, the document
   tools OUT PLAN to match `edit IN OUT PLAN`). Apps silently ignore unknown params and
   names in many places (DeckCraft, GridCraft, WordCraft, VectorCraft): the tool checks.
3. **Commands every tool has**: `make`/`edit`, `check`, lookups of the names a plan can
   use, `commands [WORD]`, `params ID`, a no-vision check (`look`: lite.describe 3x3
   colours; `levels` for sound), a `sheet`/`frame` for models that see, and live
   `start/show/do/save/quit` with `<APP>_LITE_STATE` and its own port (never the app's
   default, never `--die-with-parent` on the app, quit by PID, token only via env).
4. **SKILL.md** in the shared shape (frontmatter that triggers on the jobs, Rules, The
   tool, The plan, A job start to finish ending with an output-exists check, The open
   app); references `plan.md`, `recipes.md` (only what ran), `gotchas.md` (only traps met).
5. **Tests** `tests/test_<x>.py`: headless against the real app (any install), skip if missing,
   `<X>_LIVE=1` gates the live test (its own port, not any tool's default); assert on
   pixels/levels/read-back text, not just exit codes. Never hand a file in `tests/fixtures`
   to an app or use it as OUT: copy it to a temp folder first (a test once overwrote
   figure.png through `--replace`).
6. **Trial** with a Sonnet subagent that reads only SKILL.md and does 4–5 realistic jobs
   plus deliberate mistakes (never the Workbench plugin); fix what it hits.
7. Add it to `install.sh`'s `all_skills`, `shared/readme_table.py`'s `PURPOSE` (then run it) and
   this file.

## Tests

```sh
python3 -m unittest discover -s tests                       # headless, every app (minutes)
PC_LIVE=1 FC_LIVE=1 python3 -m unittest discover -s tests   # also live apps (opens windows);
                                                            # LC_ EC_ AC_ SC_ TC_ MC_ VC_ DC_ GC_
                                                            # PF_ WC_ KC_ GR_ CD_LIVE too
python3 -m unittest tests.test_fc.Headless.test_a_cut_keeps_only_the_part_asked_for  # one test
```

Tests run against the real apps and skip when one isn't installed (any install:
`tests/installs.py`'s `needs_app("<app>")`/`have_app("<app>")`, the tools' own finder;
`tests/test_finder.py` tests the finder with fake installs). They assert on
exact output strings (error wording, `"  <subcommand>"` in help, `FAILED at line N` and
`nothing was saved` for pc.py, `nothing was saved` for fc.py) and exact fixture colours, so changing message
wording means updating the tests. Fixtures are original generated media: `colors.mp4` is
4 s with one colour per second (red, green, blue, yellow; see `test_fc.py`'s docstring), so
`look` at a time proves which source second landed there. Don't commit copyrighted media;
the user's `~/Videos` files are fine for manual trials only.

## `photocraft-lite/scripts/pc.py`

- **Headless**: each call runs the found install's `photocraft-cli` (`APP.launch()`). `run IN --cmd X
  --params JSON ... --out OUT` executes steps (OUT's extension decides: `.pcraft` layered,
  `.png`/`.jpg`… flat; no export step); `convert` flattens/exports; pixel checks convert to
  PAM and parse it in Python. `run` drops `ui.`/`app.` steps.
- **Built on `lite.py`** like the newer tools: `App` for the CLI (`run_cli()` only where
  `run` needs stdout, stderr and the exit code at once), `out_path()` (never IN; an existing OUT
  only with `--replace`), `Control` for the live state folder.
- **Steps** are plan lines: `ID`, `ID key=value …` or `ID {json}` (an optional `step` word,
  bullets and `#` comments ignored), read by `parse()` with lite's `plan_lines`/`parse_step`/
  `settings` (the last key= takes the rest of the line); a JSON list of `[command, params]`
  goes through lite's `parse_steps`. `load_steps()` collects **every** problem in lite's
  `Problems` (`check()`: lite's `check_steps` against `commands --json` with `suggest()`,
  names that extend the word first, then `PARAM_SYNONYMS`, then lite's did-you-mean; unknown
  ids with export/save words get `SAVE_HINT`; a schema that names no `"keys"` or allows more,
  `OPEN_PARAMS`, skips the param check) and `report()` prints them by line before anything
  runs (`run`, `do`, `check`). A runtime failure says `FAILED at line N`.
  **Words** (`WORD_PARAMS`: fit, look, caption, place, vignette, redact, border, enhance)
  are expanded by `Words.expand()` inside `load_steps()` before `check()`, so what they
  make is checked like any line and keeps the word's line number; a word's unknown settings go
  through `Problems.keys()` with its `WORD_HELP` usage. The picture's size is
  tracked through raw steps (`size_after()`); one it can't foresee (trim…) refuses later
  words. `caption` measures its text at size 100 (`headless_measure()`, or in the app then
  undone) and scales it to 90% of the width. `LOOKS` names match filmcraft-lite's `grade`.
  `batch` runs `run` per file in a subprocess and skips outputs that exist.
  After a run, `text_off_picture()` warns of each `type.*` step whose reported `bounds` leave
  the picture (its size tracked through `image.imageSize`/`canvasSize`/`crop`), with a `size`
  that fits: an `ok` and a 3x3 grid can't show a cut-off caption.
- **Live**: `start` launches the app through lite's `Control` with `--control-token-file`; state in
  `~/.cache/photocraft-lite/` (`PHOTOCRAFT_LITE_STATE` moves it: the live test runs its own app there;
  saves outside home still stage under `~/.cache/photocraft-lite/out`, the app's write root);
  newline-delimited JSON-RPC over TCP, `auth` first, then no token on each line (`token_key=None`).

## `filmcraft-lite/scripts/fc.py`

FilmCraft commands need ids from earlier results (`file.import` → item ids,
`timeline.place` → clip ids), and `filmcraft-cli run -` buffers all of stdin, so a static
step list can't chain them. So the model writes a declarative **plan** and `build()`
compiles it, reading ids as it goes.

The plan is **lines**, one item per line (`clip FILE from=1:05 to=1:20`, `text WORDS at=0`,
`step ID {json}` or `step ID key=value`), parsed by `parse_lines()`; the `KV` regex peels
settings off the line's end, so file names and text need no quotes. JSON object plans are
still accepted (for programs). The format and the checks come from 9B-model trials: a model
dropped the closing `]` of a JSON array, invented an `export` step and params, then spent
its time limit writing Python to debug its JSON. Hence `prepare()` (static) and
`check_media()` (after import: lengths, kinds, step ids and param names from the command
list, `$clipN` names) collect **every** problem into `Problems`, and `report()` prints them
all, sorted by line, with did-you-mean, before anything is built. Keep checks collecting,
never raising on the first problem. Export/save steps are refused: OUT's extension decides.

Pipeline:

- **Engine**: `Headless` keeps one `filmcraft-cli mcp` process (MCP over stdio) for the
  whole run: `command_run` for commands, `render_frame` for PNG frames. `Live` speaks the
  app's control channel (`engine.execute`, token on every line, token passed through the
  env var `FILMCRAFT_CONTROL_TOKEN`, never argv). Both expose `run(id, params)`, so `make`
  (headless) and `show` (live) share `build()`.
- **check_media()** imports every file once and reads each item's kind and length from
  `project.inspect` (trust FilmCraft's type, not the extension: an animated GIF is a Movie).
  `check_names()` checks effect/transition names and every effect setting against
  `effects.list detail=true` (`paramInfo`: type, min/max, choices; `check_param()`), looks
  against `lumetri.presets`, voices against `tts.voices`, fonts against `fonts.list`; each
  list is fetched once (`_CACHE`) and only when the plan needs it.
- **Build** (class): `file.newSequence` (plan size/fps, else the first video's; implausible
  rates such as a GIF's 1 fps fall back to 30), then a fixed track layout, since a missing
  track is an error and text placed on a busy track replaces what's there: V1 clips, V2 the
  sharp copy of `fit=blur` clips, one track per overlay, then text tracks reused once a text
  has ended (`text_tracks()`); A1 clip sound, A2+ music, then voices. Clips go back to back
  on V1 (cursor = each clip's real end from `sequence.inspect`, so speed/freeze shift later
  clips). Then joins (dissolve/transition lines), overlays, music, voices (`tts.create`, wavs
  in the state dir's `narration/`), ducking (`essentialSound` types + `generateDucking`),
  text, grades, effects, subtitles (`captions.import`, burned at export), raw `steps` with
  `$clipN`/`$audioN`/`$musicN`/`$textN`/`$overlayN`/`$voiceN` swapped for ids. `parts` and
  `spans` map plan targets (`("clip", 2)`) to clip ids and times for `on=`; `geom` keeps each
  picture clip's scale/centre/source size, because masks (`area=`) are in source pixels.
- FilmCraft facts the code relies on: keyframes need `"keyframe": true` on
  `effects.setParam`; subtitle `size` is for a 1080-line picture; Auto Reframe letterboxes at
  720x1280 and up (so there is no `fit=smart`); motion `position` is the centre in sequence
  pixels and `scale` a percent of the source. This build has no speech-to-text.
- A new plan setting goes in `SETTINGS` (per line word), `USAGE` (its one-line usage, shown
  with setting mistakes) and `prepare()`; a new line word in `WORDS`/`SINGLE`/`LISTS` (and
  `ALIASES` for forgiving synonyms).
- `FILMCRAFT_LITE_STATE` moves the live app's state folder: the live test uses it so it never
  drives (or quits) a FilmCraft the user has open.
- **Output**: by extension through `PRESETS` (.mp4, .mov = ProRes 422, audio formats),
  `.gif` by format+scale, `.fcproj` by `file.saveAs`; `quality` swaps the .mp4 preset,
  `loudness` sets `loudnessLufs`, subtitles set `burnCaptions`. Exports go to a hidden
  `.part` name and are renamed on success. H.264 exports always get `.mp4` appended, so
  `.mkv` is refused.

## Shared rules

- Never overwrite an input; refuse OUT == any input (checked before `--replace`). An
  existing OUT is refused unless `--replace` (`lite.out_path`/`refuse_existing`).
- Any install: `lite.App` finds the app (`<APP>_LITE_CLI`/`_GUI`, else the Flatpak, else a
  package or `.tar.gz` on PATH or in `~/Applications`, `~/AppImages`, `~/.local/bin`, `~/.local/opt`,
  `/opt` (`<app>`, `<app>-*`, `<app>_*`, any case), an AppImage there or linked on PATH (unpacked once
  into `~/.cache/<app>-lite/appimage/`), macOS's .app;
  `ARTCRAFT_LITE_INSTALL` or `<APP>_LITE_INSTALL` = `flatpak`|`native` picks). Every command goes
  through `APP.launch()` (`cli()`/`json()`, `Mcp(APP.launch(...))`, `Control.start`), never a
  hand-made `flatpak run`; `python3 shared/lite.py find <app>` says which install is used.
- Flatpak sandbox: only the Flatpak gets `--filesystem=home --filesystem=/tmp`, and only there do
  paths elsewhere fail (`in_sandbox`, `resolve`, `out_path` ask the found install); a native app
  reaches what the user can.
- Windows (`lite.WINDOWS`): the finder searches `WIN_DIRS` (Program Files, `%LOCALAPPDATA%\Programs`)
  for `<App>`/`<app>`/`<app>-<version>` folders holding `<app>-cli.exe` (`_windows()`; no Flatpak or
  AppImage there). Start a live app with `Popen(..., **detached())` and end it with
  `end_process(pid)`, never `start_new_session`/`os.killpg`/`/proc` directly: those don't exist on
  Windows. `install.ps1` mirrors `install.sh` (same skill list: add new skills to both).
  `tests/test_windows.py` covers it; Linux-only tests carry `NOT_WINDOWS` or a class skip.
- Output contract: a few plain lines, exit 0 or 1, errors naming the next thing to do.
  Adding a subcommand means updating `HELP`, the `need` arg-count dict and dispatch in
  `main`, the tool table in SKILL.md, and the test that lists every help command.

## Skill content

- SKILL.md is what the model reads first: keep it short and plain; new detail goes in
  `references/`. Each SKILL.md ends its job steps with an explicit check that the output
  exists: a small model trialled through Workbench claimed success for a file it never wrote.
- `references/recipes.md`: only plans/step lists that actually ran. filmcraft-lite also has
  `plan.md` (every word and setting: keep it in step with `SETTINGS`/`USAGE`) and `live.md`
  (editing the open app by clip id). `references/gotchas.md`:
  only traps met in testing.
- When an app updates: run the tests; a broken recipe is a parameter/behaviour change.
  Check it with `<skill> params ID`, fix the recipe or tool, record the lesson in
  `gotchas.md`, and update the `app:` line in every file of the skill, the tested version in
  this file, then `python3 shared/readme_table.py`.
