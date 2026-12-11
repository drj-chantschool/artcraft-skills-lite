"""Tests for cadcraft-lite's cd.py, against the real CADCraft (any install).

    python3 -m unittest tests.test_cd                    headless tests (no window)
    CD_LIVE=1 python3 -m unittest tests.test_cd          also the live-app test (opens a window)

Skipped entirely when CADCraft isn't installed (the tool's own finder: Flatpak, AppImage, package...).
Every drawing is made by the tests themselves in a temporary folder (nothing in tests/fixtures is read
or written), and checked by reading the saved file back: coordinates, sizes, areas, PDF page geometry and PNG pixels.
"""
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CD = ROOT / "cadcraft-lite" / "scripts" / "cd.py"
sys.path.insert(0, str(ROOT / "shared"))
import lite  # noqa: E402
sys.path.insert(0, str(ROOT / "tests"))
from installs import have_app, needs_app  # noqa: E402  (any install of the app, the tools' own finder)

PLATE = """units mm
layer Cut color=red
rect 0,0 size=120x80 round=6 name=plate
hole 15,15 d=6 name=h1
holes 60,40 count=6 pcd=40 d=5 name=bolts
slot 40,70 80,70 w=6 name=slot
layer Notes color=yellow
text 60,-12 PLATE 3mm h=4 align=center
dims plate
expect plate width=120
expect slot area=268.2743
expect bolts count=6
"""




def cd(*args, env=None, cwd=None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(CD), *map(str, args)], capture_output=True, text=True,
                          timeout=600, env={**os.environ, **(env or {})}, cwd=cwd)


def pdf_paths_mm(path: Path) -> list[float]:
    """Widths (mm) of the paths drawn on a CADCraft PDF page, after its clip rectangle."""
    data = path.read_bytes()
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        s = zlib.decompress(m.group(1)).decode("latin1")
        s = s.split("BDC", 1)[1] if "BDC" in s else s
        for part in re.split(r"(?= [\d.]+ [\d.]+ m )", s):
            xs = [float(a) for a, _ in re.findall(r"([\d.]+) ([\d.]+) [ml]", part)]
            if len(xs) > 2:
                out.append(round((max(xs) - min(xs)) / 72 * 25.4, 2))
    return out


