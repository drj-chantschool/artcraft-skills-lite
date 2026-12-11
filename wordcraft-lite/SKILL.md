---
name: wordcraft-lite
description: Write and edit documents with WordCraft (ArtCraft's Microsoft Word, on Linux: Flatpak, AppImage, package or tarball) through one tool, wordcraft-lite. Use for letters, CVs and resumes, reports with a table of contents, essays, screenplays, invoices, templates filled from key=value, mail merge, documents from Markdown, tables, pictures, headers and page numbers, footnotes, find and replace, tracked changes and comments, converting .docx .odt .pdf .md .html .txt, and reading a document back - or when the user mentions WordCraft, Word or a .docx.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a wordcraft/
  app: WordCraft 0.19.1 (5d658dc03)
---

# WordCraft (lite)

You write documents as a PLAN (short lines, one thing per line) and run the
`wordcraft-lite` tool in the shell. It prints a few plain lines and exits 0 on success,
1 on failure. If `wordcraft-lite` is not found, run
`python3 <this skill's folder>/scripts/wc.py` (`python` on Windows) instead.

## Rules

1. Never overwrite the user's files. Always save to a new file name. The tool refuses an OUT that
   already exists; when you remake your own output after a fix, add `--replace`.
2. Use only `wordcraft-lite`. Do not write Python, pandoc or LibreOffice code.
3. When the tool reports problems, fix those lines in the plan and run it again. Never
   write a program to repair a plan: rewrite the plan.
4. Check every result with `wordcraft-lite read OUT` (OUT must be a document, not .pdf).

## The tool

```
wordcraft-lite make OUT PLAN          a new document from PLAN (a file, or lines in quotes)
wordcraft-lite edit IN OUT PLAN       open IN, apply PLAN, save OUT (IN is never changed)
wordcraft-lite convert IN OUT         change format: notes.md -> notes.docx, cv.docx -> cv.pdf
wordcraft-lite check PLAN [IN]        report every mistake without running
wordcraft-lite read FILE              the text with its structure (styles, lists, tables...)
wordcraft-lite page FILE OUT.png [--page N]   one page as a picture (if you can see images)
wordcraft-lite styles [FILE] | fonts [WORD]   style, table style, theme and font names
wordcraft-lite commands [WORD] | params ID    WordCraft commands, for step lines
```

OUT's ending decides the file: `.docx` `.odt` `.pdf` `.rtf` `.html` `.md` `.txt` `.tex`
`.png` (page 1, or `--page N`) `.dotx`. WordCraft cannot write `.doc` or open `.pdf`.
Write plans to a file; a one-line plan may go in quotes: `make note.docx "p Call Ann at 3."`

## The plan

Every line starts with a word. Settings are `key=value` at the end of the line. Text may
hold `**bold**`, `*italic*`, `[link text](https://...)`, `\n` (line break), `\t` (tab).

```
paper A4
margins 2.5cm
font Liberation Serif size=11 headings=Liberation Sans
footer Page {page} of {pages} align=center
title Quarterly Report
subtitle Third quarter, 2026
toc levels=2
h1 Summary
p Sales grew **12%**, led by *online orders*.
footnote Figures are unaudited.
bullet New warehouse opened
bullet Faster shipping level=2
number Hire staff
row Region | Q2 | Q3 style=Grid Table 4 – Blue
row North | 120 | 140
caption Sales by region
image chart.png width=60%
caption Sales over time
pagebreak
```

- Text: `title`, `subtitle`, `h1`..`h9`, `p`, `quote`, `bullet`, `number` (`level=2` nests,
  `restart=true` starts at 1). Text settings: `align=center|right|justify`, `size=14`,
  `font=`, `color=#C00000` (or red, navy...), `bold=true`, `italic=true`,
  `space-before=12`, `space-after=12`, `indent=0.5in`, `first-line=0`, `tab=right` (a `\t`
  jumps to the right margin; `tab=dots` adds dot leaders), `after=WORDS` (put it after the
  paragraph holding WORDS). A text with `=` in it goes in quotes: `p "E=mc2 is famous"`.
- `row A | B | C`: lines in a row make one table (the first row is the header; cells are
  plain text). `image FILE [width=50%|3in] [align=] [alt=]` (a FILE name is looked up next
  to the plan file; a full path always works). `caption TEXT` on the line after an image
  (shown below it) or after the rows (shown above the table). `toc`, `pagebreak`, `line`,
  `footnote TEXT` (on the end of the text line above it),
  `equation LATEX`, `date`, `signature name= title=`, `cover title= subtitle= author=`,
  `insert FILE` (a .md/.txt/.docx file's content, styles kept).
- Whole document (any place in the plan): `paper A4|Letter|Legal|A5` (default Letter),
  `landscape`, `margins 1in` or `margins narrow`, `columns 2`, `header TEXT`, `footer TEXT`
  (`{page}` `{pages}` `{date}` become fields), `pagenumbers [align=] [total=true]` (not
  with a footer: put `{page}` in the footer text instead), `font NAME size=11`,
  `spacing 2` (double), `style Heading 1 color=#C00000 size=18`,
  `style Normal first-line=0.5in space-after=0`, `theme NAME`, `watermark DRAFT`,
  `properties title= author=`, `template letter|resume|report` (make only).
- Changing what is written (works on text already there, so put it after those lines;
  with `edit` it works on IN): `replace OLD with=NEW`, `fill name=Ann Lee date=1 May`
  (replaces `{{name}}` and `{{date}}`, headers too), `delete TEXT [paragraph=true]`,
  `format WORDS bold=true highlight=yellow`, `comment TEXT on=WORDS`, `author NAME`,
  `track on` (only the lines after it are tracked: put `fill` before it), `accept all`,
  `reject all`, `tidy`.
- `merge people.csv`: one copy per CSV row, each `{{column}}` filled, all in OUT.
- Screenplays: `scene INT. KITCHEN - NIGHT`, `action TEXT`, `character NAME`,
  `paren quietly`, `dialogue TEXT`, `transition CUT TO:` (Courier, script indents).
- `step ID key=value`: any WordCraft command (`commands WORD`, `params ID`) that
  doesn't save, rename or write a file.

More: `references/plan.md` (every word), `references/recipes.md` (letter, CV, essay,
invoice, report, screenplay, mail merge), `references/gotchas.md` (traps, fonts).

## A job, start to finish

1. Editing a file? `wordcraft-lite read IN` first, to see its text, styles and any
   `{{placeholders}}`.
2. Write the plan to a file (e.g. /tmp/plan.txt), then `wordcraft-lite check /tmp/plan.txt`
   (add IN when editing) and fix every problem it lists.
3. `wordcraft-lite make OUT /tmp/plan.txt` (or `edit IN OUT /tmp/plan.txt`). It prints
   `saved OUT (N page(s), N words, paper)`. Read any warning line.
4. Check: `wordcraft-lite read OUT` (for a PDF, read the .docx made from the same plan).
   Every heading, list item, table row and filled value must be there, with no
   `placeholders:` line left. If it says "no such file", the job failed: read the error.
   `read` writes bold as `**x**`, italic as `*x*`, tracked changes as `[+new]` `[-old]`, and
   real page-number fields in a header or footer as `{page}` `{pages}`.

## The open app (when the user wants to watch)

`wordcraft-lite start [FILE]` opens WordCraft (its own window and settings),
`show PLAN` adds a plan to the open document, `do ID key=value` runs one command,
`save OUT` saves the open document, `quit` closes the app that `start` opened.
