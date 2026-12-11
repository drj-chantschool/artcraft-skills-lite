---
name: materialcraft-lite
description: Make tileable (seamless) PBR materials and texture maps for games with MaterialCraft (ArtCraft's Substance 3D Designer-like app, on Linux: Flatpak, AppImage, package or tarball) through one small tool, materialcraft-lite. Use for procedural materials and textures - bricks, tiles, wooden planks, cobblestone, hexagon tiles, riveted metal plates, brushed metal, woven fabric, dirt ground with pebbles, concrete, checker, stripes, sand - base colour, normal, roughness, metallic, height and AO maps, packed ORM maps for Godot, Unity, Unreal or glTF, 3D previews, or when the user mentions MaterialCraft or Substance Designer.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a materialcraft/
  app: MaterialCraft 0.4.1 (65f7bfd3e)
---

# MaterialCraft (lite)

You make a material by writing a PLAN (a few short lines) and running the
`materialcraft-lite` tool in the shell. It prints a few plain lines and exits 0 on success,
1 on failure. If `materialcraft-lite` is not found, run
`python3 <this skill's folder>/scripts/mc.py` (`python` on Windows) instead.

## Rules

1. Never overwrite the user's files. Always save to a new folder or file name. The tool
   refuses an OUT that already exists; when you remake your own output after a fix (a
   preview, a draft), add `--replace` (in a maps folder it removes only the files it saved
   there before).
2. Use only `materialcraft-lite`. Do not write your own Python or image code for textures.
3. When `make` reports problems, fix those lines in the plan and run it again. Never write
   a program to repair a plan: rewrite the plan.
4. Check every result: the saved files must be listed, and `tiles` must say "yes".

## The tool

```
materialcraft-lite materials [NAME]      the materials, or one material's settings
materialcraft-lite make PLAN OUT         build the PLAN (a file, or lines in quotes)
materialcraft-lite check PLAN            report every mistake without running
materialcraft-lite look FILE             size, brightness, average colour, 3x3 colour grid
materialcraft-lite tiles FOLDER|FILE     do the maps repeat without a seam?
materialcraft-lite export PKG.sbs NEWFOLDER [name=value ...]   new colours from a saved package
materialcraft-lite info PKG.sbs          its nodes and inputs (for step lines)
materialcraft-lite nodes [WORD] | commands [WORD] | params ID
```

OUT decides what is saved: a folder (texture maps + the `.sbs` package, + `preview.png`
when the plan has a `preview` line), `OUT.png` (only a 3D preview, quickest), or `OUT.sbs`
(the package, to open in MaterialCraft).

## The plan

One line each. Settings are `key=value` at the end of the line. `#` starts a comment.

```
material bricks rows=8 color=#a04a30 mortar=#c8c0b0 roughness=0.8
size 1024
engine godot
preview ball tiling=2
```

- `material NAME [settings]`: bricks, tiles, planks, cobble, hex, plates, brushed, weave,
  ground, concrete, checker, stripes, sand (also wood, stone, metal, fabric, dirt...).
  `materials NAME` lists every setting with its default. All materials take `color`,
  `color2` (mixed in by `variation` 0-1), the gap colour (`mortar`, `grout`, `seam`,
  `pebble`...), `dirt` and `dirt_amount`, `roughness`, `metallic`, `bump`, `seed`.
  bricks, cobble and ground also take `moss` (0-1) and `moss_color`.
- `size 128|256|512|1024|2048|4096`: pixels (1024 if left out).
- `format png|tga|jpg|exr|webp`, `depth 8|16` (16 for smoother height maps).
- `engine godot|unity|unreal|gltf`: map names and packing for that engine (ORM = AO,
  roughness, metallic in one map; Unity: MetallicSmoothness; Unreal: DirectX normals).
  Left out: separate basecolor, normal, roughness, metallic, height, ambientocclusion.
- `preview ball|cube|rounded-cube|sphere|plane|cylinder|torus [tiling=2]`.
- `name WORD`: file names start with it (default: the material's name).
- `step ID key=value`: any MaterialCraft command after the material is built
  (`info` gives node ids; `commands WORD`, `params ID`).

Looks (add your own colours):

- mossy castle wall: `bricks rows=6 columns=3 width=0.08 bevel=0.3 variation=0.8 moss=0.4`
  (grey colours); mossy path or floor: `cobble moss=0.5` (rounder stones, moss in the gaps)
- dark wood: `planks color=#5a3a22 color2=#2e1c10 roughness=0.5` (`grain` = dark lines
  across a board, 4 by default; more = finer)
- sci-fi panels: `plates rows=2 columns=2 color=#c8ccd0 seam=#202428 metallic=0.6
  roughness=0.35 dirt_amount=0.15` (rivets show as light heads with a dark ring)
- old dark bricks: `bricks color=#3a2a22 color2=#241812 mortar=#2a2622 dirt_amount=0.5`
- clean white tiles: `tiles rows=8 color=#ffffff grout=#c0c0c0 roughness=0.1`
- glossy = low `roughness`; metal = `metallic=1`; deeper relief = higher `bump`.

More: `references/plan.md` (every material and setting), `references/recipes.md` (tested
plans), `references/gotchas.md` (traps).

## A job, start to finish

1. `materialcraft-lite materials` and pick the closest; `materials NAME` for its settings.
2. Try it quickly: `materialcraft-lite make PLAN /tmp/try.png` and look at the preview if
   you can see images (or `look /tmp/try.png`). Adjust colours and settings.
3. `materialcraft-lite make PLAN ~/Textures/bricks` (1024 px takes 15-60 s). Add a
   `preview cube tiling=2` line: that preview is the visual proof that it tiles.
4. The output lists every saved file with its size. Then
   `materialcraft-lite tiles ~/Textures/bricks` checks every map in the folder and must
   say "tiles: yes". If a file is missing or `make` said "error", the job failed: fix and
   rerun. (The colour map is `NAME_basecolor.png`; Godot `NAME_albedo.png`, Unreal
   `NAME_BaseColor.png`, Unity `NAME_Albedo.png`, glTF `NAME_baseColor.png`.)
5. To recolour: `materialcraft-lite export ~/Textures/bricks/bricks.sbs ~/Textures/bricks2
   color=#605848 color2=#403830` (any input `info` lists; always a NEW folder).

## The open app (when the user wants to watch)

`materialcraft-lite start [PKG.sbs]` opens MaterialCraft (its own window), `show PLAN`
builds a plan and opens it there, `do ID key=value` runs one command (e.g.
`do graph.exposed.set id=color value=#406080`), `snap OUT.png` saves its 3D view,
`quit` closes the app that `start` opened.
