"""Tests for gridcraft-lite's gr.py, against the real GridCraft (any install).

    python3 -m unittest tests.test_gr                    headless tests (no window)
    GR_LIVE=1 python3 -m unittest tests.test_gr          also the live-app test (opens a window)

Skipped entirely when GridCraft isn't installed (the tool's own finder: Flatpak, AppImage, package...).
Workbooks are built from plan lines in each test (no fixture files); results are checked by reading
the saved files back (cells as GridCraft shows them, formulas with their values, CSV/JSON contents, PDF pages, chart pixels).
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GR = ROOT / "gridcraft-lite" / "scripts" / "gr.py"
sys.path.insert(0, str(ROOT / "shared"))
import lite  # noqa: E402
sys.path.insert(0, str(ROOT / "tests"))
from installs import found, have_app, needs_app  # noqa: E402  (any install of the app, the tools' own finder)

BUDGET = """sheet Budget
row Item, Category, Amount, Share
row Rent, Housing, 1200
row Food, Living, 450.5
row Transport, Living, 120
row Fun, Extra, 80
cell A6 Total
cell C6 =SUM(C2:C5)
formula D2:D5 =C2/$C$6
header A1:D1
format C2:C6 currency
format D2:D5 percent decimals=1
width A:D auto
freeze A2
chart A1:A5,C1:C5 type=column title=Spending
expect C6 1850.5
expect D2 64.8%
"""




def gr(*args, env=None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(GR), *map(str, args)], capture_output=True, text=True,
                          timeout=600, env={**os.environ, **(env or {})})


@needs_app("gridcraft")
class Headless(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gr-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_help_lists_every_command(self):
        out = gr().stdout
        for cmd in ("make", "edit", "check", "read", "convert", "picture", "lists", "functions", "commands",
                    "params", "start", "show", "do", "save", "shot", "quit"):
            self.assertIn(f"  {cmd}", out)

    def test_a_budget_computes_and_reads_back(self):
        out = self.tmp / "budget.xlsx"
        r = gr("make", out, BUDGET)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("5 formula(s), 0 error(s); 2 expect line(s) ok", r.stdout)
        self.assertTrue(out.exists())
        r = gr("read", out)
        self.assertIn("frozen at A2", r.stdout)
        self.assertIn('chart 1 ColumnClustered "Spending"', r.stdout)
        self.assertIn("$1,850.50", r.stdout)               # currency as shown
        self.assertIn("64.8%", r.stdout)                   # percent with one decimal
        self.assertIn("D3 =C3/$C$6 -> 0.2434", r.stdout)   # the fill moved the reference down, kept $C$6
        self.assertIn("C6 =SUM(C2:C5) -> 1850.5", r.stdout)
        self.assertIn("errors: none", r.stdout)

    def test_every_mistake_is_reported_before_running(self):
        out = self.tmp / "x.xlsx"
        r = gr("make", out, "sheet Sales\nrow Region, Rep, Sales\nrow East, Ann, 1,200\ncell D2 =SUMM(C2:C3)\n"
                            "formula E2:E3 =IF(C2>1000,\"big\",\"small\"\nformat C2:C3 currancy\n"
                            "highlight C2:C3 > 100 fil=#ffcc00\nchart A1:C3 type=bars3d\nsort A1:C3 by=Z\n"
                            "colour A1 red\nstep home.bold rang=A1\nstep file.saveAs path=/tmp/x.xlsx\n"
                            "pivot A1:C3 rows=Regoin values=Sales")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAILED: 11 problem(s) in the plan:", r.stdout)
        for text in ("a number like 1,200 splits at its comma", 'did you mean "SUM"', "1 ( but 0 )",
                     'did you mean "currency"', 'did you mean "fill"', 'did you mean "bar"',
                     "column Z is outside A1:C3", "use style RANGE color=#hex", 'did you mean "range"',
                     'leave out "file.saveAs"', 'no column "Regoin" in A1:C3; did you mean "Region"',
                     "nothing was saved"):
            self.assertIn(text, r.stdout)
        self.assertFalse(out.exists())

    def test_wrong_results_fail_and_save_nothing(self):
        out = self.tmp / "e.xlsx"
        r = gr("make", out, "row a, b\nrow 1, =A2/0\nrow 2, =Nope!A1\ncell C1 =AVERAGE(D1:D5)\nexpect A2 2")
        self.assertEqual(r.returncode, 1)
        self.assertIn("line 3: Sheet1!B3 shows #REF! (=Nope!A1); fix the formula", r.stdout)
        self.assertIn("line 5: expected Sheet1!A2 to be 2, but it shows 1", r.stdout)
        self.assertIn("warning: Sheet1!B2 shows #DIV/0!", r.stdout)
        self.assertIn("nothing was saved", r.stdout)
        self.assertFalse(out.exists())
        self.assertEqual(list(self.tmp.iterdir()), [])  # no .part file left behind

    def test_a_runtime_failure_names_the_plan_line(self):
        src = self.tmp / "in.csv"
        src.write_text("Region,Sales\nEast,5\n")
        r = gr("edit", src, self.tmp / "o.xlsx", "cell C1 note\npivot A1:B2 rows=Regoin values=Sales")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAILED at line 2:", r.stdout)
        self.assertIn("no field `Regoin`", r.stdout)

    def test_cleaning_a_messy_csv(self):
        src = self.tmp / "messy.csv"
        src.write_text("name , city,amount,code\n  Ann Lee , paris ,  12,a-1\nBob,ROME,7,b-2\n"
                       "  Ann Lee , paris ,  12,a-1\nCy,,3.5,c-3\n")
        out = self.tmp / "clean.csv"
        r = gr("edit", src, out, "trim\nproper B2:B5\ndedupe A1:D5\nsplit D2:D4 by=- into=E2\nsort A1:F4 by=C desc")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(out.read_text().replace("\r", "").splitlines(),
                         ["name,city,amount,code,,", "Ann Lee,Paris,12,a-1,a,1", "Bob,Rome,7,b-2,b,2",
                          "Cy,,3.5,c-3,c,3"])
        self.assertEqual(src.read_text().splitlines()[1], "  Ann Lee , paris ,  12,a-1")  # IN untouched

    def test_json_records_pdf_and_chart_pictures(self):
        book = self.tmp / "b.xlsx"
        self.assertEqual(gr("make", book, BUDGET).returncode, 0)
        js = self.tmp / "b.json"
        r = gr("convert", book, js)
        self.assertIn("5 record(s) from Budget", r.stdout)
        data = json.loads(js.read_text())
        self.assertEqual(data[0], {"Item": "Rent", "Category": "Housing", "Amount": 1200,
                                   "Share": data[0]["Share"]})
        self.assertAlmostEqual(data[0]["Share"], 1200 / 1850.5)
        pdf = self.tmp / "b.pdf"
        r = gr("convert", book, pdf)
        self.assertIn("page(s)", r.stdout)
        self.assertTrue(pdf.read_bytes().startswith(b"%PDF-"))
        png = self.tmp / "c.png"
        r = gr("picture", book, png)
        self.assertIn('chart 1 of 1 on Budget "Spending", 960x576', r.stdout)
        w, h, px = lite.decode_png(png.read_bytes())
        self.assertEqual((w, h), (960, 576))
        blue = sum(1 for p in px if abs(p[0] - 0x44) < 12 and abs(p[1] - 0x72) < 12 and abs(p[2] - 0xC4) < 12)
        self.assertGreater(blue, 5000)  # the bars in the first palette colour
        svg = self.tmp / "c.svg"
        self.assertEqual(gr("picture", book, svg).returncode, 0)
        self.assertIn(">Spending</text>", svg.read_text())

    def test_json_keeps_columns_with_repeated_or_blank_headers(self):
        # Item,Qty,Qty once became {"Item": "bolt", "Qty": 7}: the first Qty was lost, with no word said
        src = self.tmp / "dup.csv"
        src.write_text("Item,Qty,Qty,,D\nbolt,3,7,x,y\n")
        want = [{"Item": "bolt", "Qty": 3, "Qty_2": 7, "D_2": "x", "D": "y"}]  # a real header keeps its name
        js = self.tmp / "dup.json"
        r = gr("convert", src, js)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(json.loads(js.read_text()), want)
        self.assertIn('warning: column C repeats the header "Qty", so its key is "Qty_2"', r.stdout)
        self.assertIn('warning: column D has no header, so its key is "D_2"', r.stdout)
        self.assertNotIn("column E", r.stdout)
        js2 = self.tmp / "made.json"
        r = gr("make", js2, "row Item, Qty, Qty\nrow bolt, 3, 7")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(json.loads(js2.read_text()), [{"Item": "bolt", "Qty": 3, "Qty_2": 7}])
        self.assertIn('so its key is "Qty_2"', r.stdout)

    def test_a_pivot_with_its_chart(self):
        out = self.tmp / "p.xlsx"
        r = gr("make", out, "sheet Sales\nrow Region, Revenue\nrow East, 250\nrow West, 100\nrow East, 210\n"
                            "pivot A1:B4 rows=Region values=Revenue chart=column title=By region")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("pivot PivotTable1 on Pivot A3:B6", r.stdout)
        r = gr("read", out, "--sheet", "Pivot")
        self.assertIn('ColumnClustered "By region"', r.stdout)
        self.assertRegex(r.stdout, r"East\s+460")
        self.assertRegex(r.stdout, r"Grand Total\s+560")

    def test_an_existing_out_needs_replace_and_inputs_are_never_overwritten(self):
        out = self.tmp / "o.xlsx"
        self.assertEqual(gr("make", out, "cell A1 1").returncode, 0)
        r = gr("make", out, "cell A1 2")
        self.assertIn("already exists: pick a new name (or add --replace", r.stdout)
        self.assertEqual(gr("make", out, "cell A1 2", "--replace").returncode, 0)
        self.assertEqual(gr("edit", out, self.tmp / "o2.xlsx", "cell A2 =A1*2").returncode, 0)
        self.assertIn("A2 =A1*2 -> 4", gr("read", self.tmp / "o2.xlsx").stdout)
        self.assertIn("Sheet1: A1, 1 cells", gr("read", out).stdout)  # IN kept as it was
        r = gr("edit", out, out, "cell A1 3", "--replace")
        self.assertIn("never overwritten", r.stdout)
        self.assertIn("can't save .ods", gr("make", self.tmp / "x.ods", "cell A1 1").stdout)

    def test_expect_compares_exactly(self):
        # expect once compared values rounded to 2 decimals: 5% passed for 5.4%, 0 and 0.001 for 0.004
        plan = "cell C1 =0.054\nformat C1 0.0%\ncell C2 =0.004\ncell C3 =0.1+0.2\n"
        r = gr("make", self.tmp / "x.xlsx", plan + "expect C1 5%\nexpect C2 0\nexpect C2 0.001\nexpect C3 0.3")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("FAILED: 3 problem(s) after running the plan:", r.stdout)
        self.assertIn("line 5: expected Sheet1!C1 to be 5%, but it shows 5.4%", r.stdout)
        self.assertIn("line 6: expected Sheet1!C2 to be 0, but it shows 0.004", r.stdout)
        self.assertIn("line 7: expected Sheet1!C2 to be 0.001, but it shows 0.004", r.stdout)
        self.assertNotIn("line 8", r.stdout)  # 0.1+0.2 is 0.3 (float noise is not a difference)
        r = gr("make", self.tmp / "y.xlsx", plan + "expect C1 5.4%\nexpect C1 0.054\nexpect C2 0.004\nexpect C3 0.3")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("4 expect line(s) ok", r.stdout)

    def test_a_leading_zero_warning_names_its_own_line(self):
        # rows on lines 1-3 go to GridCraft as one write; the warning once said "line 1" for all of them
        r = gr("make", self.tmp / "z.xlsx", "row Code, Num\nrow A, 007\nrow B, 0042")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("warning: line 2: B2 007 became the number 7", r.stdout)
        self.assertIn("warning: line 3: B3 0042 became the number 42", r.stdout)

    def test_row_totals_take_their_label(self):
        # total ... direction=rows once dropped label= without a word: the header was "Name,Q1,Q2,"
        out = self.tmp / "t.csv"
        r = gr("make", out, "row Name, Q1, Q2\nrow Ann, 1, 2\nrow Bob, 3, 4\ntotal A1:C3 direction=rows label=Sum")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(out.read_text().replace("\r", "").splitlines(), ["Name,Q1,Q2,Sum", "Ann,1,2,3", "Bob,3,4,7"])
        r = gr("check", "row a, 1\ntotal A1:B1 function=runningTotal label=Run")
        self.assertEqual(r.returncode, 1)
        self.assertIn("line 2: label= goes with function=sum, average, count, min or max", r.stdout)

    def test_raw_steps_that_write_files_are_refused(self):
        # a macro may write a file: macro.save with a file.exportCsv step (and that permission), then
        # macro.run, wrote /tmp/.../viamacro.csv in GridCraft 0.20.0, and the plan check let both through
        dest = self.tmp / "viamacro.csv"
        macro = json.dumps({"macro": {"name": "M1", "permissions": ["file.exportCsv"], "steps": [
            {"type": "command", "id": "file.exportCsv", "params": {"path": str(dest)}}]}})
        r = gr("make", self.tmp / "m.xlsx", f"cell A1 hi\nstep macro.save {macro}\nstep macro.run name=M1 approve=true")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn('line 2: leave out "macro.save": it holds the step "file.exportCsv", which a plan can\'t run '
                      "(OUT's ending decides the file)", r.stdout)
        self.assertFalse(dest.exists())
        r = gr("check", "step data.fromTextCsv path=nowhere/new.csv\nstep pageLayout.background path=~/x/y.png")
        self.assertIn("ok: ", r.stdout)  # reading steps: a missing file is the app's to report
        # a file a reading step names is an input: never OUT, even with --replace
        src = self.tmp / "in.csv"
        src.write_text("Region,Sales\nEast,5\n")
        r = gr("make", src, f"step data.fromTextCsv path={src}", "--replace")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("is one of the input files", r.stdout)
        self.assertEqual(src.read_text(), "Region,Sales\nEast,5\n")
        # a normal raw step still runs, reading its file
        out = self.tmp / "o.xlsx"
        r = gr("make", out, f"step data.fromTextCsv path={src} sheet=Data\nstep home.bold range=Data!A1:B1")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertRegex(gr("read", out, "--sheet", "Data").stdout, r"East\s+5")
        # a button's command is a step too, whatever form its control id takes
        r = gr("check", 'step control.assign {"id": "1", "command": "file.exportCsv", "params": {"path": "/tmp/b.csv"}}')
        self.assertIn('line 1: leave out "control.assign": it holds the step "file.exportCsv"', r.stdout)

    def test_a_picture_step_reads_its_file(self):
        # insert.picture reads its picture (no plan word inserts one: a logo on an invoice needs this step);
        # the writer check once took it for a step that writes path=
        logo = self.tmp / "logo.png"
        rows = b"".join(b"\0" + b"\xff\0\0" * 8 for _ in range(8))
        chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
        logo.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
                         + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
        out = self.tmp / "p.xlsx"
        r = gr("make", out, f"cell A1 Invoice\nstep insert.picture path={logo} at=C1")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("xl/media/image1.png", zipfile.ZipFile(out).namelist())
        r = gr("make", logo, f"cell A1 x\nstep insert.picture path={logo}", "--replace")  # read, so never OUT
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("is one of the input files", r.stdout)

    def test_macros_and_buttons_stored_in_in_that_write_files_are_not_run(self):
        # a workbook can hold a macro or button that exports a file: running it from a plan wrote
        # fromfile.csv / frombutton.csv in GridCraft 0.20.0, though only OUT may be written
        def book(path, *steps):
            script = "".join(json.dumps({"command": c, "params": p}) + "\n" for c, p in steps)
            run = found("gridcraft").command("run", "--script", "/dev/stdin")  # whichever install is here
            subprocess.run(run.argv, env=run.env, input=script, text=True, capture_output=True, check=True)
        dest, bdest = self.tmp / "fromfile.csv", self.tmp / "frombutton.csv"
        safe = ("macro.save", {"macro": {"name": "Safe", "steps": [
            {"type": "command", "id": "home.bold", "params": {"range": "A1", "on": True}}]}})
        src = self.tmp / "withmacro.xlsx"
        book(src, ("cell.set", {"cell": "A1", "input": "hi"}), safe,
             ("macro.save", {"macro": {"name": "M1", "permissions": ["file.exportCsv"], "steps": [
                 {"type": "command", "id": "file.exportCsv", "params": {"path": str(dest)}}]}}),
             ("insert.button", {"at": "C3", "text": "Go", "command": "file.exportCsv",
                                "params": {"path": str(bdest)}}),
             ("file.saveAs", {"path": str(src)}))
        r = gr("edit", src, self.tmp / "o.xlsx", "cell A2 1\nstep macro.run name=M1 approve=true\n"
                                                 "step control.press id=1 approve=true\nstep macro.run name=Safe")
        self.assertEqual(r.returncode, 1, r.stdout)
        why = ('IN holds macro "M1" (file.exportCsv) and button "Button 1" (file.exportCsv), which write files; '
               "a plan can't run IN's macros or buttons while one does")
        for n, ident in ((2, "macro.run"), (3, "control.press"), (4, "macro.run")):
            self.assertIn(f'line {n}: leave out "{ident}": {why}', r.stdout)
        self.assertFalse(dest.exists() or bdest.exists() or (self.tmp / "o.xlsx").exists())
        self.assertIn('line 1: leave out "macro.run"', gr("check", "step macro.run name=M1", src).stdout)
        # a workbook whose macros only edit cells runs them
        plain = self.tmp / "plain.xlsx"
        book(plain, ("cell.set", {"cell": "A1", "input": "hi"}), safe, ("file.saveAs", {"path": str(plain)}))
        r = gr("edit", plain, self.tmp / "o2.xlsx", "step macro.run name=Safe approve=true")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_a_total_label_never_covers_a_total(self):
        # label= went in the range's first row (rows) or column (columns) even when that one got a total:
        # A2:C3 lost Ann's total of 3, B1:C3 lost Q1's total of 4
        data = "row Name, Q1, Q2\nrow Ann, 1, 2\nrow Bob, 3, 4\n"
        cases = {"total A2:C3 direction=rows label=Sum": ["Name,Q1,Q2,Sum", "Ann,1,2,3", "Bob,3,4,7"],
                 "total B2:C3 direction=rows label=Sum": ["Name,Q1,Q2,Sum", "Ann,1,2,3", "Bob,3,4,7"],
                 "total B1:C3 label=Total": ["Name,Q1,Q2", "Ann,1,2", "Bob,3,4", "Total,4,6"],
                 "total A1:C3 label=Total": ["Name,Q1,Q2", "Ann,1,2", "Bob,3,4", "Total,4,6"]}
        for i, (line, want) in enumerate(cases.items()):
            out = self.tmp / f"t{i}.csv"
            r = gr("make", out, data + line)
            self.assertEqual(r.returncode, 0, line + "\n" + r.stdout)
            self.assertEqual(out.read_text().replace("\r", "").splitlines(), want, line)
        r = gr("check", "row 1, 2, 3\ntotal A1:C1 direction=rows label=Sum")
        self.assertIn("line 2: label= has no free cell above the totals: the range starts in row 1 and its first "
                      "row gets a total; leave out label=", r.stdout)
        r = gr("check", "row 1\nrow 2\ntotal A1:A2 label=Sum")
        self.assertIn("line 3: label= has no free cell left of the totals", r.stdout)
        # data the plan didn't type is checked when it runs: nothing is saved
        src = self.tmp / "in.csv"
        src.write_text("Name,Q1,Q2,Note\nAnn,1,2,\nBob,3,4,\n")
        r = gr("edit", src, self.tmp / "o.csv", "total B1:C3 label=Total")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("line 1: label=Total would cover the total in B4: the range's first column gets a total too; "
                      "start the range at its label column, or leave out label=", r.stdout)
        r = gr("edit", src, self.tmp / "o.csv", "total A1:C3 direction=rows label=Sum")
        self.assertIn("line 1: label=Sum would replace Note in D1; clear D1 first, or leave out label=", r.stdout)
        self.assertFalse((self.tmp / "o.csv").exists())

    def test_lookups(self):
        self.assertIn("XLOOKUP(", gr("functions", "xlookup").stdout)
        self.assertIn("currency", gr("lists", "formats").stdout)
        self.assertIn("insert.chart", gr("commands", "chart").stdout)
        self.assertIn("type?: column|bar|line|pie", gr("params", "insert.chart").stdout)
        self.assertIn("ok: ", gr("check", BUDGET).stdout)


def free_port() -> int:
    import socket
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        return sk.getsockname()[1]


PICTURE = """import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import gr
tmp = Path(sys.argv[2])
(tmp / "charts.html").write_text('<div><svg width="40" height="30"><rect width="40" height="30"/></svg></div>')
try:
    print(gr.write_picture(tmp / "charts.html", tmp / "chart.png", tmp / "part.png", None, "Sheet1"))
