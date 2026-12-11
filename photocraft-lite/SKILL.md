---
name: photocraft-lite
description: Edit pictures with PhotoCraft (ArtCraft's Photoshop-like app; the Flatpak, an AppImage, a package or a .tar.gz) through one small tool, photocraft-lite. Use when the user asks to edit, resize or crop for a size (square, 16:9, a banner), grade or give a look (warm, black and white, vintage), caption, watermark or add a logo, blur or pixelate part of, frame, cut out, recolor, add a background, glow, shadow, filter, convert, or batch-edit pictures, or mentions PhotoCraft. Try it before a paid image generator when the job is an edit.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a photocraft/
  app: PhotoCraft 0.23.1 (45066c482)
---

# PhotoCraft (lite)

You edit pictures by running the `photocraft-lite` tool in the shell. It prints a few
plain lines and exits 0 on success, 1 on failure. If `photocraft-lite` is not found,
run `python3 <this skill's folder>/scripts/pc.py` (`python` on Windows) instead: same commands.

## Rules

1. Never overwrite the user's picture. Always save to a new file name. The tool refuses an OUT that
   already exists; when you remake your own output after a fix (a preview, a draft), add
   `--replace`.
2. Use only `photocraft-lite`. Do not write your own Python, ImageMagick or Pillow code for
   the picture.
3. Measure before you edit: `stats`, `probe`, `seeds`.
4. When `run` or `check` reports problems, fix those lines in the steps file and run again.
   Never write a program to repair or debug a steps file: rewrite it.
5. Do not guess command names or params: use `find` and `params`, and copy recipes.
6. Check every result (`stats`, `probe`, or look at it if you can see images).

## The tool

```
photocraft-lite help                     all commands
photocraft-lite find WORD                command ids containing WORD
photocraft-lite params ID                the params of one command
photocraft-lite stats FILE               size, transparency, colours in a 3x3 grid
photocraft-lite probe FILE X,Y [X,Y...]  colour at points
photocraft-lite seeds FILE               points inside a flat background (for cutouts)
photocraft-lite check STEPS [IN]         check a steps file without running it
photocraft-lite run IN OUT STEPS         edit without a window, save OUT
photocraft-lite batch STEPS DIR FILE...  the same steps on many pictures (--as jpg)
photocraft-lite export IN OUT            flat copy, e.g. .pcraft to .png
```

STEPS is a text file, one command per line, its params as `key=value` after it:

```
layer.selectTop
select.magicWand x=338 y=104 tolerance=18 mode=replace
layer.new.layer name=Clouds mode="Soft Light" opacity=0.7
```

**Words do whole jobs in one line.** The tool does the sizing and positioning from the
picture as it is at that line, so prefer them to raw commands:

```
fit 1080x1080                    fill the size, crop the rest (mode=contain: pad instead)
look warm                        warm cool bw noir sepia vintage fade vivid teal-orange (strength=0.5)
caption "SUMMER SALE"            sized to fit; where=top|middle|bottom
place ~/logo.png where=bottomRight width=160 opacity=0.8
vignette                         redact X Y W H (pixelate; style=blur; merges the layers)
enhance                          border size=20 color=#ffffff   (flattens: last)
```

The last value on a line may have spaces (`mode=Soft Light`); quote others. Lists are JSON: `points=[[316,200]]`. OUT's extension decides
how it is saved: `.pcraft` keeps the layers, `.png`/`.jpg` is flat. There is no export step:
a step that writes its own file (`file.saveACopy`, `layer.exportAs`...) is refused.

## How to do a job

1. `stats IN` to learn the size and where the colours are. `probe IN X,Y` for exact colours.
2. Write the steps into a file such as `steps.txt`: words for whole jobs, then recipes
   from `references/recipes.md` (with the points you measured in step 1) for the rest.
3. `run IN OUT.png steps.txt`. On `FAILED`: fix the lines it names, run again (nothing was
   saved). Keep layers for later changes with `OUT.pcraft` instead.
4. Check: `stats OUT.png` (or look at it). Compare with step 1.
5. Run `ls -l OUT.png` to see the file exists. Tell the user its name and what changed.
   Mention anything that did not work. Never say it worked without steps 4 and 5.

All coordinates are pixels of the ORIGINAL picture, so resize LAST (recipe "Resize").

## Watching it live (only if asked)

```
photocraft-lite start            open the app (once)
photocraft-lite open FILE        show the picture in it
photocraft-lite do STEPS         run steps there (same steps file as run)
photocraft-lite layers           list layers, top first
photocraft-lite shot FILE.png    screenshot, to check your work
photocraft-lite save OUT         save (.pcraft or .png)
photocraft-lite quit             close the app (unsaved work is lost)
```

Live steps that fail leave the earlier steps applied; undo one with `do edit.undo`.

## Before you start, read

- `references/recipes.md`: tested step lists for common jobs.
- `references/gotchas.md`: mistakes this app punishes. Read it once per job.
