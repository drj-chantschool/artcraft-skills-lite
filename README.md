# artcraft-skills-lite

Agent skills for ArtCraft's creative apps, written for **small local models** first.
On Linux, with the apps installed any way ArtCraft ships them (see [Install](#install)).
The aim: a local model that can do anything these apps can, at an expert's level, before anyone reaches for a hosted image or video generator.

## Which apps have a skill

Every app in ArtCraft's Flatpak remote has one: films, music, ads, memes, photos, 2D/3D
games, vector art, layout, UI design, PDFs, office documents, CAD, and inspecting files.

<!-- skills table: written by shared/readme_table.py -->
| App | What it's for | Skill | Tested with | Based on | GitHub |
|---|---|---|---|---|---|
| **PhotoCraft** | Edit pictures: cut-outs, layers, text, memes, retouching (like Photoshop) | [`photocraft-lite`](photocraft-lite) | [0.23.1&nbsp;@&nbsp;`45066c4`](https://github.com/storytold/photocraft/tree/45066c482) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/photocraft) | [GitHub](https://github.com/storytold/photocraft) |
| **FilmCraft** | Edit video: cuts, effects, titles, subtitles, narration, music (like Premiere Pro) | [`filmcraft-lite`](filmcraft-lite) | [0.21.0&nbsp;@&nbsp;`1d72183`](https://github.com/storytold/filmcraft/tree/1d72183db) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/filmcraft) | [GitHub](https://github.com/storytold/filmcraft) |
| **LightCraft** | Develop photos: looks, light and colour, crops for social, batches (like Lightroom) | [`lightcraft-lite`](lightcraft-lite) | [0.22.0&nbsp;@&nbsp;`84fad67`](https://github.com/storytold/lightcraft/tree/84fad67b6) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/lightcraft) | [GitHub](https://github.com/storytold/lightcraft) |
| **EffectCraft** | Motion graphics: animated titles, lower thirds, logo reveals, ad bumpers (like After Effects) | [`effectcraft-lite`](effectcraft-lite) | [0.26.0&nbsp;@&nbsp;`c933914`](https://github.com/storytold/effectcraft/tree/c9339144c) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/effectcraft) | [GitHub](https://github.com/storytold/effectcraft) |
| **AniCraft** | 2D animation: tweens, stickers, game sprites and sprite sheets (like Adobe Animate) | [`anicraft-lite`](anicraft-lite) | [0.3.0&nbsp;@&nbsp;`e2e8a68`](https://github.com/storytold/anicraft/tree/e2e8a68d6) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/anicraft) | [GitHub](https://github.com/storytold/anicraft) |
| **SoundCraft** | Audio and music: podcasts, beats and melodies, game sounds, loudness (like Audition / Logic Pro) | [`soundcraft-lite`](soundcraft-lite) | [0.21.0&nbsp;@&nbsp;`8e70093`](https://github.com/storytold/soundcraft/tree/8e700934f) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/soundcraft) | [GitHub](https://github.com/storytold/soundcraft) |
| **TextureCraft** | Texture 3D models for game engines: smart materials, wear, decals (like Substance 3D Painter) | [`texturecraft-lite`](texturecraft-lite) | [0.6.1&nbsp;@&nbsp;`34a1961`](https://github.com/storytold/texturecraft/tree/34a196190) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/texturecraft) | [GitHub](https://github.com/storytold/texturecraft) |
| **MaterialCraft** | Tileable PBR materials for games: bricks, tiles, wood, stone... (like Substance 3D Designer) | [`materialcraft-lite`](materialcraft-lite) | [0.4.1&nbsp;@&nbsp;`65f7bfd`](https://github.com/storytold/materialcraft/tree/65f7bfd3e) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/materialcraft) | [GitHub](https://github.com/storytold/materialcraft) |
| **VectorCraft** | Vector art: logos, icon sets, stickers, traced pictures, @2x/@3x exports (like Illustrator) | [`vectorcraft-lite`](vectorcraft-lite) | [0.25.1&nbsp;@&nbsp;`89be1ce`](https://github.com/storytold/vectorcraft/tree/89be1ce0f) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/vectorcraft) | [GitHub](https://github.com/storytold/vectorcraft) |
| **DesignCraft** | Page layout: flyers, posters, menus, newsletters, business cards, print PDFs (like InDesign) | [`designcraft-lite`](designcraft-lite) | [0.22.0&nbsp;@&nbsp;`d1cedf0`](https://github.com/storytold/designcraft/tree/d1cedf098) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/designcraft) | [GitHub](https://github.com/storytold/designcraft) |
| **FigCraft** | UI design: app screens, game menus and HUDs, components, design tokens (like Figma) | [`figcraft-lite`](figcraft-lite) | [0.19.0&nbsp;@&nbsp;`929ccc1`](https://github.com/storytold/figcraft/tree/929ccc1e7) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/figcraft) | [GitHub](https://github.com/storytold/figcraft) |
| **PdfCraft** | PDFs: merge, split, stamp, number, fill forms, sign, redact, OCR, protect (like Acrobat Pro) | [`pdfcraft-lite`](pdfcraft-lite) | [0.23.2&nbsp;@&nbsp;`1955e56`](https://github.com/storytold/pdfcraft/tree/1955e5635) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/pdfcraft) | [GitHub](https://github.com/storytold/pdfcraft) |
| **WordCraft** | Documents: letters, CVs, reports with contents, screenplays, mail merge (like Word) | [`wordcraft-lite`](wordcraft-lite) | [0.19.1&nbsp;@&nbsp;`5d658dc`](https://github.com/storytold/wordcraft/tree/5d658dc03) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/wordcraft) | [GitHub](https://github.com/storytold/wordcraft) |
| **DeckCraft** | Slide decks from an outline: charts, tables, diagrams, notes, transitions (like PowerPoint) | [`deckcraft-lite`](deckcraft-lite) | [0.20.0&nbsp;@&nbsp;`99f845c`](https://github.com/storytold/deckcraft/tree/99f845c69) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/deckcraft) | [GitHub](https://github.com/storytold/deckcraft) |
| **GridCraft** | Spreadsheets: budgets, trackers, checked formulas, charts, pivots, CSV cleanup (like Excel) | [`gridcraft-lite`](gridcraft-lite) | [0.20.0&nbsp;@&nbsp;`fc9fd45`](https://github.com/storytold/gridcraft/tree/fc9fd456b) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/gridcraft) | [GitHub](https://github.com/storytold/gridcraft) |
| **CADCraft** | 2D drafting: floor plans, laser-cut DXF parts, dimensioned drawings, level blockouts (like AutoCAD) | [`cadcraft-lite`](cadcraft-lite) | [0.21.0&nbsp;@&nbsp;`8c0f765`](https://github.com/storytold/cadcraft/tree/8c0f7658a) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/cadcraft) | [GitHub](https://github.com/storytold/cadcraft) |
| **Craft Anything** | Inspect your own files, builds, game packs and saves; extract your assets; reports | [`craft-anything-lite`](craft-anything-lite) | [0.6.1&nbsp;@&nbsp;`48a9c5a`](https://github.com/storytold/craft-anything/tree/48a9c5a60) | [artcraft-skills&nbsp;@&nbsp;`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a/craft-anything) | [GitHub](https://github.com/storytold/craft-anything) |
<!-- end of skills table -->

*Tested with* is the app release each skill's tests passed against, by the app's own source
commit (what `<app>-cli --version` prints, the same in every install); *Based on* is the
upstream skill it was cut from. `python3 shared/readme_table.py` writes this table from the
skills' own files.

## Built on midasmatterhorn/artcraft-skills

This project exists because of **[midasmatterhorn/artcraft-skills](https://github.com/midasmatterhorn/artcraft-skills)**,
and if you run a large model, it is probably the one you want. It covers 19 ArtCraft apps,
on every platform they ship for, and each skill is audited against a pinned release: every
count and capability is re-measured, cited to the source file it comes from, and backed by
an `evidence.md` that says how. Its PhotoCraft and FilmCraft skills are what taught us how
to drive the apps at all: the control channels and their handshakes, the command
registries, the headless CLIs, and the rule to verify every result because the apps are
alpha. Most of what is right here started there. It's MIT-licensed; go star it.

Every skill here is based on upstream at commit
[`3d9d630`](https://github.com/midasmatterhorn/artcraft-skills/tree/3d9d6302cac836ad379337ae9ba7afe9cbdac01a)
(v2.3.0, 2026-11-28). Each skill's files say so in two machine-readable lines, in the
SKILL.md frontmatter's `metadata`, as `#` comments at the top of the tool, and as HTML
comments at the top of each reference:

```
upstream: midasmatterhorn/artcraft-skills@<full sha> <app>/
app: <App> <version> (<source commit, 9 characters>)
```

`upstream` is the upstream folder the skill drew on, at that commit; `app` is the release the
tests passed against, by the app's source commit (its `v<version>` tag on GitHub). Comparing that folder at the sha with upstream's HEAD shows what
upstream learned since.

This repo is a different cut of the same ground, for a different reader. That depth makes
each upstream skill 45–60 KB, and a small local model spends much of its context reading it
before any work starts, then has to speak the control protocol by hand. So here:

- **One tool per app, short commands.** Each `<app>-lite` command wraps its app:
  plain output, exit 0 or 1, every failure says what to do next. No sockets, tokens or
  JSON-RPC for the model.
- **Plans, not programs.** The model writes a few plain lines (`look moody`, `crop 4x5`;
  `text SALE at=0 animate=typewriter`; `notes lead C4 E4 G4`; `material bricks rows=8`)
  and the tool checks **every** line against the app's own command, effect, preset and
  parameter lists before anything runs, reporting all the mistakes at once with "did you
  mean" and the word's usage. Raw app commands stay available as `step ID key=value`
  lines, checked the same way.
- **Headless first.** `photocraft-lite run IN OUT STEPS` opens a picture, runs its steps
  (one command per line, params as `key=value`) and saves a new file, without a window. `filmcraft-lite make PLAN OUT` builds a
  video from a short plan, one line per clip, music or text, and exports it, so the
  model never handles the clip ids FilmCraft's commands need. The live apps are there
  when someone wants to watch.
- **Words for whole jobs.** `fit 1080x1080`, `look vintage`, `caption "SALE"`,
  `place logo.png where=bottomRight`, `vignette`, `redact X Y W H`, `border`, `enhance`: one
  line each, sized from the picture so the model does no arithmetic, and `photocraft-lite
  batch` runs a steps file over many pictures. The look names match filmcraft-lite's.
- **Checks without vision.** `stats` (a 3x3 colour grid, transparency), `probe` (exact
  colours), `seeds` (where the flat background is) for pictures; `info` (length, size,
  sound), `look` (a frame's brightness and 3x3 colours at any second) and `scenes` (where
  the shots change) for video, plus `sheet` (a contact sheet) for models that can see. A
  text-only model can see enough to verify its own work.
- **Tested recipes, not a manual.** `references/recipes.md` has step lists that ran;
  `references/gotchas.md` has the app's traps, each one met in testing.
- **Small.** Each SKILL.md is 3–7 KB; the references are read on demand.
- **Trialled.** Each skill was tried by a separate, smaller model reading only its
  SKILL.md, and the gaps it hit were fixed.

## Install

```sh
./install.sh                  # every skill: apps + commands, for Claude Code and OpenCode
./install.sh filmcraft-lite   # just one skill
./install.sh --opencode       # just OpenCode (or --claude)
./install.sh --skip-app       # leave the apps alone (you install them yourself)
```

For each skill it looks for the app first, the same way the tools do. An app already
installed any way below is left as it is; a missing one is installed as a Flatpak from
ArtCraft's signed remote (`artcraft-oci`, added for your user if missing; updates:
`flatpak update`). Then it links `~/.local/bin/<skill>` to this clone, links each skill into
`~/.claude/skills/` and copies it into `~/.config/opencode/skills/`. After a `git pull`,
run it again to refresh the OpenCode copies.

The tools run whichever install of an app they find, in this order:

1. `<APP>_LITE_CLI` / `<APP>_LITE_GUI` (`PHOTOCRAFT_LITE_CLI=~/x/bin/photocraft-cli`), when
   set;
2. the Flatpak `ai.storyteller.<app>`, for your user or the whole system;
3. `<app>-cli` and `<app>` on your PATH: the release's .deb, .rpm or Arch package (they
   install to `/usr/bin`), an unpacked .tar.gz whose `bin/` is on PATH, or a link to the
   AppImage (`~/.local/bin/photocraft`);
4. a release's AppImage (`chmod +x` it) or unpacked .tar.gz folder in `~/Applications`,
   `~/AppImages` (Gear Lever's), `~/.local/bin`, `~/.local/opt` or `/opt`, the newest version
   first. Its name starts with the app's, in any case: `photocraft-0.23.1-linux-x86_64.AppImage`,
   `PhotoCraft.AppImage`, `photocraft.appimage`, a folder `photocraft-0.23.1-linux-x86_64/` or
   `photocraft/`. An AppImage is unpacked once into `~/.cache/<app>-lite/appimage/` (only
   unpacked, nothing run), because not every app's AppImage reaches its CLI.

Each app's releases are at `github.com/storytold/<app>/releases` (the GitHub column of the
table). `ARTCRAFT_LITE_INSTALL=flatpak` or `native` (or per app,
`PHOTOCRAFT_LITE_INSTALL=native`) keeps to that kind when you have both;
`python3 shared/lite.py find photocraft --version` says which one the tools would run. Only
the Flatpak is limited to your home folder and /tmp; any other install reads and writes
what you can.

macOS: the tools also look for the release's .dmg app in `/Applications` or
`~/Applications`, with the CLI from its own .zip on PATH or unzipped into
`~/Applications`; install.sh runs with macOS's own bash and `ln`, and, with no Flatpak there,
says to install a missing app yourself. This is untested, as there is no Mac here.

### Windows

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1                 # every skill, Claude Code and OpenCode
powershell -ExecutionPolicy Bypass -File .\install.ps1 pdfcraft-lite   # just one (-Claude, -OpenCode, -Force too)
```

Install the apps themselves from the ArtCraft launcher or each release's Windows installer:
install.ps1 doesn't install apps, it only says which it finds. The tools look for
`<app>-cli.exe` and `<app>.exe` in `Program Files\<App>` (where the installer puts them),
`%LOCALAPPDATA%\Programs\<App>`, an `<app>-<version>` folder in either, or on PATH;
`<APP>_LITE_CLI` works as above. install.ps1 needs Python 3.11+ (python.org, not the
Microsoft Store stub). It links each skill into `%USERPROFILE%\.claude\skills\` with a
junction (no admin rights needed; it follows this clone like install.sh's link), copies it
into `.config\opencode\skills\`, and writes two commands per skill into
`%USERPROFILE%\.local\bin` (added to your user PATH unless `-NoPath`): `<skill>.cmd` for
PowerShell and cmd, and `<skill>` for Git Bash, which Claude Code on Windows uses. Both run
Python with `-X utf8`. The live `start`/`quit` commands run the app in its own process group
and end it with `taskkill`. Tested with PdfCraft (`tests/test_windows.py`, and `test_pf.py`
against the installed app); the other apps' tools share the same finder and process code
but haven't run on Windows yet.

install.sh never replaces a skill folder it didn't make (unless `--force`), so it won't clash with
upstream's `photocraft` or `filmcraft` skills: both can be installed, under different names. A good split
is upstream's skills for your large model, these for your small ones.

## Use

```sh
photocraft-lite help
photocraft-lite stats ~/Pictures/cat.png
photocraft-lite run ~/Pictures/cat.png ~/Pictures/cat-edit.png steps.txt
```

`steps.txt` has one command per line, its params after it as `key=value`
(`select.magicWand x=338 y=104 tolerance=18`); `tests/fixtures/demo-steps.txt` is a full
example (cut-out, sky, shadow, glow, painterly, recolor, caption, resize). Every command and
param is checked before anything runs, and every mistake is listed at once. OUT's
extension decides the format: `.pcraft` keeps the layers, `.png` is flat.

```sh
filmcraft-lite help
filmcraft-lite info ~/Videos/holiday.mkv
filmcraft-lite make plan.txt ~/Videos/day-one.mp4
filmcraft-lite look ~/Videos/day-one.mp4 1 8 14
```

where `plan.txt` is

```
clip ~/Videos/holiday.mkv from=1:05 to=1:20
clip ~/Pictures/beach.jpg seconds=3
dissolve 0.5
music ~/Music/song.mp3 volume=-8
text Day one at=0 for=3
```

A plan is one thing per line: clips (videos with `from`/`to`, pictures with `seconds`)
played back to back, with settings as `key=value`. The rest is optional: `transition`,
`effect` (any FilmCraft effect, animated, or limited to a tracked area to blur a face),
`grade` (colour looks), `overlay` (picture-in-picture, logos, green screen), `music` (ducked
under speech), `voice` (text to speech), `text`, `subtitles`, and raw `step` commands.
Clips also take `reverse`, `freeze`, `zoom`/`pan` (Ken Burns) and `fit=blur` (a vertical
video with no black bars). There are no brackets to balance, and `make` checks every
line, effect name and effect setting before it runs anything, listing all the problems at
once (with "did you mean"). `filmcraft-lite/references/plan.md` describes every word, and
`recipes.md` has a tested plan for each common job.

The other tools work the same way (`<skill> help` lists the commands):

```sh
lightcraft-lite edit ~/Pictures/cat.jpg ~/Pictures/cat-post.jpg "look moody
size 1080x1350"
effectcraft-lite make "template lower-third name=Ann Example title=Chief Baker" lt.mp4
anicraft-lite make plan.txt coin.png            # a sprite sheet + coin.json frame map
soundcraft-lite make plan.txt intro.wav         # then: soundcraft-lite levels intro.wav
texturecraft-lite make plan.txt ~/game/textures # textures for the plan's engine
materialcraft-lite make "material bricks rows=8" ~/game/bricks
vectorcraft-lite make logo.txt logo.svg logo@2x.png
designcraft-lite make flyer.txt flyer.pdf       # then: designcraft-lite look flyer.pdf
figcraft-lite make menu.txt menu.png            # a game title menu with its HUD
pdfcraft-lite make "open a.pdf
add b.pdf
numbers" both.pdf
wordcraft-lite make cv.txt cv.docx              # then: wordcraft-lite read cv.docx
deckcraft-lite make pitch.txt pitch.pptx        # then: deckcraft-lite outline pitch.pptx
gridcraft-lite make budget.txt budget.xlsx      # `expect B10 1250` lines check the sums
cadcraft-lite make plate.txt plate.dxf          # then: cadcraft-lite info plate.dxf
craft-anything-lite make "deep
extract" ~/game/build.pck ~/game/assets   # your own pack only
```

(Plans are files or quoted lines; `<skill> help` shows each tool's exact arguments.)

## Layout

```
install.sh                       installer (Linux, macOS)
install.ps1                      installer (Windows)
<skill>/SKILL.md                 what the model reads first
<skill>/references/              recipes.md, gotchas.md (read on demand); filmcraft-lite
                                 also plan.md (every plan word) and live.md (the open app)
<skill>/scripts/                 the tool (pc.py, fc.py, lc.py, ec.py, ac.py, sc.py, tc.py, mc.py, vc.py,
                                 dc.py, gc.py, pf.py, wc.py, kc.py, gr.py, cd.py, ca.py;
                                 Python 3.11+, standard library only) and lite.py
shared/lite.py                   the core every tool shares (finding the app's install, plan lines,
                                 collected problems, did-you-mean, MCP/control channels, PNG/WAV
                                 checks); copied into each skill by shared/sync.py
shared/readme_table.py           writes this README's table from the skills' provenance lines
tests/test_<x>.py                tests against the installed apps; test_shared.py checks the copies
                                 and the table, test_finder.py the finder (fake installs),
                                 test_windows.py the Windows finder, processes and install.ps1
tests/fixtures/                  original test media: figure.png (a drawing), colors.mp4
                                 (one colour per second, a tone), tone.mp3, demo-steps.txt (.json)
```

## Tests

```sh
python3 -m unittest discover -s tests          # headless, a few minutes for all apps
FC_LIVE=1 python3 -m unittest tests.test_fc    # also one app's live test (opens a window);
                                               # PC_ LC_ EC_ AC_ SC_ TC_ MC_ VC_ DC_ GC_ PF_
                                               # WC_ KC_ GR_ CD_LIVE likewise (Craft Anything
                                               # has no live control)
```

Each app's tests skip when no install of it is found; live tests run their own copy of the
app on their own port, never the one you have open. The table above says which release each
skill was tested with.

## When an app updates

Run the tests. A recipe that breaks is a parameter or behaviour change: check it with
`<skill> params ID`, fix the recipe (or the tool), and add what you learned to `gotchas.md`.
Keep SKILL.md short: new detail goes in the references. Once a skill passes on the new
release, update its `app:` line in every file of the skill (the commit of the app's
`v<version>` tag on GitHub; some apps' `<app>-cli --version` prints it too) and run
`python3 shared/readme_table.py`.

## Credits

- [midasmatterhorn/artcraft-skills](https://github.com/midasmatterhorn/artcraft-skills)
  (MIT): the thorough, evidence-backed skills for all 19 ArtCraft apps that this one
  stands on.
- [ArtCraft](https://getartcraft.com) and the [storytold](https://github.com/storytold) apps:
  the apps, and the signed Flatpak remote `install.sh` uses.
