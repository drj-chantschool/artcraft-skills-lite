---
name: cadcraft-lite
description: Make exact 2D CAD drawings with CADCraft (ArtCraft's AutoCAD; its Flatpak, AppImage, package or .tar.gz) through one small tool, cadcraft-lite. Use for floor plans and room layouts with dimensions, laser-cut and CNC parts as DXF (exact mm/inch sizes, holes, bolt circles, slots, rounded corners, kerf notes), mechanical drawings with dimensions and a title block, game level blockouts and tile maps, site plans, drawing from coordinates (lines, polylines, arcs, circles, rectangles, polygons), layers with colours and linetypes, hatches, text, blocks, arrays, offset/mirror/rotate/scale, measuring area and length, converting DWG <-> DXF, exporting PDF/SVG/PNG at scale, and reading an existing DXF/DWG back - or when the user mentions CADCraft, AutoCAD, DXF or DWG.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a cadcraft/
  app: CADCraft 0.21.0 (8c0f7658a)
---

# CADCraft (lite)

You draw by writing a PLAN (short lines) and running the `cadcraft-lite` tool in the shell.
It prints a few plain lines and exits 0 on success, 1 on failure. If `cadcraft-lite` is not
found, run `python3 <this skill's folder>/scripts/cd.py` (`python` on Windows) instead.

## Rules

1. Never overwrite the user's files. Always save to a new name. The tool refuses an OUT that
   already exists; when you remake your own output after a fix, add `--replace`. OUT can never be
   a file the job reads (IN, an `insert FILE.dxf`, a step's `file=`, IN's xrefs), even with `--replace`.
2. Use only `cadcraft-lite`. Do not write Python, ezdxf or SVG code yourself.
3. When the tool reports problems, fix those lines in the plan and run it again. Never write
   a program to repair a plan: rewrite the plan.
4. Sizes are exact numbers in drawing units (mm unless `units` says otherwise). Put `expect`
   lines in the plan for the sizes that matter, and read the result back with `info`.

## The tool

```
cadcraft-lite make OUT PLAN        draw PLAN (a file, or lines in quotes) in a new drawing, save OUT
cadcraft-lite edit IN OUT PLAN     open IN (.dxf .dwg .svg .pdf), apply PLAN, save OUT
cadcraft-lite convert IN OUT       DWG <-> DXF, or PDF/SVG/PNG of a drawing
cadcraft-lite check PLAN           report every mistake without drawing
cadcraft-lite info FILE [--all] [--layer NAME]   units, size, layers, every object's geometry
cadcraft-lite view FILE OUT.png    a picture (only if you can see images)
cadcraft-lite words [WORD]         plan words and their usage
cadcraft-lite names [patterns|linetypes|colors|papers|units]
cadcraft-lite commands [WORD] | params ID     raw CADCraft commands, for step lines
```

OUT's ending decides the file: `.dxf` `.dwg` `.dwt` (CAD), `.pdf` (paper, from the sheet
line), `.svg`, `.png` (white background).

## The plan

One thing per line, in order. Settings are `key=value` at the end. Points are `X,Y`, or
`@DX,DY` (from the last point), or `@LENGTH<ANGLE`. Give objects a `name=` to use them later.

```
units mm
layer Cut color=red
rect 0,0 size=120x80 round=6 name=plate
hole 15,15 d=6 name=h1
holes 60,40 count=6 pcd=40 d=5 name=bolts
slot 40,70 80,70 w=6
layer Notes color=yellow
text 60,-12 PLATE 3mm ALU, kerf 0.15 h=4 align=center
dims plate
dimdiameter h1
expect plate width=120
expect bolts count=6
```

- Setup: `units mm|cm|m|in|ft` (first line), `layer NAME [color=] [linetype=dashed] [weight=0.5]`
  (later lines go on it), `sheet A3 [portrait] [scale=1:50]` (PDF paper; no scale = fit),
  `textsize H`, `version 2000` (DXF/DWG version, for old laser software).
