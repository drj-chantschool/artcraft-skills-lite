---
name: vectorcraft-lite
description: Draw vector art with VectorCraft (ArtCraft's Illustrator-like app, on Linux: Flatpak, AppImage, package or tarball) through one small tool, vectorcraft-lite. Use for logos and wordmarks, icons and icon sets, stickers and badges, posters, flyers and meme graphics, game UI art (buttons, coins, health bars) and simple 2D game assets, shapes with fills, strokes and gradients, text in any installed font (also around a circle or along a curve), cutting and joining shapes, aligning and spacing, tracing a picture into vectors, recolouring an SVG, converting between SVG, PNG, PDF, EPS and AI, PNGs at @2x/@3x or every icon size - or when the user mentions VectorCraft, Illustrator or SVG.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a vectorcraft/
  app: VectorCraft 0.25.1 (89be1ce0f)
---

# VectorCraft (lite)

You draw by writing a PLAN (short lines, one thing per line) and running the
`vectorcraft-lite` tool in the shell. It prints a few plain lines and exits 0 on success, 1 on
failure. If `vectorcraft-lite` is not found, run `python3 <this skill's folder>/scripts/vc.py` (`python` on Windows).

## Rules

1. Never overwrite the user's files. Always save to a new file name. The tool refuses an OUT that
   already exists; when you remake your own output after a fix, add `--replace`. It never writes
   over an input, even with `--replace`: pick another OUT name when it says `is one of the input files`.
2. Use only `vectorcraft-lite`. Do not write SVG by hand, or Python, ImageMagick or Inkscape code.
3. When the tool reports problems, fix those lines in the plan and run it again. Never write a
   program to repair a plan: rewrite the plan.
4. Read every `warning:` line (something runs off the canvas, text doesn't fit) and fix the plan.
5. Check every result with `look OUT`.

## The tool

```
vectorcraft-lite make PLAN OUT [OUT...]      draw PLAN (a file, or lines in quotes), save each OUT
vectorcraft-lite edit IN PLAN OUT [OUT...]   open IN (.svg .pdf .ai .eps .png), draw PLAN on it, save
vectorcraft-lite convert IN OUT [OUT...] [--size PX]   logo.svg -> logo.pdf logo.eps logo.png
vectorcraft-lite icons IN OUTDIR [16,32,...]  square PNGs at icon sizes: OUTDIR/NAME-16.png ...
vectorcraft-lite check PLAN                  report every mistake without drawing
vectorcraft-lite look FILE [FILE...]         size, objects, text, fonts, colours, 3x3 colour grid
vectorcraft-lite fonts [NAME] | effects [WORD] | traces     names a plan can use
vectorcraft-lite commands [WORD] | params ID                VectorCraft commands, for step lines
```

OUT's ending decides the file: `.svg .png .pdf .eps .ai .jpg .webp .gif .tif .psd .vectorcraft`.
`logo@2x.png` has twice the pixels. With several artboards each one gets its own file
(`icons-home.svg`, `icons-home.png`); a PDF gets one page each.

## The plan

Positions are canvas pixels: `0,0` is the top-left corner, x goes right, y goes DOWN.
Settings are `key=value` at the end of a line. Every drawn thing gets a name: `name=ring`, or
automatic `circle1`, `rect2`, `text1`... (the first circle is `circle1`). Later lines use names.

```
canvas 800x300 bg=#ffffff
circle 150,150 100 fill=#ff6600 name=ring
circle 150,150 55 name=hole
subtract ring hole
text ACME size=120 font=Inter style=SemiBold color=#222222 at=500,150
```

- `canvas WxH [bg=#rrggbb]` first (default 512x512, transparent). Also `canvas a4` (mm),
  `square` 1080x1080, `instagram` 1080x1350, `story` 1080x1920, `hd` 1920x1080, `youtube`, `icon`.
- Shapes: `rect X,Y W,H [radius=R]` (X,Y = top-left), `circle CX,CY R`, `ellipse CX,CY RX,RY`,
  `polygon CX,CY R sides=6` (3 = triangle), `star CX,CY R [inner=R2] [points=5]`,
  `line X1,Y1 X2,Y2`, `path M 10 80 C 40 10 65 10 95 80 Z` (SVG path data).
  Leave out the centre to centre it on the canvas: `circle 200`, `rect 400,400`, `star 80`.
- Style settings on any shape: `fill=#ff6600` (default black; `fill=none` for an outline),
  `stroke=#000000 weight=4`, `opacity=0-100`, `gradient=#ffcc00,#ff6600` (top to bottom;
  `angle=0` left to right, `radial=true`), `dash=6,4`, `cap=round`, `rotate=DEG` (clockwise),
  `shadow=true`.
- `text WORDS [at=X,Y] size=48 font=NAME style=Bold color=#rrggbb [align=left|right]`:
  X,Y is the MIDDLE of the letters (default: the canvas centre). `width=W` sets the size so it
  is exactly W wide. `arc=top radius=R` / `arc=bottom radius=R` curves it round the centre (a
  badge); `on=PATHNAME` runs it along a drawn path; `box=W,H` with at= (top-left) wraps a
  paragraph. `fonts` lists this install's fonts (the Flatpak: Inter, Source Sans 3, TeX Gyre
  Adventor, Nimbus Sans...; natively your system's too); each has only a few styles:
  `fonts Inter` prints them (Regular, Medium, SemiBold).
- Combine: `unite A B`, `subtract A B` (A minus B), `intersect A B`, `exclude A B`,
  `group A B name=G`, `clip A B with=SHAPE`, `sticker NAME border=12 shadow=true` (white die-cut edge).
- Place: `align NAME... center|hcenter|vcenter|left|right|top|bottom [to=canvas|together|NAME]`,
  `distribute A B C horizontal [gap=20]`, `move NAME by=DX,DY|to=X,Y|center=X,Y`,
  `rotate NAME 45`, `scale NAME 150`, `flip NAME horizontal`, `order NAME front|back`,
  `copy NAME count=11 rotate=30 around=256,256` (or `by=DX,DY`), `delete NAME`.
- Change: `style NAME fill=... stroke=...`, `effect NAME shadow|glow|blur|roughen|arc|wave|...
  key=value` (`effects` lists them), `recolor [NAME] #from #to`, `outline` (text to shapes).
- Pictures: `image FILE [at=X,Y] [width=W]`, `trace FILE preset=logo|color|bw|photo|lineart
  [width=W] [at=X,Y]` (picture to vector shapes; without width/at it fills the canvas; at= is
  the top-left; the picture's background colour is left out unless `background=keep`).
- Pages: `artboard NAME [WxH]` starts a new artboard; positions after it are inside it. An icon
  set is one plan with one artboard per icon: `make icons.txt icons.png` saves `icons-gem.png`...
- `output size=1024` (PNG long side), `output sizes=16,32,64` (one PNG per size), `ppi=300`,
  `background=#ffffff`, `quality=90`.
- `step ID key=value`: any VectorCraft command (`commands WORD`, `params ID`); `$NAME` is a
  drawn object's id, `as=NAME` names what it makes.

More: `references/plan.md` (every word and setting), `references/recipes.md` (tested logos,
icon sets, badges, stickers, posters, game UI, memes), `references/gotchas.md` (traps).

## A job, start to finish

1. Pick the canvas size and sketch positions: centre of a 512 canvas is 256,256.
2. Write the plan to a file, then `vectorcraft-lite make plan.txt logo.svg logo.png`.
3. If it prints problems or warnings, fix those lines and run again (`--replace`).
4. `vectorcraft-lite look logo.svg` must print its size, objects and colours, and
   `look logo.png` its colour grid. If it says "no such file", nothing was saved: read the
   error and fix the plan. Compare the colours and the text it lists with what was asked.

## The open app (when the user wants to watch)

`vectorcraft-lite start [FILE]` opens VectorCraft (its own window and settings), `show PLAN`
draws a plan in it (names carry over to the next show), `do ID key=value` runs one command,
`save OUT` saves by OUT's ending, `quit` closes the app that start opened.
