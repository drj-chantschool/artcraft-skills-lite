---
name: pdfcraft-lite
description: Work on PDFs with PdfCraft (ArtCraft's Acrobat, any install on Linux or Windows) through one small tool, pdfcraft-lite. Use for any PDF job - merge or combine PDFs, split, extract, reorder, rotate or delete pages, compress, watermark, stamp, page numbers, headers and footers, Bates numbers, fill and flatten forms, sign (typed or digital ID), redact names, emails and numbers for real, OCR a scan, password protect or unlock, highlight and add notes, add text or a logo to a page, PDF/A, pictures to PDF, pages to PNG/JPG, PDF to text, Word or Markdown, reading a PDF's text, pages and form fields - or when the user mentions PdfCraft or Acrobat.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a pdfcraft/
  app: PdfCraft 0.23.2 (1955e5635)
---

# PdfCraft (lite)

You work on PDFs by writing a PLAN (a few short lines) and running the `pdfcraft-lite`
tool in the shell. It prints a few plain lines and exits 0 on success, 1 on failure. If
`pdfcraft-lite` is not found, run `python3 <this skill's folder>/scripts/pf.py` (`python` on Windows) instead.

## Rules

1. Never overwrite the user's files. Always save to a new file name. The tool refuses an OUT that
   already exists (every OUT-1, OUT-2... too); when you remake your own output after a fix, add
   `--replace`. No output may have an input's name, even with `--replace`.
2. Use only `pdfcraft-lite`. Do not write Python, qpdf, ghostscript or pdftk code.
3. Read before you plan: `info FILE` (pages, sizes, form fields, password) and `text FILE`.
4. When the tool reports problems, fix those lines in the plan and run it again. Never write
   a program to repair a plan: rewrite the plan.
5. Check every result with `info OUT` and `text OUT` (or `look OUT`).

## The tool

```
pdfcraft-lite edit IN OUT PLAN       do PLAN (a file, or lines in quotes) to IN, save OUT
pdfcraft-lite make OUT PLAN          the same, the plan's open/add lines name the files
pdfcraft-lite check PLAN             report every mistake without running
pdfcraft-lite info FILE              pages, sizes, title, password, form fields, comments, signatures
pdfcraft-lite text FILE [PAGE]       the text, page by page
pdfcraft-lite look FILE [PAGE...]    each page: brightness, ink and colours in a 3x3 grid
pdfcraft-lite sheet FILE OUT.png     all pages as thumbnails in one picture (if you can see images)
pdfcraft-lite names                  stamps, redact patterns, places, page sizes, field types
pdfcraft-lite newid NAME OUT.p12 [PASSWORD]   a digital ID for `digital` lines (password 8+ characters)
pdfcraft-lite commands [WORD] | params TOOL   PdfCraft's own tools, for step lines
```

OUT's ending decides the file: `.pdf`; `.png` `.jpg` `.tif` (one picture per page:
OUT-1.png, OUT-2.png...; a one-page result is OUT itself); `.txt`; `.docx` `.pptx`
`.html` `.rtf` `.md`. A protected IN or FILE needs `--password PW` at the end of the command;
to keep a password out of `ps` and shell history use `--password-file FILE` (the password on its
first line) or the variable `PDFCRAFT_PASSWORD=PW` (both work for `newid` too).

## The plan

One thing per line, done top to bottom. Settings are `key=value` at the end. Pages are
written `1-3,7`, `4-last`, `odd`, `even`. Positions: `where=top-left|top|top-right|left|center|
right|bottom-left|bottom|bottom-right`, or `at=X,Y` in points from the page's top-left
(72 points = 1 inch; a Letter page is 612x792, A4 595x842).

```
open contract.pdf
add appendix.pdf pages=1-2
delete 2
rotate 90 pages=3
redact pattern=email
redact Ann Example
numbers where=bottom-right
watermark DRAFT
```

