"""Tests for designcraft-lite's dc.py, against the real DesignCraft (any install).

    python3 -m unittest tests.test_dc                    headless tests (no window)
    DC_LIVE=1 python3 -m unittest tests.test_dc          also the live-app test (opens a window)

Skipped entirely when no DesignCraft install is found (tests/installs.py: the tool's own finder).
figure.png is the 400x300 drawing on grey #e0e0e0 (a green face in the middle).
Pages render at 150 dpi for print sizes (A5 = 874x1240 px) and 1 px per px for screen sizes.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DC = ROOT / "designcraft-lite" / "scripts" / "dc.py"
FIXTURE = ROOT / "tests" / "fixtures" / "figure.png"  # read-only: tests use a copy (self.fig)
sys.path.insert(0, str(ROOT / "shared"))
import lite  # noqa: E402

sys.path.insert(0, str(ROOT / "tests"))
import installs  # noqa: E402


def have_app() -> bool:
    return installs.have_app("designcraft")


def dc(*args, env=None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(DC), *map(str, args)], capture_output=True, text=True,
                          timeout=600, env={**os.environ, **(env or {})})


def pixels(path: Path):
    return lite.decode_png(path.read_bytes())


def near(c, want, tol=12) -> bool:
    return all(abs(a - b) <= tol for a, b in zip(c, want))


@installs.needs_app("designcraft")
class Headless(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dc-test-", dir=Path.home() / ".cache"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fig = self.tmp / "figure.png"  # a copy: no app ever gets the shared fixture itself
        shutil.copy(FIXTURE, self.fig)

    def test_help_lists_every_command(self):
        out = dc().stdout
        for cmd in ("make", "edit", "check", "look", "sheet", "sizes", "fonts", "styles", "commands", "params",
                    "start", "show", "do", "save", "quit"):
            self.assertIn(f"  {cmd}", out)

    def test_a_flyer_png_is_a5_with_its_colours_where_asked(self):
        out = self.tmp / "flyer.png"
        r = dc("make", out, "page A5 bleed=3mm\nbackground #1d4ed8\nbox at=bottom h=20% fill=#ffcc00 bleed=true\n"
                            "text Summer Fair style=title color=white align=center")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("(874x1240 px, 150 dpi)", r.stdout)
        w, h, px = pixels(out)
        self.assertEqual((w, h), (874, 1240))
        self.assertTrue(near(px[20 * w + 20], (0x1d, 0x4e, 0xd8)), px[20 * w + 20])        # blue page
        self.assertTrue(near(px[(h - 10) * w + w // 2], (0xff, 0xcc, 0x00)))                 # yellow band
        self.assertTrue(near(px[int(h * 0.79) * w + 10], (0x1d, 0x4e, 0xd8)))                # band is 20% high

    def test_text_goes_where_asked_and_look_lists_it(self):
        out = self.tmp / "t.designcraft"
        r = dc("make", out, "page A4 margins=20mm\ntext Hello there style=headline\n"
                            "text Bottom line x=30mm y=250mm w=100mm\nimage " + str(self.fig) + " h=50mm")
        self.assertEqual(r.returncode, 0, r.stdout)
        look = dc("look", out).stdout
        self.assertIn("1 page(s), 210x297 mm", look)
        self.assertIn('text frame at 20,20 size 170x', look)
        self.assertIn('"Hello there"', look)
        self.assertIn('text frame at 30,250 size 100x', look)
        self.assertRegex(look, r"image at 20,\d+(\.\d)? size 170x50 mm")
        with zipfile.ZipFile(out) as z:
            self.assertIn("document.json", z.namelist())

    def test_pdf_gets_bleed_and_crop_marks(self):
        out = self.tmp / "p.pdf"
        r = dc("make", out, "page business-card bleed=3mm\ntext Ann Example\noutput marks=true")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("1 page(s), 85x55 mm, bleed 3 mm, crop marks", r.stdout)
        data = out.read_bytes()
        trim = [float(v) for v in re.search(rb"/TrimBox\s*\[([^\]]+)\]", data).group(1).split()]
        bleed = [float(v) for v in re.search(rb"/BleedBox\s*\[([^\]]+)\]", data).group(1).split()]
        self.assertAlmostEqual(trim[2] - trim[0], 85 / 25.4 * 72, delta=0.5)
        self.assertAlmostEqual((bleed[2] - bleed[0]) - (trim[2] - trim[0]), 2 * 3 / 25.4 * 72, delta=0.5)
        media = [float(v) for v in re.search(rb"/MediaBox\s*\[([^\]]+)\]", data).group(1).split()]
        self.assertGreater(media[2], bleed[2])  # room for the marks

    def test_parent_page_numbers_sit_on_the_outside_corner(self):
        out = self.tmp / "book.png"
        r = dc("make", out, "page A5 facing=true pages=2\nparent\nbox at=bottom-outside w=20mm h=8mm fill=#ff0000\n"
                            "text {page} style=folio at=bottom-outside w=20mm align=right")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("one file per page", r.stdout)
        w, h, p1 = pixels(self.tmp / "book-1.png")   # a right-hand page: red at the bottom right
        _, _, p2 = pixels(self.tmp / "book-2.png")   # a left-hand page: red at the bottom left
        y = h - 40
        right = [x for x in range(w) if near(p1[y * w + x], (255, 0, 0), 30)]
        left = [x for x in range(w) if near(p2[y * w + x], (255, 0, 0), 30)]
        self.assertTrue(right and min(right) > w // 2, right[:3])
        self.assertTrue(left and max(left) < w // 2, left[-3:])

    def test_a_long_story_flows_onto_new_pages(self):
        story = self.tmp / "story.txt"
        story.write_text("\n".join(f"Paragraph {i}. " + "Lorem ipsum dolor sit amet, consectetur adipiscing elit. " * 6
                                   for i in range(60)))
        out = self.tmp / "mag.pdf"
        r = dc("make", out, f"page A4 columns=3\nheadline The Long Read\nstory {story} flow=true")
        self.assertEqual(r.returncode, 0, r.stdout)
        pages = int(re.search(r"\((\d+) page\(s\)", r.stdout).group(1))
        self.assertGreater(pages, 2)
        self.assertNotIn("doesn't fit", r.stdout)
        r = dc("make", self.tmp / "short.pdf", f"page A5\nstory {story} h=40mm")
        self.assertIn("line 2: the text doesn't fit its frame", r.stdout)

    def test_size_fit_fills_the_width(self):
        out = self.tmp / "post.png"
        r = dc("make", out, "page instagram margins=60px\ntext SALE style=title size=fit color=black align=center")
        self.assertEqual(r.returncode, 0, r.stdout)
        w, h, px = pixels(out)
        self.assertEqual((w, h), (1080, 1080))
        dark = [x for y in range(0, h, 4) for x in range(0, w, 2) if sum(px[y * w + x]) < 200]
        self.assertGreater(max(dark) - min(dark), 0.85 * (1080 - 120))
        self.assertGreaterEqual(min(dark), 55)

    def test_every_mistake_is_reported_before_running(self):
        out = self.tmp / "x.pdf"
        r = dc("make", out, "page A55\ncolor brand #e4572e\nstyle title colour=brand\nheadlin Big Sale\n"
                            "text Hello style=heading at=topp\nimage nothere.jpg\nbox fill=brnd h=10mm\n"
                            "text More font=Comic Sans\nstep frame.create rect=[0,0,10,10] bogus=1\n"
                            "step file.exportPdf path=/tmp/x.pdf\nexport pdf")
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAILED: 11 problem(s)", r.stdout)
        for text in ('no page size "A55"; did you mean "a5"?', 'unknown setting "colour"; did you mean "color"?',
                     '"headlin" is not a plan word; did you mean "headline"?', 'did you mean "headline"?',
                     'did you mean "top"?', "no such file", 'no colour "brnd"; did you mean "brand"?',
                     'font "Comic Sans" is not installed', 'frame.create has no parameter "bogus"',
                     'leave out "file.exportPdf"', '"export" is not a plan word', "nothing was saved"):
            self.assertIn(text, r.stdout)
        self.assertFalse(out.exists())

    def test_an_existing_out_needs_replace_and_inputs_are_never_overwritten(self):
        out = self.tmp / "o.designcraft"
        self.assertEqual(dc("make", out, "page A6\ntext one").returncode, 0)
        r = dc("make", out, "page A6\ntext two")
        self.assertIn("already exists: pick a new name (or add --replace", r.stdout)
        self.assertEqual(dc("make", out, "page A6\ntext two", "--replace").returncode, 0)
        before = out.read_bytes()
        r = dc("edit", out, out, "replace two with three", "--replace")
        self.assertIn("never overwritten", r.stdout)
        self.assertEqual(out.read_bytes(), before)
        r = dc("make", self.tmp / "f.png", f"page A6\nimage {self.fig}\nbackground {self.fig}")
        self.assertEqual(r.returncode, 0, r.stdout)
        pic = self.fig.read_bytes()
        for extra in ((), ("--replace",)):  # OUT is the plan's own picture: refused, with or without --replace
            r = dc("make", self.fig, f"page A6\nimage {self.fig}", *extra)
            self.assertIn("never overwritten", r.stdout)
        self.assertEqual(self.fig.read_bytes(), pic)

    def test_steps_that_write_files_are_refused_whatever_their_name(self):
        out, side, copies = self.tmp / "o.png", self.tmp / "side.designcraft", self.tmp / "copies"
        lib, book = self.tmp / "l.dclib", self.tmp / "b.dcbook"
        lib.write_bytes(b"")
        r = dc("make", out, f"page A6\nimage {self.fig}\n"
                            f"step script.run text='file.saveACopy {{\"path\": \"{side}\"}}'\n"  # runs any command
                            f"step links.copyTo dir={copies}\n"      # writes the placed files there
                            f"step book.new path={book}\n"           # path param: a new file
                            f"step library.open path={lib}\nstep library.add name=x\n"  # rewrites the .dclib
                            f"step book.paginate\nstep links.unembed asset=a dir={copies}\n"
                            "step file.exportPdf path=/tmp/x.pdf")
        self.assertEqual(r.returncode, 1, r.stdout)
        for ident in ("script.run", "links.copyTo", "book.new", "library.add", "book.paginate", "links.unembed",
                      "file.exportPdf"):
            self.assertIn(f'leave out "{ident}"', r.stdout)
        self.assertNotIn('leave out "library.open"', r.stdout)  # it only reads the file
        self.assertIn("only OUT is saved", r.stdout)
        self.assertIn("nothing was saved", r.stdout)
        for f in (out, side, copies, book):
            self.assertFalse(f.exists(), f)
        self.assertEqual(lib.read_bytes(), b"")
        # in-document settings and reading steps are not file writes
        r = dc("check", f"page A6\nstep object.exportOptions altText=Hi\nstep path.close id=1\n"
                        f"step place.styles path={self.fig} name=f.png")
        self.assertEqual(r.returncode, 0, r.stdout)
        # a file a reading step names is an input: never OUT, even nested (place.load files=[{path}])
        pic = self.fig.read_bytes()
        r = dc("make", self.fig, f'page A6\nstep place.load {{"files": [{{"path": "{self.fig}"}}]}}', "--replace")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("never overwritten", r.stdout)
        self.assertEqual(self.fig.read_bytes(), pic)

    def test_page_files_and_linked_pictures_are_never_overwritten(self):
        pic = self.fig.read_bytes()
        p1 = self.tmp / "p-1.png"  # a 2-page p.png is saved as p-1.png, p-2.png: p-1.png is the plan's picture
        shutil.copy(self.fig, p1)
        r = dc("make", self.tmp / "p.png", f"page A6 pages=2\nimage {p1}\npage 2\ntext two", "--replace")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(f"{p1} is one of the input files", r.stdout)
        self.assertIn("one file per page", r.stdout)
        self.assertEqual(p1.read_bytes(), pic)
        self.assertFalse((self.tmp / "p-2.png").exists())
        story = self.tmp / "s.txt"  # one page in the plan, more once the story flows: still refused
        story.write_text("\n".join("Lorem ipsum dolor sit amet, consectetur adipiscing elit. " * 6 for _ in range(12)))
        r = dc("make", self.tmp / "p.png", f"page A6\nimage {p1} h=20mm\nstory {story} flow=true", "--replace")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(f"{p1} is one of the input files", r.stdout)
        self.assertEqual(p1.read_bytes(), pic)
        self.assertFalse((self.tmp / "p-2.png").exists())
        doc = self.tmp / "d.designcraft"  # the document links its picture: edit and sheet never write over it
        self.assertEqual(dc("make", doc, f"page A6\nimage {self.fig}").returncode, 0)
        for args in (("edit", doc, self.fig, ""), ("sheet", doc, self.fig)):
            r = dc(*args, "--replace")
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn(f"{self.fig} is one of the input files", r.stdout)
            self.assertEqual(self.fig.read_bytes(), pic)

    def test_edit_replaces_text_and_converts(self):
        src = self.tmp / "a.designcraft"
        self.assertEqual(dc("make", src, "page A5\ntext Saturday 14 June style=subhead").returncode, 0)
        out = self.tmp / "b.designcraft"
        r = dc("edit", src, out, "replace Saturday 14 June with Sunday 15 June")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("replaced 1 time(s)", r.stdout)
        self.assertIn('"Sunday 15 June"', dc("look", out).stdout)
        r = dc("edit", src, self.tmp / "c.pdf", "")
        self.assertIn("1 page(s), 148x210 mm", r.stdout)

    def test_jpg_pages_and_a_menu_with_tab_leaders(self):
        out = self.tmp / "m.jpg"
        r = dc("make", out, "page A5 pages=2\nmenu Margherita\\t9.50\\nDiavola\\t11.00\npage 2\ntext two\n"
                            "output dpi=100 quality=80")
        self.assertEqual(r.returncode, 0, r.stdout)
        for n in (1, 2):
            data = (self.tmp / f"m-{n}.jpg").read_bytes()
            self.assertEqual(data[:2], b"\xff\xd8")
        self.assertIn("583x827 px, 100 dpi", r.stdout)
        doc = self.tmp / "m.designcraft"
        self.assertEqual(dc("make", doc, "page A5\nmenu Margherita\\t9.50").returncode, 0)
        with zipfile.ZipFile(doc) as z:
            js = z.read("document.json").decode()
        self.assertIn("Margherita\\t9.50", js)
        self.assertRegex(js, r'"leader":\s*"\. "')

    def test_lookups(self):
        self.assertIn("instagram", dc("sizes").stdout)
        self.assertIn("menu", dc("styles").stdout)
        self.assertIn("Inter: regular", dc("fonts").stdout)
        self.assertIn("parameter names: caret, content, rect", dc("params", "frame.create").stdout)
        self.assertIn("text.thread", dc("commands", "thread").stdout)
        self.assertIn("figure.png: a picture", dc("look", self.fig).stdout)


class NativeFonts(unittest.TestCase):
    """No app needed: a fake native install (DESIGNCRAFT_LITE_CLI) and a fake fc-list on PATH."""

    @unittest.skipIf(sys.platform == "win32", "Windows: its fake designcraft-cli is a shell script")

    def test_a_native_install_lists_the_computers_fonts_not_the_flatpak_runtimes(self):
        # 2026-12-03, any install: natively DesignCraft uses the host's fonts, so `fonts` asks the host's
        # fc-list (the Flatpak's runtime fc-list would list fonts that app can't see).
        tmp = Path(tempfile.mkdtemp(prefix="dc-native-", dir=Path.home() / ".cache"))
        self.addCleanup(shutil.rmtree, tmp, True)
        for name, body in (("designcraft-cli", "exit 0"), ("fc-list", 'echo "Host Only Sans,Host Only Sans Light"')):
            (tmp / name).write_text(f"#!/bin/sh\n{body}\n")
            (tmp / name).chmod(0o755)
        code = ("import sys; sys.argv = ['dc']; sys.path.insert(0, %r); import dc; "
                "print(dc.APP.install.kind); print(dc.sandbox_families())" % str(DC.parent))
        env = {**os.environ, "DESIGNCRAFT_LITE_CLI": str(tmp / "designcraft-cli"),
               "PATH": f"{tmp}{os.pathsep}{os.environ.get('PATH', '')}"}
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        kind, fams = r.stdout.splitlines()[:2]
        self.assertEqual(kind, "native")
        self.assertIn("'Host Only Sans'", fams)
        self.assertIn("'Inter'", fams)  # the app's own fonts stay listed


@unittest.skipUnless(have_app() and os.environ.get("DC_LIVE"), "set DC_LIVE=1 to open DesignCraft")
class Live(unittest.TestCase):
    def test_start_show_save_quit(self):
        tmp = Path(tempfile.mkdtemp(prefix="dc-live-", dir=Path.home() / ".cache"))
        env = {"DESIGNCRAFT_LITE_STATE": str(tmp / "state")}  # never the user's own app
        try:
            r = dc("start", "--port", "7972", env=env)
            self.assertEqual(r.returncode, 0, r.stdout)
            r = dc("show", "page A6\nbackground #00aa00\ntext Live!", env=env)
            self.assertIn("built as a new document in the open app", r.stdout)
            self.assertIn('"active": true', dc("do", "document.list", env=env).stdout)
            r = dc("save", tmp / "live.png", env=env)
            self.assertIn("saved", r.stdout)
            w, h, px = pixels(tmp / "live.png")
            self.assertTrue(near(px[10 * w + 10], (0, 0xaa, 0)))
        finally:
            dc("quit", env=env)
            shutil.rmtree(tmp, True)


if __name__ == "__main__":
    unittest.main()
