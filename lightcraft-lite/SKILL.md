---
name: lightcraft-lite
description: Edit photos with LightCraft (ArtCraft's Lightroom-like photo developer; the Flatpak, an AppImage, a package or a .tar.gz) through one small tool, lightcraft-lite. Use for any photo look or fix - colour looks and presets, exposure, contrast, white balance, black and white, crops for Instagram/stories/banners, straightening, brightening or darkening part of a picture (sky, face), healing spots, colour grading, curves, watermarks, resizing and converting, editing a whole folder the same way, comparing looks side by side - or when the user mentions LightCraft or Lightroom.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a lightcraft/
  app: LightCraft 0.22.0 (84fad67b6)
---

# LightCraft (lite)

You edit photos by writing a PLAN (a few short lines) and running the `lightcraft-lite`
tool in the shell. It prints a few plain lines and exits 0 on success, 1 on failure. If
`lightcraft-lite` is not found, run `python3 <this skill's folder>/scripts/lc.py` (`python` on Windows) instead.

## Rules

1. Never overwrite the user's pictures. Always save to a new file name. The tool refuses an OUT that
   already exists; when you remake your own output after a fix (a preview, a draft), add
   `--replace`.
2. Use only `lightcraft-lite`. Do not write your own Python, ImageMagick or ffmpeg code.
3. When `edit` reports problems, fix those lines in the plan and run it again. Never
   write a program to repair a plan: rewrite the plan.
4. Check every result: `look OUT` must print its size and colours.

## The tool

```
lightcraft-lite edit IN OUT PLAN          develop IN with PLAN (a file, or lines in quotes), save OUT
lightcraft-lite batch FOLDER OUTDIR PLAN [--as jpg]   the same PLAN on every picture in FOLDER
lightcraft-lite check PLAN                report every mistake without running
lightcraft-lite look FILE [FILE...]       size, brightness, average colour, 3x3 colour grid
lightcraft-lite looks                     list looks (presets) and profiles
lightcraft-lite looks IN OUT.png [NAME...]   IN in every look, one picture; prints names per row
lightcraft-lite controls [WORD]           every slider with its range
lightcraft-lite commands [WORD] | params ID   LightCraft commands, for step lines
```

OUT's ending decides the file: `.jpg` `.png` `.tif` `.webp` `.avif` `.jxl` `.psd` `.dng`.

## The plan

One thing per line, applied in order. Settings are `key=value` at the end of the line.

```
look teal-orange strength=80
exposure 0.4
contrast 15
wb daylight
area top exposure=-0.8
crop 4x5
size 1080x1350
watermark @ann where=bottom-right
```

- `look NAME [strength=0-200]`: a preset (`looks` lists 41: moody, cinematic, golden-hour,
  neon-night, bw-high-contrast, instant-70s...). Short names: warm, cool, vintage, fade,
  bw, noir, sepia, vivid, teal-orange. `profile NAME` sets the base rendering.
- Sliders: `exposure` (stops, -5 to 5), `contrast` `highlights` `shadows` `whites`
  `blacks` `saturation` `vibrance` `clarity` `dehaze` `texture` `vignette` (-100 to 100),
  `grain` `noise` (0 to 100), `sharpen` (0 to 150), `temp` (kelvin: 8000 warmer, 4500
  cooler), `tint`. Any id from `controls` works too: `grading.shadows.hue 200`.
- `auto` (automatic tone), `bw` (black and white), `wb daylight|cloudy|shade|tungsten|auto`.
- `crop 4x5` (as written: 4x5 portrait, 16x9 wide, 9x16 story), or `crop X0,Y0,X1,Y1`
  (fractions 0-1 from the top left). `straighten 3` or `straighten auto`. `rotate left|right`,
  `flip horizontal|vertical`.
- `area center|top|bottom|left|right|X,Y,R exposure= saturation= ...`: change part of the
  picture: a soft circle, or a gradient from that edge. X,Y is the circle's middle (0-1
  from the top left: 0.7,0.4 is right of centre, a bit high), R its radius (0.3 = 30% of
  the long side). `invert=true` changes everything outside instead.
- `heal X,Y [size=0.03]` removes a spot; `dust` heals sensor dust.
- `grade shadows|midtones|highlights HUE SAT`, `curve master 0,0 0.25,0.2 0.75,0.85 1,1`.
- Saving: `size 1080` (long edge), `size 1080x1350` (exactly that many pixels; crops to
  that shape, so no crop line is needed; small pictures are enlarged and look soft),
  `quality 85`, `watermark TEXT [where=] [size=] [opacity=]`, `metadata none`.
- `step ID key=value`: any LightCraft command (`commands WORD`, `params ID`).

Tested combinations:

```
# spotlight the subject (aim X,Y at it), darker edges
area 0.5,0.45,0.3 exposure=0.7
vignette -40

# punchy black and white
bw
contrast 40
clarity 25
```

A look too faint? Raise it: `look warm strength=180`. Words that are not plan words
(brightness, warmth, resize, text...) get an error saying what to write instead.

More: `references/plan.md` (every word), `references/recipes.md` (tested jobs),
`references/gotchas.md` (traps).

## A job, start to finish

1. `lightcraft-lite look IN` (size and colours). To choose a look, compare a few:
   `lightcraft-lite looks IN /tmp/looks.png moody cinematic golden-hour bw-soft` (or all
   41 with no names), then pick from the printed rows.
2. Write the plan, then `lightcraft-lite edit IN OUT PLAN`.
3. `lightcraft-lite look OUT`: it must print OUT's size. Compare its colours with IN's.
   If it says "no such file", the job failed: read the error and fix the plan.

## The open app (when the user wants to watch)

`lightcraft-lite start [FILE]` opens LightCraft (its own window and library),
`show PLAN` applies a plan to the open photo, `do ID key=value` runs one command,
`save OUT` exports it (never over the file `start` opened, even with `--replace`),
`quit` closes the app that `start` opened.