- Files: `open FILE` (first; a PDF, picture or .txt; `password=PW`, `pages=`), `add FILE`
  (at the end, or `at=N`), `blank [count=] [size=a4]`. Pictures: `fit=a4|letter`.
- Pages: `keep 3,1,2,4-last` (only these, in this order), `delete 2,5`, `move 5 to=1`,
  `rotate 90|180|left|right [pages=]`, `reverse`, `duplicate 2`, `crop 36`,
  `split every=1|before=4,9|bookmarks=true` (saves OUT-1.pdf, OUT-2.pdf...; a `password` line
  protects every part).
- Marks: `watermark TEXT [opacity=0.3] [color=]`, `header TEXT [where=left|center|right]`,
  `footer TEXT`, `numbers [where=] [format="Page {page} of {pages}"]`, `bates ACME- [start=]`,
  `stamp approved [page=] [where=]`, `background #fff6d0`, `labels 1-4 style=lower-roman`.
  Put numbers/footers below page changes.
- On a page: `text WORDS page=N where=top [size=12] [color=red] [bold=true]`,
  `image logo.png page=1 where=top-left [width=120]`, `replace OLD with=NEW`.
- Comments: `highlight TEXT [color=] [style=underline|strikeout]`, `note TEXT page=N where=`.
- Forms: `fill FIELD = VALUE` (names from `info`; check boxes `= yes`), `field NAME type=text
  page=1 rect=X0,Y0,X1,Y1`, `flatten` (bakes fields and comments in).
- Signing: `sign Ann Example page=3 where=bottom-right` (handwriting font) or `sign
  image=sig.png page=3 where=...`; `digital id=me.p12 password=PW field=NAME` (or `page=N
  where=`): a real digital signature, always done last.
- Privacy: `redact TEXT`, `redact pattern=email|phone|ssn|credit-card|date|iban`, `redact
  regex=RE`, `redact page=N area=X0,Y0,X1,Y1`, `redact pages=4`; `page=N`/`pages=` on a TEXT or
  pattern line redacts only there (removed for good, also from bookmark titles, comments, fields and
  metadata, then audited: a WARNING names what is left, e.g. an attachment's name), `sanitize`
  (hidden data). Scans have no text: put `ocr` above redact lines, and
  redact the exact words too (OCR can split an email: `ann @example.com`).
- `ocr [force=true]` (English scans become searchable), `password OPEN [owner=PW
  printing=none copy=false]` (owner must be a different password: tell the user both), `unlock` (open with `password=PW`), `title`/`author TEXT`,
  `pdfa`, `compress [target=2MB] [quality=50]` (.pdf OUT, not with split), `dpi 200` (for .png/.jpg output).
- `step TOOL key=value`: any PdfCraft tool (`commands WORD`, `params TOOL`); doc= is filled in;
  a tool that writes files is refused (OUT is the only file saved).

More: `references/plan.md` (every word), `references/recipes.md` (tested jobs),
`references/gotchas.md` (traps).

## A job, start to finish

1. `pdfcraft-lite info IN` and `pdfcraft-lite text IN`: page count, sizes, field names, the
   exact words to redact or highlight.
2. Write the plan, then `pdfcraft-lite edit IN OUT PLAN` (several files: `make OUT PLAN`
   with `open`/`add` lines). It prints `saved OUT (N page(s), ...)`.
3. Check: `pdfcraft-lite info OUT` must print OUT's pages; `pdfcraft-lite text OUT` must
   show the change (redacted words gone, numbers present, OCR text there). After a redact,
   read all of `text OUT` for leftovers (`ann @example.com`) and redact those too. If it
   says "no such file", the job failed: read the error and fix the plan.

## The open app (when the user wants to watch)

`pdfcraft-lite start [FILE]` opens PdfCraft (its own window), `show PLAN` does the plan to
the started FILE and opens the result there (`show FILE.pdf` just opens a file), `do ID`
runs a menu command (`view.next_page`, `view.zoom.in`), `save OUT` keeps what `show`
showed last, `quit` closes the app that `start` opened.
