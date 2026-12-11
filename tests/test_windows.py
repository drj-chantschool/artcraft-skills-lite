"""Windows: the finder sees a release's install (C:\\Program Files\\<App>\\<app>-cli.exe and <app>.exe, as
PdfCraft 0.23.2's installer leaves them, 2026-12-10), lite's detached()/end_process() start and end an app
there, and install.ps1 installs the skills. Fake installs are empty .exe files in a temp WIN_DIRS folder:
found, never run. Skipped elsewhere (test_finder.py covers Linux and macOS)."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "shared"))
sys.path.insert(0, str(ROOT / "tests"))
import lite  # noqa: E402
import installs  # noqa: E402

CLEAR = ("ARTCRAFT_LITE_INSTALL", "PHOTOCRAFT_LITE_INSTALL", "PHOTOCRAFT_LITE_CLI", "PHOTOCRAFT_LITE_GUI")


@contextmanager
def temp_home():
    """A temp %USERPROFILE%. install.ps1 links skills into it with junctions back into this clone, so
    every junction is removed (the link only: os.rmdir) before the folder is, never followed."""
    with tempfile.TemporaryDirectory() as t:
        home = Path(t)
        try:
            yield home
        finally:
            for root in (home / ".claude" / "skills", home / ".config" / "opencode" / "skills"):
                for e in (root.iterdir() if root.is_dir() else []):
                    if e.is_junction() or e.is_symlink():
                        os.rmdir(e)


def exe(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ")
    return path


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class Finder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pf, self.local = Path(tmp.name) / "Program Files", Path(tmp.name) / "Local" / "Programs"
        env = {k: v for k, v in os.environ.items() if k not in CLEAR}
        env["PATH"] = str(Path(tmp.name) / "empty")
        for p in (mock.patch.dict(os.environ, env, clear=True),
                  mock.patch.object(lite, "WIN_DIRS", (str(self.pf), str(self.local)))):
            p.start()
            self.addCleanup(p.stop)

    def app(self, name="photocraft"):
        return lite.App(f"ai.storyteller.{name}", f"{name}-cli")

    def test_program_files_install_is_found_with_both_programs(self):
        cli = exe(self.pf / "PhotoCraft" / "photocraft-cli.exe")
        gui = exe(self.pf / "PhotoCraft" / "photocraft.exe")
        found = self.app().find()
        self.assertEqual((found.kind, found._cli, found._gui), ("native", str(cli), str(gui)))
        self.assertEqual(found.cli, [str(cli)])
        self.assertFalse(found.sandboxed)

    def test_a_per_user_install_and_a_spaced_title_are_found(self):
        cli = exe(self.local / "Craft Anything" / "craft-anything-cli.exe")
        exe(self.local / "Craft Anything" / "craft-anything.exe")
        self.assertEqual(self.app("craft-anything").find()._cli, str(cli))

    def test_an_install_with_both_programs_beats_one_with_only_the_window(self):
        exe(self.pf / "PhotoCraft" / "photocraft.exe")
        cli = exe(self.local / "photocraft-0.24.0" / "bin" / "photocraft-cli.exe")
        exe(self.local / "photocraft-0.24.0" / "bin" / "photocraft.exe")
        self.assertEqual(self.app().find()._cli, str(cli))

    def test_the_newest_versioned_folder_comes_first(self):
        exe(self.pf / "photocraft-0.9.0" / "photocraft-cli.exe")
        exe(self.pf / "photocraft-0.9.0" / "photocraft.exe")
        new = exe(self.pf / "photocraft-0.23.1" / "photocraft-cli.exe")
        exe(self.pf / "photocraft-0.23.1" / "photocraft.exe")
        self.assertEqual(self.app().find()._cli, str(new))

    def test_only_the_window_says_the_cli_is_missing_without_a_flatpak_or_install_sh(self):
        exe(self.pf / "PhotoCraft" / "photocraft.exe")
        a = self.app()
        self.assertFalse(a.installed())
        msg = a.no_cli(a.find())
        self.assertIn("photocraft-cli.exe", msg)
        self.assertNotIn("install.sh", msg)
        self.assertNotIn("Flatpak", msg)

    def test_nothing_installed_names_where_it_looked_and_the_windows_way_to_get_it(self):
        msg = self.app().missing()
        self.assertIn(str(self.pf), msg)
        self.assertIn("Windows installer", msg)
        self.assertNotIn("Flatpak", msg)
        self.assertNotIn("chmod", msg)

    def test_a_cli_given_in_the_environment_finds_its_window_next_to_it(self):
        cli = exe(self.pf / "elsewhere" / "photocraft-cli.exe")
        gui = exe(self.pf / "elsewhere" / "photocraft.exe")
        with mock.patch.dict(os.environ, {"PHOTOCRAFT_LITE_CLI": str(cli)}):
            found = self.app().find()
        self.assertEqual((found._cli, found._gui), (str(cli), str(gui)))

    def test_a_file_that_is_not_a_program_is_not_executable(self):
        self.assertFalse(lite._executable(exe(self.pf / "notes.txt")))
        self.assertTrue(lite._executable(exe(self.pf / "x.exe")))


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class Paths(unittest.TestCase):
    def test_a_quoted_windows_path_in_a_plan_is_taken_as_written(self):
        for path in (r"C:\Users\me\Ann Example.txt", r"C:\temp\new.txt", r"\\server\share\a b.pdf", r".\notes\x.txt"):
            with self.subTest(path):
                opts, left = lite.settings(f' path="{path}"')
                self.assertEqual((opts["path"], lite.raw_value(opts, "path"), left.strip()), (path, path, ""))
        self.assertEqual(lite.value('"a\\tb"'), "a\tb")  # not a path: JSON as before
        self.assertEqual(lite.value('"two words"'), "two words")

    def test_windows_paths_are_paths_to_the_write_checks(self):
        for v in (r"C:\x\y.png", "C:/x", r"\\srv\share\a", r".\a.png"):
            self.assertTrue(lite.path_start(v), v)
        self.assertTrue(lite.abs_path(r"C:\x") and not lite.abs_path(r".\x"))
        self.assertFalse(lite.path_start("Frame 1/Circle") or lite.path_start("textures"))


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class Processes(unittest.TestCase):
    def test_every_process_a_tool_starts_has_no_console_window(self):
        seen = []
        orig = subprocess.Popen.__mro__[1]._execute_child

        def spy(self, args, executable, preexec_fn, close_fds, pass_fds, cwd, env, startupinfo,
                creationflags, *rest):
            seen.append(creationflags)
            return orig(self, args, executable, preexec_fn, close_fds, pass_fds, cwd, env, startupinfo,
                        creationflags, *rest)

        with mock.patch.object(subprocess.Popen.__mro__[1], "_execute_child", spy):
            subprocess.run([sys.executable, "-c", "pass"], check=True)
            subprocess.run([sys.executable, "-c", "pass"], check=True,
                           creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
        self.assertTrue(all(f & subprocess.CREATE_NO_WINDOW for f in seen), seen)
        self.assertTrue(seen[1] & subprocess.CREATE_NEW_PROCESS_GROUP)
        self.assertTrue(subprocess.Popen._lite_no_window)

    def test_a_detached_app_outlives_nothing_and_end_process_ends_it(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, **lite.detached())
        self.addCleanup(proc.kill)
        self.assertIsNone(proc.poll())
        lite.end_process(proc.pid)
        for _ in range(50):
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        self.assertIsNotNone(proc.poll())
        with self.assertRaises(ProcessLookupError):
            lite.end_process(proc.pid)


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class Install(unittest.TestCase):
    """install.ps1 into a temp home: skills linked, both command shims made, nothing it didn't make touched."""


    def run_ps(self, home: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                               str(ROOT / "install.ps1"), "-NoPath", *args],
                              capture_output=True, text=True, timeout=120,
                              # PowerShell keeps a module cache under LOCALAPPDATA (else the current folder)
                              env={**os.environ, "USERPROFILE": str(home), "LOCALAPPDATA": str(home / "AppData")})

    def test_install_copies_the_skill_and_makes_shims_for_powershell_and_bash(self):
        with temp_home() as home:
            r = self.run_ps(home, "pdfcraft-lite")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            skill = home / ".claude" / "skills" / "pdfcraft-lite"
            self.assertTrue((skill / "SKILL.md").is_file())
            self.assertTrue((skill / "scripts" / "pf.py").is_file())
            self.assertTrue((skill / "scripts" / "lite.py").is_file())
            cmd = (home / ".local" / "bin" / "pdfcraft-lite.cmd").read_text()
            sh = (home / ".local" / "bin" / "pdfcraft-lite").read_text()
            self.assertIn("pf.py", cmd)
            self.assertIn("-X utf8", cmd)
            self.assertTrue(sh.startswith("#!/bin/sh"))
            self.assertIn("pf.py", sh)
            self.assertFalse((home / ".claude" / "skills" / "photocraft-lite").exists())
            out = subprocess.run([str(home / ".local" / "bin" / "pdfcraft-lite.cmd"), "names"],
                                 capture_output=True, text=True, timeout=120)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertIn("OUT endings", out.stdout)

    def test_install_never_replaces_a_skill_it_did_not_make(self):
        with temp_home() as home:
            mine = home / ".claude" / "skills" / "pdfcraft-lite"
            mine.mkdir(parents=True)
            (mine / "SKILL.md").write_text("mine")
            r = self.run_ps(home, "pdfcraft-lite")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)  # a skip, as install.sh does
            self.assertIn("use -Force", r.stdout + r.stderr)
            self.assertEqual((mine / "SKILL.md").read_text(), "mine")
            r = self.run_ps(home, "pdfcraft-lite", "-Force")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotEqual((mine / "SKILL.md").read_text(), "mine")

    def test_installing_twice_updates_without_force(self):
        with temp_home() as home:
            self.assertEqual(self.run_ps(home, "pdfcraft-lite").returncode, 0)
            r = self.run_ps(home, "pdfcraft-lite")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


@unittest.skipUnless(sys.platform == "win32" and installs.have_app("pdfcraft"), "Windows with PdfCraft installed")
class RealPdfCraft(unittest.TestCase):
    def test_the_installed_pdfcraft_is_found_and_runs(self):
        found = installs.found("pdfcraft")
        self.assertEqual(found.kind, "native")
        self.assertTrue(found._cli.lower().endswith("pdfcraft-cli.exe"))
        v = found.version()
        self.assertIsNotNone(v, "pdfcraft-cli --version could not be read")
        self.assertRegex(v.number, r"^\d+\.\d+")


if __name__ == "__main__":
    unittest.main()
