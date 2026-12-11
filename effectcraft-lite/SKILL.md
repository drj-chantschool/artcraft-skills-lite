---
name: effectcraft-lite
description: Make motion graphics with EffectCraft (ArtCraft's After Effects-like compositor, any install on Linux or Windows) through one small tool, effectcraft-lite. Use for animated titles, lower thirds, logo reveals, ad and commercial bumpers, social-media promos (square, 9:16 stories), kinetic typography, animated text over video, glowing or blurred effects, sliding or spinning shapes, transparent overlays (.mov/.png) for a video editor, animated stickers, GIFs and PNG frame sequences for games - or when the user mentions EffectCraft or After Effects.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a effectcraft/
  app: EffectCraft 0.26.0 (c9339144c)
---

# EffectCraft (lite)

You make motion graphics by writing a PLAN (short lines of text) and running the
`effectcraft-lite` tool in the shell. It prints a few plain lines and exits 0 on success,
1 on failure. If `effectcraft-lite` is not found, run
`python3 <this skill's folder>/scripts/ec.py` (`python` on Windows) instead.

## Rules

1. Never overwrite the user's files. Always save to a new file name. The tool refuses an
   OUT that already exists; when you remake your own output after a fix (a preview, a
   draft), add `--replace`.
2. Use only `effectcraft-lite`. Do not write your own Python, JavaScript or ffmpeg code.
3. When `make` reports problems, fix those lines in the plan file and run it again.
   Never write a program to repair or debug a plan: rewrite the plan.
4. Check every result with `info`, `look` or `sheet`.

## The tool

```
effectcraft-lite make PLAN OUT           build the plan, save OUT
effectcraft-lite check PLAN [OUT]        report every mistake without running
effectcraft-lite info FILE               size, length, frame rate
effectcraft-lite look FILE SECONDS...    colours of the frame at each time (3x3 grid)
effectcraft-lite frame FILE SECONDS OUT.png   one frame as a picture
effectcraft-lite sheet FILE OUT.png [N]  N frames in one picture
effectcraft-lite templates               ready-made animations and their controls
effectcraft-lite effects [WORD]          effect names; an exact name lists its settings
effectcraft-lite fonts [WORD] | commands [WORD] | params ID
```

OUT's ending decides the file: `.mp4`, `.mov` (ProRes, for editors), `.webm`, `.gif`,
`.png` (one frame; add a line `still 2` for the time, else the middle one), a name with no
ending (a folder of PNG frames), or `.ecproj` (a project the user can open in EffectCraft).
See-through results (a `transparent` line) only work as `.mov`, `.webm`, `.png` or a
folder; `.mp4` and `.gif` are refused.

## The plan

One thing per line; later lines draw on top. Settings are `key=value` at the end of the
line; the last setting's value may have spaces (`name=Ann Example`), others need quotes.
Times are seconds. `#` starts a comment.

```
comp 1080x1920 seconds=5 background=#0b1020
video ~/Videos/beach.mp4 size=fill loop=true
solid #000000 opacity=40
text NEW DROP size=160 bold=true glow=true at=0.3 name=title
slam title at=0.3
shake title at=0.65 for=0.4
shape rect size=700x14 color=#ff3366 name=bar
move bar from=off-left to=540,1150 at=0.5 for=0.8
image ~/Pictures/logo.png size=25 where=top name=logo
effect Gaussian Blur on=logo blurriness=40-0 at=0 for=0.8
fade logo in
shape rounded size=360x100 color=#ff0033 where=bottom name=button
text SHOP NOW size=50 on=button
pulse button amount=8 at=1
```

- `comp WxH [fps=30] [seconds=] [background=#]`, or `template ID control=value ...`
  first (`templates` lists them: lower-third, title-card, logo-reveal, kinetic-type,
  social-square, vertical-story, slideshow, text-orbit-3d). A template is a finished
  animated design where you only change its words and colours, and `scale=150` for
  bigger. Its own backdrop is removed when the plan has `transparent` or a `video`
  line (the video goes under it). For anything else, build from `comp`.
- Layers (named text1, shape1, image1, video1, solid1 unless `name=`):
  `text WORDS`, `shape rect|rounded|ellipse|star|polygon`, `solid #RRGGBB`,
  `image FILE`, `video FILE`. They take `at=` `for=` (when they show: after `for=`
  the layer is GONE; leave `for=` out to keep it to the end), `where=`
  (middle, top, top-right, bottom-left, ...: corners and sides keep a 6%/8% margin;
  or X,Y pixels = where the layer's MIDDLE goes, text too), `on=SHAPE` (centred on
  it and moving, scaling and pulsing with it), `with=LAYER` (moves with it), `opacity=`, `shadow=true`,
  `glow=true` (or `glow=#66ccff`), `blend=Screen`. Text: `size= color= font= bold=true
  outline=#000000 animate=typewriter|fade-up|bounce|tracking|scramble|blur|jitter|drop`
  (they take 1.2-2 s; `speed=2` plays one twice as fast).
  Image/video: `size=40` (% of the width), `size=fit`, `size=fill`. A video shorter
  than the comp leaves black: add `loop=true` or `hold=true` (freeze its last frame).
- Animation: `move NAME from=WHERE to=WHERE` (also off-left, off-right, off-top,
  off-bottom), `scale NAME 0-100`, `spin NAME 0-360`, `fade NAME in|out|0-100`,
  `wiggle NAME [speed=3] [amount=20]`. All take `at= for=` and `ease=smooth|linear|in|out|hold`.
  `slam NAME` crashes it in from 4x its size (0.35 s); `shake NAME` jolts it (0.4 s).
  Wiggle and shake move only between `at=` and `at=`+`for=` when given.
  `pulse NAME [amount=10] [speed=1]` grows and shrinks it, to the end unless `for=`.
- `effect NAME on=LAYER setting=value`: any of 308 effects (`effects glow`); a FROM-TO
  value (`blurriness=40-0`) animates it over `at=`..`for=`. For a glow use `glow=true`,
  not the Glow effect (it washes pictures out to white).
- `transparent` (no background; OUT `.mov`, `.webm`, `.png` or a folder), `still SECONDS`.
- `step ID key=value`: any EffectCraft command (`commands WORD`, `params ID`); steps that
  save, render or export a file, run a script, or change EffectCraft's own files (settings,
  presets, plug-ins, caches) are refused (only OUT is saved).

More: `references/plan.md` (every word), `references/recipes.md` (tested jobs),
`references/gotchas.md` (traps).

## A job, start to finish

1. For a user's video or picture: `effectcraft-lite info FILE` (size, length).
2. Write the plan to a file, then `effectcraft-lite make PLAN OUT`.
3. `effectcraft-lite info OUT` must print OUT's size and length. If it says "no such
   file", the job failed: read the error and fix the plan.
4. `effectcraft-lite look OUT 0.5 2` (or `sheet OUT /tmp/s.png` if you can see images)
   to check things appear when they should. For a see-through result `look` must say
   "N% see-through"; if it doesn't, the background is still there.
5. Read every `note:` and `warning:` line `make` prints; they flag layers that vanish
   early and effect values that look broken.

## The open app (when the user wants to watch)

`effectcraft-lite start` opens EffectCraft (its own window), `show PLAN` builds a plan
in it, `do ID key=value` runs one command, `save OUT` renders it (as make's OUT),
`quit` closes the app that `start` opened.
