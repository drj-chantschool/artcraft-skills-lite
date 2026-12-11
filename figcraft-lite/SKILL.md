---
name: figcraft-lite
description: Design screens and UI with FigCraft (ArtCraft's Figma-like interface designer; the Flatpak, an AppImage, a package or a .tar.gz) through one small tool, figcraft-lite. Use for app and website mockups (mobile, tablet, desktop, landing pages, dashboards), game UI (title menus, HUDs, health bars, inventory grids), wireframes, components and variants, auto layout, design tokens (colours, light/dark mode, text styles), icons, social media graphics and banners, clickable prototypes, opening .fig .sketch .penpot files, exporting frames to PNG/SVG/PDF at any scale, code from a design (HTML/React/SwiftUI...), or describing what is in a design - or when the user mentions FigCraft or Figma.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a figcraft/
  app: FigCraft 0.19.0 (929ccc1e7)
---

# FigCraft (lite)

You design by writing a PLAN (short indented lines) and running the `figcraft-lite` tool
in the shell. It prints a few plain lines and exits 0 on success, 1 on failure. If
`figcraft-lite` is not found, run `python3 <this skill's folder>/scripts/gc.py` (`python` on Windows) instead.

## Rules

1. Never overwrite the user's files. Always save to a new file name. The tool refuses an OUT that
   already exists; when you remake your own output after a fix, add `--replace`.
2. Use only `figcraft-lite`. Do not write your own Python, HTML or SVG code.
3. When `make` reports problems, fix those lines in the plan file and run it again.
   Never write a program to repair a plan: rewrite the plan.
4. Read every `warning:` line (cut-off text, low contrast) and fix the plan.
5. Check every result with `tree OUT.figcraft` (texts, sizes, places) and `look OUT`.

## The tool

```
figcraft-lite make PLAN OUT [OUT...] [--on DOC] [--scale 2]   build the plan, save each OUT
figcraft-lite check PLAN [--on DOC]     every mistake, without running
figcraft-lite tree DOC [NAME]           every layer: type, name, size, place, colour, text
figcraft-lite look DOC [NAME...]        each frame's brightness and 3x3 colour grid
figcraft-lite info DOC                  frames, components, colours, text styles, fonts
figcraft-lite audit DOC                 design review: contrast, tiny text, spacing
figcraft-lite export DOC OUT [--scale 2] [--only NAME]   pictures/files again (2x: --scale 2)
figcraft-lite code DOC NAME OUT.html    a frame as code (.html .jsx .vue .css .swift .kt .dart)
figcraft-lite tokens DOC OUT.css        the colour tokens (.css .json .dart)
figcraft-lite sizes | icons | fonts [WORD] | templates      names a plan can use
figcraft-lite commands [WORD] | params ID                   FigCraft commands, for step lines
```

OUT's ending decides the file: `.figcraft` (opens in FigCraft), `.fig` `.penpot` `.json`,
`.png` `.jpg` `.webp` `.svg` (all screens in one picture; `--only NAME` for one), `.pdf`
(a page per screen), or a folder ending in `/` (a file per screen, named after it, `--as png|svg|jpg`;
two names that make one file, `Home Page` and `Home-Page`, get `Home-Page-2.png` and a warning).
Save a `.figcraft` too, so `tree` and later edits can read it: `make plan.txt app.figcraft app.png`.
DOC can be `.figcraft` `.fig` `.penpot` `.json` `.svg` (`.sketch` untried); it is never changed.
Pictures leave out the "Components" frame that components make (`--only Components` shows it).

## The plan

One thing per line. **Indent** (2 spaces) the lines that go inside a screen, row, column,
grid, card, frame or component. Settings are `key=value` at the end. Colours are `#rrggbb`
(`#rrggbbaa` see-through) or a name from a `color` line. Auto layout does the placing: no x/y.

```
color primary #4f46e5 dark=#818cf8
color muted #667085
screen Login size=iphone padding=24 gap=16
  icon lock size=40 color=primary
  text Welcome back style=h1
  text Sign in to see your progress. color=muted
  input you@example.com label=Email icon=mail
  row justify=between
    checkbox Remember me checked=true
    text Forgot password? color=primary size=14
  button Sign in width=fill go=Home
screen Home size=iphone fill=#f9fafb
  card
    text Today's steps color=muted
    text 8,421 size=32 weight=bold
    bar 0.72
```

- `screen NAME size=iphone|android|tablet|desktop|hd|instagram|story|youtube|WxH`
  (`sizes`): a top-level frame, a column with padding=24 gap=16 fill=#ffffff by default;
  `layout=none` for free placement, `mode=dark` for the dark= colours.
- Boxes: `row`, `column`, `grid cols=3`, `card` (white, rounded, shadow), `frame WxH`
  (no layout). Settings: `gap=` `padding=16` or `12,24` `justify=start|center|end|between`
  `align=start|center|end` `fill=` `gradient=#a,#b` `radius=` `stroke=#hex thick=1`
  `shadow=sm|md|lg|glow` `width=N|fill` `height=` `wrap=true` `color=` (text colour of
  everything inside).
- Things: `text WORDS size= weight=bold color= align=center width=fill style=h1|h2|h3|body|small`,
  `button LABEL style=solid|outline|ghost icon= size=16`, `input PLACEHOLDER label=`, `checkbox`,
  `toggle on|off`, `badge`, `avatar AB`, `icon NAME size= color=` (`icons`, or an emoji
  up to size 127; emoji in text up to size 108), `image FILE WxH` (or `image WxH`: a grey
  placeholder), `bar 0.7 fill=#e11d48 width=300 height=12` (health/mana/progress),
  `chart bar|line 3,5,8`, `divider`, `spacer`, `rect WxH`, `circle D`, `star D`, `line L`.
- Anywhere: `at=X,Y` (free spot), `pin=top-left|top|top-right|left|center|right|bottom-left|bottom|bottom-right
  margin=24` (for HUDs and overlays; the screen's corners), `go=SCREEN|back` (a click
  link in the prototype), `name=`, `opacity=`, `rotate=`, `hidden=true`.
- Design system, at the top: `color NAME #hex [dark=#hex]`, `textstyle NAME size= weight=`
  (then `style=NAME`), `font Montserrat` (`fonts`), `component NAME ...` with its lines
  indented, `variants NAME` with indented `variant state=hover ...` lines. Copies:
  `use NAME [TEXT] [state=hover] [width=fill]`.
- Editing a file (`--on DOC`) or a starter (`template mobile-app` as line 1, see
  `templates`): `set LAYER text= fill= color= size= hidden=true` (LAYER is a name from
  `tree`, `Screen/Name`, or `Name#2`; `all=true` changes every layer of that name),
  `delete LAYER`, `inside LAYER` + indented lines, and new screens.
- `step ID key=value` runs any FigCraft command (`commands WORD`, `params ID`); `$NAME` is a
  layer named with name=.

More: `references/plan.md` (every word), `references/recipes.md` (tested plans: game HUD,
landing page, social posts...), `references/gotchas.md` (traps).

## A job, start to finish

1. Pick sizes (`sizes`), write the plan file: colours first, then components, then screens.
2. `figcraft-lite make plan.txt OUT.figcraft OUT.png`. Fix problems and warnings, run again
   with `--replace`.
3. `figcraft-lite tree OUT.figcraft`: every text must say what you meant, every size must fit
   its screen. `figcraft-lite look OUT.figcraft` must print each screen with colours. If it says
   "no such file", nothing was made: read the error and fix the plan.

## The open app (when the user wants to watch)

`figcraft-lite start [DOC]` opens FigCraft (its own window), `show PLAN` builds a plan into
the open design, `do ID key=value` runs one command, `save OUT` saves it (.figcraft .png
.pdf ...), `quit` closes the app that `start` opened.
