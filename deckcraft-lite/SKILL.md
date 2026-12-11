---
name: deckcraft-lite
description: Make slide decks with DeckCraft (ArtCraft's PowerPoint, any install on Linux or Windows) through one small tool, deckcraft-lite. Use for any presentation job - pitch decks, class or lecture slides, meme and joke decks, game design pitches, product launches, slides from an outline, speaker notes, charts, tables, diagrams, pictures, transitions and animations - for saving PowerPoint .pptx, PDF (also notes pages and handouts), one PNG per slide or an animated GIF, for reading an existing .pptx back as an outline, or editing one; or when the user mentions DeckCraft, PowerPoint or slides.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a deckcraft/
  app: DeckCraft 0.20.0 (99f845c69)
---

# DeckCraft (lite)

You make decks by writing a PLAN (short lines, one thing per line) and running the
`deckcraft-lite` tool in the shell. It prints a few plain lines and exits 0 on success, 1 on
failure. If `deckcraft-lite` is not found, run `python3 <this skill's folder>/scripts/kc.py` (`python` on Windows).

## Rules

1. Never overwrite the user's files. Always save to a new file name. The tool refuses an OUT that
   already exists; when you remake your own output after a fix, add `--replace`.
2. Use only `deckcraft-lite`. Do not write Python, python-pptx or LibreOffice code.
3. When `make` reports problems, fix those lines in the plan and run it again. Never write a
   program to repair a plan: rewrite the plan.
4. Check every result: `outline OUT` must list the slides you planned.

## The tool

```
deckcraft-lite make OUT PLAN        build a deck from PLAN (a file, or lines in quotes), save OUT
deckcraft-lite edit IN OUT PLAN     change the deck IN with PLAN, save OUT (IN is never changed)
deckcraft-lite check PLAN [IN]      report every mistake without building
deckcraft-lite outline FILE         a deck read back as plan lines (check your work, read a .pptx)
deckcraft-lite look FILE [N...]     each slide's brightness and 3x3 colour grid
deckcraft-lite sheet FILE OUT.png   all slides small on one picture (for models that see)
deckcraft-lite list WHAT            themes transitions animations shapes icons charts diagrams tables places targets
deckcraft-lite commands [WORD] | params ID   DeckCraft commands, for step lines
```

OUT's ending decides the file: `.pptx` (PowerPoint), `.pdf`, `.png`/`.jpg` (one picture per
slide: OUT-01.png, OUT-02.png ...), `.gif` (animated, one frame per slide; DeckCraft has no video),
`.md`/`.txt`/`.rtf` (outline), `.deckcraft`, `.ppsx` (opens as a show), `.potx` (template).

## The plan

Slide words start a new slide. The lines under a slide add to it. `#` starts a comment.

```
theme Ember
transition fade
footer Acme Rockets
numbers

title Acme Rockets sub=Series A pitch, 2026
notes Hi, I'm Ann. Thanks for coming.

slide The problem
- Launches cost $10M each
- Rockets fly once
  - even the small ones
animate bullets fly
notes Most of the cost is the rocket we throw away.

big 10x label=cheaper per launch

columns Before and after
left Today
- $10M a launch
right With Acme
- $1M a launch

image rocket.png title=Meet Rocky caption=Our first rocket, 3 m tall

chart column Revenue ($M)
labels 2024, 2025, 2026
series Revenue 1, 3, 9

table The plan
row Quarter | Goal | Owner
row Q1 | First flight | Ann

diagram cycle How we fly
- Launch
- Land
- Refuel

quote The cheapest rocket is the one you fly twice. by=Ann Example
```

Slide words: `title TEXT [sub=]`, `section TEXT [sub=]`, `slide TITLE` (then `- bullets`,
two spaces of indent = a sub-point; `numbered=true` for 1. 2. 3.), `columns TITLE` (then
`left [HEADING]`, bullets, `right [HEADING]`, bullets), `image FILE [title=] [caption=]
[fit=contain|cover]` (no title: the picture fills the slide), `meme FILE top= bottom=`,
`quote TEXT by=`, `big TEXT label=` (one number or word), `chart TYPE [TITLE]` (then `labels`
and one `series NAME n, n, n` per line; `values=true` shows the numbers), `table [TITLE]` (then
`row A | B | C`; the first row is the header), `diagram KIND [TITLE]` (then `- items`; kinds:
cycle process list hierarchy pyramid matrix timeline venn funnel ...), `blank`.

On a slide: `notes TEXT` (speaker notes), `transition KIND`, `animate TARGET EFFECT` (targets:
title bullets left right image chart table diagram quote number caption text shape icon
everything; e.g. `animate bullets fly` = one bullet per click), `add image FILE at=right`,
`add text WORDS at=bottom size=24`, `add shape star5 at=top-right text=New! fill=#FFCC00`,
`add icon zap at=right` (at=: left right top bottom center full top-left top-right
bottom-left bottom-right, or X,Y,W,H in points of a 960x540 slide), `background #112233`,
`hide`, `step ID key=value` (any DeckCraft command).

For the whole deck (put them first): `theme NAME [colors=] [fonts=] [variant=1-4]`, `size 4x3`
(or 9x16, 1x1...), `transition KIND` (every slide), `background FILE|#RRGGBB`, `footer TEXT`,
`numbers`, and for the output: `pdf notes` or `pdf handouts per=6`, `gif seconds=3`, `png scale=1`.
Editing: `on N [title=NEW TITLE]` (lines below change slide N: bullets replace its text, notes,
animate, add...), `delete N` (N as in the deck you opened), `replace OLD with=NEW`; slide words
add new slides at the end.

Keep slides short: up to 8 bullets, under 110 characters each, titles under 70 (the tool
refuses more). Put the detail in `notes`. More: `references/plan.md` (every word),
`references/recipes.md` (decks that ran), `references/gotchas.md` (traps).

## A job, start to finish

1. Pick a theme: `deckcraft-lite list themes` (DeckCraft, Harbor, Ember, Meadow, Nocturne
   (dark), Paper, Coral Reef, Slate). For a picture, check its path exists.
2. Write the plan to a file, then `deckcraft-lite check plan.txt`. Fix every line it names.
3. `deckcraft-lite make ~/talk.pptx plan.txt`. It prints `saved ... (N slides, ...)`.
4. `deckcraft-lite outline ~/talk.pptx`: it must list every slide, bullet and note you planned.
   If it says "no such file", the job failed: read the error and fix the plan. Each output is
   its own `make` with the same plan: `deckcraft-lite make ~/talk.pdf plan.txt`. `outline` and
   `look` read decks (.pptx), not PDFs or GIFs: check those by their `saved` line.

To read or fix someone's deck: `outline their.pptx`, then `edit their.pptx new.pptx fix.txt`.

## The open app (when the user wants to watch)

`deckcraft-lite start [FILE]` opens DeckCraft (its own window, a new deck or FILE),
`show PLAN` applies a plan to it, `do ID key=value` runs one command, `save OUT` saves or
exports it, `quit` closes the app that `start` opened.
