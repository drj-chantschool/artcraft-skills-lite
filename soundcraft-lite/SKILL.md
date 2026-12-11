---
name: soundcraft-lite
description: Edit audio and make music with SoundCraft (ArtCraft's Audition / Logic-like audio editor and DAW, on Linux: Flatpak, AppImage, package or tarball) through one small tool, soundcraft-lite. Use for any sound job - cut, trim, join, loop, fade, change pitch, reverse, clean up a voice (gate, EQ, de-ess, compress), podcasts and voice-overs with music that ducks under speech, mixing tracks, mastering to a loudness (LUFS) for streaming, beats, drum patterns, melodies and chords on synths, game sound effects (blips, coins, lasers, noise bursts), converting formats - or when the user mentions SoundCraft, Audition or Logic.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a soundcraft/
  app: SoundCraft 0.21.0 (8e700934f)
---

# SoundCraft (lite)

You make audio by writing a PLAN (a short text file) and running the `soundcraft-lite`
tool in the shell. It prints a few plain lines and exits 0 on success, 1 on failure. If
`soundcraft-lite` is not found, run `python3 <this skill's folder>/scripts/sc.py` (`python` on Windows) instead.

## Rules

1. Never overwrite the user's files. Always save to a new file name. The tool refuses an OUT that
   already exists; when you remake your own output after a fix (a preview, a draft), add
   `--replace`.
2. Use only `soundcraft-lite`. Do not write your own Python, sox or ffmpeg code for the audio.
3. Measure before you cut: `info FILE` gives the length, `levels FILE` where it is loud.
4. When `make` reports problems, fix those lines in the plan and run it again. Never
   write a program to repair a plan: rewrite the plan.
5. You can't hear: check every result with `levels OUT` (loudness and level over time).

## The tool

```
soundcraft-lite make PLAN OUT        build the plan, save OUT
soundcraft-lite check PLAN           report every mistake without running
soundcraft-lite info FILE            length, sample rate, channels
soundcraft-lite levels FILE [N]      loudness (LUFS), peak, level in N time slices (default 12)
soundcraft-lite effects [NAME]       effect names; a NAME lists its settings and ranges
soundcraft-lite instruments          synth/drums/sampler settings, drum names, note names
soundcraft-lite commands [WORD] | params ID   SoundCraft commands, for step lines
```

OUT's ending decides the file: `.wav` `.flac` `.aif`, `.scraft` (a session the user can
open in SoundCraft); `.mp3` `.ogg` `.m4a` only when ffmpeg is installed (their loudness
can end a few tenths off the target).

## The plan

One thing per line. Settings are `key=value` at the end; a value with spaces goes in
quotes (`type="High Pass"`). Times are seconds (`75`) or minutes (`1:15`). `#` comments.

```
clip ~/rec/voice.wav from=2.5 to=61 fade-out=1 track=voice
music ~/Music/bed.mp3 volume=-10 duck=-14 under=voice fill=true fade-out=3
effect compressor on=voice threshold=-24 ratio=3 makeup=4
loudness -16
```

- `clip FILE`: played one after another on track `clips` (or `track=NAME`; `at=S` puts it
  at a time). `from=` `to=` trim, `volume=` dB, `fade-in=` `fade-out=` seconds, `loop=N`,
  `pitch=` semitones, `reverse=true`. `silence S` leaves a gap on every track (`track=NAME`: one).
- `music FILE`: its own track from 0. `volume=` dB, `duck=-14` makes it that much quieter
  wherever other tracks play (`under=TRACK` for one), `fill=true` loops it to the end.
  `duck=` also works on a `synth` line or a `track NAME` line (a synth bed under a voice).
  `make` then prints how many dB the ducked track drops: that line is your proof.
- `tempo BPM`, `synth NAME [instrument=synth|drums|sampler] [SETTING=...]`, then
  `notes NAME C4 E4 G4:1/4 - C4+E4+G4 [length=1/8] [repeat=N] [at=S]` (- is a rest,
  + a chord, :1/4 a length) and `drums NAME kick=x...x... snare=....x... hat=x.x.x.x.`
  (x hit, X loud, o soft, . rest; one character per 1/16; `repeat=N`). Notes are C0-B8
  with a capital letter (`Bb2`, `F#3`); lengths 1, 1/2, 1/4, 1/8, 1/16, 1/32, dotted
  `1/4.`, triplet `1/8t`. `bars N` makes the file exactly N bars (4 beats each): a seamless
  loop, cut at the bar line even if a reverb rings on (otherwise reverb tails are kept).
- `tone HZ seconds=S [wave=sine|square|saw|triangle] [level=-12]`, `noise seconds=S
  [color=white|pink]`: game sounds, one after another on track `sfx`. For sounds under
  0.4 s, "too short to measure loudness" is normal: judge them by peak and slices.
- `effect NAME on=TRACK|all|master SETTING=VALUE`: reverb, EQ, compressor, gate, delay,
  bit crusher... (`effects`, `effects NAME`). Clips without `track=` are on track `clips`,
  tones/noises on `sfx`, music on `music`, a synth on its own name. `track NAME volume=dB pan=-1..1 mute=true`.
- `loudness -14` (streaming; -16 podcasts) or `normalize` (peak -0.1 dB) when saving;
  fades are straight (linear) and must fit inside the sound;
  `bits 24`, `rate 44100`.
- `step ID key=value`: any SoundCraft command (`commands WORD`, `params ID`).

More: `references/plan.md` (every word), `references/recipes.md` (tested jobs),
`references/gotchas.md` (traps).

## A job, start to finish

1. `soundcraft-lite info IN` and `soundcraft-lite levels IN` (length, where the sound is).
2. Write the plan, then `soundcraft-lite make PLAN OUT`.
3. `soundcraft-lite levels OUT`: it must print OUT's length and loudness. Check the
   length, the loudness, and that the slices are loud or quiet where they should be
   (a fade gets quieter, ducked music drops). If it says "no such file", the job failed:
   read the error and fix the plan.

## The open app (when the user wants to watch)

`soundcraft-lite start [FILE.scraft]` opens SoundCraft (its own window; `--no-audio`
for silence), `show PLAN` builds a plan into the open session (lines add to tracks of the
same name), `do ID key=value` runs one command, `save OUT` saves the mix or session, `quit`
closes the app. None of them writes over the open session or a sound it plays, even with
`--replace`.
