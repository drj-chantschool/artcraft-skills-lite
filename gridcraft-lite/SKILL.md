---
name: gridcraft-lite
description: Make and edit spreadsheets with GridCraft (ArtCraft's Excel; its Flatpak, AppImage, package or .tar.gz) through one small tool, gridcraft-lite. Use for any spreadsheet job - budgets, invoices, trackers, schedules, sales reports, game stat and balance tables; formulas (SUM, AVERAGE, IF, VLOOKUP, XLOOKUP...) checked to compute; currency, percent and date formats; bold headers, colours, borders, column widths, freeze panes; sorting, filtering, removing duplicates, cleaning messy CSV files (trim, split columns); conditional formatting; pivot tables; bar/line/pie charts saved as pictures; several sheets; converting between xlsx, csv, json, html and pdf; reading back what a workbook holds - or when the user mentions GridCraft, Excel or a spreadsheet.
metadata:
  upstream: midasmatterhorn/artcraft-skills@3d9d6302cac836ad379337ae9ba7afe9cbdac01a gridcraft/
  app: GridCraft 0.20.0 (fc9fd456b)
---

# GridCraft (lite)

You build spreadsheets by writing a PLAN (short lines) and running the `gridcraft-lite` tool
in the shell. It prints a few plain lines and exits 0 on success, 1 on failure. If
`gridcraft-lite` is not found, run `python3 <this skill's folder>/scripts/gr.py` (`python` on Windows) instead.

## Rules

1. Never overwrite the user's files. Always save to a new file name. The tool refuses an OUT that
   already exists; when you remake your own output after a fix, add `--replace`.
2. Use only `gridcraft-lite`. Do not write Python, openpyxl, pandas or csv code.
3. When it reports problems, fix those lines in the plan and run it again. Never write a
   program to repair a plan: rewrite the plan.
4. Check every result with `gridcraft-lite read OUT`: the values must be the ones you expect.

## The tool

```
gridcraft-lite make OUT PLAN          a new workbook from the PLAN (a file, or lines in quotes)
gridcraft-lite edit IN OUT PLAN       open IN (.xlsx .csv .tsv .xls .ods), apply the PLAN, save OUT
gridcraft-lite check PLAN [IN]        report every mistake without running
gridcraft-lite read FILE [RANGE] [--sheet S]   sheets, cells as shown, formulas -> values, errors
gridcraft-lite convert IN OUT [--sheet S]      another format
gridcraft-lite picture BOOK OUT.png [--chart N]   a chart as a picture (.png or .svg)
gridcraft-lite lists [formats|charts|borders|icons|tables|highlight|colors]
gridcraft-lite functions [WORD]       spreadsheet functions and their arguments
gridcraft-lite commands [WORD] | params ID     GridCraft commands, for step lines
```

OUT's ending decides the file: `.xlsx`, `.csv` `.tsv` `.json` `.html` (one sheet: the plan's
last sheet, or `--sheet NAME`), `.pdf` (every sheet), `.png` `.svg` (the plan's last chart).

## The plan

One thing per line, in order. Settings are `key=value` at the end of a line.

```
sheet Budget
row Item, Category, Amount, Share
row Rent, Housing, 1200
row Food, Living, 450.50
cell A4 Total
cell C4 =SUM(C2:C3)
formula D2:D3 =C2/$C$4
header A1:D1
format C2:C4 currency
format D2:D3 percent decimals=1
width A:D auto
freeze A2
chart A1:A3,C1:C3 type=pie title=Where the money goes
expect C4 1650.5
```

- `row a, b, =FORMULA`: one row of cells, written under the previous row (starting at A1, or
  under the data already in an edited sheet; `at A7` moves the next row). Write numbers
  without thousands commas (1200, not 1,200). Dates as 2026-01-31, money as 12.50 or $12.50,
  percents as 15%. Text with a comma goes in quotes: `"Smith, Ann"`. Keep leading zeros with
  a quote mark: `'007`.
- `cell B7 VALUE` one cell. `formula D2:D20 =B2*C2`: the formula is written for the first cell
  and moves down like Excel's fill (use `$C$4` for a cell that must not move).
- `sheet NAME`: the sheet the next lines work on (the first one names Sheet1; new names add a
  sheet). Formulas reach other sheets with `Units!B2`.
- Looks: `header RANGE`, `bold RANGE`, `style RANGE fill=lightblue color=#9C0006 bold=true
  size=12 align=center wrap=true`, `border RANGE all|outside|double-bottom`, `format RANGE
  currency|number|integer|percent|date|time|text` (or a code like `0.0%`, `dd/mm/yyyy`),
  `width A:D auto|15`, `height 1 30`, `freeze A2`, `merge A1:D1`.
- Data: `sort A1:D20 by=D desc`, `filter A1:D20 D>100`, `dedupe A1:D20`, `trim` (whole sheet,
  or a range; also `proper`, `upper`, `lower`, `clean`), `split A2:A50 by=, into=B2`,
  `replace RANGE old with=new`, `total A1:D20 label=Total`, `table A1:D20 totals=true`.
  `split C2:C50 by=;` puts the parts in C, D, E... (the first part replaces C); `into=F2` puts
  them in F, G... instead. Sort, dedupe and filter take the whole table, header row included.
- Rules: `highlight D2:D20 >100` (also `<0`, `between 10 and 20`, `=Done`, `contains late`,
  `duplicates`, `top 3`, `above-average`, `formula =$C2>100`; `fill=` `color=`),
  `colorscale RANGE`, `databar RANGE`, `icons RANGE`, `dropdown B2:B50 Todo,Doing,Done`,
  `validate C2:C50 whole min=0 max=100`.
- `chart RANGE type=column|bar|line|pie|area|scatter title=... [stacked=true] [labels=true]`:
  the range starts at the header row; first column = labels, then number columns only (skip
  text columns with a comma: `A1:A9,C1:C9`). column = upright bars, bar = sideways. A pie takes one number column.
- `pivot A1:F50 rows=Region values=Revenue [columns=Quarter] [func=sum] [chart=column]`: a
  summary on a new sheet named Pivot (or `at=Summary!A3`).
- `expect CELL VALUE`: after the job the cell must show VALUE, or nothing is saved. Add one
  for every total you compute.
- `step ID key=value`: any GridCraft command (`commands WORD`, `params ID`).

More: `references/plan.md` (every word), `references/recipes.md` (tested plans),
`references/gotchas.md` (traps).

## A job, start to finish

1. Editing a file? `gridcraft-lite read IN` first: its sheets, ranges and columns.
2. Write the plan to a file (e.g. /tmp/plan.txt) with an `expect` line for each total, then
   `gridcraft-lite make OUT /tmp/plan.txt` (or `edit IN OUT /tmp/plan.txt`).
3. `FAILED` lists every problem with its line: fix those lines, run again (add `--replace` if
   OUT was saved before). A `warning:` about #DIV/0! or #N/A means a formula uses empty or
   missing cells: fix it unless that is meant.
4. The tool printed `saved OUT (...)`. Now run `gridcraft-lite read OUT`: it must list OUT's
   sheets, the cells you wrote and `errors: none`. If it says "no such file", the job failed.
   For a chart picture, `saved OUT.png (chart 1 of 1 ...)` is the proof.

## The open app (when the user wants to watch)

`gridcraft-lite start [FILE]` opens GridCraft (its own window), `show PLAN` applies a plan to
the open workbook, `do ID key=value` runs one command, `save OUT` saves it (by ending),
`shot OUT.png` screenshots the window (it must be visible on screen), `quit` closes the app
that `start` opened (save first: unsaved changes are lost).
