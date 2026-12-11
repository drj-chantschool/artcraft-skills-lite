---
name: anicraft-lite
description: Make 2D animation and game sprites with AniCraft (ArtCraft's Adobe Animate / Flash-like animation studio; the Flatpak, an AppImage, a package or a .tar.gz) through one small tool, anicraft-lite. Use for any 2D animation job - moving, spinning, scaling, fading and morphing shapes, text and pictures, tweens with easing, bouncing balls, logo reveals, animated stickers and memes, looping GIF/APNG/WebP, sprite sheets with a JSON frame map and PNG frame sequences for Godot/Unity/Phaser, frame-by-frame animation, Lottie, MP4 - or when the user mentions AniCraft, Animate or Flash.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a anicraft/
  app: AniCraft 0.3.0 (e2e8a68d6)
---

# AniCraft (lite)

You make animations by writing a PLAN (a short text file) and running the `anicraft-lite`
tool in the shell. It prints a few plain lines and exits 0 on success, 1 on failure. If
`anicraft-lite` is not found, run `python3 <this skill's folder>/scripts/ac.py` (`python` on Windows) instead.

## Rules

1. Never overwrite the user's files. Always save to a new file name. The tool refuses an OUT that
   already exists (a sprite sheet's `NAME.json` too); when you remake your own output after a fix
   (a preview, a draft), add `--replace`. A file the plan reads is never replaced, even then.
2. Use only `anicraft-lite`. Do not write your own Python, ImageMagick or ffmpeg code.
3. When `make` reports problems, fix those lines in the plan file and run it again.
   Never write a program to repair a plan: rewrite the plan.
4. Read every `warning:` line (cut-off text says which size fits) and fix the plan.
5. Check every result with `look OUT FRAME...` (or `sheet` if you can see images).

## The tool

```
anicraft-lite make PLAN OUT           build the plan, save OUT
anicraft-lite check PLAN              every mistake, without running
anicraft-lite look FILE [FRAME...] [--only NAME]   colours of frames (1 = first), where things are
anicraft-lite sheet FILE OUT.png [N]  N frames in one picture; frame numbers printed per row
anicraft-lite frame FILE N OUT.png    one frame as a picture
anicraft-lite info FILE               size, fps, frames, layers and tweens
anicraft-lite export DOC.anicraft OUT a saved document as any OUT kind
anicraft-lite eases | fonts | formats names for ease=, font= and OUT
anicraft-lite guide WORDS             search AniCraft's user guide
```

OUT's ending decides the file: `.gif`, `.webp`, `.apng` (animated), `.png` (a SPRITE
SHEET: every frame in a grid, plus `NAME.json` beside it: each frame's x, y, w, h and
duration in ms, for Godot/Unity/Phaser), a folder name ending in
`/` (one PNG per frame: frame_00001.png, frame_00002.png...; make lists them), `.mp4` `.webm`, `.svg` (frame 1), `.json` (Lottie), `.html`,
`.anicraft` (a document the user can open in AniCraft). FILE for look/sheet/frame/info can
be anything `make` saved.

## The plan

One thing per line. **Later lines are drawn in front of earlier ones** (the stage first,
then the background, then what goes in front). Settings are `key=value` at the end.
Frames count from 1. `at=X,Y` is an object's CENTRE; 0,0 is the top left. Colours are
`#rrggbb` (not names: red is `#ff0000`).

```
stage 320x240 fps=12 frames=24 background=#fffbe6
rect 320x40 at=160,220 color=#55aa33
circle 20 at=40,60 color=#ff3300 name=ball
move to=280,180 frames=1-12 ease=QuadIn
move to=280,60 frames=13-24 ease=QuadOut
spin turns=2
text Bounce! size=36 at=160,30 color=#223366 bold=true
fade from=0 to=100 frames=1-6
```

- `stage WxH fps= frames=` (or `seconds=`), `background=#rrggbb` or `none` (see-through
  PNG/WebP/APNG/sprite sheets), `loop=true` for anything that repeats (a walk, a spin, a
  GIF): the last frame then leads smoothly into frame 1 with no doubled frame. Put it first.
- Objects, each on its own layer, later lines in front: `rect WxH`, `ellipse WxH`,
  `circle R`, `star R points=5`, `polygon R sides=6`, `line X0,Y0 X1,Y1`, `path M10 10 L90
  10 L50 80 Z`, `text WORDS size= font= bold=true`, `image FILE width=` (png/jpg/svg).
  Settings: `at=`, `color=`, `stroke=`, `thick=`, `name=`, `rotate=`, `opacity=`, `size=`
  (start scale %), `pivot=top|bottom|left|right|center|top-left...|X,Y` (the point it turns
  and scales about; default its centre: a leg needs `pivot=top`).
- Animation lines change the object above them (or `on=NAME`), over `frames=A-B` (default:
  all frames): `move to=X,Y [from=X,Y]`, `spin turns=1` (or `degrees=`), `wiggle degrees=25 times=1` (swing
  back and forth, ending where it began), `scale to=150
  [from=0]` (or `to=5,100` = width,height %), `fade to=0-100 [from=]`, `tint to=#rrggbb`,
  `brightness to=-100..100`, `shake amount=6`, `morph circle 30 [at=] [color=]` (shape
  change; not with move/spin on the same object). `ease=QuadInOut`, `BackOut`,
  `BounceOut`, `ElasticOut`, `SineIn`... (`eases`). Changes of one property must not
  overlap in time.
- `effect glow|shadow|blur|bevel color= blur= strength= distance=` on the object above.
- Frame-by-frame (hand-drawn frames, or a sprite from pictures): `frame 1`, its drawing
  lines, `frame 2`, its lines... (`keep=true` starts from the previous frame); `frame end`.
- `output scale=2 repeat=false columns=8 padding=2`, and `step ID key=value` (any AniCraft
  command: `commands WORD`, `params ID`).

More: `references/plan.md` (every word), `references/recipes.md` (tested jobs),
`references/gotchas.md` (traps).

## A job, start to finish

1. Write the plan (stage first, then objects back to front, each followed by its moves).
2. `anicraft-lite make plan.txt OUT`. Fix any problems or warnings and run it again.
3. `anicraft-lite look OUT 1 12 24`: it must print each frame. Its x/y/centre line covers
   ALL objects together; to check one moving object give it `name=` and run
   `look OUT 1 12 --only NAME`: its centre must change between frames. The first line says
   whether the saved file is see-through (for `background=none`). If it says "no such
   file", OUT was not made: read the error and fix the plan.

## The open app (when the user wants to watch)

`anicraft-lite start [DOC]` opens AniCraft (its own window), `show PLAN` adds a plan's
drawing and animation to the open document, `do ID key=value` runs one command,
`save OUT.anicraft` saves it, `quit` closes the app that `start` opened.
