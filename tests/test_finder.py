"""The install finder (shared/lite.py's App, Install, Launch): every install of an app is found and
run, not only its Flatpak (the owner, 2026-12-03: "i dont know why it wouldn't be supportive of more
than one install method"). Fake binaries, AppImages, tarball folders and .app bundles on a temp PATH
and HOME: no real app is needed, and nothing outside the temp folder is read for an install."""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "shared"))
sys.path.insert(0, str(ROOT / "tests"))
import lite  # noqa: E402
import installs  # noqa: E402

VERSION = "photocraft-cli 0.23.1 (45066c482, 2026-11-12)"
CLEAR = ("ARTCRAFT_LITE_INSTALL", "PHOTOCRAFT_LITE_INSTALL", "PHOTOCRAFT_LITE_CLI", "PHOTOCRAFT_LITE_GUI")


def program(path: Path, says: str = VERSION) -> Path:
    """A stand-in binary: prints `says` (its --version line) and its own name and arguments."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\nimport sys\nprint({says!r}) if sys.argv[1:] == ['--version'] "
                    "else print(sys.argv)\n")
    path.chmod(0o755)
    return path


def appimage(path: Path, says: str = VERSION) -> Path:
    """A stand-in AppImage: `--appimage-extract` unpacks squashfs-root/usr/bin/{photocraft,photocraft-cli}
    into the current folder (as the real runtime does) and counts its runs in <path>.runs."""
    path.parent.mkdir(parents=True, exist_ok=True)
    cli = f"#!{sys.executable}\\nimport sys\\nprint({says!r}) if sys.argv[1:] == ['--version'] else print(sys.argv)\\n"
    path.write_text(f"""#!{sys.executable}
