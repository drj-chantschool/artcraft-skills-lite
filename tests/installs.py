"""Is <app> installed, any way: the tools' own finder (shared/lite.py's App.find), so a test skips
only when the tool itself would find nothing to run. Every tests/test_<x>.py uses it instead of a
have_app() of its own that knew only the Flatpak (the owner, 2026-12-03: "i dont know why it wouldn't
be supportive of more than one install method").

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from installs import have_app, needs_app, found

    @needs_app("photocraft")          # skip text: "PhotoCraft isn't installed"
    class Headless(unittest.TestCase): ...
    @unittest.skipUnless(have_app("photocraft") and os.environ.get("PC_LIVE") == "1", "...")
    found("photocraft").kind          # flatpak | native | appimage | macos (None when not installed)
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))
import lite  # noqa: E402

_APPS: dict[str, "lite.App"] = {}


def app(name: str) -> "lite.App":
    """The App for photocraft, craft-anything... (ai.storyteller.<name>, <name>-cli), made once."""
    if name not in _APPS:
        current = lite.CURRENT  # a tool loaded into this test process keeps its own App for in_sandbox()
        _APPS[name] = lite.App(f"ai.storyteller.{name}", f"{name}-cli")
        lite.CURRENT = current
    return _APPS[name]


def found(name: str) -> "lite.Install | None":
    """The install the tool would run, or None (never fails)."""
    a = app(name)
    return a.find() if a.installed() else None


def have_app(name: str) -> bool:
    """An install with the headless CLI is found (Flatpak, package, .tar.gz, AppImage or macOS)."""
    return app(name).installed()


def skip_text(name: str) -> str:
    return f"{lite.title(name)} isn't installed"


def needs_app(name: str):
    """A class or test decorator: skip it, saying "<App> isn't installed", when nothing is found."""
    return unittest.skipUnless(have_app(name), skip_text(name))


def fake_install(tmp, name: str, kind: str) -> dict:
    """Environment for a stand-in install of <name> that never runs anything (exit 0): "native" names its
    binaries in <APP>_LITE_CLI/_GUI, "flatpak" puts a `flatpak` on PATH that says it is installed and
    keeps to it (<APP>_LITE_INSTALL). For tests of a tool's launch lines without the app (with
    mock.patch.dict(os.environ, ...), then a freshly loaded tool module)."""
    a = app(name)
    if sys.platform == "win32":
        if kind != "native":
            raise unittest.SkipTest("no Flatpak on Windows")
        bin_ = Path(tmp) / f"fake-{name}-{kind}"
        bin_.mkdir(parents=True, exist_ok=True)
        for n in (a.cli_name, a.gui_name):
            (bin_ / f"{n}.cmd").write_text("@exit /b 0\r\n")
        return {f"{a.env_prefix}_LITE_CLI": str(bin_ / f"{a.cli_name}.cmd"),
                f"{a.env_prefix}_LITE_GUI": str(bin_ / f"{a.gui_name}.cmd")}
    bin_ = Path(tmp) / f"fake-{name}-{kind}"
    bin_.mkdir(parents=True, exist_ok=True)
    names = [a.cli_name, a.gui_name] if kind == "native" else ["flatpak"]
    for n in names:
        (bin_ / n).write_text("#!/bin/sh\nexit 0\n")
        (bin_ / n).chmod(0o755)
    if kind == "native":
        return {f"{a.env_prefix}_LITE_CLI": str(bin_ / a.cli_name), f"{a.env_prefix}_LITE_GUI": str(bin_ / a.gui_name)}
    return {"PATH": f"{bin_}:{os.environ.get('PATH', '')}", f"{a.env_prefix}_LITE_INSTALL": "flatpak"}
