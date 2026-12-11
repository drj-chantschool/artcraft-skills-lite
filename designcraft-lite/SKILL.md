---
name: designcraft-lite
description: Lay out print and screen pages with DesignCraft (ArtCraft's InDesign-like page layout app, any install on Linux or Windows) through one small tool, designcraft-lite. Use for flyers, posters, event invites, menus and price lists, brochures and tri-folds, business cards, postcards, magazine and newsletter pages with columns, page numbers and stories that flow across pages, Instagram/Facebook/story posts and banners; print-ready PDF with bleed and crop marks, PNG/JPG of each page, .designcraft/.idml/.pptx files; changing text in an existing .designcraft or .idml - or when the user mentions DesignCraft or InDesign.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a designcraft/
  app: DesignCraft 0.22.0 (d1cedf098)
---

# DesignCraft (lite)

You lay out pages by writing a PLAN (short lines) and running the `designcraft-lite` tool
in the shell. It prints a few plain lines and exits 0 on success, 1 on failure. If
`designcraft-lite` is not found, run `python3 <this skill's folder>/scripts/dc.py` (`python` on Windows) instead.

## Rules

1. Never overwrite the user's files. Always save to a new file name. The tool refuses an OUT that
   already exists; when you remake your own output after a fix, add `--replace`. It never writes
   over a file the job reads (a plan picture, a document's linked picture), even with `--replace`.
2. Use only `designcraft-lite`. Do not write your own Python, HTML or ImageMagick code.
3. When `make` reports problems, fix those lines in the plan and run it again. Never
   write a program to repair a plan: rewrite the plan.
4. Read every `warning:` line: text that doesn't fit, or runs off the page, is only shown there.

## The tool

```
designcraft-lite make OUT PLAN          build a new document from PLAN (a file, or lines in quotes)
designcraft-lite edit IN OUT PLAN       open IN (.designcraft .idml .indd), apply PLAN, save OUT ("" = convert)
designcraft-lite check PLAN             report every mistake without building
designcraft-lite look FILE              pages, colours (3x3 grid), every frame and its text, problems
designcraft-lite sheet FILE OUT.png     all pages side by side (for models that can see)
designcraft-lite sizes | fonts | styles     page sizes, installed fonts, ready-made text styles
designcraft-lite commands [WORD] | params ID   DesignCraft commands, for step lines
```

OUT's ending decides the file: `.pdf` (print), `.png` `.jpg` (a document with several pages
becomes OUT-1.png, OUT-2.png...), `.designcraft` (editable), `.idml`, `.pptx`, `.html`, `.epub`.

## The plan

One thing per line, top to bottom. Settings are `key=value` at the end. `#` comments.

```
page A5 bleed=3mm margins=12mm
color brand #e4572e
style title color=brand align=center
image photo.jpg at=top h=45% bleed=true
text Summer Fair style=title size=fit
text Saturday 14 June\n10am - 4pm style=subhead align=center
text Games, **live music**, cakes and a *dog show*. style=body align=center
text Village Green style=subhead color=white fill=brand at=bottom h=18mm bleed=true valign=middle
```

- `page SIZE` first: A4 A5 A3 letter business-card postcard dl trifold instagram story
  facebook-post youtube-thumbnail... (`sizes`), or `85x55mm`, `1080x1350px`; add `landscape`.
  Settings: `bleed=3mm` (print shops want 3mm), `margins=`, `columns=3`, `gutter=`,
  `facing=true` (books, magazines), `pages=N`. Lengths: always write the unit, `mm` `in` `pt`
  `px` or `%` (a bare number is the size's own unit: in on letter, px on instagram).
  Font sizes are points.
- A later `page` line starts the next page (`page 3` goes to page 3; `parent=B` picks its parent).
- Lines without `at=`, `x=`/`y=` stack down the page, each below the one before (`gap=` space
  above; `gap 10mm` line). `at=top|bottom|center|top-left|bottom-right|...` pins to the
  margins; `at=full` = the whole page with bleed; `bleed=true` reaches out to the page edge.
  `x= y= w= h=` places exactly (from the page's top-left corner). `col=2` / `col=1-2` uses the
  page's columns (tri-fold panels: `col=3 at=full`). Text height is measured; images keep
  their shape unless `h=` is given.
- `text WORDS`: `\n` new paragraph, `\t` tab, `{page}` page number, `**bold**`, `*italic*`.
  Type other characters as they are: £ € – é "quotes".
  Settings: `style=` `font=` `weight=bold` `size=` (or `size=fit`: as big as fits the width)
  `color=` `align=left|center|right|justify` `caps=true` `leading=` `fill=` (a coloured box
  behind the words) `valign=middle` `columns=2` `rotate=` `name=`.
- A style name can start a line: `headline Our Story` = `text Our Story style=headline`.
  Ready-made (`styles`): title headline subhead kicker body quote caption small folio menu
  button. Change one: `style headline color=brand size=36`; make one: `style price font=Inter weight=semibold size=14`.
- `color NAME #rrggbb` (or `C,M,Y,K`). Colours anywhere: a name, #rrggbb, black, white, none.
- `image FILE [fit=fill|fit] [focus=top]`, `background COLOR|FILE`, `box h= fill= stroke=
  corner= shape=ellipse`, `rule [color=] [weight=]`, `qr URL size=25mm at=bottom-right`.
- `parent` then lines: they appear on every page (headers, footers, `text {page} style=folio
  at=bottom-outside`); `at=top`/`at=bottom` on a parent sit in the margin.
- `story FILE.txt|.md|.docx [columns=2] [flow=true] [name=a]`: long text; `flow=true` adds
  pages until it fits; `more a` (on a later page) continues it in a new frame. Text runs from
  column to column only inside one frame (`columns=2`); separate `col=1`/`col=2` frames don't flow.
- `menu Margherita\t9.50` gives dotted leaders to a right-aligned price.
- `replace OLD with NEW` (in `edit`), `output dpi=300 quality=90 marks=true standard=x4 pages=1`.
- `step ID key=value`: any DesignCraft command (`commands WORD`, `params ID`).

More: `references/plan.md` (every word), `references/recipes.md` (tested jobs),
`references/gotchas.md` (traps).

## A job, start to finish

1. Pick the size (`sizes`), then write the plan in a file, e.g. `/tmp/flyer.txt`.
2. `designcraft-lite make /tmp/flyer.png /tmp/flyer.txt` to preview it. Fix every `FAILED`
   and `warning:` line, and remake with `--replace`.
3. Make the real file: `designcraft-lite make ~/flyer.pdf /tmp/flyer.txt` (print; for a print
   shop add an `output marks=true` line: crop marks), plus `~/flyer.designcraft` (editable).
4. Check it: `designcraft-lite look ~/flyer.pdf` must print the page count (for .png/.jpg/.pdf
   it shows only pages and colours). To check the words, `look ~/flyer.designcraft` (make one
   if you have none): it lists every frame on the pages with its words (not `parent` lines);
   check the text is all there and nothing says `TEXT DOESN'T FIT`. A picture of several pages
   is OUT-1.png, OUT-2.png... If `look` says "no such file", the job failed.

## The open app (when the user wants to watch)

`designcraft-lite start [FILE]` opens DesignCraft (its own window and settings), `show PLAN`
builds the plan as a new document in it, `do ID key=value` runs one command, `save OUT`
saves the open document by OUT's ending, `quit` closes the app that `start` opened.