- Shapes: `line P P ...`, `pline P P ... [close] [round=R]`, `rect P1 P2` or
  `rect P size=WxH [center] [round=R] [chamfer=D] [angle=DEG]`, `circle P r=R|d=D`, `hole P d=D`,
  `holes P count=N pcd=D d=D` (bolt circle) or `holes P rows= cols= dx= dy= d=`,
  `slot P1 P2 w=W`, `arc P r=R from=DEG to=DEG` or `arc P1 P2 P3`, `polygon P sides=N r=R`,
  `ellipse P rx= ry=`, `point P`, `text P WORDS [h=] [align=]` (no quotes needed; `\n` = new line),
  `leader P1 P2 WORDS`.
- Buildings and maps: `walls P P ... close t=200` (points are the room's inside face; the
  thickness goes outside), `door P w=900 [angle=0] [swing=left|right] wall=NAME` (P = hinge,
  the opening runs from P along angle), `window P1 P2 wall=NAME`. With wall= the opening is cut
  through the whole wall, so P may be on either face or the centre line.
  `grid P cols= rows= size=`, `tiles P size=S rows=####|#S.#|####` (rows split by `|`, top row
  first; # wall, . floor, other letters are labels), `north P`.
- Notes: `dim P1 P2 [offset=D]` (- offset puts it below/left), `dims NAME` (overall width and
  height), `dimradius NAME`, `dimdiameter NAME`, `dimangle V P1 P2`,
  `hatch NAME [pattern=ansi31|solid|brick|...]` or `hatch at=X,Y`,
  `titleblock title= by= number= material= [scale=1:50]` (needs a sheet line; frames the sheet;
  scale= is the plot scale).
- Changes (NAMES = `a,b` or `all` or `last` or `layer:Cut`): `move NAMES by=DX,DY`,
  `copy NAMES by=DX,DY [count=N]`, `rotate NAMES angle=90 [about=X,Y] [copy=true]`,
  `scale NAMES factor=2 [about=]`, `mirror NAMES P1 P2`, `offset NAME distance=D side=out|in`,
  `array NAMES rows= cols= dx= dy=`, `array NAMES count=N center=X,Y`, `fillet NAME r=R`,
  `chamfer NAME d=D`, `erase NAMES`, `explode NAMES`, `block NAME from=NAMES`, `insert NAME at=P`.
- Checks: `measure NAMES` prints size/area/length; `expect NAME width= height= area= perimeter=
  length= radius= count= [tol=0.01]` stops with `FAILED at line N` when wrong (nothing is saved).
- `step ID key=value`: any CADCraft command; `$NAME` stands for named objects.

Text and dimension sizes follow the sheet scale (2.5 mm on paper), or the drawing's size.
More: `references/plan.md` (every word), `references/recipes.md` (tested jobs),
`references/gotchas.md` (traps).

## A job, start to finish

1. To change an existing drawing, read it first: `cadcraft-lite info IN.dxf` (units, size,
   layers, objects with coordinates). Use its layer names as `layer:NAME` targets.
2. Write the plan to a file (e.g. `part.txt`) with `expect` lines for the key sizes, then
   `cadcraft-lite check part.txt`, then `cadcraft-lite make part.dxf part.txt`
   (or `edit IN OUT part.txt`). Fix any reported line and run again.
3. The tool must print `saved OUT (...)` and `ok` for every expect. Then check the file:
   `cadcraft-lite info part.dxf` must list the objects with the sizes the user asked for
   (hole centres and diameters, outline size, area). If it says "no such file", the job
   failed: read the error, fix the plan, run again.
4. For paper: add `sheet A3 scale=1:50` (and a `titleblock`) and save `.pdf`; the tool
   prints the page size and scale. `info` on a PDF cannot prove sizes (a PDF is a picture), so
   also make a `.dxf` from the same plan and check that with `info`.

## The open app (when the user wants to watch)

`cadcraft-lite start [FILE]` opens CADCraft (its own settings), `show PLAN` draws a plan in
it (a `units` line starts a new drawing), `do ID key=value` runs one command, `save OUT`
saves the open drawing by its ending, `quit` closes the app that `start` opened.
