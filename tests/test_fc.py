"""Tests for filmcraft-lite's fc.py, against the real FilmCraft (any install).

    python3 -m unittest tests.test_fc                    headless tests (no window)
    FC_LIVE=1 python3 -m unittest tests.test_fc          also the live-app test (opens a window)

Skipped entirely when FilmCraft isn't installed (the tool's own finder: Flatpak, AppImage, package...).
Fixtures (original, generated): colors.mp4 is 4 s at 320x180, 30 fps, one colour per second
(red #d02121, green #209f40, blue #2150cf, yellow #dfc020) over a 440 Hz tone; tone.mp3 is
8 s of 660 Hz; figure.png is the 400x300 drawing on grey #e0e0e0 from the PhotoCraft tests.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from installs import have_app, needs_app  # noqa: E402  (any install of the app, the tools' own finder)

ROOT = Path(__file__).resolve().parent.parent
FC = ROOT / "filmcraft-lite" / "scripts" / "fc.py"
FIXTURES = ROOT / "tests" / "fixtures"
COLORS = FIXTURES / "colors.mp4"
TONE = FIXTURES / "tone.mp3"
FIGURE = FIXTURES / "figure.png"
LIVE_PORT = 7898
RED, GREEN, BLUE, YELLOW = "#d02121", "#209f40", "#2150cf", "#dfc020"




def fc(*args, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(FC), *map(str, args)], capture_output=True, text=True,
                          timeout=900, env={**os.environ, **(env or {})})


def near(a: str, b: str, tol: int = 12) -> bool:
    return all(abs(int(a[i:i + 2], 16) - int(b[i:i + 2], 16)) <= tol for i in (1, 3, 5))


def look(path, *times) -> list[dict]:
    """Each frame: {"bright": percent, "avg": hex, "grid": [[hex x3] x3]}."""
    r = fc("look", path, *times)
    assert r.returncode == 0, r.stdout
    lines, frames = r.stdout.splitlines(), []
    for i in range(0, len(lines), 4):
        head = lines[i].split()
        frames.append({"bright": int(head[3].rstrip("%,")), "avg": head[6],
                       "grid": [lines[i + k].split() for k in (1, 2, 3)]})
    return frames


def pixels(path, t, tmp: Path):
    """Every pixel of the frame at t: (width, height, [(r, g, b), ...]), decoded by fc.py's own PNG reader."""
    r = fc("frame", path, t, tmp / "frame.png")
    assert r.returncode == 0, r.stdout
    spec = importlib.util.spec_from_file_location("fc", FC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.decode_png((tmp / "frame.png").read_bytes())


@needs_app("filmcraft")
class Headless(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fc-test-", dir=None if sys.platform == "win32" else "/tmp"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def make(self, plan: str, name: str = "out.mp4") -> Path:
        """Write the plan (lines, or a JSON object) to a file and make it."""
        (self.tmp / "plan.txt").write_text(plan)
        out = self.tmp / name
        r = fc("make", self.tmp / "plan.txt", out)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertTrue(out.exists())
        return out

    def test_help_lists_every_command(self):
        out = fc("help").stdout
        for word in ("info", "look", "frame", "sheet", "scenes", "make", "export", "effects", "looks", "voices",
                     "fonts", "find", "params", "start", "show", "clips", "do", "shot", "save", "quit"):
            self.assertIn(f"  {word}", out)

    def test_info_tells_video_sound_and_picture_apart(self):
        self.assertIn("video, 4 s, 320x180, 30 fps, sound AAC", fc("info", COLORS).stdout)
        self.assertIn("sound only, 8 s", fc("info", TONE).stdout)
        self.assertIn("picture, 400x300", fc("info", FIGURE).stdout)

    def test_look_reads_each_second_and_refuses_times_outside(self):
        frames = look(COLORS, 0.5, 1.5, 2.5, 3.5)
        for f, want in zip(frames, (RED, GREEN, BLUE, YELLOW)):
            self.assertTrue(near(f["avg"], want), f"{f['avg']} != {want}")
        r = fc("look", COLORS, 9)
        self.assertEqual(r.returncode, 1)
        self.assertIn("outside the video (0 to 4 s)", r.stdout)

    def test_a_cut_keeps_only_the_part_asked_for(self):
        out = self.make(f"clip {COLORS} from=1 to=3")
        self.assertIn("video, 2 s, 320x180", fc("info", out).stdout)
        green, blue = look(out, 0.5, 1.5)
        self.assertTrue(near(green["avg"], GREEN), green)
        self.assertTrue(near(blue["avg"], BLUE), blue)

    def test_a_one_line_plan_and_minutes(self):
        out = self.tmp / "inline.mp4"
        r = fc("make", f"clip {COLORS} from=0:01 to=0:02.5", out)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("video, 1.5 s", fc("info", out).stdout)

    def test_clips_play_in_order_and_pictures_take_seconds(self):
        out = self.make(f"# yellow, then the drawing\n"
                        f"clip {COLORS} from=3 to=4\n"
                        f"- clip {FIGURE} seconds=1 fit=fill\n")
        self.assertIn("video, 2 s", fc("info", out).stdout)
        yellow, figure = look(out, 0.5, 1.5)
        self.assertTrue(near(yellow["avg"], YELLOW), yellow)
        self.assertTrue(near(figure["grid"][0][0], "#e0e0e0"), figure)  # the figure's grey corner

    def test_speed_200_halves_the_length(self):
        out = self.make(f"clip {COLORS} speed=200")
        self.assertIn("video, 2 s", fc("info", out).stdout)
        self.assertTrue(near(look(out, 0.75)[0]["avg"], GREEN))  # 1.5 s of the source

    def test_fade_starts_black_and_dissolve_mixes_neighbours(self):
        # Red then yellow; at the cut the dissolve mixes red's tail (green) with yellow's head (blue).
        out = self.make(f"clip {COLORS} from=0 to=1.5\nclip {COLORS} from=3 to=4\ndissolve 0.5\nfade 0.5")
        self.assertIn("video, 2.5 s", fc("info", out).stdout)
        start, red, cut, yellow = look(out, 0, 0.8, 1.5, 1.9)
        self.assertLess(start["bright"], 3)
        self.assertTrue(near(red["avg"], RED), red)
        self.assertTrue(near(yellow["avg"], YELLOW), yellow)
        self.assertFalse(any(near(cut["avg"], c) for c in (RED, GREEN, BLUE, YELLOW)), cut)

    def test_text_lands_at_the_bottom(self):
        out = self.make(f'clip {COLORS} from=0 to=1\ntext "HI THERE" at=0 for=1 where=bottom size=40')
        f = look(out, 0.5)[0]
        self.assertTrue(near(f["grid"][0][1], RED), f)          # top: untouched
        self.assertFalse(near(f["grid"][2][1], RED), f)         # bottom: the white text

    def test_text_too_wide_for_the_picture_is_shrunk_and_said(self):
        (self.tmp / "plan.txt").write_text(f"clip {COLORS} to=1\ntext A CAPTION FAR TOO WIDE FOR THIS at=0 size=40")
        r = fc("make", self.tmp / "plan.txt", self.tmp / "wide.mp4")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("(size 40 was wider than the picture: made it", r.stdout)
        w, h, px = pixels(self.tmp / "wide.mp4", 0.5, self.tmp)
        edges = [px[y * w + x] for y in range(h * 2 // 3, h) for x in (0, 1, 2, w - 3, w - 2, w - 1)]
        self.assertTrue(all(near("#%02x%02x%02x" % p, RED) for p in edges), "text touches the edge")

    def test_music_plays_under_a_muted_clip_and_is_cut_to_length(self):
        out = self.make(f"clip {COLORS} mute=true\nmusic {TONE} from=2 volume=-6")
        self.assertIn("video, 4 s", fc("info", out).stdout)
        self.assertIn("sound AAC", fc("info", out).stdout)

    def test_fill_makes_a_vertical_video_without_bars(self):
        out = self.make(f"size 180x320\nclip {COLORS} to=1 fit=fill")
        self.assertIn("180x320", fc("info", out).stdout)
        f = look(out, 0.5)[0]
        self.assertTrue(near(f["grid"][0][1], RED), f)
        bars = self.make(f"size 180x320\nclip {COLORS} to=1", "bars.mp4")
        self.assertLess(look(bars, 0.5)[0]["bright"], 10)

    def test_steps_reach_clips_by_name_as_json_or_key_value(self):
        out = self.make(f"clip {COLORS} from=0 to=1\n"
                        'step effects.apply {"clips": ["$clip1"], "effect": "Black & White"}\n'
                        'step clip.audioGain clips=["$audio1"] mode=set db=-3')
        avg = look(out, 0.5)[0]["avg"]
        self.assertTrue(avg[1:3] == avg[3:5] == avg[5:7], avg)

    def test_a_json_plan_works_too(self):
        out = self.make(json.dumps({"clips": [{"file": str(COLORS), "from": 2, "to": 3}],
                                    "steps": [["effects.apply", {"clips": ["$clip1"], "effect": "Black & White"}]]}))
        self.assertIn("video, 1 s", fc("info", out).stdout)

    def test_gif_mp3_project_and_export(self):
        plan = f"clip {COLORS} from=1 to=3"
        self.assertIn("320x180", fc("info", self.make(plan, "out.gif")).stdout)
        self.assertIn("sound only", fc("info", self.make(plan, "out.mp3")).stdout)
        proj = self.make(plan, "out.fcproj")
        self.assertRegex(fc("info", proj).stdout, r"V1 clip \d+: colors.mp4  0-2 s")
        r = fc("export", proj, self.tmp / "again.mp4")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("video, 2 s", fc("info", self.tmp / "again.mp4").stdout)
        r = fc("frame", proj, 0.5, self.tmp / "f.png")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual((self.tmp / "f.png").read_bytes()[:4], b"\x89PNG")

    def test_every_mistake_is_reported_at_once_and_nothing_runs(self):
        out = self.tmp / "bad.mp4"
        (self.tmp / "bad.txt").write_text("\n".join([
            f"clip {COLORS} form=1 to=9",
            f"clip {FIGURE} from=1",
            f"clip {TONE}",
            f"text Hi colour=#ff0000 where=left",
            "step export path=out.mp4",
            'step effects.apply {"clips": ["$clip9"], "efect": "Black & White"}',
            'step clip.audioGain {"clips": ["$audio1"], "db": -3',
            "dissolv 0.5",
        ]))
        r = fc("make", self.tmp / "bad.txt", out)
        self.assertEqual(r.returncode, 1)
        for msg in ['line 1: unknown setting "form"; did you mean "from"?',
                    "line 1: to 9 is past the end of colors.mp4 (4 s)",
                    "line 2: a picture has no from/to",
                    "line 3: tone.mp3 is sound only: use it as music",
                    'line 4: unknown setting "colour"; did you mean "color"?',
                    "line 4: where must be one of: top, middle, bottom",
                    'line 5: no command "export"; the name you give make',
                    'line 6: effects.apply has no parameter "efect"; did you mean "effect"?',
                    "line 6: $clip9 is not a name here",
                    "line 7: the step's {...} is not valid JSON",
                    'line 8: "dissolv" is not a plan word; did you mean "dissolve"?',
                    "FAILED: 11 problem(s)", "nothing was saved", "Never write code to repair a plan"]:
            self.assertIn(msg, r.stdout)
        self.assertFalse(out.exists())
        r = fc("make", '{"clips": [{"file": "a.mp4"}', out)  # a JSON plan missing its last bracket
        self.assertEqual(r.returncode, 1)
        self.assertIn("not valid JSON (line 1, column", r.stdout)

    def test_steps_that_write_files_are_refused_and_nothing_runs(self):
        out, side = self.tmp / "out.mp4", self.tmp / "side.fcproj"
        (self.tmp / "steps.txt").write_text("\n".join([
            f"clip {COLORS} to=1",
            f"step file.saveAs path={side}",                                  # a writer by its name
            f"step export.queue.add path={self.tmp / 'q.mp4'} start=true",    # reads as "add", still writes
            f"step markers.exportCsv path={self.tmp / 'm.csv'}",
            "step tts.preview text=hi path=narration",                        # a file param, any spelling
            "step media.makeOffline deleteFiles=true",                        # deletes media on disk
            'step effects.apply {"clips": ["$clip1"], "effect": "Black & White"}',  # fine
        ]))
        r = fc("make", self.tmp / "steps.txt", out)
        self.assertEqual(r.returncode, 1, r.stdout)
        for msg in ['line 2: leave out "file.saveAs": it writes files (its name says "saveAs"); only OUT is saved, '
                    "and no other file is changed",
                    'line 3: leave out "export.queue.add": it queues an export to a file (start=true writes it)',
                    'line 4: leave out "markers.exportCsv": it writes files',
                    'line 5: leave out "tts.preview": path=narration is where it writes a file',
                    'line 6: leave out "media.makeOffline": deleteFiles=true deletes the media files on disk',
                    "FAILED: 5 problem(s)", "nothing was saved"]:
            self.assertIn(msg, r.stdout)
        self.assertNotIn("line 7", r.stdout)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["steps.txt"])
        # a file a reading step names is an input: never OUT, even with --replace
        shutil.copy(COLORS, out)
        r = fc("make", f"clip {COLORS} to=1\nstep graphics.newFromFile path={out}", out, "--replace")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("is one of the input files: pick a new name, inputs are never overwritten", r.stdout)
        self.assertEqual(out.read_bytes(), COLORS.read_bytes())

    def test_never_overwrites_an_input_and_refuses_mkv(self):
        copy = self.tmp / "in.mp4"
        shutil.copy(COLORS, copy)
        r = fc("make", f"clip {copy}", copy)
        self.assertEqual(r.returncode, 1)
        self.assertIn("never overwritten", r.stdout)
        self.assertEqual(copy.read_bytes(), COLORS.read_bytes())
        r = fc("make", f"clip {COLORS}", self.tmp / "x.mkv")
        self.assertEqual(r.returncode, 1)
        self.assertIn("can't save .mkv", r.stdout)
        self.assertEqual(list(self.tmp.glob("*x.mkv*")), [])

    def test_an_existing_out_needs_replace_and_an_input_never_gets_it(self):
        out, plan = self.tmp / "out.mp4", f"clip {COLORS} to=1"
        out.write_bytes(b"the user's video")
        for args in (("make", plan, out), ("frame", COLORS, 0.5, out), ("sheet", COLORS, out)):
            if args[0] != "make":
                out = out.with_suffix(".png")
                out.write_bytes(b"the user's picture")
                args = (*args[:-1], out)
            before = out.read_bytes()
            r = fc(*args)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn(f"{out} already exists: pick a new name (or add --replace to replace it)", r.stdout)
            self.assertEqual(out.read_bytes(), before)
        r = fc("make", plan, "--replace", self.tmp / "out.mp4")  # --replace goes anywhere on the line
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("video, 1 s", fc("info", self.tmp / "out.mp4").stdout)
        r = fc("--replace", "frame", COLORS, 0.5, out)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(out.read_bytes()[:4], b"\x89PNG")
        copy = self.tmp / "in.mp4"
        shutil.copy(COLORS, copy)
        r = fc("make", f"clip {copy}", copy, "--replace")  # an input stays refused, even with --replace
        self.assertEqual(r.returncode, 1)
        self.assertIn("is one of the input files: pick a new name, inputs are never overwritten", r.stdout)
        self.assertEqual(copy.read_bytes(), COLORS.read_bytes())

    def test_export_and_frame_never_overwrite_the_projects_own_footage(self):
        src, pic = self.tmp / "src.mp4", self.tmp / "pic.png"
        shutil.copy(COLORS, src)
        shutil.copy(FIGURE, pic)
        (self.tmp / "sub").mkdir()
        proj = self.make(f"clip {src} to=1\nclip {pic} seconds=1", "sub/p.fcproj")  # stored as ../src.mp4
        for args in (("export", proj, src), ("export", proj, src, "--replace"), ("frame", proj, 0.5, pic, "--replace")):
            r = fc(*args)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("is one of the input files: pick a new name, inputs are never overwritten", r.stdout)
        self.assertEqual(src.read_bytes(), COLORS.read_bytes())
        self.assertEqual(pic.read_bytes(), FIGURE.read_bytes())
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["pic.png", "plan.txt", "src.mp4", "sub"])
        again = self.tmp / "again.mp4"
        again.write_bytes(b"older")
        r = fc("export", proj, again)
        self.assertEqual(r.returncode, 1)
        self.assertIn("already exists", r.stdout)
        r = fc("export", proj, again, "--replace")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("video, 2 s", fc("info", again).stdout)

    def test_reverse_then_freeze_the_last_frame(self):
        out = self.make(f"clip {COLORS} reverse=true freeze=1")
        self.assertRegex(fc("info", out).stdout, r"video, (4.9\d|5) s")
        first, last, held = look(out, 0.5, 3.5, 4.6)
        self.assertTrue(near(first["avg"], YELLOW), first)   # reversed: the end comes first
        self.assertTrue(near(last["avg"], RED), last)
        self.assertTrue(near(held["avg"], RED), held)       # the frozen last frame

    def test_zoom_animates_from_bars_to_full_frame(self):
        out = self.make(f"size 180x320\nclip {COLORS} to=1 zoom=100-320")
        start, end = look(out, 0.02, 0.97)
        self.assertLess(int(start["grid"][0][1][1:3], 16), 20, start)   # black bar above the picture
        self.assertTrue(near(end["grid"][0][1], RED), end)               # zoomed in: no bar

    def test_fit_blur_fills_the_bars_with_a_darker_copy(self):
        out = self.make(f"size 180x320\nclip {COLORS} to=1 fit=blur")
        f = look(out, 0.5)[0]
        self.assertTrue(near(f["grid"][1][1], RED), f)
        top = f["grid"][0][1]
        self.assertGreater(int(top[1:3], 16), 60, f)                     # not a black bar...
        self.assertFalse(near(top, RED), f)                              # ...a darkened copy

    def test_named_transition_after_one_clip(self):
        out = self.make(f"clip {COLORS} from=0 to=1\nclip {COLORS} from=3 to=4\ntransition Dip to White after=1 for=0.6")
        self.assertGreater(look(out, 1.0)[0]["bright"], 85)

    def test_effect_on_one_clip_animated_and_grade(self):
        out = self.make(f"clip {COLORS} from=0 to=1\nclip {COLORS} from=2 to=3\n"
                        "effect Brightness & Contrast on=1 brightness=0--100\ngrade bw on=2")
        early, late, mono = look(out, 0.05, 0.95, 1.5)
        self.assertTrue(near(early["avg"], RED), early)
        self.assertLess(late["bright"], early["bright"] - 5, late)       # darker by the end of clip 1
        self.assertTrue(mono["avg"][1:3] == mono["avg"][3:5] == mono["avg"][5:7], mono)  # bw: grey

    def test_effect_in_an_area_and_outside_it(self):
        grey = lambda c: max(int(c[i:i + 2], 16) for i in (1, 3, 5)) - min(int(c[i:i + 2], 16) for i in (1, 3, 5)) < 16  # noqa: E731,E501
        inside = look(self.make(f"clip {COLORS} to=1\neffect Black & White area=80,45,160,90"), 0.5)[0]
        self.assertTrue(grey(inside["grid"][1][1]), inside)
        self.assertTrue(near(inside["grid"][0][0], RED), inside)
        outside = look(self.make(f"clip {COLORS} to=1\neffect Black & White area=80,45,160,90 invert=true",
                                 "inv.mp4"), 0.5)[0]
        self.assertTrue(near(outside["grid"][1][1], RED), outside)
        self.assertTrue(grey(outside["grid"][0][0]), outside)

    def test_overlay_in_a_corner_and_a_green_key(self):
        out = self.make(f"clip {COLORS} from=0 to=1\n"
                        f"overlay {COLORS} from=2 to=3 where=bottom-right size=40\n"
                        f"overlay {COLORS} from=1 to=2 where=full key=green")
        f = look(out, 0.5)[0]
        self.assertTrue(near(f["grid"][0][0], RED), f)                    # the green full overlay is keyed out
        corner = f["grid"][2][2]
        self.assertGreater(int(corner[5:7], 16), int(corner[1:3], 16) + 60, f)  # the blue picture-in-picture

    def test_voice_subtitles_ducking_and_mov(self):
        srt = self.tmp / "s.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nSUBTITLE\n")
        plan = (f"clip {COLORS} to=2 mute=true\nmusic {TONE} duck=true\nvoice Hello there at=0.2\n"
                f"subtitles {srt} size=60\nloudness -16")
        (self.tmp / "plan.txt").write_text(plan)
        r = fc("make", self.tmp / "plan.txt", self.tmp / "v.mov")
        self.assertEqual(r.returncode, 0, r.stdout)
        for msg in ("voice basic-female 'Hello there'", "music ducked under speech", "1 subtitle(s), burned"):
            self.assertIn(msg, r.stdout)
        self.assertIn("video, 2 s, 320x180", fc("info", self.tmp / "v.mov").stdout)
        w, h, px = pixels(self.tmp / "v.mov", 0.5, self.tmp)
        white = lambda rows: sum(1 for y in rows for x in range(w) if min(px[y * w + x]) > 200)  # noqa: E731
        self.assertGreater(white(range(h * 2 // 3, h)), 50)             # the subtitle at the bottom
        self.assertEqual(white(range(0, h // 3)), 0)

    def test_new_words_report_every_mistake(self):
        (self.tmp / "bad.txt").write_text("\n".join([
            f"clip {COLORS} to=2 zoom=big fit=blurry",
            "effect Gausian Blur on=5",
            "effect Gaussian Blur blurines=20",
            "transition flashh after=3",
            "grade warmish",
            f"overlay {COLORS} where=upper-left key=purple",
            "voice hello voice=robot",
            "text hi in=spinny font=Comic Sans",
        ]))
        r = fc("make", self.tmp / "bad.txt", self.tmp / "bad.mp4")
        self.assertEqual(r.returncode, 1)
        for msg in ['line 1: fit must be one of: fit, fill, blur, none (not "blurry"); did you mean "blur"?',
                    "line 1: zoom must be a number or FROM-TO",
                    "line 2: on=5: the plan has 1 clip line(s)",
                    'line 2: no effect "Gausian Blur"; did you mean "Gaussian Blur"?',
                    'line 3: Gaussian Blur has no setting "blurines"; did you mean "blurriness"?',
                    'line 4: no transition "flashh"; did you mean "Flash"?',
                    'line 5: no look "warmish"; did you mean "warm"?',
                    'line 6: where must be one of: top-left',
                    "line 6: key must be green, blue, black, white",
                    'line 7: no voice "robot"',
                    'line 8: "in=spinny..." is in the middle of the line',
                    "line 4: a transition goes between two clips, and the plan has one",
                    "FAILED: 12 problem(s)"]:
            self.assertIn(msg, r.stdout)

    def test_scenes_and_sheet(self):
        r = fc("scenes", COLORS)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("4 shot(s) from 0 to 4 s", r.stdout)
        self.assertIn("2: 1-2 s (1 s)", r.stdout)
        r = fc("sheet", COLORS, self.tmp / "sheet.png", 8)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("row 1: 0.25 s, 0.75 s, 1.25 s, 1.75 s", r.stdout)
        self.assertEqual((self.tmp / "sheet.png").read_bytes()[:4], b"\x89PNG")

    def test_lookups(self):
        r = fc("effects", "gaussian blur")
        self.assertIn("blurriness: number 0 to 3000 (FROM-TO animates it)", r.stdout)
        self.assertIn("warm (Golden Dusk)", fc("looks").stdout)
        self.assertIn("basic-male", fc("voices").stdout)
        self.assertEqual(fc("fonts").returncode, 0)
        self.assertIn("Cross Dissolve  (video transition", fc("effects", "dissolve").stdout)
        self.assertIn("timeline.razor", fc("find", "razor").stdout)
        r = fc("params", "no.such.command")
        self.assertEqual(r.returncode, 1)
        self.assertIn("fc.py find", r.stdout)


FAKE_MCP = r"""
import json, sys, time
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m:
        continue
    if m["method"] == "initialize":
        sys.stderr.write("a log line the app writes\n" * 20000)  # 520 KB: far more than a pipe holds
        sys.stderr.flush()
        print("FilmCraft headless starting", flush=True)           # not JSON-RPC: log noise
        print(json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {}}), flush=True)
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {}}), flush=True)
        continue
    cmd = m["params"]["arguments"]["id"]
    if cmd == "slow":
        time.sleep(120)
    if cmd == "die":
        sys.stderr.write("boom: out of memory\n")
        sys.exit(3)
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"content": [
        {"type": "text", "text": json.dumps({"ok": cmd})}]}}), flush=True)
"""

CLIENT = r"""
import importlib.util, sys
spec = importlib.util.spec_from_file_location("fc", sys.argv[1])
fc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fc)
eng = fc.Headless([sys.executable, sys.argv[2]])  # the stand-in server, not FilmCraft
print("ping", eng.run("ping"))
eng.timeout = 2
eng.run(sys.argv[3])
print("not reached")  # (the last call answered)
"""


class HeadlessClient(unittest.TestCase):
    """fc.py's own MCP client against a fake server (no FilmCraft needed): a chatty stderr, log lines and
    notifications on stdout, a call that never answers, a server that dies."""

    def client(self, then: str) -> subprocess.CompletedProcess:
        tmp = Path(tempfile.mkdtemp(prefix="fc-mcp-", dir=None if sys.platform == "win32" else "/tmp"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        (tmp / "server.py").write_text(FAKE_MCP)
        (tmp / "client.py").write_text(CLIENT)
        try:
            return subprocess.run([sys.executable, tmp / "client.py", FC, tmp / "server.py", then],
                                  capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            self.fail(f"the client hung on {then!r} (a full stderr pipe, or no timeout)")

    def test_a_chatty_app_with_log_lines_never_hangs(self):
        r = self.client("ping")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["ping {'ok': 'ping'}", "not reached"], r.stdout)

    def test_a_call_with_no_answer_stops_the_app_and_says_so(self):
        r = self.client("slow")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("error: FilmCraft gave no answer to slow in 2 s, so it was stopped and nothing more was "
                      "done: try a shorter video or fewer steps", r.stdout)
        self.assertNotIn("not reached", r.stdout)

    def test_a_server_that_dies_is_named_with_its_last_words(self):
        r = self.client("die")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("error: filmcraft-cli stopped: boom: out of memory; its last output: "
                      "FilmCraft headless starting", r.stdout)


def free_port() -> int:
    import socket
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        return sk.getsockname()[1]


class NativeInstall(unittest.TestCase):
    """FilmCraft installed natively (2026-12-03: the tools run any install, not only the Flatpak), with a
    fake app (tests/fake_native_app.py): no app needed, no window."""

    def setUp(self):
        import fake_native_app
        self.tmp = Path(tempfile.mkdtemp(prefix="fc-native-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = {**fake_native_app.install(self.tmp, "filmcraft"), "FILMCRAFT_LITE_STATE": str(self.tmp / "state")}

    def test_start_runs_the_app_itself_with_its_token_in_the_environment_and_quit_closes_it(self):
        import fake_native_app
        port = free_port()
        r = fc("start", "--port", port, env=self.env)
        self.addCleanup(fc, "quit", env=self.env)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn(f"FilmCraft is running, remote control on port {port}", r.stdout)
        rec = json.loads((self.tmp / "record.json").read_text())
        self.assertEqual(rec["argv"][1:], ["--control", str(port), "--empty", "--no-recover"])  # no flatpak
        token = (self.tmp / "state" / "control.token").read_text()
        self.assertEqual(rec["env"]["FILMCRAFT_CONTROL_TOKEN"], token)
        self.assertEqual(fc("quit", env=self.env).stdout.strip(), "FilmCraft closed")
        for _ in range(50):
            if not fake_native_app.running(rec["pid"]):
                break
            time.sleep(0.1)
        self.assertFalse(fake_native_app.running(rec["pid"]))

    @unittest.skipIf(sys.platform == "win32", "Windows: POSIX paths (/usr, /etc) aren't absolute there")

    def test_only_the_flatpak_keeps_files_in_home_and_tmp(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1])\nimport fc\n"
                "print(fc.out_path('/usr/x.mp4'))\nprint(fc.resolve('/etc/passwd', fc.Path.cwd(), 'clip'))\n")
        run = lambda env: subprocess.run([sys.executable, "-c", code, str(FC.parent)], capture_output=True,  # noqa: E731
                                         text=True, timeout=60, env=env)
        r = run(self.env)  # native: wherever you can
        self.assertEqual(r.stdout.split(), ["/usr/x.mp4", "/etc/passwd"], r.stdout + r.stderr)
        r = run({**self.env, "FILMCRAFT_LITE_INSTALL": "flatpak"})  # the Flatpak (or none found): home and /tmp
        self.assertEqual(r.returncode, 1)
        self.assertIn("error: /usr is outside your home folder and /tmp, where FilmCraft can't write", r.stdout)


@unittest.skipUnless(have_app("filmcraft") and os.environ.get("FC_LIVE") == "1", "set FC_LIVE=1 (opens a window)")
class Live(unittest.TestCase):
    """One app, one walk through every live command."""

    def test_start_show_do_shot_save_quit(self):
        tmp = Path(tempfile.mkdtemp(prefix="fc-live-", dir=None if sys.platform == "win32" else "/tmp"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        env = {"FILMCRAFT_LITE_STATE": str(tmp / "state")}  # its own app: never the user's open FilmCraft
        fc = lambda *a: globals()["fc"](*a, env=env)  # noqa: E731
        plan = f"clip {COLORS} from=1 to=3\ntext LIVE at=0 for=1"
        try:
            r = fc("start", "--port", LIVE_PORT)
            self.assertEqual(r.returncode, 0, r.stdout)
            r = fc("show", plan)
            self.assertEqual(r.returncode, 0, r.stdout)
            r = fc("show", plan)  # a second build starts over in a new project
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("ok  timeline.razor", fc("do", "timeline.razor", '{"seconds": 1}').stdout)
            clips = fc("clips").stdout
            self.assertRegex(clips, r"V1 clip \d+: colors.mp4  0-1 s")   # the razor cut it in two
            self.assertRegex(clips, r"V1 clip \d+: colors.mp4  1-2 s")
            r = fc("do", "no.such.command")
            self.assertEqual(r.returncode, 1)
            self.assertIn("ERR no.such.command", r.stdout)
            self.assertEqual(fc("shot", tmp / "shot.png").returncode, 0)
            self.assertTrue((tmp / "shot.png").exists())
            self.assertEqual(fc("save", tmp / "live.fcproj").returncode, 0)
            info = fc("info", tmp / "live.fcproj").stdout
            self.assertIn("2 s, 320x180", info)
            self.assertIn("LIVE", info)
        finally:
            fc("quit")


if __name__ == "__main__":
    unittest.main()