except gr.Failed as e:
    print(f"Failed: {e}")
"""


class NativeInstall(unittest.TestCase):
    """GridCraft installed natively (2026-12-03: the tools run any install, not only the Flatpak), with a
    fake app (tests/fake_native_app.py): no app needed, no window."""

    def setUp(self):
        import fake_native_app
        self.tmp = Path(tempfile.mkdtemp(prefix="gr-native-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = {**fake_native_app.install(self.tmp, "gridcraft"), "GRIDCRAFT_LITE_STATE": str(self.tmp / "state")}

    def picture(self, path: str) -> str:
        r = subprocess.run([sys.executable, "-c", PICTURE, str(GR.parent), str(self.tmp)], capture_output=True,
                           text=True, timeout=60, env={**self.env, "PATH": path})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    @unittest.skipIf(sys.platform == "win32", "Windows: its fake rsvg-convert is a shell script")

    def test_a_chart_picture_uses_your_rsvg_convert_and_says_plainly_when_there_is_none(self):
        out = self.picture(str(self.tmp / "nothing-here"))
        self.assertIn("Failed: could not draw the chart as a picture: rsvg-convert is not installed", out)
        self.assertIn("install rsvg-convert (librsvg), or save it as chart.svg instead", out)
        tools = self.tmp / "tools"
        tools.mkdir()
        (tools / "rsvg-convert").write_text(f"#!{sys.executable}\nimport sys\n"
                                            "open(sys.argv[sys.argv.index('-o') + 1], 'w').write(' '.join(sys.argv))\n")
        (tools / "rsvg-convert").chmod(0o755)
        self.assertIn("chart 1 of 1 on Sheet1, 80x60", self.picture(str(tools)))
        self.assertIn("-z 2 -o", (self.tmp / "part.png").read_text())  # the host's, run directly

    @unittest.skipIf(sys.platform == "win32", "Windows: the fake app is a .cmd, so tasklist names cmd.exe, not gridcraft.exe, and quit rightly leaves it")

    def test_start_runs_the_app_itself_and_quit_closes_it(self):
        import fake_native_app
        port = free_port()
        r = gr("start", "--port", port, env=self.env)
        self.addCleanup(gr, "quit", env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn(f"GridCraft is open, remote control on port {port}", r.stdout)
        rec = json.loads((self.tmp / "record.json").read_text())
        state = json.loads((self.tmp / "state" / "state.json").read_text())
        if sys.platform != "win32":  # Windows: the fake is a .cmd, so cmd.exe is what was launched
            self.assertEqual(state["pid"], rec["pid"])  # natively the launched process is the app
        token = (self.tmp / "state" / "control.token").read_text()
        self.assertEqual(rec["env"]["GRIDCRAFT_CONTROL_TOKEN"], token)
        self.assertEqual(rec["env"]["GRIDCRAFT_NO_PREFS"], "1")
        self.assertNotIn(token, " ".join(rec["argv"]))
        self.assertNotIn("flatpak", " ".join(rec["argv"]))
        self.assertEqual(gr("quit", env=self.env).stdout.strip(), "closed")
        for _ in range(50):
            if not fake_native_app.running(rec["pid"]):
                break
            time.sleep(0.1)
        self.assertFalse(fake_native_app.running(rec["pid"]))


@unittest.skipUnless(have_app("gridcraft") and os.environ.get("GR_LIVE"), "set GR_LIVE=1 to open GridCraft")
class Live(unittest.TestCase):
    def test_start_show_save_quit(self):
        tmp = Path(tempfile.mkdtemp(prefix="gr-live-"))
        env = {"GRIDCRAFT_LITE_STATE": str(tmp / "state")}  # never the user's own app
        try:
            self.assertEqual(gr("start", "--port", "7977", env=env).returncode, 0)
            r = gr("show", "row Item, Qty\nrow Pens, 4\ncell B3 =B2*3\nexpect B3 12", env=env)
            self.assertIn("ok: the plan is in the open workbook", r.stdout)
            self.assertIn("1 expect line(s) ok", r.stdout)
            r = gr("save", tmp / "live.xlsx", env=env)
            self.assertIn("saved", r.stdout)
            self.assertIn("B3 =B2*3 -> 12", gr("read", tmp / "live.xlsx").stdout)
        finally:
            gr("quit", env=env)
            shutil.rmtree(tmp, True)


if __name__ == "__main__":
    unittest.main()
