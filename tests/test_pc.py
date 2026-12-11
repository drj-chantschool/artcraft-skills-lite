"""Tests for photocraft-lite's pc.py, against the real PhotoCraft (any install: tests/installs.py).

    python3 -m unittest discover -s tests            headless tests (no window)
    PC_LIVE=1 python3 -m unittest discover -s tests  also the live-app tests (opens a window)

Skipped entirely when PhotoCraft isn't installed (the tool's own finder: Flatpak, AppImage, package...).
The fixture figure.png is an original test drawing: grey background (#e0e0e0), a green
figure with a pink cap, a gold cross at the right, a blue stick at the left.
"""
import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import math
import os
import random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
PC = ROOT / "photocraft-lite" / "scripts" / "pc.py"
FIXTURES = ROOT / "tests" / "fixtures"
FIGURE = FIXTURES / "figure.png"
DEMO = FIXTURES / "demo-steps.txt"      # the steps as lines, the format the skill teaches
DEMO_JSON = FIXTURES / "demo-steps.json"  # the same steps as a JSON list, still read
LIVE_PORT = 7899
sys.path.insert(0, str(Path(__file__).resolve().parent))
from installs import fake_install, found, have_app as _have_app, skip_text  # noqa: E402


def have_app() -> bool:
    return _have_app("photocraft")


SKIP = skip_text("photocraft")


def cli(*args) -> subprocess.CompletedProcess:
    """photocraft-cli from whichever install the tool finds (not a hand-made flatpak run)."""
    run = found("photocraft").command(*map(str, args))
    return subprocess.run(run.argv, env=run.env, capture_output=True, text=True)



def pc(*args, env=None, input=None, cwd=None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(PC), *map(str, args)], capture_output=True, text=True,
                          timeout=900, env=env, input=input, cwd=cwd)


def with_exif_thumbnail(jpeg: bytes, thumb: bytes) -> bytes:
    """JPEG with an EXIF block as a camera writes it: IFD0 (Make) and IFD1 holding THUMB, a
    small JPEG of the whole picture, as its thumbnail."""
    make = b"TestCam\0"
    ifd1_at = 8 + 2 + 12 + 4 + len(make)
    thumb_at = ifd1_at + 2 + 2 * 12 + 4
    tiff = (b"II*\0" + struct.pack("<I", 8)
            + struct.pack("<HHHII", 1, 0x010F, 2, len(make), 8 + 2 + 12 + 4) + struct.pack("<I", ifd1_at) + make
            + struct.pack("<HHHIIHHII", 2, 0x0201, 4, 1, thumb_at, 0x0202, 4, 1, len(thumb))
            + struct.pack("<I", 0) + thumb)
    body = b"Exif\0\0" + tiff
    return jpeg[:2] + b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body + jpeg[2:]


def with_xmp_thumbnail(jpeg: bytes, thumb: bytes) -> bytes:
    """JPEG with an XMP packet as an editor writes it: xmp:Thumbnails holding THUMB as base64."""
    xmp = ('<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
           '<rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmlns:xmpGImg="http://ns.adobe.com/xap/1.0/g/img/">'
           '<xmp:Thumbnails><rdf:Alt><rdf:li><xmpGImg:image>' + base64.b64encode(thumb).decode()
           + '</xmpGImg:image></rdf:li></rdf:Alt></xmp:Thumbnails></rdf:Description></rdf:RDF></x:xmpmeta>').encode()
    body = b"http://ns.adobe.com/xap/1.0/\0" + xmp
    return jpeg[:2] + b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body + jpeg[2:]


def holds_thumbnail(data: bytes, thumb: bytes) -> str | None:
    """What in DATA (a saved file's bytes) still holds THUMB or metadata that can: its JPEG data (the
    tail: a JPEG's header tables match any other's), its base64, an EXIF block or an XMP packet."""
    for what, mark in (("the thumbnail", thumb[-200:-2]), ("its base64", base64.b64encode(thumb)[-200:-4]),
                       ("an EXIF block", b"Exif\0\0"), ("an XMP packet", b"xmpmeta")):
        if mark in data:
            return what
    return None


def unzstd(data: bytes) -> bytes | None:
    """A .pcraft blob's bytes, when this Python or the zstd tool can decompress them."""
    try:
        from compression import zstd  # Python 3.14+
        return zstd.decompress(data)
    except ImportError:
        pass
    if shutil.which("zstd"):
        return subprocess.run(["zstd", "-dcq"], input=data, capture_output=True).stdout
    return None


def can_unzstd() -> bool:
    return importlib.util.find_spec("compression.zstd") is not None or shutil.which("zstd") is not None


def noise_png(path: Path, w: int, h: int) -> list[bytes]:
    """PATH as a PNG of random colours (no run of them is in any other picture); its RGB rows."""
    rnd = random.Random(7)
    rows = [bytes(rnd.randrange(256) for _ in range(3 * w)) for _ in range(h)]

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(b"".join(b"\0" + r for r in rows))) + chunk(b"IEND", b""))
    return rows


def stores(data: bytes):
    """DATA and every store inside it: a .pcraft's entries, its zstd tiles and blobs decompressed,
    a blob that is itself a .pcraft (an embedded smart object) opened in turn."""
    yield data
    if data[:2] != b"PK":
        return
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for name in z.namelist():
                blob = z.read(name)
                yield from stores(unzstd(blob) or b"" if name.endswith(".zst") else blob)
    except zipfile.BadZipFile:
        return


def holds_pixels(data: bytes, rows: list[bytes], x: int, y: int, w: int, h: int) -> int:
    """How many 12-pixel runs from inside the area X Y W H of a picture with ROWS (RGB) are in
    DATA or a store inside it, as RGB, RGBA or one channel's plane (as a PSD or TIFF keeps it)."""
    marks = []
    for yy in range(y + 4, y + h - 4, 7):
        for xx in range(x + 4, x + w - 16, 9):
            px = [rows[yy][3 * i:3 * i + 3] for i in range(xx, xx + 12)]
            marks += [b"".join(px), b"".join(p + b"\xff" for p in px), bytes(p[0] for p in px)]
    found = set()
    for store in stores(data):
        found.update(i for i, m in enumerate(marks) if m in store)
    return len(found)


def pcraft_metadata(path: Path) -> tuple[dict, dict]:
    """The document's metadata from a .pcraft's manifest, and its blobs by hash."""
    with zipfile.ZipFile(path) as z:
        man = json.loads(z.read("manifest.json"))
        blobs = {n[6:].split(".")[0]: z.read(n) for n in z.namelist() if n.startswith("blobs/")}
    return man["document"]["metadata"], blobs


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def grid(stats_out: str) -> list[list[str]]:
    rows = stats_out.splitlines()[2:5]
    return [r.split() for r in rows]


def saturation(hexcol: str) -> float:
    r, g, b = (int(hexcol[i:i + 2], 16) for i in (1, 3, 5))
    return (max(r, g, b) - min(r, g, b)) / 255