@needs_app("cadcraft")
class Headless(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cd-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def make(self, name, plan, *extra):
        out = self.tmp / name
        r = cd("make", out, plan, *extra)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(out.exists())
        return out, r.stdout

    def test_help_lists_every_command(self):
        out = cd().stdout
        for cmd in ("make", "edit", "convert", "check", "info", "view", "words", "names", "commands", "params",
                    "start", "show", "do", "save", "quit"):
            self.assertIn(f"  {cmd}", out)

    def test_a_laser_plate_reads_back_exactly(self):
        out, said = self.make("plate.dxf", PLATE)
        self.assertIn("saved", said)
        self.assertIn("expect slot (line 11): ok", said)
        info = cd("info", out, "--layer", "Cut").stdout
        self.assertIn("units mm", info)
        self.assertIn("Cut: red #ff0000", info)
        self.assertIn("closed, 8 vertices (4 arcs), from 0,0 to 120,80, area 9569.1", info)  # 120x80, r6 corners
        self.assertIn("centre 15,15, r 3 (d 6)", info)
        self.assertIn("centre 80,40, r 2.5 (d 5)", info)  # the bolt circle's first hole: pcd 40 around 60,40
        self.assertIn("centre 50,57.32, r 2.5", info)
        self.assertIn("closed, 4 vertices (2 arcs), from 40,67 to 80,73, area 268.27", info)
        self.assertEqual(len(re.findall(r" Circle +Cut ", info)), 7)
        notes = cd("info", out, "--layer", "Notes").stdout
        self.assertIn("measures 120", notes)
        self.assertIn("measures 80", notes)
        self.assertIn('"PLATE 3mm"', notes)

    def test_every_mistake_is_reported_before_drawing(self):
        out = self.tmp / "bad.dxf"
        r = cd("make", out, "units mm\nrectangle 0,0 10,10\nrect 0,0 size=100x60 roundd=5 name=p\ncircle 10,10\n"
                            "hatch p pattern=ansi99\noffset q distance=2\nlayer X linetype=dashd color=orang\n"
                            "step circle center=[0,0] radius=3 colour=red\nstep saveas path=/tmp/x.dxf\nsheet A9")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAILED: 10 problem(s)", r.stdout)
        for text in ('"rectangle" is not a plan word: use rect', 'did you mean "round"', "circle needs r= or d=",
                     'did you mean "ANSI38"', 'no object named "q"', 'did you mean "orange"', 'did you mean "DASHED"',
                     'circle has no parameter "colour"', 'leave out "saveas"', 'paper "A9"', "nothing was saved"):
            self.assertIn(text, r.stdout)
        self.assertFalse(out.exists())

    def test_a_failed_expect_names_its_line_and_saves_nothing(self):
        out = self.tmp / "e.dxf"
        r = cd("make", out, "rect 0,0 size=10x10 name=a\nexpect a area=99")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAILED at line 2: expected area 99, got 100", r.stdout)
        self.assertIn("nothing was saved", r.stdout)
        self.assertFalse(out.exists())

    def test_an_existing_out_needs_replace_and_inputs_are_never_overwritten(self):
        out, _ = self.make("o.dxf", "circle 0,0 r=5")
        r = cd("make", out, "circle 0,0 r=6")
        self.assertIn("already exists: pick a new name (or add --replace", r.stdout)
        self.assertEqual(cd("make", out, "circle 0,0 r=6", "--replace").returncode, 0)
        self.assertIn("r 6 (d 12)", cd("info", out).stdout)
        before = out.read_bytes()
        self.assertIn("never overwritten", cd("edit", out, out, "point 1,1", "--replace").stdout)
        self.assertIn("never overwritten", cd("convert", out, out, "--replace").stdout)
        self.assertEqual(out.read_bytes(), before)
        self.assertIn("can't save .bmp", cd("make", self.tmp / "x.bmp", "point 0,0").stdout)

    def test_a_file_the_plan_reads_is_an_input_too(self):
        lib, _ = self.make("lib.dxf", "circle 0,0 r=5")
        before = lib.read_bytes()
        link = self.tmp / "link.dxf"
        os.link(lib, link)  # the same file under another name
        for args in (("make", lib, "insert lib.dxf at=100,0"),  # an insert FILE, with or without --replace
                     ("make", lib, "insert lib.dxf at=100,0", "--replace"),
                     ("make", link, f"insert {lib} at=100,0", "--replace"),
                     ("make", lib, f"step insert name=lib file={lib} at=[0,0]", "--replace"),  # a raw step's file
                     ("edit", link, lib, "point 1,1", "--replace"),
                     ("edit", self.make("a.dxf", "point 0,0")[0], lib, "insert lib.dxf at=0,0", "--replace")):
            r = cd(*args, cwd=self.tmp)
            self.assertEqual(r.returncode, 1, args)
            self.assertIn(f"{lib} is one of the input files: pick a new name, inputs are never overwritten",
                          r.stdout.replace(str(link), str(lib)), args)
        self.assertEqual(lib.read_bytes(), before)
        plan = self.tmp / "sub" / "plan.txt"  # a plan in another folder: OUT still names the current one
        plan.parent.mkdir()
        plan.write_text("insert ../lib.dxf at=100,0\n")
        r = cd("make", "out.dxf", plan, cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.tmp / "out.dxf").exists())
        self.assertIn("Block Reference", r.stdout)

    def test_a_raw_steps_file_in_a_plan_elsewhere_is_the_file_the_app_reads(self):
        lib, _ = self.make("lib.dxf", "circle 0,0 r=5")
        before = lib.read_bytes()
        sub = self.tmp / "sub"
        sub.mkdir()
        plan = sub / "plan.txt"  # no sub/lib.dxf: the step reads ./lib.dxf, so OUT can't be ./lib.dxf
        plan.write_text("step insert name=lib file=lib.dxf at=[0,0]\n")
        r = cd("make", "lib.dxf", plan, "--replace", cwd=self.tmp)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(f"{lib} is one of the input files: pick a new name, inputs are never overwritten", r.stdout)
        self.assertEqual(lib.read_bytes(), before)
        r = cd("make", "probe.dxf", plan, cwd=self.tmp)  # and the drawing really holds ./lib.dxf
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("1 Block Reference", r.stdout)
        self.assertIn("size 10 x 10", r.stdout)
        shutil.copy(lib, sub / "lib.dxf")  # a file beside the plan comes first, as for `insert FILE`
        r = cd("make", "lib.dxf", plan, "--replace", cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(f"{sub / 'lib.dxf'} is one of the input files",
                      cd("make", sub / "lib.dxf", plan, "--replace", cwd=self.tmp).stdout)

    def test_a_file_a_step_writes_and_a_drawings_xrefs_are_guarded_too(self):
        lib, _ = self.make("lib.dxf", "circle 0,0 r=5")
        before = lib.read_bytes()
        csv = self.tmp / "t.csv"
        csv.write_text("keep\n")
        r = cd("make", "x.dxf", "point 0,0\nstep dataextraction file=t.csv", cwd=self.tmp)  # written beside OUT
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"{csv} already exists: pick a new name (or add --replace", r.stdout)
        r = cd("make", "x.dxf", f"insert {lib} at=0,0\nstep dataextraction file=lib.dxf", "--replace", cwd=self.tmp)
        self.assertIn(f"{lib} is one of the input files", r.stdout)
        self.assertEqual(csv.read_text(), "keep\n")
        self.assertFalse((self.tmp / "x.dxf").exists())
        r = cd("make", "x.dxf", "point 0,0\nstep dataextraction file=t.csv", "--replace", cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Count,Name", csv.read_text())
        # a drawing's xref is an input of edit, convert and view
        xr, _ = self.make("xr.dxf", f"point 0,0\nstep xattach path={lib}\nstep imageattach path={self.make('p.png', 'circle 0,0 r=5')[0]}")
        for args in (("edit", xr, lib, "point 1,1", "--replace"), ("convert", xr, lib, "--replace"),
                     ("view", xr, self.tmp / "p.png", "--replace")):
            r = cd(*args)
            self.assertEqual(r.returncode, 1, args)
            self.assertIn("is one of the input files", r.stdout, args)
        self.assertEqual(lib.read_bytes(), before)
        # a path= that is an object's handle is left alone
        r = cd("make", self.tmp / "a.dxf", 'circle 0,0 r=1 name=c\nline 0,0 100,0 name=l\n'
                                           'step arraypath {"handles": ["$c"], "path": "$l", "count": 3}')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("3 Circle", r.stdout)
        spec = importlib.util.spec_from_file_location("cd_tool", CD)
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        ins, outs = [], []
        self.assertEqual(tool.step_files("arraypath", {"path": "1A3"}, self.tmp, lite.Problems(), "line 1", ins, outs),
                         {"path": "1A3"})
        self.assertEqual((ins, outs), ([], []))

    def test_a_nul_in_a_file_name_is_a_plan_problem(self):
        r = cd("make", self.tmp / "n.dxf", 'step insert name=x file="a\x00b.dxf" at=[0,0]'.replace("\x00", "\\u0000"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("line 1: file= can't hold a NUL character", r.stdout)
        self.assertIn("nothing was saved", r.stdout)

    def test_a_folder_named_like_out_is_refused(self):
        d = self.tmp / "e.dxf"
        d.mkdir()
        for args in (("make", d, "point 0,0", "--replace"), ("make", d, "point 0,0")):
            r = cd(*args)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertIn(f"{d} is a folder: pick a file name for OUT", r.stdout)
        self.assertTrue(d.is_dir())

    def test_live_save_never_overwrites_a_file_the_app_read(self):
        # start FILE, show (insert FILE) and do record what they read; save checks it before the app is asked
        state = self.tmp / "state"
        state.mkdir()
        lib, _ = self.make("lib.dxf", "circle 0,0 r=5")
        (state / "inputs.json").write_text(f'["{lib}"]')
        r = cd("save", lib, "--replace", env={"CADCRAFT_LITE_STATE": str(state)})
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"{lib} is one of the input files: pick a new name, inputs are never overwritten", r.stdout)
        r = cd("save", self.tmp / "new.dxf", env={"CADCRAFT_LITE_STATE": str(state)})
        self.assertIn("the app is not started", r.stdout)

    def test_a_floor_plan_has_openings_and_plots_at_scale(self):
        plan = ("units mm\nsheet A3 scale=1:50\nlayer Walls\n"
                "walls 0,0 6000,0 6000,4000 0,4000 close t=200 name=walls\n"
                "layer Doors color=green\ndoor 800,-100 w=900 wall=walls\n"
                "window 3000,4000 4500,4000 t=200 wall=walls\n"
                "window 0,1000 0,2500 t=200 wall=walls\n"  # a third cut in faces already broken
                "rect 0,0 6000,4000 name=room\nexpect room area=24000000\nerase room\n"
                "titleblock title=Studio by=Ann\n")
        dxf, _ = self.make("floor.dxf", plan)
        info = cd("info", dxf, "--all").stdout
        self.assertIn("from 800,0 to 800,-200, length 200", info)  # a jamb closes each side of the door
        self.assertIn("from 1700,0 to 1700,-200, length 200", info)
        self.assertIn("from 800,0 to 800,900, length 900", info)  # the leaf opens from the inside face
        self.assertIn("from 3000,4000 to 3000,4200, length 200", info)  # and of the window
        self.assertIn("from -200,2500 to 3000,4200", info)  # the outer face, cut by the windows and the door
        self.assertIn("from 1700,-200 to 6200,4200", info)
        self.assertIn("from -200,-200 to 800,1000", info)
        self.assertRegex(info, r"from (0,1000 to -200,1000|-200,1000 to 0,1000), length 200")
        pdf, said = self.make("floor.pdf", plan)
        self.assertIn("A3 landscape, 1:50, page 420 x 297 mm", said)
        widths = pdf_paths_mm(pdf)
        self.assertIn(400.0, widths)  # the frame: A3 less 10 mm each side, so 1:50 is exact on paper

    def test_scale_is_exact_in_any_units_and_paper(self):
        for units, size, paper, scale, want in (("m", "10x6", "A3", "1:50", 200.0), ("in", "4x2", "A4", "1:1", 101.6),
                                                ("mm", "100x50", "Letter", "1:2", 50.0)):
            pdf, _ = self.make(f"s-{units}.pdf", f"units {units}\nsheet {paper} scale={scale}\nrect 0,0 size={size}")
            self.assertIn(want, pdf_paths_mm(pdf), units)

    def test_a_tile_map_png_is_walls_and_floor(self):
        png, said = self.make("level.png", "units m\ntiles 0,0 size=2 rows=#####|#S..#|#####")
        self.assertIn("PNG", said)
        w, h, px = lite.decode_png(png.read_bytes())
        self.assertLess(sum(px[(h // 2) * w + w // 10]), 300)  # the left wall cell is filled
        self.assertGreater(sum(px[(h // 2) * w + w * 6 // 10]), 700)  # a floor cell is white
        dxf, _ = self.make("level.dxf", "units m\ntiles 0,0 size=2 rows=#####|#S..#|#####")
        info = cd("info", dxf).stdout
        self.assertIn("units m", info)
        self.assertIn('"S" at 3,3', info)

    def test_copies_arrays_and_mirrors_land_where_asked(self):
        plan = ("circle 10,10 r=2 name=c\narray c rows=2 cols=3 dx=20 dy=15 name=grid\nexpect grid count=5\n"
                "circle 100,0 r=2 name=p\narray p count=4 center=80,0 name=ring\n"
                "line 0,0 30,10 name=l\nmirror l 0,0 0,10\nrotate l angle=90 about=0,0 copy=true\n"
                "rect 200,0 size=50x30 name=r\noffset r distance=5 side=out name=big\nexpect big width=60\n"
                "step dimlinear object=$r at=[225,-20]\n")
        dxf, _ = self.make("t.dxf", plan)
        info = cd("info", dxf, "--all").stdout
        self.assertIn("centre 50,25, r 2", info)  # the array's last copy: 2 cols right, 1 row up
        self.assertIn("centre 80,20, r 2", info)  # the ring, a quarter turn round 80,0
        self.assertIn("from 0,0 to -30,10", info)  # the mirror image
        self.assertIn("from 0,0 to -10,30", info)  # the rotated copy
        self.assertIn("from 195,-5 to 255,35", info)  # the offset outline
        self.assertIn("measures 50", info)  # the raw step's dimension of $r

    def test_dwg_round_trip_keeps_every_object(self):
        dxf, _ = self.make("p.dxf", PLATE)
        dwg = self.tmp / "p.dwg"
        r = cd("convert", dxf, dwg)
        self.assertIn("DWG", r.stdout)
        back = self.tmp / "back.dxf"
        self.assertEqual(cd("convert", dwg, back).returncode, 0)
        a, b = cd("info", dxf).stdout, cd("info", back).stdout
        self.assertEqual(a.splitlines()[0].split(":", 1)[1], b.splitlines()[0].split(":", 1)[1])
        r = cd("edit", dwg, self.tmp / "e.dxf", "hatch layer:Cut pattern=solid\nerase layer:Notes")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("Hatch", r.stdout)
        self.assertNotIn("Dimension", r.stdout)

    def test_a_turned_rect_keeps_its_size_in_every_form(self):
        # 40x20 at 30 deg: 800 in area and 44.64 x 37.32 across, whichever form; the corner forms turn about
        # their first corner (CADCraft's own rotation skewed them: area 119.62, and at 90 deg not turned)
        plan = ("rect 100,0 140,20 angle=30 name=b\nmeasure b\nrect 200,0 size=40x20 angle=30 name=c\nmeasure c\n"
                "rect 300,0 size=40x20 angle=30 center=true name=d\nmeasure d\n"
                "rect 400,0 size=40x20 angle=90 round=3 name=e\nmeasure e\n")
        dxf, said = self.make("turned.dxf", plan)
        for name, line in (("b", 2), ("c", 4), ("d", 6)):
            self.assertIn(f"  {name} (line {line}): 1 object(s), size 44.64 x 37.32, area 800, perimeter 120", said)
        self.assertIn("  e (line 8): 1 object(s), size 20 x 40, area 792.27", said)  # round=3 corners kept
        info = cd("info", dxf).stdout
        self.assertIn("from 90,0 to 134.64,37.32, area 800", info)  # turned about its first corner 100,0
        self.assertIn("from 380,0 to 400,40", info)
        self.assertIn("from 277.68,-18.66 to 322.32,18.66, area 800", info)  # turned about its centre

    def test_bare_words_go_anywhere_on_a_line(self):
        plan = ("rect 50,50 size=40x20 center name=rc\nmeasure rc\n"  # a bare center between settings
                "pline 0,100 10,100 10,110 close width=0.5 name=p\nexpect p area=50\n"
                "walls 0,200 100,200 100,300 close t=10 name=w\nexpect w count=2\n"
                "sheet A4 portrait scale=1:5\n")
        dxf, said = self.make("bare.dxf", plan)
        self.assertIn("  rc (line 2): 1 object(s), size 40 x 20, area 800", said)
        self.assertIn("expect p (line 4): ok", said)
        self.assertIn("from 30,40 to 70,60, area 800", cd("info", dxf).stdout)  # centred on 50,50
        pdf, said = self.make("bare.pdf", plan)
        self.assertIn("A4 portrait, 1:5", said)

    def test_a_titleblock_without_a_sheet_is_a_plan_problem(self):
        for cmd in (("check",), ("make", self.tmp / "tb.dxf")):
            r = cd(*cmd, "rect 0,0 size=10x10\ntitleblock title=X")
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertIn("line 2: a titleblock needs a sheet line first, e.g. sheet A3", r.stdout)
        self.assertFalse((self.tmp / "tb.dxf").exists())

    def test_the_title_block_frames_the_whole_drawing_at_one_scale(self):
        # text and dims come before the 8 m rect: the scale is picked from the whole drawing, not from the
        # 100 x 50 part drawn before them (that gave "2:1" and a 200 mm frame round an 8 m drawing)
        plan = ("sheet A3\nrect 0,0 size=100x50 name=a\ndims a\ntext 0,-30 NOTE\nrect 0,100 size=8000x5000\n"
                "titleblock title=Big\n")
        dxf, _ = self.make("big.dxf", plan)
        info = cd("info", dxf, "--all").stdout
        self.assertIn('"SCALE: 1:25   UNITS: mm"', info)
        self.assertRegex(info, r"TBLOCK +closed, 4 vertices, from [-\d.]+,[-\d.]+ to [-\d.]+,[-\d.]+, area 69250000")
        self.assertIn('"NOTE" at 0,-30, h 62.5', info)  # 2.5 mm on paper at 1:25
        pdf, said = self.make("big.pdf", plan)
        self.assertIn("A3 landscape, 1:25", said)
        self.assertNotIn("outside the title block", said)
        self.assertIn(400.0, pdf_paths_mm(pdf))  # the frame
        self.assertIn(320.0, pdf_paths_mm(pdf))  # 8 m at 1:25

    def test_a_titleblock_scale_is_the_scale_it_prints_at(self):
        pdf, said = self.make("tb50.pdf", "sheet A3\nrect 0,0 size=8000x5000\ntitleblock title=Big scale=1:50")
        self.assertIn("A3 landscape, 1:50", said)  # not the fitted 1:25 under a 1:50 label
        self.assertIn(160.0, pdf_paths_mm(pdf))  # 8 m at 1:50
        dxf, _ = self.make("tb50.dxf", "sheet A3\nrect 0,0 size=8000x5000\ntitleblock title=Big scale=1:50")
        self.assertIn('"SCALE: 1:50   UNITS: mm"', cd("info", dxf, "--all").stdout)
        r = cd("check", "sheet A3 scale=1:25\nrect 0,0 size=8000x5000\ntitleblock scale=1:50")
        self.assertEqual(r.returncode, 1)
        self.assertIn("line 3: titleblock scale=1:50 and the sheet line's scale=1:25 disagree: give the scale once, "
                      "on the sheet line", r.stdout)
        r = cd("check", "sheet A3\nrect 0,0 size=8000x5000\ntitleblock scale=1/50")
        self.assertIn('line 3: scale must look like 1:50 or 2:1 (paper:real), not "1/50"', r.stdout)

    def test_names_follow_exploded_and_blocked_objects(self):
        dxf, said = self.make("ex.dxf", "rect 0,0 size=10x10 name=r\nexplode r\nmove r by=100,100\nexpect r count=4\n"
                                        "circle 0,0 r=2 name=c\nblock B from=c\nmove c by=50,0\n")
        self.assertIn("expect r (line 4): ok", said)
        info = cd("info", dxf).stdout
        self.assertIn("from 100,100 to 110,100, length 10", info)  # the pieces moved with their name
        self.assertIn("block B at 48,-2", info)  # the block reference moved with the circle's name
        r = cd("make", self.tmp / "gone.dxf", "circle 0,0 r=2 name=c\nstep erase handles=$c\nmove c by=1,1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("FAILED at line 3: c has no objects left (erased or exploded?)", r.stdout)

    def test_a_failed_expect_shows_the_digits_that_differ(self):
        r = cd("make", self.tmp / "s.dxf", "slot 40,70 80,70 w=6 name=s\nexpect s area=268.27 tol=0")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAILED at line 2: expected area 268.27, got 268.274 (off by 0.004)", r.stdout)

    def test_files_an_inserted_drawing_reads_are_inputs_too(self):
        lib, _ = self.make("lib.dxf", "circle 0,0 r=5")
        pic, _ = self.make("pic.png", "circle 0,0 r=5")
        (self.tmp / "sub").mkdir()
        rel, _ = self.make("sub/rel.dxf", "circle 0,0 r=3")
        xr, _ = self.make("xr.dxf", f"point 0,0\nstep xattach path={lib}\nstep imageattach path={pic}")
        text = xr.read_text()
        self.assertIn(f"\n{lib}\n", text)  # DXF is text: the xref's path is its BLOCK record's group 1
        (self.tmp / "rel-xr.dxf").write_text(text.replace(str(lib), "sub/rel.dxf"))  # relative to its own folder
        (self.tmp / "chain.dxf").write_text(text.replace(str(lib), str(xr)))  # an xref of an xref of lib.dxf
        before = {p: p.read_bytes() for p in (lib, pic, rel)}
        for out, plan in ((lib, "insert xr.dxf at=0,0"), (pic, "insert xr.dxf at=0,0"),
                          (lib, f"step insert name=x file={xr} at=[0,0]"), (pic, "step import path=xr.dxf"),
                          (lib, "step xattach path=chain.dxf"), (rel, "insert rel-xr.dxf at=0,0")):
            r = cd("make", out, plan, "--replace", cwd=self.tmp)
            self.assertEqual(r.returncode, 1, (plan, r.stdout))
            self.assertIn(f"{out} is one of the input files: pick a new name, inputs are never overwritten",
                          r.stdout, plan)
        self.assertEqual(before, {p: p.read_bytes() for p in (lib, pic, rel)})

    def test_raw_steps_that_write_files_are_refused_and_their_files_are_inputs(self):
        # CADCraft's script and lisp commands wrote files headless ((open F "w") in a .scr or in code=)
        made = self.tmp / "made.txt"
        (self.tmp / "w.scr").write_text(f'(setq f (open "{made}" "w"))\n(write-line "hi" f)\n(close f)\n')
        (self.tmp / "ok.scr").write_text("circle 0,0 7\n")
        r = cd("make", "x.dxf", f"point 0,0\nstep script path=w.scr\nstep lisp code='(setq f (open \"{made}\" \"w\"))'\n"
                                "step drawingrecovery action=discard path=ok.scr", cwd=self.tmp)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('line 2: leave out "script": its LISP calls (open ...), which can write files; only OUT is '
                      "saved, and no other file is changed", r.stdout)
        self.assertIn('line 3: leave out "lisp": its LISP calls (open ...)', r.stdout)
        self.assertIn('line 4: leave out "drawingrecovery": action=discard deletes a recovery file', r.stdout)
        self.assertFalse(made.exists())
        # a harmless script, LISP and a plain raw step run; the script is an input, never OUT
        r = cd("make", "y.dxf", "step script path=ok.scr\nstep lisp code='(+ 1 2)'\nstep circle center=[0,0] radius=3",
               cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("2 Circle", r.stdout)
        r = cd("make", "ok.scr", "step script path=ok.scr", "--replace", cwd=self.tmp)
        self.assertIn(f"{self.tmp / 'ok.scr'} is one of the input files", r.stdout)
        self.assertEqual((self.tmp / "ok.scr").read_text(), "circle 0,0 7\n")

    def test_lookups(self):
        self.assertIn("ANSI31", cd("names", "patterns").stdout)
        self.assertIn("ARCH D", cd("names", "papers").stdout)
        self.assertIn("dims NAMES", cd("words", "dims").stdout)
        self.assertIn("pattern?", cd("params", "hatch").stdout)
        self.assertIn("arraypolar", cd("commands", "array").stdout)
        self.assertIn("ok: ", cd("check", PLATE).stdout)


def free_port() -> int:
    import socket
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        return sk.getsockname()[1]


class NativeStart(unittest.TestCase):
    """start and quit with a native install (2026-12-03: the tools run any install, not only the
    Flatpak), against a fake CADCraft window (tests/fake_native_app.py): no app needed, no window."""

    def start(self, token_dir: str, **more):
        import fake_native_app
        tmp = Path(tempfile.mkdtemp(prefix="cd-native-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        env = {**fake_native_app.install(tmp, "cadcraft"), "CADCRAFT_LITE_STATE": str(tmp / "state"),
               "XDG_RUNTIME_DIR": str(tmp / "run"), "FAKE_TOKEN_DIR": str(tmp / token_dir), **more}
        for d in ("run", token_dir):
            (tmp / d).mkdir(exist_ok=True)
        port = free_port()
        r = cd("start", "--port", port, env=env)
        self.addCleanup(cd, "quit", env=env)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn(f"CADCraft is open, remote control on port {port}", r.stdout)
        rec = json.loads((tmp / "record.json").read_text())
        state = json.loads((tmp / "state" / "state.json").read_text())
        token = (tmp / token_dir / f"cadcraft-control-{port}.token").read_text()
        self.assertEqual((tmp / "state" / "control.token").read_text(), token)
        return env, tmp, rec, state

    def test_the_app_itself_is_started_with_its_settings_folder_and_its_token_is_found(self):
        env, tmp, rec, state = self.start("run", FAKE_TOKEN_QUIET="1")  # $XDG_RUNTIME_DIR, unlogged
        self.assertEqual(rec["argv"][1:3], ["--control", str(state["port"])])
        self.assertNotIn("flatpak", " ".join(rec["argv"]))
        self.assertEqual(rec["env"]["CADCRAFT_CONFIG_DIR"], str(tmp / "state" / "config"))
        if sys.platform != "win32":  # Windows: the fake is a .cmd, so cmd.exe is what was launched
            self.assertEqual(state["pid"], rec["pid"])  # natively the launched process is the app
        token = tmp / "run" / f"cadcraft-control-{state['port']}.token"
        self.assertTrue(token.is_file())
        r = cd("quit", env=env)
        self.assertEqual(r.stdout.strip(), "closed")
        self.assertFalse(token.exists())  # the real app leaves it behind (0.21.0 AppImage, 2026-12-03)
        for _ in range(50):
            if not fake_running(rec["pid"]):
                break
            time.sleep(0.1)
        self.assertFalse(fake_running(rec["pid"]))

    def test_a_token_elsewhere_is_found_by_the_path_the_app_logs(self):
        self.start("elsewhere")

    def test_quit_stops_an_app_that_ignores_app_quit_by_its_pid(self):
        env, tmp, rec, state = self.start("run", FAKE_IGNORE_QUIT="1")
        self.assertEqual(cd("quit", env=env).stdout.strip(), "closed")
        for _ in range(50):
            if not fake_running(rec["pid"]):
                break
            time.sleep(0.1)
        self.assertFalse(fake_running(rec["pid"]))


def fake_running(pid: int) -> bool:
    import fake_native_app
    return fake_native_app.running(pid)


@unittest.skipUnless(have_app("cadcraft") and os.environ.get("CD_LIVE"), "set CD_LIVE=1 to open CADCraft")
class Live(unittest.TestCase):
    def test_start_show_save_quit(self):
        tmp = Path(tempfile.mkdtemp(prefix="cd-live-"))
        env = {"CADCRAFT_LITE_STATE": str(tmp / "state")}  # never the user's own app
        try:
            self.assertEqual(cd("start", "--port", "7978", env=env).returncode, 0)
            r = cd("show", "units mm\nrect 0,0 size=80x50 name=p\nexpect p width=80", env=env)
            self.assertIn("expect p (line 3): ok", r.stdout)
            self.assertIn('"handle"', cd("do", "circle", "center=[40,25]", "radius=8", env=env).stdout)
            r = cd("save", tmp / "live.dxf", env=env)
            self.assertIn("saved", r.stdout)
            info = cd("info", tmp / "live.dxf").stdout
            self.assertIn("centre 40,25, r 8", info)
            self.assertIn("from 0,0 to 80,50", info)
        finally:
            cd("quit", env=env)
            shutil.rmtree(tmp, True)


if __name__ == "__main__":
    unittest.main()
