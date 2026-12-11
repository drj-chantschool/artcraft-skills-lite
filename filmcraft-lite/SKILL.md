---
name: filmcraft-lite
description: Make and edit videos with FilmCraft (ArtCraft's Premiere-like video editor; its Flatpak, AppImage, package or .tar.gz) through one small tool, filmcraft-lite. Use for any video job - cut, trim, join, speed, reverse, freeze, zoom/Ken Burns, vertical crops, transitions, effects, colour looks, green screen, picture-in-picture, logos, blurring faces, titles, subtitles, narration (text to speech), music with ducking, GIF/MP3 - for finding shots or seeing a whole video at once, or when the user mentions FilmCraft.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a filmcraft/
  app: FilmCraft 0.21.0 (1d72183db)
---

# FilmCraft (lite)

You make videos by writing a PLAN (a short text file) and running the `filmcraft-lite`
tool in the shell. It prints a few plain lines and exits 0 on success, 1 on failure. If
`filmcraft-lite` is not found, run `python3 <this skill's folder>/scripts/fc.py` (`python` on Windows) instead.

## Rules

1. Never overwrite the user's files. Always save to a new file name. The tool refuses an OUT
   that already exists; when you remake your own output after a fix, add `--replace`.
2. Use only `filmcraft-lite`. Do not write your own Python or ffmpeg code for the video.
3. Measure before you cut: `info` gives the length; `scenes` gives the shots.
4. When `make` reports problems, fix those lines in the plan file and run it again.
   Never write a program to repair or debug a plan: rewrite the plan.
5. Check every result with `info` and `look` (or `sheet`/`frame` if you can see images).

## The tool

```
filmcraft-lite info FILE                  length, size, frame rate, sound
filmcraft-lite look FILE SECONDS [...]    colours of the frame at each time (3x3 grid)
filmcraft-lite frame FILE SECONDS OUT.png save one frame as a picture
filmcraft-lite sheet FILE OUT.png [N]     N frames of the video in one picture
filmcraft-lite scenes FILE [FROM TO]      where the shots change, in seconds
filmcraft-lite make PLAN OUT              build the plan, save OUT
filmcraft-lite export PROJECT.fcproj OUT  a saved project to a video
filmcraft-lite effects WORD               effect and transition names; an exact name
                                          lists its settings
filmcraft-lite looks | voices | fonts     names for grade, voice and font=
```

OUT's ending decides how it is saved: `.mp4` (video), `.mov` (ProRes, for editors),
`.gif`, `.mp3`/`.wav`/`.m4a`/`.flac`/`.aif` (sound only), or `.fcproj` (a project the user
can open in FilmCraft). Not `.mkv`.

## The plan

One thing per line. Settings are `key=value` at the end of the line; a value with spaces
goes in quotes (`font="DejaVu Sans"`). Times are seconds (`75`) or minutes (`1:15`).
`#` starts a comment.

```
size 1080x1920
clip ~/Videos/holiday.mkv from=1:05 to=1:20 fit=blur
clip ~/Pictures/beach.jpg seconds=4 zoom=100-130 pan=right
transition flash after=1
grade warm
music ~/Music/song.mp3 from=30 volume=-8 duck=true
voice What a day at=1
text Day one at=0 for=3 where=top in=typewriter
```

- `clip FILE`: played one after another. Video: `from`/`to`. Picture: `seconds`. Also
  `speed=200`, `reverse=true`, `freeze=2`, `mute=true`, `volume=-6`, `zoom=100-150`,
  `pan=left|right|up|down`, `fit=fit|fill|blur|none`, `rotate=`, `flip=`.
- `dissolve S`, `fade S`, or `transition NAME after=1 for=0.5` (flash, black, white,
  push, slide, whip, glitch, zoom, wipe ... or any name from `effects`).
- `effect NAME on=2 SETTING=VALUE`: any effect, e.g. `effect Gaussian Blur blurriness=0-40`
  (FROM-TO animates). `area=X,Y,W,H` limits it to part of the picture, `follow=true`
  tracks it (blur a face), `invert=true` does the rest.
- `grade LOOK`: warm, cool, vintage, fade, bw, noir, sepia, vivid, teal-orange.
- `overlay FILE where=top-right size=25`: picture-in-picture or logo; `key=green` for
  green screen, `opacity=`, `at=`, `for=`.
- `music FILE` (`duck=true` lowers it under speech), `voice WORDS` (text to speech),
  `text WORDS`, `subtitles FILE.srt`, `size WxH`, `fps N`, `loudness -14`, `quality high`.
- `step ID key=value`: any other FilmCraft command (`find`, `params`); one that
  writes files is refused (OUT is the only file saved).

Every word and setting: `references/plan.md`. `make` checks every line before it runs
anything and lists all the problems at once.

## How to do a job

1. `info` every input file: lengths, sizes, which have sound. For a long video, `scenes`
   (and `sheet` if you can see images) to find the parts.
2. Pick a recipe from `references/recipes.md`. Write it to a file such as `plan.txt`
   with the real files (full paths, `~/...`) and times.
3. `make plan.txt OUT.mp4`. Each `ok` line says where a part landed in the video.
   On `FAILED`: fix the lines it names, run again (nothing was saved).
4. Check: `info OUT.mp4` (length and size as planned?) and `look OUT.mp4` at a time in
   each clip (black or wrong colours mean a wrong `from`). Read every `warning:` line.
5. Run `ls -l OUT.mp4` to see the file exists. Tell the user its name and what is in it.
   Mention anything that did not work. Never say it worked without steps 4 and 5.

## Working in the open app (only if the user wants to watch or edit with you)

```
filmcraft-lite start           open the app (once)
filmcraft-lite show PLAN       build the plan in it (starts a new project)
filmcraft-lite clips           every clip and transition on the timeline, with ids
filmcraft-lite do ID 'JSON'    one command on those ids (see references/live.md)
filmcraft-lite shot OUT.png    screenshot, to check
filmcraft-lite save OUT.fcproj save; then export it to make the video
```

## Before you start, read

- `references/recipes.md`: tested plans for common jobs.
- `references/gotchas.md`: mistakes this app punishes. Read it once per job.