@unittest.skipUnless(have_app(), SKIP)
class Headless(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pc-test-", dir=None if sys.platform == "win32" else "/tmp"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_help_lists_every_command(self):
        out = pc("help").stdout
        for word in ("find", "params", "stats", "probe", "seeds", "check", "batch", "run", "export",
                     "start", "open", "do", "layers", "shot", "save", "quit"):
            self.assertIn(f"  {word}", out)

    def test_find_names_the_glow_command(self):
        r = pc("find", "outerglow")
        self.assertEqual(r.returncode, 0)
        self.assertIn("layer.layerStyle.outerGlow", r.stdout)

    def test_params_of_an_unknown_command_fails_with_a_hint(self):
        r = pc("params", "no.such.command")
        self.assertEqual(r.returncode, 1)
        self.assertIn("pc.py find", r.stdout)

    def test_stats_reads_size_and_transparency(self):
        r = pc("stats", FIGURE)
        self.assertEqual(r.returncode, 0)
        self.assertIn("size 400x300, transparent 0.0%", r.stdout)
        self.assertEqual(grid(r.stdout)[1][1], "#5a9749")  # the green figure, centre cell

    def test_probe_reads_exact_colours_and_flags_points_outside(self):
        r = pc("probe", FIGURE, "5,5", "316,200", "999,1")
        self.assertIn("5,5: #e0e0e0 alpha 255", r.stdout)
        self.assertIn("316,200: #cdb844 alpha 255", r.stdout)
        self.assertIn("999,1: outside the 400x300 picture", r.stdout)

    def test_seeds_land_on_the_background(self):
        r = pc("seeds", FIGURE)
        self.assertEqual(r.returncode, 0)
        self.assertIn("background colour #e0e0e0", r.stdout)
        point = r.stdout.strip().splitlines()[-1].strip()
        self.assertIn("#e0e0e0", pc("probe", FIGURE, point).stdout)

    def test_the_demo_recipes_make_a_sky_a_grey_cap_and_a_caption(self):
        flat = self.tmp / "demo.png"  # straight to PNG: OUT's extension decides, no export step
        r = pc("run", FIGURE, flat, DEMO)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn(f"saved {flat}", r.stdout)
        s = pc("stats", flat).stdout
        self.assertIn("size 800x600", s)
        g = grid(s)
        self.assertNotEqual(g[0][0], "#e0e0e0")              # the grey background is gone
        self.assertGreater(saturation(g[1][1]), 0.3)          # the figure is still green
        # The cap, (210,60) before the 2x resize: pink #c09597 (red 43 over green) without the
        # recolor, #aea7a8 (7) with it. The 3x3 grid can't tell them apart: probe it.
        cap = pc("probe", flat, "420,120").stdout.split()[1]
        r, g_ = int(cap[1:3], 16), int(cap[3:5], 16)
        self.assertLess(r - g_, 15, f"cap is still pink: {cap}")

    def test_a_caption_that_runs_off_the_picture_is_named_with_a_size_that_fits(self):
        # A caption cut off at both sides still reads "ok", and a 3x3 grid can't show it
        # (filmcraft-lite's trials, 2026-12-02): run warns, with a size that fits the width
        steps = self.tmp / "steps.txt"
        steps.write_text('layer.selectTop\ntype.create x=200 y=290 text="A VERY LONG CAPTION THAT RUNS OFF" '
                         'align=center font=Inter size=40 color=#ffffff name=Caption\n')
        r = pc("run", FIGURE, self.tmp / "a.png", steps)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("warning: line 2: the text runs off the 400x300 picture", r.stdout)
        fit = r.stdout.split("make it smaller (size=")[1].split(")")[0]
        steps.write_text(steps.read_text().replace("size=40", f"size={fit}"))
        r = pc("run", FIGURE, self.tmp / "b.png", steps)
        self.assertNotIn("runs off", r.stdout)

    def test_run_never_overwrites_the_original(self):
        copy = self.tmp / "figure.png"
        shutil.copy(FIGURE, copy)
        before = sha(copy)
        r = pc("run", copy, copy, DEMO)
        self.assertEqual(r.returncode, 1)
        self.assertIn("never overwritten", r.stdout)
        self.assertEqual(sha(copy), before)

    def test_an_existing_out_needs_replace_and_an_input_is_refused_even_with_it(self):
        # Trial models read a silent overwrite as breaking rule 1 (the suite's --replace, c2a9eb5);
        # the input check comes first, so --replace never lets OUT be IN
        copy, out = self.tmp / "figure.png", self.tmp / "o.png"
        shutil.copy(FIGURE, copy)
        before = sha(copy)
        self.assertEqual(pc("run", copy, out, "look bw").returncode, 0)
        made = sha(out)
        r = pc("run", copy, out, "look sepia")
        self.assertEqual(r.returncode, 1)
        self.assertIn("already exists: pick a new name (or add --replace", r.stdout)
        self.assertEqual(sha(out), made)
        r = pc("run", copy, out, "look sepia", "--replace")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotEqual(sha(out), made)
        self.assertIn("never overwritten", pc("run", copy, copy, "look bw", "--replace").stdout)
        self.assertIn("already exists", pc("export", copy, out).stdout)
        self.assertEqual(sha(copy), before)

    def test_the_same_steps_as_a_json_list_make_the_same_picture_as_a_pcraft_kept_in_layers(self):
        lines, layered = self.tmp / "lines.png", self.tmp / "kept.pcraft"
        self.assertEqual(pc("run", FIGURE, lines, DEMO).returncode, 0)
        r = pc("run", FIGURE, layered, DEMO_JSON)
        self.assertEqual(r.returncode, 0, r.stdout)
        flat = self.tmp / "kept.png"
        self.assertEqual(pc("export", layered, flat).returncode, 0)
        self.assertEqual(pc("stats", lines).stdout, pc("stats", flat).stdout)

    def test_a_step_that_fails_in_photocraft_names_its_line_and_saves_nothing(self):
        out = self.tmp / "bad.png"
        steps = self.tmp / "steps.txt"
        steps.write_text("# select a layer that isn't there\nlayer.selectTop\n\nlayer.select name=Nope\n")
        r = pc("run", FIGURE, out, steps)
        self.assertEqual(r.returncode, 1)
        self.assertIn("FAILED at line 4", r.stdout)
        self.assertFalse(out.exists())

    def test_every_mistake_is_reported_at_once_and_nothing_runs(self):
        # The 9B trial (2026-12-02): a JSON list missing its last bracket, a made-up command
        # and params, an export step, then its whole time limit spent writing code to repair it
        out = self.tmp / "bad.png"
        steps = self.tmp / "steps.txt"
        steps.write_text("\n".join([
            "- layer.selectTop",
            "select.magicWand x=338 y=104 mode=replace threshold=30",
            "layer.rename name=Subject",
            "layer.newFillLayer type=solid color=#ffffff",
            "layer.new.layer name=Clouds mode=Soft Light",
            'image.imageSize {"width": 900, "height": 675',
            "export path=figure-edit.png",
            "select.inverse invert=true",
        ]))
        r = pc("run", FIGURE, out, steps)
        self.assertEqual(r.returncode, 1)
        for msg in ['line 2: select.magicWand has no parameter "threshold"; did you mean "tolerance"?',
                    'line 3: no command "layer.rename"; did you mean "layer.renameLayer"',
                    'line 4: no command "layer.newFillLayer"; did you mean "layer.newFillLayer.gradient"',
                    "line 6: the step's {...} is not valid JSON",
                    'line 7: no step "export": OUT\'s extension decides how it is saved',
                    "line 8: select.inverse takes no params",
                    "FAILED: 6 problem(s) in the plan", "nothing was saved",
                    "Never write code to repair a plan"]:
            self.assertIn(msg, r.stdout)
        self.assertNotIn("line 1:", r.stdout)               # a list bullet is fine
        self.assertNotIn("line 5:", r.stdout)               # the last key= takes the rest: mode=Soft Light
        self.assertFalse(out.exists())
        self.assertIn("FAILED: 6 problem(s)", pc("check", steps).stdout)  # check says the same
        r = pc("run", FIGURE, out, '[["layer.selectTop", {}]')  # a JSON list missing its last bracket
        self.assertEqual(r.returncode, 1)
        self.assertIn("not valid JSON (line 1, column", r.stdout)
        self.assertIn("one step per line", r.stdout)
        r = pc("run", FIGURE, out, '[{"cmd": "layer.selectTop"}]')
        self.assertIn("steps[1]: is not [command, params]", r.stdout)
        r = pc("run", FIGURE, self.tmp / "x.svg", DEMO)
        self.assertEqual(r.returncode, 1)
        self.assertIn("can't save .svg: use .pcraft .png", r.stdout)

    def test_a_file_writing_step_is_refused_before_anything_runs_registered_or_not(self):
        # Review of bdf27bd: file.saveACopy (a registered command) replaced an existing PNG, then a
        # later step failed and run said "nothing was saved". Every step that writes a file of its
        # own (or runs other steps that could) is refused with the plan's other problems.
        victim = self.tmp / "victim.png"
        victim.write_bytes(b"the user's own file")
        before = sha(victim)
        steps = self.tmp / "steps.txt"
        steps.write_text("\n".join([
            f"file.saveACopy path={victim}",
            "layer.select name=Nope",
            f"layer.quickExportAsPng path={victim}",
            f"file.export.layersToFiles dir={self.tmp}",
            f"ui.screenshot path={victim}",
            f"app.save path={victim}",
            'file.automate.batch steps=[["layer.selectTop", {}]]',
            f"layer.smartObjects.convertToLinked path={victim}",
        ]))
        r = pc("run", FIGURE, self.tmp / "out.png", steps)
        self.assertEqual(r.returncode, 1)
        for msg in ["line 1: file.saveACopy writes a file: OUT's extension decides how it is saved",
                    "line 3: layer.quickExportAsPng writes a file",
                    "line 4: file.export.layersToFiles writes a file",
                    "line 5: ui.screenshot writes a file",
                    "line 6: app.save writes a file",
                    "line 7: file.automate.batch runs other steps, which can write files",
                    "line 8: layer.smartObjects.convertToLinked writes a file",
                    "FAILED: 7 problem(s) in the plan", "nothing was saved"]:
            self.assertIn(msg, r.stdout)
        self.assertNotIn("ok  ", r.stdout)                 # nothing ran
        self.assertEqual(sha(victim), before)
        self.assertIn("FAILED: 7 problem(s)", pc("check", steps).stdout)
        # editing steps whose names hold such words still run: a render filter, a saved selection
        steps.write_text("filter.render.clouds\nselect.rect x=1 y=1 width=9 height=9\nselect.saveSelection\n")
        r = pc("check", steps)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_a_placed_picture_is_an_input_and_never_overwritten_even_with_replace(self):
        # Review of bdf27bd: OUT == a `place` picture, with --replace, overwrote the logo
        src, logo = self.tmp / "in.png", self.tmp / "logo.png"
        shutil.copy(FIGURE, src)
        shutil.copy(FIGURE, logo)
        before = sha(logo)
        steps = self.tmp / "steps.txt"
        for line in (f"place {logo} width=50", f"file.placeEmbedded path={logo}"):
            steps.write_text(line + "\n")
            r = pc("run", src, logo, steps, "--replace")
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn(f"{logo} is one of the input files: pick a new name, inputs are never overwritten",
                          r.stdout)
            self.assertEqual(sha(logo), before)
        r = pc("run", src, logo, f"place {logo} width=50", "--replace")  # the step given inline
        self.assertIn("inputs are never overwritten", r.stdout)
        self.assertEqual(sha(logo), before)
        r = pc("run", src, self.tmp / "ok.png", f"place {logo} width=50")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_editing_commands_whose_params_say_output_still_run_and_real_writers_do_not(self):
        # Verifier of the first fix: `output`, `out` and `folder` were refused by name, though
        # refineEdge's output is selection|layerMask|..., convertPoint's out is a point
        for line in ("select.refineEdge radius=3 output=layerMask", "edit.contentAwareFill output=new",
                     "path.convertPoint out=[1,2]", 'brush.presets.move folder=["a"]', "ui.key keys=Ctrl+Z",
                     "edit.keyboardShortcuts list=true"):
            r = pc("check", line)
            self.assertEqual(r.returncode, 0, f"{line}: {r.stdout}")
        steps = self.tmp / "steps.txt"
        steps.write_text("\n".join([
            f'edit.keyboardShortcuts summarize={{"path": "{self.tmp}/keys.html"}}',  # no save word in its id
            f"file.generate.imageAssets dir={self.tmp}/assets",
            "ui.menu.invoke id=file.saveACopy",                    # the GUI saving for it (live do)
            "ui.key keys=Ctrl+S",
            "ui.key keys=Ctrl+Alt+S",                              # file.saveACopy's own shortcut
        ]))
        r = pc("check", steps)
        self.assertEqual(r.returncode, 1)
        for msg in ["line 1: edit.keyboardShortcuts writes a file: OUT's extension decides",
                    "line 2: file.generate.imageAssets writes a file",
                    "line 3: ui.menu.invoke runs file.saveACopy, which writes a file",
                    "line 4: ui.key Ctrl+S is the shortcut of save, which writes a file",
                    "line 5: ui.key Ctrl+Alt+S is the shortcut of file.saveACopy, which writes a file",
                    "FAILED: 5 problem(s) in the plan"]:
            self.assertIn(msg, r.stdout)

    def test_a_file_a_raw_step_reads_is_an_input_and_a_step_naming_a_new_file_is_refused(self):
        # The suite's shared writer check (lite.step_files) on every step: a displacement map named
        # without a folder was no input, so --replace overwrote it with OUT; a live-only step that
        # names a file it would write passed (the tool's lists only knew registry ids)
        src, disp = self.tmp / "in.png", self.tmp / "map.png"
        shutil.copy(FIGURE, src)
        shutil.copy(FIGURE, disp)
        before = sha(disp)
        r = pc("run", src, "map.png", "filter.distort.displace mapPath=map.png horizontal=5 vertical=5",
               "--replace", cwd=self.tmp)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(f"{disp} is one of the input files: pick a new name, inputs are never overwritten", r.stdout)
        self.assertEqual(sha(disp), before)
        lut = self.tmp / "look.cube"
        lut.write_text("LUT_3D_SIZE 2\n" + "0 0 0\n1 0 0\n0 1 0\n1 1 0\n0 0 1\n1 0 1\n0 1 1\n1 1 1\n")
        r = pc("check", f"image.adjustments.colorLookup file={lut}")  # a LUT is read, never refused
        self.assertEqual(r.returncode, 0, r.stdout)
        r = pc("check", f"ui.dialog.set path={self.tmp}/copy.png")
        self.assertEqual(r.returncode, 1)
        self.assertIn(f'line 1: leave out "ui.dialog.set": path={self.tmp}/copy.png names a file that doesn\'t '
                      "exist yet, so the step would write it; only OUT is saved, and no other file is changed",
                      r.stdout)
        r = pc("run", src, self.tmp / "ok.png", f"filter.distort.displace mapPath={disp} horizontal=5 vertical=5")
        self.assertEqual(r.returncode, 0, r.stdout)  # the raw steps the skill teaches still run

    def test_a_steps_file_that_is_not_there_is_named_not_taken_for_a_command(self):
        # Verifier of the first fix: "edits.json" read as a one-line step gave 'no command
        # "edits.json"; did you mean "edit.stroke"?', sending a model hunting for a command
        for name in ("edits.json", "steps.txt", "steps.md", "plan.steps"):
            r = pc("run", FIGURE, self.tmp / "o.png", name, cwd=self.tmp)
            self.assertEqual(r.returncode, 1)
            self.assertIn(f"error: can't read the steps: no such file: {self.tmp / name}", r.stdout)
            self.assertNotIn("no command", r.stdout)

    def test_an_input_clash_is_named_before_an_existing_out(self):
        # Verifier of the first fix: OUT == a placed picture said "add --replace" first, then
        # refused it with --replace: the input check now comes first
        src, logo = self.tmp / "in.png", self.tmp / "logo.png"
        shutil.copy(FIGURE, src)
        shutil.copy(FIGURE, logo)
        r = pc("run", src, logo, f"place {logo} width=50")
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"{logo} is one of the input files: pick a new name", r.stdout)
        self.assertNotIn("already exists", r.stdout)

    def test_a_layer_name_that_matches_a_file_is_not_an_input(self):
        # Verifier of the first fix: any text naming an existing file was an input, so a layer
        # called prev.png refused a valid --replace of prev.png
        shutil.copy(FIGURE, self.tmp / "prev.png")
        r = pc("run", FIGURE, "prev.png", "layer.renameLayer name=prev.png", "--replace", cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn(f"saved {self.tmp / 'prev.png'}", r.stdout)

    def test_batch_reads_steps_from_stdin_once_for_every_picture(self):
        # Review of bdf27bd: `batch - OUTDIR FILE...` read stdin to check the steps, then each
        # picture's run read '-' again, got nothing, and failed with "there are no steps"
        a, b = self.tmp / "a.png", self.tmp / "b.png"
        shutil.copy(FIGURE, a)
        shutil.copy(FIGURE, b)
        r = pc("batch", "-", self.tmp / "out", a, b, input="fit 100x100\nlook bw\n")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("2 saved, 0 failed, of 2", r.stdout)
        for name in ("a.png", "b.png"):
            self.assertIn("size 100x100", pc("stats", self.tmp / "out" / name).stdout)


@unittest.skipUnless(have_app(), SKIP)
class Words(unittest.TestCase):
    """The words (fit, look, caption, place, vignette, redact, border, enhance) do the
    arithmetic a small model got wrong: sizes, centres, baselines, read from the picture."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pc-test-", dir=None if sys.platform == "win32" else "/tmp"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def run_words(self, steps: str, name="out.png", src=FIGURE):
        out = self.tmp / name
        r = pc("run", src, out, steps)
        self.assertEqual(r.returncode, 0, r.stdout)
        return out, r.stdout

    def test_a_square_in_black_and_white_with_a_caption_that_fits_and_a_border(self):
        out, said = self.run_words("fit 600x600\nlook bw\ncaption HELLO FROM THE WORKBENCH\nborder size=12 color=#ff0000")
        self.assertIn("size 624x624", pc("stats", out).stdout)
        bounds = json.loads(said.split('"type.create","result":')[1].split("}")[0] + "}")["bounds"]
        self.assertTrue(0 <= bounds[0] and bounds[2] <= 600 and 500 < bounds[3] <= 600, bounds)  # bottom, inside
        self.assertNotIn("runs off", said)
        probe = pc("probe", out, "4,4", "312,200").stdout
        self.assertIn("4,4: #ff0000", probe)                                   # the border, past the look
        figure = probe.split("312,200: ")[1].split()[0]
        self.assertEqual(figure[1:3], figure[3:5], f"not grey: {figure}")      # bw

    def test_contain_pads_with_its_colour_and_cover_crops_to_the_size(self):
        out, _ = self.run_words("fit 600x300 mode=contain color=#203040")
        self.assertIn("size 600x300", pc("stats", out).stdout)
        self.assertIn("50,150: #203040", pc("probe", out, "50,150").stdout)
        out, _ = self.run_words("fit 300x300", "cover.png")
        self.assertIn("size 300x300", pc("stats", out).stdout)
        self.assertNotIn("#203040", pc("probe", out, "5,150").stdout)

    def test_place_puts_a_picture_in_its_corner_at_its_width_and_redact_hides_only_its_area(self):
        out, said = self.run_words(f"place {FIGURE} where=topRight width=100\nredact 240 140 60 60")
        self.assertIn('"bounds":[291.0,9.0,391.0,84.0]', said)  # 100 wide, a 9 px margin from the corner
        before = pc("probe", FIGURE, "250,160", "100,250").stdout.split()
        after = pc("probe", out, "250,160", "100,250").stdout.split()
        self.assertNotEqual(before[1], after[1])  # the eye is pixelated
        self.assertEqual(before[5], after[5])     # the rest is not

    def test_redact_keeps_no_original_pixels_in_any_layer_of_a_pcraft(self):
        # Review of bdf27bd: redact stamped a pixelated copy on top, so deleting that layer of
        # the saved .pcraft gave the face back. Now no layer may hold the original there.
        points = ["250,160", "245,150", "270,170", "290,190", "255,180"]  # inside the area

        def colours(f):
            return [ln.split()[1] for ln in pc("probe", f, *points).stdout.splitlines()]
        original = colours(FIGURE)
        out, _ = self.run_words("look bw\nredact 240 140 60 60", "r.pcraft")
        layers = json.loads(zipfile.ZipFile(out).read("manifest.json"))["document"]["layers"]
        ids = []

        def walk(items):
            for layer in items:
                ids.append(layer["id"])
                walk(layer.get("children") or (layer.get("content") or {}).get("children") or [])
        walk(layers)
        self.assertTrue(ids)
        for keep in ids:
            alone = self.tmp / f"alone-{keep}.png"
            others = [i for i in ids if i != keep]
            if others:
                r = pc("run", out, alone, "\n".join(f"layer.delete layer={i}" for i in others))
            else:
                r = pc("export", out, alone)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertNotEqual(colours(alone), original, f"layer {keep} keeps the original pixels")

    def exif_photo(self) -> tuple[Path, bytes]:
        """figure.png as a camera JPEG: an EXIF thumbnail of the whole picture inside."""
        plain, thumb = self.tmp / "plain.jpg", self.tmp / "thumb.jpg"
        self.assertEqual(pc("export", FIGURE, plain).returncode, 0)
        self.assertEqual(pc("run", FIGURE, thumb, "fit 80x60").returncode, 0)
        photo = self.tmp / "photo.jpg"
        photo.write_bytes(with_exif_thumbnail(plain.read_bytes(), thumb.read_bytes()))
        return photo, thumb.read_bytes()

    def test_redact_drops_the_photos_exif_thumbnail_from_a_pcraft(self):
        # Verifier of the first fix: the merged layers hid the face, but the .pcraft kept the
        # input's EXIF as a blob, and a camera's EXIF holds a thumbnail of the whole photo
        photo, thumb = self.exif_photo()
        kept, _ = self.run_words("look bw", "kept.pcraft", src=photo)
        meta, blobs = pcraft_metadata(kept)
        self.assertIn(meta["exif"], blobs)  # PhotoCraft keeps it, so the check below means something
        if (raw := unzstd(blobs[meta["exif"]])) is not None:
            self.assertIn(thumb, raw)
        out, said = self.run_words("redact 240 140 60 60", "red.pcraft", src=photo)
        self.assertIn("dropped the picture's metadata", said)
        meta2, blobs2 = pcraft_metadata(out)
        self.assertIsNone(meta2["exif"])
        self.assertIsNone(meta2["xmp"])
        self.assertNotIn(meta["exif"], blobs2)
        for data in blobs2.values():
            raw = unzstd(data)
            self.assertFalse(raw is not None and thumb in raw, "a blob still holds the thumbnail")
        self.assertIn("size 400x300", pc("stats", out).stdout)  # PhotoCraft still opens it
        self.assertEqual(pcraft_metadata(self.run_words("look bw", "k2.pcraft", src=photo)[0])[0]["exif"],
                         meta["exif"])  # without redact the metadata stays

    def test_word_mistakes_are_reported_at_once_with_each_words_usage(self):
        out = self.tmp / "bad.png"
        r = pc("run", FIGURE, out, "fit 1080 by 1080\nlook sunset\nlook warm strenght=0.5\n"
                                    "redact 10 10 900 20\nimage.trim\ncaption HI")
        self.assertEqual(r.returncode, 1)
        for msg in ['line 1: "1080 by 1080" is not WxH, e.g. 1080x1080; usage: fit WxH',
                    'line 2: no look "sunset"; the looks: warm, cool',
                    'line 3: unknown setting "strenght"; did you mean "strength"? (usage: look warm',
                    "line 4: redact: the area 10,10 900x20 is not inside the 400x300 picture",
                    "line 6: caption needs the picture's size", "FAILED: 5 problem(s)"]:
            self.assertIn(msg, r.stdout)
        self.assertFalse(out.exists())

    def test_bad_word_settings_are_reported_with_the_other_problems_not_a_crash(self):
        # Review of the first fix: `fit width=wide`, `place F x=left` and `place F margin=big` died
        # with a TypeError, so the plan's other problems were never reported
        steps = self.tmp / "steps.txt"
        steps.write_text("\n".join([
            "fit width=wide", f"place {FIGURE} x=left", f"place {FIGURE} margin=big",
            "caption HI size=big color=red", f"place {FIGURE} width=-5 opacity=abc", "fit -100x100",
            "border size=2.5", "enhance denoise=yes", "vignette strength=2", "fit 100x100 anchor=middle",
            "redact x=a y=1 width=2 height=3", "layer.rename name=Subject"]))
        r = pc("check", steps)
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        for msg in ['line 1: width must be a number, not "wide"', 'line 2: x must be a number, not "left"',
                    'line 3: margin must be a number, not "big"', 'line 4: color must look like #ffcc00, not "red"',
                    'line 4: size must be a number, not "big"', "line 5: width must be at least 1",
                    'line 5: opacity must be a number, not "abc"', 'line 6: "-100x100": each side must be at least 1',
                    "line 7: size must be a whole number of pixels", "line 8: denoise must be true or false",
                    "line 9: strength must be a number above 0, at most 1", 'line 10: anchor must be one of: topLeft',
                    'line 11: x must be a number, not "a"', 'line 12: no command "layer.rename"',
                    "FAILED: 14 problem(s)"]:
            self.assertIn(msg, r.stdout)
        # ...and a setting written null (verifier of the second fix: a TypeError hid line 2's problem)
        for word in ("border size=null", "look warm strength=null", f"place {FIGURE} margin=null"):
            r = pc("check", f"{word}\nlayer.rename name=X")
            self.assertNotIn("Traceback", r.stdout + r.stderr)
            self.assertIn("FAILED: 2 problem(s)", r.stdout)
            self.assertIn('line 2: no command "layer.rename"', r.stdout)
        r = pc("check", f"fit width=600\nplace {FIGURE} x=10 y=20 width=50 opacity=0.50\nlook warm strength=0.5")
        self.assertEqual(r.returncode, 0, r.stdout)  # numbers written as JSON respells them still pass

    def test_redact_deletes_the_saved_channels_that_keep_the_original(self):
        # Review of the second fix: an alpha channel copied from Red is the whole photo in grey, and
        # redact kept it in a .pcraft or .psd: every redacted save drops the saved channels
        src = self.tmp / "with-channel.pcraft"
        r = pc("run", FIGURE, src, "channel.duplicate channel=red name=Copy")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual([c["name"] for c in json.loads(zipfile.ZipFile(src).read("manifest.json"))
                          ["document"]["channels"]], ["Copy"])  # the input has one, so the check means something
        out = self.tmp / "r.pcraft"
        r = pc("run", src, out, "redact 240 140 60 60")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("ok  deleted 1 saved channel(s) (Copy): a channel can keep a grey copy of what redact hides",
                      r.stdout)
        self.assertEqual(json.loads(zipfile.ZipFile(out).read("manifest.json"))["document"]["channels"], [])
        self.assertIn("size 400x300", pc("stats", out).stdout)  # PhotoCraft still opens it
        psd = self.tmp / "r.psd"
        self.assertEqual(pc("run", src, psd, "redact 240 140 60 60").returncode, 0)
        info = cli("info", psd, "--compact")
        self.assertEqual(json.loads(info.stdout)["channels"]["alpha"], [])

    def test_redact_keeps_no_original_pixels_anywhere_in_the_saved_file(self):
        # A pattern defined from the photo (document["patterns"]: a pattern fill layer adds it) kept
        # the redacted area in a .pcraft, .psd or .tif after redact. Every store of pixels in the
        # document goes: the saved file is scanned for runs of the original pixels
        if not can_unzstd():
            self.skipTest("needs Python 3.14 or the zstd tool to read a .pcraft's tiles")
        rows = noise_png(self.tmp / "noise.png", 200, 150)
        area = (40, 40, 80, 80)
        src = self.tmp / "src.pcraft"
        r = pc("run", self.tmp / "noise.png", src, "layer.duplicate\nlayer.smartObjects.convertToSmartObject\n"
               "edit.definePattern name=Face rect=[40,40,120,120]\nlayer.newFillLayer.pattern patternName=Face\n"
               "layer.setProps visible=false")
        self.assertEqual(r.returncode, 0, r.stdout)
        doc = json.loads(zipfile.ZipFile(src).read("manifest.json"))["document"]
        self.assertEqual([p["name"] for p in doc["patterns"]], ["Face"])  # so the check below means something
        self.assertEqual([la["content"]["kind"] for la in doc["layers"]], ["raster", "smart", "fill"])
        for ext in ("pcraft", "psd", "tif"):
            kept = self.tmp / f"kept.{ext}"
            self.assertEqual(pc("export", src, kept).returncode, 0)
            self.assertTrue(holds_pixels(kept.read_bytes(), rows, *area), f"the scan can't see a {ext}'s pixels")
            out = self.tmp / f"red.{ext}"
            r = pc("run", src, out, "history.newSnapshot name=Before\nlayerComp.new name=Before\nredact 40 40 80 80")
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("ok  dropped 1 pattern(s) (Face): a pattern can keep a copy of what redact hides", r.stdout)
            self.assertEqual(holds_pixels(out.read_bytes(), rows, *area), 0, f"{ext} keeps original pixels")
            self.assertIn("size 200x150", pc("stats", out).stdout)  # PhotoCraft still opens it
        self.assertEqual(json.loads(zipfile.ZipFile(self.tmp / "red.pcraft").read("manifest.json"))
                         ["document"]["patterns"], [])

    def test_a_caption_and_a_picture_placed_after_the_skills_redacts_are_saved_in_every_format(self):
        # Verifier of the third fix: the guard against stores redact can't clear took a layer made
        # after the redact (a caption's cache, a placed picture's source) for one, so the recipe's
        # redacts followed by a caption or a logo were refused for .png, .jpg and .pcraft alike
        logo = self.tmp / "logo.png"
        self.assertEqual(pc("run", FIGURE, logo, "fit 80x60\nlook bw").returncode, 0)
        steps = f"redact 240 140 60 60\nredact 20 20 40 40 style=blur\ncaption HELLO\nplace {logo} where=topLeft width=60"
        original = pc("probe", FIGURE, "250,160", "150,120").stdout.split()
        for ext in ("png", "jpg", "pcraft"):
            out, said = self.run_words(steps, f"after.{ext}")
            self.assertIn(f"saved {out}", said)
            after = pc("probe", out, "250,160", "150,120").stdout.split()
            self.assertNotEqual(original[1], after[1])  # the eye is still pixelated
            if ext != "jpg":
                self.assertEqual(original[5], after[5])  # the rest is not
        names = [la["name"] for la in json.loads(zipfile.ZipFile(self.tmp / "after.pcraft").read("manifest.json"))
                 ["document"]["layers"]]
        self.assertEqual(len(names), 3, names)  # the redacted picture, the caption and the logo, as layers
        if can_unzstd():  # and no layer made after the redact holds the original
            rows = noise_png(self.tmp / "noise.png", 200, 150)
            out = self.tmp / "noise.pcraft"
            r = pc("run", self.tmp / "noise.png", out, f"redact 40 40 80 80\ncaption HI\nplace {logo} width=50")
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertEqual(holds_pixels(out.read_bytes(), rows, 40, 40, 80, 80), 0)

    def test_a_step_after_a_redact_that_can_bring_back_the_original_is_refused_before_anything_runs(self):
        # Verifier of the third fix: `history.selectState state=0`, two `edit.undo` or a snapshot
        # taken before the redact saved the face, and the save reported a clean redaction
        out = self.tmp / "back.png"
        r = pc("run", FIGURE, out, "history.newSnapshot name=Before\nredact 240 140 60 60\n"
               "history.selectSnapshot snapshot=1\nedit.undo\nedit.fill contents=history\nfile.revert\n"
               f"caption HI\nplace {FIGURE} width=50")
        self.assertEqual(r.returncode, 1)
        why = "after a redact can bring back what it hides (history, snapshots and the clipboard still hold " \
              "the original): put it before the redact, or leave it out"
        for line, ident in ((3, "history.selectSnapshot"), (4, "edit.undo"), (5, "edit.fill"), (6, "file.revert")):
            self.assertIn(f'line {line}: "{ident}" {why}', r.stdout)
        self.assertIn("line 8: place reads figure.png after a redact, which puts back what it hides: put it "
                      "before the redact", r.stdout)
        self.assertIn("FAILED: 5 problem(s)", r.stdout)
        self.assertNotIn("line 1", r.stdout)  # before the redact, a snapshot is fine
        self.assertNotIn("line 7", r.stdout)
        self.assertNotIn('"command"', r.stdout)  # nothing ran
        self.assertFalse(out.exists())

    def test_steps_after_a_redact_reach_only_the_redacted_picture_and_the_saved_area_is_checked(self):
        # Behind the refusals: the steps after a redact run in a photocraft-cli of their own, on
        # the scrubbed redacted picture, so no history or snapshot holds the original; and the
        # saved area is compared with IN before anything is written
        mod = load_pc()
        mod.RESTORES, mod.RESTORE_PREFIXES = set(), ()  # as if a restoring step got through

        def run(steps: str, name: str) -> tuple[Path, str]:
            out, buf = self.tmp / name, io.StringIO()
            with contextlib.redirect_stdout(buf):
                try:
                    mod.cmd_run(str(FIGURE), str(out), steps)
                except SystemExit:
                    pass
            return out, buf.getvalue()
        out, said = run("history.newSnapshot name=Before\nredact 240 140 60 60\nhistory.selectSnapshot snapshot=1",
                        "snap.png")
        self.assertIn("no snapshot 1", said)
        self.assertIn("FAILED at line 3", said)
        self.assertFalse(out.exists())
        copy = self.tmp / "copy.png"  # the original under another name, put back over the area
        shutil.copy(FIGURE, copy)
        out, said = run(f"redact 240 140 60 60\nplace {copy} width=400 where=center margin=0", "put-back.png")
        self.assertIn("error: the redacted area 240,140 60x60 shows the original picture again after the redact, so "
                      "nothing was saved", said)
        self.assertFalse(out.exists())
        out, said = run("redact 240 140 60 60\ncaption HELLO WORLD where=middle", "over.png")  # over the area
        self.assertIn(f"saved {out}", said)

    def test_redact_drops_metadata_thumbnails_from_every_format(self):
        # Review of the second fix: flat outputs kept the input's XMP (an xmp:Thumbnails JPEG of the
        # whole photo) and EXIF (its thumbnail): only .pcraft was cleaned
        photo, thumb = self.exif_photo()
        photo.write_bytes(with_xmp_thumbnail(photo.read_bytes(), thumb))
        kept, _ = self.run_words("look bw", "kept.png", src=photo)
        self.assertEqual(holds_thumbnail(kept.read_bytes(), thumb), "its base64")  # PhotoCraft keeps it
        for ext in ("jpg", "png", "webp", "tif", "psd", "pcraft"):
            out, said = self.run_words("redact 240 140 60 60", f"red.{ext}", src=photo)
            self.assertIn("ok  dropped the picture's metadata", said)
            self.assertIsNone(holds_thumbnail(out.read_bytes(), thumb), f"{ext} still holds it")
            self.assertIn("size 400x300", pc("stats", out).stdout)

    def test_batch_sizes_each_picture_and_never_overwrites_an_output(self):
        tall = self.tmp / "tall.png"
        r = pc("run", FIGURE, tall, "image.imageRotation.90cw")
        self.assertEqual(r.returncode, 0, r.stdout)
        steps = self.tmp / "steps.txt"
        steps.write_text("fit 200x200\nlook sepia\n")
        r = pc("batch", steps, self.tmp / "out", FIGURE, tall, "--as", "jpg")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("2 saved, 0 failed, of 2", r.stdout)
        for name in ("figure.jpg", "tall.jpg"):
            self.assertIn("size 200x200", pc("stats", self.tmp / "out" / name).stdout)
        r = pc("batch", steps, self.tmp / "out", FIGURE)
        self.assertIn("figure.png", r.stdout)  # png by default: a new name, made
        r = pc("batch", steps, self.tmp / "out", FIGURE)
        self.assertIn("skipped figure.png", r.stdout)


def load_pc():
    """pc.py as a module, for the live commands' checks that run before the app is asked anything."""
    spec = importlib.util.spec_from_file_location("pc_under_test", PC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class RedactScrub(unittest.TestCase):
    """What redact can't see in a .pcraft refuses the save instead of keeping it (scrub_redacted)."""

    def pcraft(self, tmp: Path, doc: dict, extra: dict | None = None) -> Path:
        surface = {"tiles": [{"tx": 0, "ty": 0, "hash": "aa"}]}
        doc = {"layers": [{"id": 1, "content": {"kind": "raster", "surface": surface}}], "patterns": [],
               "metadata": {}, **doc}
        path = tmp / "r.pcraft"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("manifest.json", json.dumps({"document": doc, "thumbnail": "thumb.png"}))
            for name, blob in {"thumb.png": b"t", "tiles/aa.zst": b"a", "tiles/bb.zst": b"b",
                               "blobs/cc.zst": b"c", **(extra or {})}.items():
                z.writestr(name, blob)
        return path

    def scrub(self, path: Path) -> tuple[int, str]:
        """scrub_redacted(PATH)'s exit code, and what it printed and its notes."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                notes, code = load_pc().scrub_redacted(path), 0
            except SystemExit as e:
                notes, code = [], e.code
        return code, out.getvalue() + "\n".join(notes)

    def test_a_store_of_pixels_redact_does_not_know_refuses_the_save(self):
        with tempfile.TemporaryDirectory(dir=None if sys.platform == "win32" else "/tmp") as t:
            tmp = Path(t)
            for doc, extra, where in [
                    ({"timeline": {"frames": [{"surface": {"tiles": [{"hash": "bb"}]}}]}}, None,
                     "the document's timeline.frames[0].surface.tiles[0].hash"),
                    ({"layers": [{"id": 1, "content": {"kind": "raster", "surface": {"tiles": []}},
                                  "mask": {"surface": {"tiles": [{"hash": "bb"}]}}}]}, None,
                     "the document's layers[0].mask.surface.tiles[0].hash"),
                    ({}, {"preview/full.png": b"x"}, "preview/full.png in the .pcraft")]:
                path = self.pcraft(tmp, doc, extra)
                before = path.read_bytes()
                code, said = self.scrub(path)
                self.assertEqual(code, 1, said)
                self.assertIn(f"error: redact can't clear {where}: it can keep a copy of what redact hides, so "
                              "nothing was saved", said)
                self.assertEqual(path.read_bytes(), before)

    def test_after_a_redact_only_the_stores_from_before_it_are_refused(self):
        # Verifier of the third fix: a layer made after the redact (a caption's cache) refused the save
        with tempfile.TemporaryDirectory(dir=None if sys.platform == "win32" else "/tmp") as t:
            doc = {"layers": [{"id": 1, "content": {"kind": "raster", "surface": {"tiles": [{"hash": "aa"}]}}},
                              {"id": 2, "content": {"kind": "text", "cache": {"tiles": [{"hash": "bb"}]}}}]}
            self.assertEqual(self.scrub(self.pcraft(Path(t), doc))[0], 1)  # nothing known: refused
            pc_mod = load_pc()
            for suspect, code in (({"cc"}, 0), ({"bb"}, 1)):
                path = self.pcraft(Path(t), doc)
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    try:
                        pc_mod.scrub_redacted(path, suspect)
                        got = 0
                    except SystemExit as e:
                        got = e.code
                self.assertEqual(got, code, out.getvalue())

    def test_patterns_and_raw_psd_data_go_and_what_only_they_used(self):
        with tempfile.TemporaryDirectory(dir=None if sys.platform == "win32" else "/tmp") as t:
            path = self.pcraft(Path(t), {"patterns": [{"name": "Face", "surface": {"tiles": [{"hash": "bb"}]}}],
                                         "text_styles": {"psd_raw": "cc"}})
            code, said = self.scrub(path)
            self.assertEqual(code, 0, said)
            self.assertIn("dropped 1 pattern(s) (Face): a pattern can keep a copy of what redact hides", said)
            with zipfile.ZipFile(path) as z:
                doc = json.loads(z.read("manifest.json"))["document"]
                self.assertEqual(sorted(z.namelist()), ["manifest.json", "thumb.png", "tiles/aa.zst"])
            self.assertEqual(doc["patterns"], [])
            self.assertIsNone(doc["text_styles"]["psd_raw"])


class WordText(unittest.TestCase):
    """Review of the first fix: caption 9.90 became "9.9", true "True", null "None"."""

    def test_caption_and_place_names_are_kept_exactly_as_written(self):
        mod = load_pc()
        lite = sys.modules[mod.Problems.__module__]
        for line, field, want in [("caption 9.90", "text", "9.90"), ("caption true", "text", "true"),
                                  ("caption null", "text", "null"), ("caption 1e3 where=top", "text", "1e3"),
                                  ('caption "two  words"', "text", "two  words"),
                                  ("caption Price: 2.50 EUR", "text", "Price: 2.50 EUR"),
                                  (f"place {FIGURE} name=1.50", "name", "1.50"),
                                  (f"place {FIGURE} name=true", "name", "true"),
                                  ("caption HI font=1.0", "font", "1.0")]:
            chk = lite.Problems()
            steps = mod.Words((400, 300), None, chk).expand(mod.parse(line, chk))
            self.assertEqual(chk.items, [], line)
            got = [s["params"][field] for s in steps if field in s["params"]]
            self.assertEqual(got, [want], line)

    def test_every_word_setting_written_null_nan_or_infinite_is_reported_never_a_crash_or_dropped(self):
        # Verifier of the second fix: `border size=null`, `look warm strength=null` and `place F
        # margin=null` died with a TypeError; `fit width=null` vanished from the plan and `vignette
        # strength=null` reached the app; `fit nanx100` and `redact 1 1 inf 3` crashed in round()
        mod = load_pc()
        lite = sys.modules[mod.Problems.__module__]
        args = {"fit": "100x100", "look": "warm", "caption": "HI", "place": str(FIGURE), "vignette": "",
                "redact": "1 1 5 5", "border": "", "enhance": ""}

        def unusable(v):  # a None or a NaN/infinity anywhere in a step's params
            if isinstance(v, dict):
                return any(unusable(x) for x in v.values())
            if isinstance(v, list):
                return any(unusable(x) for x in v)
            return v is None or (isinstance(v, float) and not math.isfinite(v))

        lines = [" ".join(filter(None, [w, a, f"{k}={v}"])) for w, a in args.items()
                 for k in sorted(mod.WORD_PARAMS[w])
                 for v in ("null", "wide", "nan", "NaN", "inf", "Infinity", "1e999", "-1", "0", "true", "[1]", "{}")]
        lines += ["fit nanx100", "fit infx100", "fit 1e999x100", "redact nan 1 2 3", "redact 1 1 inf 3"]
        for line in lines:
            chk = lite.Problems()
            steps = mod.Words(None, None, chk).expand(mod.parse(line, chk))
            self.assertFalse(any(unusable(s["params"]) for s in steps), line)
            if line.endswith("=null") and line.rsplit(" ", 1)[1] not in ("name=null", "font=null"):
                self.assertTrue(chk.items, f"{line} passed")
        for line, msg in [("border size=null", "line 1: size=null: give size a value, or leave it out"),
                          ("fit width=null", "line 1: width=null: give width a value, or leave it out"),
                          ("vignette strength=null", "line 1: strength=null: give strength a value"),
                          ("fit nanx100", 'line 1: "nanx100" is not WxH'),
                          ("redact 1 1 inf 3", "line 1: give the area as X Y W H (pixels)")]:
            chk = lite.Problems()
            self.assertEqual(mod.Words(None, None, chk).expand(mod.parse(line, chk)), [], line)
            self.assertTrue(any(p.startswith(msg) for p in chk.items), (line, chk.items))


class LiveSaveGuards(unittest.TestCase):
    """Review of bdf27bd: live `save` passed no inputs, so it could overwrite the picture that
    `open` (or the app's own File > Open) loaded. Checked with a stand-in app: no window."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pc-test-", dir=None if sys.platform == "win32" else "/tmp"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.pc = load_pc()
        lite = sys.modules[self.pc.Problems.__module__]
        old = lite.REPLACE
        lite.REPLACE = True  # an input is refused even with --replace
        self.addCleanup(setattr, lite, "REPLACE", old)
        ctl = self.pc.CTL
        ctl.dir = self.tmp / "state"
        ctl.state, ctl.token_file = ctl.dir / "state.json", ctl.dir / "control.token"
        self.pc.HOME = self.tmp  # the stand-in app writes its copies here
        self.pic = self.tmp / "photo.png"
        shutil.copy(FIGURE, self.pic)
        self.calls, self.inspect_path, self.size, self.on_save, self.on_copy = [], None, None, None, None
        test = self

        class FakeLive:
            def call(self, method, params):
                test.calls.append(method)
                if method == "app.save" and test.on_save:
                    test.on_save(params["path"])
                if method == "file.saveACopy" and test.on_copy:
                    test.on_copy(params["path"])
                return None

            def step(self, name, params):
                if name != "document.inspect":
                    return self.call(name, params)
                test.calls.append(name)
                doc = {"path": test.inspect_path} if test.inspect_path else {}
                return {**doc, "width": test.size[0], "height": test.size[1]} if test.size else doc
        self.pc.Live = FakeLive

    def run_pc(self, fn, *args) -> str:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                fn(*args)
            except SystemExit:
                pass
        return buf.getvalue()

    def test_a_native_app_reads_any_path_but_its_one_write_root_stays_home(self):
        """Any install (2026-12-03): natively the tool lets every path through, so the app gets / as a read
        root too; the Flatpak sees only home and /tmp. The write root is home on both."""
        lite = sys.modules[self.pc.Problems.__module__]
        before = lite.CURRENT
        self.addCleanup(setattr, lite, "CURRENT", before)
        home = str(Path.home())
        for kind, extra in (("native", ["/"]), ("flatpak", [])):
            with mock.patch.dict(os.environ, fake_install(self.tmp, "photocraft", kind)):
                mod = load_pc()
                self.assertEqual(mod.APP.install.kind, kind)
                want = [a for r in [home, "/tmp", *extra] for a in ("--automation-read-root", r)]
                self.assertEqual(mod.read_roots(), want, kind)
                self.assertFalse(mod.in_write_root("/tmp/x.png"), kind)
                self.assertTrue(mod.in_write_root(Path.home() / "x.png"), kind)

    @unittest.skipIf(sys.platform == "win32", "Windows: the temp folder is inside your home folder there")

    def test_a_native_app_still_saves_outside_home_through_the_cache(self):
        """Natively lite's in_sandbox() says yes to every path, but the open app writes only in home (its
        write root): a save to /tmp goes to the cache first and is moved, as with the Flatpak."""
        asked = []
        self.on_save = lambda path: (asked.append(path), shutil.copy(self.pic, path))
        self.addCleanup(setattr, self.pc.APP, "_searched", False)
        out = self.tmp / "native.png"
        with mock.patch.dict(os.environ, fake_install(self.tmp, "photocraft", "native")):
            self.pc.APP._searched = False
            self.assertEqual(self.pc.APP.install.kind, "native")
            said = self.run_pc(self.pc.cmd_save, str(out))
        self.assertIn(f"saved {out}", said)
        self.assertEqual(sha(out), sha(self.pic))
        self.assertEqual(len(asked), 1)
        self.assertNotEqual(Path(asked[0]), out)
        self.assertEqual(Path(asked[0]).parent, self.pc.stage_folder() / "out")
        self.assertFalse(Path(asked[0]).exists())  # moved, not copied

    def test_save_never_overwrites_the_opened_picture(self):
        before = sha(self.pic)
        self.run_pc(self.pc.cmd_open, str(self.pic))
        for fn in (self.pc.cmd_save, self.pc.cmd_shot):
            said = self.run_pc(fn, str(self.pic))
            self.assertIn("is one of the input files: pick a new name, inputs are never overwritten", said)
        self.assertNotIn("app.save", self.calls)
        self.assertNotIn("ui.screenshot", self.calls)
        self.assertEqual(sha(self.pic), before)

    def test_save_never_overwrites_the_picture_the_app_says_is_open(self):
        self.inspect_path = str(self.pic)  # opened in the app's window, not through the tool
        said = self.run_pc(self.pc.cmd_save, str(self.pic))
        self.assertIn("inputs are never overwritten", said)
        self.assertNotIn("app.save", self.calls)


    @unittest.skipUnless(have_app(), SKIP)
    def test_live_save_of_a_redacted_pcraft_drops_the_exif_thumbnail(self):
        # the same hole through the open app: `do redact`, then `save x.pcraft`
        photo = self.tmp / "photo.jpg"
        plain = self.tmp / "plain.jpg"
        self.assertEqual(pc("export", FIGURE, plain).returncode, 0)
        photo.write_bytes(with_exif_thumbnail(plain.read_bytes(), b"THUMBNAIL-OF-THE-FACE" * 20))
        made = self.tmp / "made.pcraft"  # what the app would write: the photo, EXIF and all
        self.assertEqual(pc("run", photo, made, "look bw").returncode, 0)
        self.assertIsNotNone(pcraft_metadata(made)[0]["exif"])
        self.size = (400, 300)
        self.on_save = lambda path: shutil.copy(made, path)
        said = self.run_pc(self.pc.cmd_do, ["redact 240 140 60 60"])
        self.assertNotIn("FAILED", said)
        out = self.tmp / "out.pcraft"
        said = self.run_pc(self.pc.cmd_save, str(out))
        self.assertIn("app.save", self.calls)
        self.assertIn("dropped the picture's metadata", said)
        self.assertIsNone(pcraft_metadata(out)[0]["exif"])

    @unittest.skipUnless(have_app(), SKIP)
    def test_live_caption_after_a_redact_is_saved_and_undo_after_it_is_refused(self):
        # Verifier of the third fix, through the open app: `do redact`, `do caption`, `save x.png`
        # was refused for the caption's own cache, and `do edit.undo` after the redact put the face back
        at, made = self.tmp / "at.pcraft", self.tmp / "made.pcraft"  # the app's copy at the redact; at the save
        self.assertEqual(pc("run", FIGURE, at, "redact 240 140 60 60").returncode, 0)
        self.assertEqual(pc("run", FIGURE, made, "redact 240 140 60 60\ncaption HELLO").returncode, 0)
        self.size, self.inspect_path = (400, 300), str(FIGURE)
        self.on_copy = lambda path: shutil.copy(at, path)
        self.on_save = lambda path: shutil.copy(made, path)
        self.assertNotIn("FAILED", self.run_pc(self.pc.cmd_do, ["redact 240 140 60 60"]))
        self.assertIn("file.saveACopy", self.calls)
        said = self.run_pc(self.pc.cmd_do, ["edit.undo"])
        self.assertIn('line 1: "edit.undo" after a redact can bring back what it hides', said)
        out = self.tmp / "out.png"
        said = self.run_pc(self.pc.cmd_save, str(out))
        self.assertIn(f"saved {out}", said)
        self.assertNotEqual(pc("probe", out, "250,160").stdout, pc("probe", FIGURE, "250,160").stdout)
        undone = self.tmp / "undone.pcraft"  # as if the app had undone it all (its own window's Undo)
        self.assertEqual(pc("export", FIGURE, undone).returncode, 0)
        self.on_save = lambda path: shutil.copy(undone, path)
        said = self.run_pc(self.pc.cmd_save, str(self.tmp / "undone.png"))
        self.assertIn("shows the original picture again after the redact, so nothing was saved", said)
        self.assertFalse((self.tmp / "undone.png").exists())

    @unittest.skipUnless(have_app(), SKIP)
    def test_live_save_of_a_redacted_flat_picture_drops_the_thumbnails(self):
        # the flat formats through the open app: `do redact`, then `save x.jpg`; the stand-in app
        # saves as PhotoCraft does, carrying the photo's EXIF and XMP into the format asked for
        plain, thumb = self.tmp / "plain.jpg", self.tmp / "thumb.jpg"
        self.assertEqual(pc("export", FIGURE, plain).returncode, 0)
        self.assertEqual(pc("run", FIGURE, thumb, "fit 80x60").returncode, 0)
        photo = self.tmp / "photo.jpg"
        photo.write_bytes(with_xmp_thumbnail(with_exif_thumbnail(plain.read_bytes(), thumb.read_bytes()),
                                             thumb.read_bytes()))
        self.size = (400, 300)
        self.on_save = lambda path: cli("convert", photo, path)
        self.assertNotIn("FAILED", self.run_pc(self.pc.cmd_do, ["redact 240 140 60 60"]))
        out = self.tmp / "out.jpg"
        said = self.run_pc(self.pc.cmd_save, str(out))
        self.assertIn("dropped the picture's metadata", said)
        self.assertIn(f"saved {out}", said)
        self.assertIsNone(holds_thumbnail(out.read_bytes(), thumb.read_bytes()))


@unittest.skipUnless(have_app() and os.environ.get("PC_LIVE") == "1", "set PC_LIVE=1 (opens a window)")
class Live(unittest.TestCase):
    """One app, one walk through every live command. Uses its own state folder."""

    def test_start_open_do_layers_shot_save_quit(self):
        tmp = Path(tempfile.mkdtemp(prefix="pc-live-", dir=None if sys.platform == "win32" else "/tmp"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        env = {**os.environ, "PHOTOCRAFT_LITE_STATE": str(tmp / "state")}  # never the user's open app
        try:
            r = pc("start", "--port", LIVE_PORT, env=env)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertEqual(pc("open", FIGURE, env=env).returncode, 0)
            r = pc("do", DEMO, env=env)
            self.assertEqual(r.returncode, 0, r.stdout)
            layers = pc("layers", env=env).stdout
            for name in ("Caption", "Recolor", "Painterly", "Glow", "Subject", "Clouds", "Sky"):
                self.assertIn(name, layers)
            self.assertEqual(pc("shot", tmp / "shot.png", env=env).returncode, 0)
            self.assertTrue((tmp / "shot.png").exists())
            self.assertEqual(pc("save", tmp / "live.png", env=env).returncode, 0)
            self.assertIn("size 800x600", pc("stats", tmp / "live.png").stdout)
            r = pc("do", "no.such.command", env=env)  # checked before it reaches the app
            self.assertEqual(r.returncode, 1)
            self.assertIn('line 1: no command "no.such.command"', r.stdout)
            r = pc("do", "layer.select", "name=Nope", env=env)  # one step as key=value; fails in the app
            self.assertEqual(r.returncode, 1)
            self.assertIn("FAILED at line 1", r.stdout)
        finally:
            pc("quit", env=env)


if __name__ == "__main__":
    unittest.main()