import os, sys
assert sys.argv[1:] == ["--appimage-extract"], sys.argv
runs = {str(path)!r} + ".runs"
open(runs, "a").write("x")
for name in ("photocraft", "photocraft-cli"):
    p = os.path.join("squashfs-root", "usr", "bin", name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write("{cli}")
    os.chmod(p, 0o755)
""")
    path.chmod(0o755)
    return path


@unittest.skipIf(sys.platform == "win32", "fake Linux/macOS installs (shebang scripts); Windows: test_windows.py")
class Finder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.bin = Path(self.tmp.name) / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        env = {k: v for k, v in os.environ.items() if k not in CLEAR}
        env.update(HOME=str(self.home), PATH=str(self.bin))
        for p in (mock.patch.dict(os.environ, env, clear=True),
                  mock.patch.object(lite, "SEARCH_DIRS", ("~/Applications", "~/AppImages", "~/.local/bin",
                                                          "~/.local/opt")),
                  mock.patch.object(lite, "MACOS", False),
                  mock.patch.object(lite, "MAC_DIRS", (str(self.home / "Mac"), "~/Applications")),
                  mock.patch.object(lite, "CURRENT", None),
                  mock.patch.dict(lite._VERSIONS, {}, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def app(self) -> lite.App:
        return lite.App("ai.storyteller.photocraft", "photocraft-cli")

    def fake_flatpak(self, installed=("ai.storyteller.photocraft",)) -> None:
        """`flatpak info <id>` exits 0 for these ids (user or system alike), 1 for the rest."""
        program(self.bin / "flatpak").write_text(
            f"#!{sys.executable}\nimport sys\nsys.exit(0 if sys.argv[1:2] == ['info'] and sys.argv[-1] in "
            f"{list(installed)!r} else 1)\n")

    def failing(self, fn) -> str:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit):
            fn()
        return out.getvalue()

    # -- which install --

    def test_a_package_on_path_is_found_and_run_directly(self):
        cli, gui = program(self.bin / "photocraft-cli"), program(self.bin / "photocraft")
        a = self.app()
        i = a.install
        self.assertEqual((i.kind, i.where, i.cli, i.gui), ("native", str(cli), [str(cli)], [str(gui)]))
        self.assertEqual(a.version(), lite.Version("0.23.1", "45066c482", VERSION))
        self.assertEqual(a.cli("commands", "--json").strip(), str([str(cli), "commands", "--json"]))
        self.assertTrue(a.installed())

    def test_the_flatpak_comes_first_so_todays_users_see_no_change(self):
        program(self.bin / "photocraft-cli")
        self.fake_flatpak()
        i = self.app().install
        self.assertEqual((i.kind, i.where), ("flatpak", "the Flatpak ai.storyteller.photocraft"))
        self.assertEqual(i.cli, ["flatpak", "run", "--die-with-parent", "--filesystem=home", "--filesystem=/tmp",
                                 "--command=photocraft-cli", "ai.storyteller.photocraft"])
        self.assertEqual(i.gui, ["flatpak", "run", "--filesystem=home", "--filesystem=/tmp",
                                 "ai.storyteller.photocraft"])

    def test_install_kind_can_be_chosen_per_app_or_for_every_app(self):
        program(self.bin / "photocraft-cli")
        self.fake_flatpak()
        os.environ["ARTCRAFT_LITE_INSTALL"] = "native"
        self.assertEqual(self.app().install.kind, "native")
        os.environ["PHOTOCRAFT_LITE_INSTALL"] = "Flatpak"  # the app's own setting wins
        self.assertEqual(self.app().install.kind, "flatpak")
        self.fake_flatpak(installed=())
        self.assertIsNone(self.app().find())  # flatpak only, and there is none: never a native one instead
        os.environ["PHOTOCRAFT_LITE_INSTALL"] = "snap"
        with self.assertRaisesRegex(lite.Failed, "PHOTOCRAFT_LITE_INSTALL=snap: use flatpak or native"):
            self.app().find()
        self.assertFalse(self.app().installed())

    def test_paths_given_in_the_environment_win_and_find_their_sibling(self):
        self.fake_flatpak()
        cli = program(self.home / "src" / "build" / "photocraft-cli")
        gui = program(self.home / "src" / "build" / "photocraft")
        os.environ["PHOTOCRAFT_LITE_CLI"] = "~/src/build/photocraft-cli"
        i = self.app().install
        self.assertEqual((i.kind, i.cli, i.gui), ("native", [str(cli)], [str(gui)]))
        os.environ["PHOTOCRAFT_LITE_CLI"] = "~/src/build/nope-cli"
        with self.assertRaisesRegex(lite.Failed, "PHOTOCRAFT_LITE_CLI=~/src/build/nope-cli: no such program"):
            self.app().find()

    def test_the_newest_release_in_the_usual_folders_is_found(self):
        program(self.home / ".local" / "opt" / "photocraft-0.22.0-linux-x86_64" / "bin" / "photocraft-cli")
        new = program(self.home / ".local" / "opt" / "photocraft-0.23.1-linux-x86_64" / "bin" / "photocraft-cli")
        program(new.parent / "photocraft")
        appimage(self.home / "Applications" / "photocraft-0.23.1-linux-x86_64.AppImage")
        appimage(self.home / "Applications" / "photocraft-0.21.0-linux-x86_64.AppImage")
        i = self.app().install  # a folder before an AppImage of the same version: nothing to unpack
        self.assertEqual((i.kind, i.where, i.cli), ("native", str(new.parent.parent), [str(new)]))
        new.unlink()
        i = self.app().install
        self.assertEqual((i.kind, i.where), ("appimage", str(self.home / "Applications" /
                                                                "photocraft-0.23.1-linux-x86_64.AppImage")))

    def test_a_renamed_appimage_or_a_plain_app_folder_is_found_after_versioned_ones(self):
        """Only <app>-* was matched (the 2026-12-03 review): PhotoCraft.AppImage, Gear Lever's
        ~/AppImages/photocraft.appimage and ~/.local/opt/photocraft/ were missed, and install.sh added
        the Flatpak as a second copy."""
        for name in ("PhotoCraft.AppImage", "photocraft.appimage", "photocraft_0.23.1.AppImage"):
            img = appimage(self.home / "AppImages" / name)
            i = self.app().install
            self.assertEqual((i.kind, i.where), ("appimage", str(img)), name)
            img.unlink()
        cli = program(self.home / ".local" / "opt" / "photocraft" / "bin" / "photocraft-cli")
        program(cli.parent / "photocraft")
        i = self.app().install
        self.assertEqual((i.kind, i.cli, i.where), ("native", [str(cli)], str(cli.parents[1])))
        new = appimage(self.home / "Applications" / "photocraft-0.23.1-linux-x86_64.AppImage")
        appimage(self.home / "AppImages" / "PhotoCraft.AppImage")
        self.assertEqual(self.app().install.where, str(new))  # a version in the name ranks first
        program(self.home / "Applications" / "photocraft-cli-0.23.1-macos-universal" / "photocraft-cli")
        new.unlink()
        self.assertEqual(self.app().install.where, str(self.home / ".local" / "opt" / "photocraft"))

    def test_an_appimage_linked_on_path_under_the_apps_name_is_an_appimage(self):
        """~/.local/bin/photocraft -> the release's AppImage was counted as a GUI-only native install:
        the tools failed and sent the user to install.sh, which skipped the app (the 2026-12-03 review)."""
        img = appimage(self.home / "Downloads" / "photocraft-0.23.1-linux-x86_64.AppImage")
        (self.bin / "photocraft").symlink_to(img)
        a = self.app()
        i = a.install
        self.assertEqual((i.kind, i.appimage), ("appimage", img.resolve()))
        self.assertTrue(a.installed())
        self.assertEqual(a.version().commit, "45066c482")
        (self.bin / "photocraft").unlink()
        local = self.home / ".local" / "bin" / "photocraft"  # not on PATH: the usual folders
        local.parent.mkdir(parents=True)
        local.symlink_to(img)
        self.assertEqual(self.app().install.kind, "appimage")
        local.unlink()
        renamed = self.bin / "photocraft"  # an AppImage copied without its ending: told by its magic
        renamed.write_bytes(b"\x7fELF\x02\x01\x01\x00AI\x02" + bytes(64))
        renamed.chmod(0o755)
        i = self.app().install
        self.assertEqual((i.kind, i.appimage), ("appimage", renamed.resolve()))

    def test_paths_given_in_the_environment_are_made_absolute(self):
        """A relative PHOTOCRAFT_LITE_CLI was unpacked from the cache folder (no such file) or, bare, run
        through PATH instead of the file checked (the 2026-12-03 review)."""
        work = self.home / "work"
        img = appimage(work / "photocraft-0.23.1-linux-x86_64.AppImage")
        cli = program(work / "photocraft-cli", says="photocraft-cli 9.9.9 (bbbbbbbbb)")
        program(self.bin / "photocraft-cli")  # another one on PATH, which must not run
        cwd = os.getcwd()
        os.chdir(work)
        self.addCleanup(os.chdir, cwd)
        os.environ["PHOTOCRAFT_LITE_CLI"] = img.name
        i = self.app().install
        self.assertEqual((i.kind, i.appimage), ("appimage", img.resolve()))
        self.assertEqual(i.version().number, "0.23.1")
        os.environ["PHOTOCRAFT_LITE_CLI"] = "photocraft-cli"
        a = self.app()
        self.assertEqual(a.install.cli, [str(cli)])
        self.assertEqual(a.version().number, "9.9.9")
        os.environ["PHOTOCRAFT_LITE_CLI"] = "nope-cli"
        with self.assertRaisesRegex(lite.Failed, f"no such program .*{work / 'nope-cli'}"):
            self.app().find()

    def test_a_wrapper_that_runs_the_flatpak_is_not_a_native_install(self):
        wrapper = self.bin / "photocraft-cli"
        wrapper.write_text("#!/bin/sh\nexec flatpak run --command=photocraft-cli ai.storyteller.photocraft \"$@\"\n")
        wrapper.chmod(0o755)
        a = self.app()
        self.assertIsNone(a.find())
        self.assertIn(f"{wrapper} only runs the Flatpak", a.missing())

    def test_an_appimage_is_unpacked_once_and_run_from_the_cache(self):
        img = appimage(self.home / "Applications" / "photocraft-0.23.1-linux-x86_64.AppImage")
        a = self.app()
        i = a.install
        self.assertEqual(i.kind, "appimage")
        self.assertFalse((self.home / ".cache").exists())  # finding unpacks nothing
        root = Path(i.cli[0]).parents[2]
        self.assertEqual(root.name, "squashfs-root")
        self.assertEqual(root.parent.parent, self.home / ".cache" / "photocraft-lite" / "appimage")
        self.assertRegex(root.parent.name, r"^[0-9a-f]{12}$")
        self.assertEqual(i.gui, [str(root / "usr" / "bin" / "photocraft")])
        self.assertEqual(a.version().commit, "45066c482")
        self.assertEqual(self.app().install.cli, i.cli)  # a new run: the same folder, not unpacked again
        self.assertEqual(Path(str(img) + ".runs").read_text(), "x")
        appimage(img, says="photocraft-cli 0.24.0 (aaaaaaaaa, 2026-12-01)")  # updated in place
        os.utime(img, ns=(1, 1))
        i2 = self.app().install
        self.assertNotEqual(i2.cli, i.cli)
        self.assertFalse(root.parent.exists())  # the old AppImage's folder is gone
        self.assertEqual(i2.version().number, "0.24.0")

    def test_a_folder_a_running_app_was_started_from_is_kept_when_a_new_appimage_is_unpacked(self):
        """A live app from the old AppImage must keep its files (the 2026-12-03 review)."""
        img = appimage(self.home / "Applications" / "photocraft-0.23.1-linux-x86_64.AppImage")
        gui = Path(self.app().install.gui[0])
        live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", str(gui)])
        self.addCleanup(live.wait)
        self.addCleanup(live.kill)
        appimage(img, says="photocraft-cli 0.24.0 (aaaaaaaaa, 2026-12-01)")
        os.utime(img, ns=(1, 1))
        self.assertNotEqual(self.app().install.gui[0], str(gui))
        self.assertTrue(gui.exists())  # still in use
        live.kill()
        live.wait()
        appimage(img, says="photocraft-cli 0.24.1 (ccccccccc, 2026-12-02)")
        os.utime(img, ns=(2, 2))
        self.app().install.gui  # the next unpack clears it
        self.assertFalse(gui.exists())

    def test_an_appimage_that_is_not_executable_is_named_in_the_message(self):
        img = appimage(self.home / "Applications" / "photocraft-0.23.1-linux-x86_64.AppImage")
        img.chmod(0o644)
        a = self.app()
        self.assertIsNone(a.find())
        self.assertIn(f"{img} isn't executable: chmod +x {img}", a.missing())

    def test_macos_finds_the_app_bundle_and_the_cli_zip(self):
        lite.MACOS = True
        gui = program(self.home / "Mac" / "PhotoCraft.app" / "Contents" / "MacOS" / "photocraft")
        cli = program(self.home / "Applications" / "photocraft-cli-0.23.1-macos-universal" / "photocraft-cli")
        i = self.app().install
        self.assertEqual((i.kind, i.where, i.cli, i.gui),
                         ("macos", str(self.home / "Mac" / "PhotoCraft.app"), [str(cli)], [str(gui)]))

    def test_nothing_found_says_what_was_looked_for_and_how_to_install(self):
        a = self.app()
        self.assertFalse(a.installed())
        out = self.failing(lambda: a.install)
        for want in ("error: PhotoCraft isn't installed: looked for the Flatpak ai.storyteller.photocraft",
                     "photocraft-cli on PATH", "~/Applications, ~/AppImages, ~/.local/bin, ~/.local/opt",
                     "photocraft*.AppImage, any case", "install.sh",
                     "https://github.com/storytold/photocraft/releases", ".AppImage", ".deb, .rpm or Arch package",
                     ".tar.gz", ".dmg", "PHOTOCRAFT_LITE_CLI"):
            self.assertIn(want, out)
        os.environ["ARTCRAFT_LITE_INSTALL"] = "flatpak"
        self.assertIn("is flatpak, so only that kind", self.app().missing())

    def test_an_install_without_its_cli_says_so(self):
        program(self.bin / "photocraft")
        i = self.app().install
        self.assertEqual(i.kind, "native")
        out = self.failing(lambda: i.cli)
        self.assertIn("found PhotoCraft at", out)
        # never a plain install.sh, which skips an installed app: the way to the Flatpak is named
        self.assertIn("PHOTOCRAFT_LITE_CLI", out)
        self.assertIn("PHOTOCRAFT_LITE_INSTALL=flatpak ./install.sh photocraft-lite", out)
        self.assertFalse(self.app().installed())

    def test_find_exits_apart_for_missing_without_its_cli_and_a_wrong_setting(self):
        """install.sh reads find's exit: 1 installs the Flatpak; 3 (no CLI) and 4 (a wrong setting) are
        said and skipped, not counted as installed nor quietly installed again (the 2026-12-03 review)."""
        def find():
            r = subprocess.run([sys.executable, str(ROOT / "shared" / "lite.py"), "find", "nosuchcraft"],
                               capture_output=True, text=True, env=os.environ)
            return r.returncode, r.stdout
        code, out = find()
        self.assertEqual(code, 1, out)
        self.assertIn("NosuchCraft isn't installed", out)
        os.environ["NOSUCHCRAFT_LITE_GUI"] = str(program(self.home / "x" / "nosuchcraft"))
        code, out = find()
        self.assertEqual(code, 3, out)
        self.assertIn("but not its nosuchcraft-cli", out)
        program(self.home / "x" / "nosuchcraft-cli")
        code, out = find()
        self.assertEqual((code, out.split()[0]), (0, "native"))
        os.environ["NOSUCHCRAFT_LITE_CLI"] = "/typo"
        code, out = find()
        self.assertEqual(code, 4, out)
        self.assertIn("NOSUCHCRAFT_LITE_CLI=/typo: no such program", out)

    def test_titles_and_names(self):
        a = lite.App("ai.storyteller.craft-anything", "craft-anything-cli")
        self.assertEqual((a.name, a.gui_name, a.title, a.env_prefix),
                         ("craft-anything", "craft-anything", "Craft Anything", "CRAFT_ANYTHING"))
        self.assertEqual([lite.title(n) for n in ("cadcraft", "pdfcraft", "anicraft")],
                         ["CADCraft", "PdfCraft", "AniCraft"])

    # -- running it --

    def test_settings_become_flatpak_env_args_and_secrets_never_reach_argv(self):
        self.fake_flatpak()
        run = self.app().launch("--control", 7899, gui=True, env={"PHOTOCRAFT_CONFIG_DIR": "/s/config"},
                                secret_env={"PHOTOCRAFT_CONTROL_TOKEN": "s3cret"})
        self.assertEqual(run.argv, ["flatpak", "run", "--filesystem=home", "--filesystem=/tmp",
                                    "--env=PHOTOCRAFT_CONFIG_DIR=/s/config", "ai.storyteller.photocraft",
                                    "--control", "7899"])
        self.assertEqual((run.env["PHOTOCRAFT_CONFIG_DIR"], run.env["PHOTOCRAFT_CONTROL_TOKEN"]), ("/s/config", "s3cret"))
        self.assertEqual(run.env["HOME"], str(self.home))  # the rest of the environment carries over
        mcp = self.app().launch("mcp", "--headless")
        self.assertEqual(mcp.argv[:3], ["flatpak", "run", "--die-with-parent"])
        self.assertEqual(mcp.argv[-3:], ["ai.storyteller.photocraft", "mcp", "--headless"])
        tool = self.app().launch("-z", "2", tool="rsvg-convert")
        self.assertIn("--command=rsvg-convert", tool.argv)
        self.assertEqual(self.app().install.env({"A": 1}), (["--env=A=1"], {**os.environ, "A": "1"}))

    def test_natively_settings_go_in_the_process_environment_only(self):
        cli, gui = program(self.bin / "photocraft-cli"), program(self.bin / "photocraft")
        a = self.app()
        run = a.launch("--control", "7899", gui=True, env={"PHOTOCRAFT_CONFIG_DIR": "/s/config"},
                       secret_env={"PHOTOCRAFT_CONTROL_TOKEN": "s3cret"})
        self.assertEqual(run.argv, [str(gui), "--control", "7899"])
        self.assertEqual(run.env["PHOTOCRAFT_CONFIG_DIR"], "/s/config")
        self.assertEqual(a.launch("mcp").argv, [str(cli), "mcp"])
        self.assertEqual(a.install.env({"A": "1"})[0], [])
        with self.assertRaisesRegex(lite.Failed, "rsvg-convert is not installed"):
            a.launch("x.svg", tool="rsvg-convert")
        helper = program(self.bin / "rsvg-convert")
        self.assertEqual(a.launch("x.svg", tool="rsvg-convert").argv, [str(helper), "x.svg"])
        cli.write_text(f"#!{sys.executable}\nimport json, os, sys\nfor line in sys.stdin:\n"  # an MCP server
                       "    msg = json.loads(line)\n    if 'id' in msg:\n"
                       "        print(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': "
                       "{'argv': sys.argv[1:], 'dir': os.environ.get('PHOTOCRAFT_CONFIG_DIR')}}), flush=True)\n")
        m = lite.Mcp(a.launch("mcp", env={"PHOTOCRAFT_CONFIG_DIR": "/s/config"}), a)  # argv and environment
        self.assertEqual(m.rpc("tools/list", {}), {"argv": ["mcp"], "dir": "/s/config"})
        m.close()

    def test_a_native_app_that_dies_at_once_is_said_at_once(self):
        """WSL2 without a display: the app exits at once, and the tools waited 45 s to say it timed out
        (the 2026-12-03 review). Not under Flatpak, nor on exit 0 (a hand-off)."""
        log = self.home / "app.log"
        log.write_text("starting\nError: cannot open display: :0\n\n")
        died = subprocess.Popen([sys.executable, "-c", "raise SystemExit(1)"])
        died.wait()
        program(self.bin / "photocraft-cli")
        out = self.failing(lambda: self.app().stopped(died, log))
        self.assertIn("PhotoCraft stopped at once (exit 1): Error: cannot open display: :0", out)
        handed = subprocess.Popen([sys.executable, "-c", "pass"])
        handed.wait()
        self.app().stopped(handed, log)
        self.fake_flatpak()
        self.app().stopped(died, log)
        running = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(running.wait)
        self.addCleanup(running.kill)
        self.app().stopped(running, log)

    # -- what the app can reach --

    def test_only_the_flatpak_is_limited_to_home_and_tmp(self):
        outside = Path("/usr/bin/env").resolve()
        self.fake_flatpak()
        self.app()
        self.assertTrue(lite.CURRENT.sandboxed())
        self.assertFalse(lite.in_sandbox(outside))
        with self.assertRaisesRegex(lite.Failed, "outside your home folder and /tmp"):
            lite.resolve(str(outside), Path.cwd(), "picture")
        self.assertIn("where the app can't write", self.failing(lambda: lite.out_path("/var/tmp/out.png", [])))
        self.fake_flatpak(installed=())
        program(self.bin / "photocraft-cli")
        self.app()
        self.assertFalse(lite.CURRENT.sandboxed())
        self.assertTrue(lite.in_sandbox(outside) and lite.in_sandbox("/var/tmp/x", home_only=True))
        self.assertEqual(lite.resolve(str(outside), Path.cwd(), "picture"), outside)
        if Path("/var/tmp").is_dir() and not Path("/var/tmp/lite-finder-out.png").exists():
            self.assertEqual(lite.out_path("/var/tmp/lite-finder-out.png", []), Path("/var/tmp/lite-finder-out.png"))

    def test_with_nothing_found_the_limits_stay(self):
        self.app()
        self.assertTrue(lite.CURRENT.sandboxed())
        self.assertFalse(lite.in_sandbox("/usr/bin/env"))


@unittest.skipIf(sys.platform == "win32", "fake Linux/macOS installs (shebang scripts); Windows: test_windows.py")
class Helper(unittest.TestCase):
    """tests/installs.py: the one "is <app> installed" every test file uses."""

    def test_the_helper_asks_the_tools_finder_and_skips_by_name(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.dict(os.environ, {"HOME": d, "PATH": d}, clear=False), \
                mock.patch.object(lite, "SEARCH_DIRS", ()), mock.patch.dict(installs._APPS, {}, clear=True):
            for k in ("ARTCRAFT_LITE_INSTALL", "NOSUCHCRAFT_LITE_INSTALL", "NOSUCHCRAFT_LITE_CLI"):
                os.environ.pop(k, None)
            before = lite.CURRENT
            self.assertFalse(installs.have_app("nosuchcraft"))
            self.assertIs(lite.CURRENT, before)  # a tool's own App stays the one in_sandbox asks
            self.assertIsNone(installs.found("nosuchcraft"))
            self.assertEqual(installs.skip_text("cadcraft"), "CADCraft isn't installed")

            @installs.needs_app("nosuchcraft")
            class T(unittest.TestCase):
                def test_x(self):
                    pass
            self.assertTrue(T.__unittest_skip__)
            self.assertEqual(T.__unittest_skip_why__, "NosuchCraft isn't installed")
            installs._APPS.clear()
            program(Path(d) / "nosuchcraft-cli")
            self.assertTrue(installs.have_app("nosuchcraft"))
            self.assertEqual(installs.found("nosuchcraft").kind, "native")


if __name__ == "__main__":
    unittest.main()
