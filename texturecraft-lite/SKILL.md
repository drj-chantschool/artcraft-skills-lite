---
name: texturecraft-lite
description: Texture 3D models with TextureCraft (ArtCraft's Substance 3D Painter-like texture painter, on Linux: Flatpak, AppImage, package or tarball) through one small tool, texturecraft-lite. Use for game art on a model (.glb .obj .fbx .gltf .usd or a built-in crate/sphere/cube) - PBR texture sets, smart materials (rusty painted steel, weathered wood, mossy brick...), edge wear, rust, dirt, dust, moss and snow masks, colour/roughness/metal fills and patterns, decals, logos and text on a model, baking mesh maps, exporting textures for Godot, Unity, Unreal, Blender or glTF, a textured .glb, preview renders - or when the user mentions TextureCraft or Substance Painter.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a texturecraft/
  app: TextureCraft 0.6.1 (34a196190)
---

# TextureCraft (lite)

You texture models by writing a PLAN (a few short lines) and running the
`texturecraft-lite` tool in the shell. It prints a few plain lines and exits 0 on success,
1 on failure. If `texturecraft-lite` is not found, run
`python3 <this skill's folder>/scripts/tc.py` (`python` on Windows) instead.

## Rules

1. Never overwrite the user's models or pictures. Always save to a new file or folder name. The tool refuses
   any file it would write (OUT, the textures in or beside it) that already exists; when you remake your own
   output after a fix (a preview, a draft), add `--replace`. A file the plan reads (mesh, decal) is never
   replaced, even with `--replace`: pick another OUT name or folder.
2. Use only `texturecraft-lite`. Do not write your own Python or Blender code for textures.
3. When `make` reports problems, fix those lines in the plan and run it again. Never
   write a program to repair a plan: rewrite the plan.
4. Check every result: the textures it lists must exist; look at a `.png` preview.

## The tool

```
texturecraft-lite make PLAN OUT        run PLAN (a file, or lines in quotes), save OUT
texturecraft-lite check PLAN           report every mistake without running
texturecraft-lite info FILE            texture sets, triangles, UV problems (or a project's layers)
texturecraft-lite look FILE            colours of a .png texture, or of a render of a model
texturecraft-lite render FILE OUT.png [yaw=30] [pitch=20]   a picture of a model or project
texturecraft-lite materials [WORD] | masks | engines | fonts   names the plan can use
texturecraft-lite commands [WORD] | params ID                  TextureCraft commands, for step lines
```

OUT decides what is saved: a folder name (no ending) gets the textures for the plan's
`engine`; `.glb` `.obj` `.usdz` a textured model; `.png` a preview picture; `.tcraft` a
project the user can open in TextureCraft.

## The plan

One thing per line, applied in order (later layers cover earlier ones). Settings are
`key=value` at the end. The first line is always `mesh`.

```
mesh crate
material steel_painted_rust
material wood_weathered set=Lid
wear edge_wear
decal text=DANGER at=front color=#ff0000
engine godot
size 1024
```

- `mesh crate|sphere|cube|rounded_cube|cylinder|torus|plane|material_ball`, or
  `mesh ~/models/chair.glb` (also .obj .fbx .gltf .usd, or a .tcraft to keep working).
  `resolution=1024` (512, 1024, 2048).
- `material NAME`: a whole material on every texture set (`materials` lists 93; the smart
  ones are already layered and worn). `set=NAME` for one set only (`info` lists the sets).
- `fill color=#2050c0 roughness=0.4 metallic=0`: a flat layer. `pattern=bricks scale=4`
  shows it only in a pattern (bricks, tiles, stripes, checker, wood, marble, grunge, ...).
  `projection=triplanar` hides UV seams.
- `wear MASK`: a layer only where the mask says: edge_wear, rust_leaks, dirt_cavities,
  dust_top, moss_top, snow_top, scratches, paint_chips, ... (`masks`). It picks a fitting
  colour (rust brown, dirt, bare metal on edges); change it with `color=` `roughness=`
  `metallic=`. Edge and cavity masks need corners: on smooth models (sphere, cylinder,
  torus) edge_wear covered a whole sphere and dirt showed almost nothing; use `grunge` or
  `scratches` there. Wear too faint? Give it a bolder `color=`.
- `decal FILE.png at=front` or `decal text=AMMO 42 at=front color=#ffffff font="DejaVu Sans"`:
  a picture or words on the model, `at` front, back, left, right, top or bottom (sides of
  the model, not of the camera), `size=0.4` (height in model units), `rotation=`.
- `bake [resolution=1024]`: mesh maps for wear; added for you when needed. At most 2048.
- Saving: `engine godot|unity|unity-hdrp|unreal|gltf|blender|openpbr|separate`
  (default godot), `size 1024` (texture pixels), `format png|jpg|tga|tif|exr`,
  `camera yaw=30 pitch=20` (for a .png preview).
- `step ID key=value`: any TextureCraft command (`commands WORD`, `params ID`); acts on the
  active texture set only.

More: `references/plan.md` (every word), `references/recipes.md` (tested jobs),
`references/gotchas.md` (traps).

## A job, start to finish

1. `texturecraft-lite info MODEL`: note the texture sets and any UV problems.
2. Write the plan. Preview it: `texturecraft-lite make PLAN /tmp/preview.png`, then
   `texturecraft-lite look /tmp/preview.png` (or open the picture if you can see images).
3. `texturecraft-lite make PLAN OUTFOLDER`. It lists every texture written; each must
   exist (`ls OUTFOLDER`). If it says FAILED, read the line it names and fix the plan.
4. Want a textured model too? Run `make` again with the same plan and `OUT.glb`. A .glb
   can't be previewed by `render` (it opens untextured): the .png preview of the same
   plan is what it looks like; check the .glb with `ls -l` (a size of hundreds of KB).

## The open app (when the user wants to watch)

`texturecraft-lite start [MODEL]` opens TextureCraft in its own window, `show PLAN`
applies plan lines (no `mesh` needed) to the open project, `do ID key=value` runs one
command, `shot OUT.png` saves the 3D view, `quit` closes the app that `start` opened.
