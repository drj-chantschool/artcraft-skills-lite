"""lite.py: the shared core of the *-lite tools (one copy in each skill's scripts/ folder).

Edit shared/lite.py, then run `python3 shared/sync.py` to copy it into every skill;
tests/test_shared.py fails when a copy differs. Standard library only.

What every tool gets from here:
- App: find the app, however it is installed (Flatpak, AppImage, a package, a .tar.gz, macOS), and
  run its headless CLI, its window or its MCP server through launch(), with plain errors.
- Problems: collect EVERY mistake in a plan before anything runs, with did-you-mean.
- parse_steps(): plan lines `ID key=value ...` or `ID {json}` (bullets and # comments ok).
- check_steps(): step ids and parameter names against the app's own command list, and (step_files /
  step_writes) raw steps that would write files refused, the files they read reported as inputs.
- settings() / value() / raw_value(): key=value settings; text that only looks like a number keeps its spelling.
- Mcp / Control: an app's MCP server on stdio, or its live control channel (JSON lines + token).
- decode_png / encode_png / describe(): see a picture without vision (brightness, 3x3 colours).
- wav_levels(): length, peak and RMS of a WAV, read in blocks.
"""
from __future__ import annotations

import base64
import difflib
import hashlib
import json
import math
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import zlib
from collections import deque
from pathlib import Path
from typing import NamedTuple

HOME = Path.home()
# `--replace` anywhere on a tool's command line lets OUT replace an existing file (it is taken off
# sys.argv here, before the tool reads its arguments). Without it an existing OUT is refused.
REPLACE = "--replace" in sys.argv
if REPLACE:
    sys.argv = [a for a in sys.argv if a != "--replace"]
SANDBOX = ["--filesystem=home", "--filesystem=/tmp"]


def _roots() -> tuple[Path, ...]:
    """Home and /tmp as spelled and as resolved: paths are resolved before they are compared, so a $HOME
    that is a symlink (or a /tmp that is one) must count in its real place too."""
    out: list[Path] = []
    for r in (HOME, Path("/tmp")):
        for p in (r, r.resolve()):
            if p not in out:
                out.append(p)
    return tuple(out)


ROOTS = _roots()


def in_sandbox(p, home_only: bool = False) -> bool:
    """Can the app read and write p? The Flatpak sees only your home folder and /tmp (p, ~ expanded and
    resolved here, must be one of them or inside one; a $HOME or /tmp that is a symlink counts in its real
    place too; home_only: home, not /tmp). Any other install reaches what you can, so every path is fine
    (2026-12-03). Which install: the tool's App (the last one made), found on first ask."""
    if CURRENT is not None and not CURRENT.sandboxed():
        return True
    try:
        p = Path(os.path.expanduser(str(p))).resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    roots = [r for r in ROOTS if r in (HOME, HOME.resolve())] if home_only else ROOTS
    return any(r == p or r in p.parents for r in roots)


class Failed(Exception):
    pass


def fail(msg: str) -> None:
    print(f"error: {msg}")
    sys.exit(1)


def say(msg: str) -> None:
    print("ok  " + msg)


def warn(msg: str) -> None:
    print("warning: " + msg)


def fmt(x: float) -> str:
    """3, 2.5, 0.33: short numbers for plain output."""
    return f"{x:.2f}".rstrip("0").rstrip(".") if x != int(x) else f"{int(x)}"


# ---------- the app: whichever install of it is here ----------
# The owner, 2026-12-03: "i dont know why it wouldn't be supportive of more than one install method".
# Every ArtCraft release ships the same binaries as a Flatpak, an AppImage, a .deb, .rpm and Arch
# package, a .tar.gz (and for macOS a .dmg plus the CLI in its own .zip), so a tool runs whichever one
# is here. Only the Flatpak is sandboxed to home and /tmp; every other install reaches what you can.

KINDS = ("flatpak", "native", "appimage", "macos")
TITLES = {"cadcraft": "CADCraft", "craft-anything": "Craft Anything"}  # the rest: photo+craft = PhotoCraft
# Linux places a release's AppImage, unpacked .tar.gz folder or bare binaries are looked for (besides
# PATH, which covers the .deb, .rpm and Arch package's /usr/bin); tests swap these for their own.
# ~/AppImages is Gear Lever's default (it renames each to <app>.appimage: the 2026-12-03 review).
SEARCH_DIRS = ("~/Applications", "~/AppImages", "~/.local/bin", "~/.local/opt", "/opt")
MACOS = sys.platform == "darwin"
MAC_DIRS = ("/Applications", "~/Applications")
# Windows: each release's installer puts <App>\<app>.exe and <app>-cli.exe in Program Files (PdfCraft
# 0.23.2, seen 2026-12-10), a per-user install in %LOCALAPPDATA%\Programs. Tests swap these for their own.
WINDOWS = sys.platform == "win32"
WIN_DIRS = ("%ProgramFiles%", "%ProgramW6432%", "%ProgramFiles(x86)%", "%LOCALAPPDATA%\\Programs", "~/Applications")
EXE = ".exe" if WINDOWS else ""
RELEASES = "https://github.com/storytold/{name}/releases"
CURRENT: "App | None" = None  # the App this tool drives (the last one made): in_sandbox() asks it


def title(name: str) -> str:
    """photocraft -> PhotoCraft, cadcraft -> CADCraft, craft-anything -> Craft Anything."""
    if name in TITLES:
        return TITLES[name]
    return " ".join(w[:-5].capitalize() + "Craft" if w.endswith("craft") and len(w) > 5 else w.capitalize()
                    for w in name.split("-"))


class Version(NamedTuple):
    """What `<app>-cli --version` says: `photocraft-cli 0.23.1 (45066c482, 2026-11-12)`."""
    number: str  # 0.23.1
    commit: str  # the app's own source commit as printed (9 or 40 hex; the same in every install), or ""
    text: str    # the whole line


class Launch(NamedTuple):
    """A command to run: argv, and the environment to run it in (os.environ plus what was asked for)."""
    argv: list[str]
    env: dict[str, str]


_VERSIONS: dict[tuple, "Version | None"] = {}


class Install:
    """One install of an app, found by App.find(). kind: flatpak, native (a package, a .tar.gz folder,
    binaries on PATH or named by <APP>_LITE_CLI/_GUI), appimage (unpacked once into ~/.cache/<app>-lite/
    appimage/<its sha256[:12]>/squashfs-root and run from there: CADCraft's AppImage has no way to its
    CLI) or macos (the .app's GUI, the CLI from PATH or its unzipped folder). where: for messages."""

    def __init__(self, app: "App", kind: str, cli: str | None = None, gui: str | None = None,
                 where: str = "", appimage: Path | None = None) -> None:
        self.app, self.kind, self.where, self.appimage = app, kind, where, appimage
        self._cli, self._gui = cli, gui

    def __repr__(self) -> str:
        return f"<Install {self.kind} {self.where}>"

    @property
    def sandboxed(self) -> bool:
        return self.kind == "flatpak"

    def _paths(self) -> tuple[str | None, str | None]:
        if self.kind == "appimage" and self.appimage and (self._cli, self._gui) == (None, None):
            usr = self._unpack() / "usr" / "bin"
            self._cli = str(usr / self.app.cli_name) if (usr / self.app.cli_name).is_file() else None
            self._gui = str(usr / self.app.gui_name) if (usr / self.app.gui_name).is_file() else None
        return self._cli, self._gui

    @property
    def has_cli(self) -> bool:
        """Without running anything: does this install have the headless CLI? (An AppImage: yes, both
        binaries are in every release's.)"""
        return self.kind in ("flatpak", "appimage") or bool(self._cli)

    @property
    def cli(self) -> list[str]:
        """The headless CLI's argv prefix (Flatpak: flatpak run --die-with-parent ... --command=<cli> <id>)."""
        if self.kind == "flatpak":
            return self.command().argv
        cli = self._paths()[0]
        if not cli:
            fail(self.app.no_cli(self))
        return [cli]

    @property
    def gui(self) -> list[str]:
        """The app's window (the GUI) argv prefix (Flatpak: flatpak run --filesystem=home --filesystem=/tmp <id>)."""
        if self.kind == "flatpak":
            return self.command(gui=True).argv
        gui = self._paths()[1]
        if not gui:
            fail(f"found {self.app.title} at {self.where}, but not the app itself ({self.app.gui_name}), which "
                 f"start opens: {self.app.get_it()}")
        return [gui]

    def env(self, extra: dict | None = None) -> tuple[list[str], dict[str, str]]:
        """extra environment variables as (Flatpak's --env=K=V arguments, the process environment). The
        Flatpak gets both (its own --env survives Flatpak's filtering); any other install only the second."""
        extra = {str(k): str(v) for k, v in (extra or {}).items() if v is not None}
        args = [f"--env={k}={v}" for k, v in extra.items()] if self.kind == "flatpak" else []
        return args, {**os.environ, **extra}

    def command(self, *args, gui: bool = False, tool: str | None = None, env: dict | None = None,
                secret_env: dict | None = None, die_with_parent: bool | None = None) -> Launch:
        """See App.launch."""
        flags, environ = self.env(env)
        environ.update({str(k): str(v) for k, v in (secret_env or {}).items() if v is not None})
        args = [str(a) for a in args]
        if self.kind == "flatpak":
            keep = (not gui) if die_with_parent is None else die_with_parent
            argv = ["flatpak", "run", *(["--die-with-parent"] if keep else []), *SANDBOX, *flags]
            if tool or not gui:
                argv.append(f"--command={tool or self.app.cli_name}")
            return Launch(argv + [self.app.id, *args], environ)
        if tool:
            path = shutil.which(tool)
            if not path:
                raise Failed(f"{tool} is not installed (with {self.app.title} installed natively the tools use "
                             f"your system's {tool})")
            return Launch([path, *args], environ)
        return Launch([*(self.gui if gui else self.cli), *args], environ)

    def version(self) -> Version | None:
        """`<cli> --version`, read once per binary; None when it can't be run or read."""
        key = tuple(self.cli)
        if key not in _VERSIONS:
            try:
                proc = subprocess.run([*key, "--version"], capture_output=True, text=True, timeout=120,
                                      stdin=subprocess.DEVNULL)
                text = (proc.stdout.strip() or proc.stderr.strip()).splitlines()
            except (OSError, subprocess.SubprocessError):
                text = []
            line = next((ln.strip() for ln in text if re.search(r"\d+\.\d+", ln)), "")
            m = re.search(r"(\d+\.\d+(?:\.\d+)?[\w.+~-]*)(?:\s*\(([0-9a-f]{7,40})\b)?", line)
            _VERSIONS[key] = Version(m[1], m[2] or "", line) if m else None
        return _VERSIONS[key]

    def stamp(self) -> str:
        """A cheap key that changes when the install changes (for caches of what the app lists): the
        Flatpak's commit (flatpak info, no app started), else the binary's (or AppImage's) path, size and
        modification time."""
        if self.kind == "flatpak":
            try:
                out = subprocess.run(["flatpak", "info", "--show-commit", self.app.id], capture_output=True,
                                     text=True, timeout=30).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                out = ""
            return f"flatpak:{out}"
        f = Path(self.appimage or self._cli or self._gui)
        try:
            st = f.stat()
        except OSError:
            return f"{self.kind}:{f}"
        return f"{self.kind}:{f}:{st.st_size}:{st.st_mtime_ns}"

    def _unpack(self) -> Path:
        """The AppImage's files, unpacked once (`--appimage-extract` only unpacks; it runs nothing of the
        app) into ~/.cache/<app>-lite/appimage/<sha256[:12]>/squashfs-root. The sha is remembered by the
        file's path, size and time, so it is hashed once; folders of AppImages that are gone or changed
        are deleted when a new one is unpacked."""
        img = self.appimage
        cache = Path.home() / ".cache" / f"{self.app.name}-lite" / "appimage"
        index_file = cache / "index.json"
        try:
            index = json.loads(index_file.read_text())
        except (OSError, ValueError):
            index = {}
        index = index if isinstance(index, dict) else {}
        st = img.stat()
        key = f"{img}:{st.st_size}:{st.st_mtime_ns}"
        sha = index.get(key)
        if isinstance(sha, str) and (cache / sha / "squashfs-root").is_dir():
            return cache / sha / "squashfs-root"
        h = hashlib.sha256()
        with open(img, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        sha = h.hexdigest()[:12]
        root = cache / sha / "squashfs-root"
        if not root.is_dir():
            print(f"unpacking {img.name} once into {cache / sha} ...", file=sys.stderr)
            tmp = cache / f".unpack-{os.getpid()}-{secrets.token_hex(4)}"
            tmp.mkdir(parents=True)
            try:
                try:
                    proc = subprocess.run([str(img), "--appimage-extract"], cwd=tmp, capture_output=True, text=True,
                                          timeout=900, stdin=subprocess.DEVNULL)
                    said = (proc.stderr or proc.stdout).strip().splitlines()
                    bad = proc.returncode != 0 or not (tmp / "squashfs-root").is_dir()
                except (OSError, subprocess.SubprocessError) as e:
                    said, bad = [str(e)], True
                if bad:
                    fail(f"couldn't unpack {img}: {said[-1] if said else 'it made no squashfs-root'}")
                (cache / sha).mkdir(exist_ok=True)
                try:
                    (tmp / "squashfs-root").rename(root)
                except OSError:
                    if not root.is_dir():  # another run unpacked it first: theirs is the same
                        raise
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        keep = {key: sha}
        for k, v in index.items():  # other AppImages still there and unchanged keep their folders
            path = str(k).rsplit(":", 2)[0]  # path:size:mtime_ns
            try:
                pst = Path(path).stat()
            except OSError:
                continue
            if isinstance(v, str) and k == f"{path}:{pst.st_size}:{pst.st_mtime_ns}":
                keep[k] = v
        for d in cache.iterdir():
            if re.fullmatch(r"[0-9a-f]{12}", d.name) and d.name not in keep.values() and not _in_use(d):
                shutil.rmtree(d, ignore_errors=True)  # one in use goes on a later unpack, once it's closed
        tmp_index = cache / f".index-{os.getpid()}.json"
        tmp_index.write_text(json.dumps(keep, indent=1))
        tmp_index.replace(index_file)
        return root


def _version_key(name: str, prefix: str) -> tuple:
    """photocraft-0.23.1-linux-x86_64.AppImage -> (0, 23, 1): the newest first; no version sorts last."""
    m = re.match(re.escape(prefix) + r"[-_]v?(\d+(?:\.\d+)*)", name, re.I)
    return tuple(int(x) for x in m[1].split(".")) if m else ()


def _executable(p: Path) -> bool:
    if WINDOWS:  # os.access says X_OK for any file there: only a program counts
        return p.is_file() and p.suffix.lower() in (".exe", ".com", ".bat", ".cmd")
    return p.is_file() and os.access(p, os.X_OK)


_DRIVE = re.compile(r"[A-Za-z]:[\\/]")


def abs_path(v: str, tilde: bool = True) -> bool:
    """Does v start as an absolute path (/x, ~/x unless tilde=False; on Windows also C:\\x, C:/x, \\\\server)?
    Checks that refuse raw steps writing files must see Windows paths as paths too."""
    if v.startswith("/") or (tilde and v.startswith("~")):
        return True
    return WINDOWS and (bool(_DRIVE.match(v)) or v.startswith("\\\\"))


def path_start(v: str) -> bool:
    """Does v start like a path: absolute (abs_path), or ./ ../ (on Windows also .\\ ..\\ and a lone \\)?"""
    return abs_path(v) or v.startswith(("./", "../")) or (WINDOWS and v.startswith((".\\", "..\\", "\\")))


def path_sep_in(v: str) -> bool:
    """A folder separator in v: / (and \\ on Windows)."""
    return "/" in v or (WINDOWS and "\\" in v)


def detached() -> dict:
    """Popen arguments that start an app on its own, outliving the tool that started it: its own
    session on Linux and macOS (so quit can end its whole group), its own process group and hidden
    console on Windows (the terminal's Ctrl+C can't reach it). Not DETACHED_PROCESS: an app started
    through cmd.exe (a .cmd launcher) then loses its output, and a logged token path with it (2026-12-10)."""
    if WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


if WINDOWS:
    class _NoWindowPopen(subprocess.Popen):
        """Every process a tool starts on Windows gets CREATE_NO_WINDOW: run from a session without a
        console (an agent's shell), each console program (<app>-cli.exe, taskkill, cmd.exe) would
        otherwise open a window of its own (2026-12-10: "you're spamming me with cmd windows"). It
        hides consoles only: an app's own window still opens. A caller asking for a new console keeps it."""

        def __init__(self, *args, creationflags: int = 0, **kwargs):
            if not creationflags & subprocess.CREATE_NEW_CONSOLE:
                creationflags |= subprocess.CREATE_NO_WINDOW
            super().__init__(*args, creationflags=creationflags, **kwargs)

    if not getattr(subprocess.Popen, "_lite_no_window", False):  # once, however many copies are loaded
        _NoWindowPopen._lite_no_window = True
        subprocess.Popen = _NoWindowPopen  # subprocess.run/call/check_output look it up at call time


def end_process(pid: int, group: bool = True) -> None:
    """End a started app: SIGTERM to its process group (group=False: to the process only) on Linux and
    macOS; on Windows taskkill ends it and what it started (/T; /F, as there is no SIGTERM to catch).
    Raises ProcessLookupError when it is already gone, as os.kill does."""
    if WINDOWS:
        proc = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
        if proc.returncode == 128 or "not found" in (proc.stderr + proc.stdout).lower():
            raise ProcessLookupError(pid)
        return
    import signal
    if group:
        os.killpg(pid, signal.SIGTERM)
    else:
        os.kill(pid, signal.SIGTERM)


def _appimage(p) -> Path | None:
    """The AppImage p is, through any symlinks, else None: by its name (.AppImage, any case) or, renamed,
    by the AppImage magic (AI\\x01/AI\\x02 at byte 8 of the ELF). `~/.local/bin/photocraft` linked to a
    release's AppImage is a common setup, and was taken for a GUI-only install with no CLI, so the tools
    sent the user to install.sh, which skipped the app (the 2026-12-03 review)."""
    try:
        real = Path(p).resolve()
        if not real.is_file():
            return None
        if real.name.lower().endswith(".appimage"):
            return real
        with open(real, "rb") as f:
            head = f.read(11)
    except OSError:
        return None
    return real if head[:4] == b"\x7fELF" and head[8:11] in (b"AI\x01", b"AI\x02") else None


def _in_use(folder: Path) -> bool:
    """Does a running process run from folder (its executable or an argument inside it)? A live app
    started from an unpacked AppImage must keep its files when a newer AppImage is unpacked (the
    2026-12-03 review). Linux's /proc only; elsewhere nothing is unpacked."""
    inside = str(folder) + os.sep
    try:
        pids = [d for d in os.listdir("/proc") if d.isdigit()]
    except OSError:
        return False
    for pid in pids:
        try:
            if os.readlink(f"/proc/{pid}/exe").startswith(inside):
                return True
        except OSError:
            pass
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                if any(a.decode(errors="replace").startswith(inside) for a in f.read().split(b"\0")):
                    return True
        except OSError:
            pass
    return False


def _runs_flatpak(p) -> bool:
    """A script that only runs the Flatpak (`exec flatpak run ... <cli>`, such as the ~/.local/bin
    wrappers found on the owner's machine, 2026-12-03) is not a native install: it is sandboxed."""
    try:
        with open(p, "rb") as f:
            head = f.read(4096)
    except OSError:
        return False
    return head.startswith(b"#!") and b"flatpak" in head


class App:
    """An ArtCraft app, run from whichever install is here (App.find()). Every command a tool runs goes
    through launch() (or cli()/json() for one headless call), never a hand-made `flatpak run`."""

    def __init__(self, app_id: str, cli_name: str, gui_name: str | None = None) -> None:
        global CURRENT
        self.id, self.cli_name = app_id, cli_name
        self.name = app_id.rsplit(".", 1)[-1]                      # photocraft, craft-anything
        self.gui_name = gui_name or cli_name.removesuffix("-cli")  # the app's window: photocraft
        self.title = title(self.name)                              # PhotoCraft
        self.env_prefix = self.name.upper().replace("-", "_")      # PHOTOCRAFT, CRAFT_ANYTHING
        self._found: Install | None = None
        self._searched = False
        self._looked: list[str] = []
        self._notes: list[str] = []
        CURRENT = self

    # -- finding it --

    def mode(self) -> str:
        """"" (any install), "flatpak" or "native": <APP>_LITE_INSTALL, else ARTCRAFT_LITE_INSTALL."""
        for var in (f"{self.env_prefix}_LITE_INSTALL", "ARTCRAFT_LITE_INSTALL"):
            v = os.environ.get(var, "").strip().lower()
            if v:
                if v not in ("flatpak", "native"):
                    raise Failed(f"{var}={v}: use flatpak or native (or leave it unset for whichever is installed)")
                return v
        return ""

    def find(self) -> Install | None:
        """The install to run, looked for once: <APP>_LITE_CLI / <APP>_LITE_GUI when set; else the
        Flatpak (user or system); else a native one: on PATH, then an unpacked .tar.gz folder, bare
        binaries or an AppImage in ~/Applications, ~/.local/bin, ~/.local/opt or /opt (the newest version
        first), then on macOS the .app. <APP>_LITE_INSTALL or ARTCRAFT_LITE_INSTALL = flatpak or native
        keeps to that kind. None when nothing is found (install fails with what was looked for)."""
        if not self._searched:
            self._found, self._searched = self._search(), True
        return self._found

    def _search(self) -> Install | None:
        mode = self.mode()
        self._looked, self._notes = [], []
        if mode != "flatpak":
            given = self._given()
            if given:
                return given
        if mode != "native" and not WINDOWS:
            self._looked.append(f"the Flatpak {self.id}")
            if shutil.which("flatpak"):
                try:
                    ok = subprocess.run(["flatpak", "info", self.id], capture_output=True, timeout=30,
                                        stdin=subprocess.DEVNULL).returncode == 0
                except (OSError, subprocess.SubprocessError):
                    ok = False
                if ok:
                    return Install(self, "flatpak", where=f"the Flatpak {self.id}")
        if mode == "flatpak":
            return None
        found = list(self._native())
        for want in (lambda i: i.has_cli and (i._gui or i.kind == "appimage"), lambda i: i.has_cli, lambda i: True):
            for i in found:
                if want(i):
                    return i
        return None

    def _given(self) -> Install | None:
        cli = os.environ.get(f"{self.env_prefix}_LITE_CLI", "").strip()
        gui = os.environ.get(f"{self.env_prefix}_LITE_GUI", "").strip()
        if not (cli or gui):
            return None
        paths = []
        for var, v in ((f"{self.env_prefix}_LITE_CLI", cli), (f"{self.env_prefix}_LITE_GUI", gui)):
            # absolute: an AppImage is unpacked from another folder, and a bare name would be run through
            # PATH, not the file checked here (the 2026-12-03 review)
            p = Path(os.path.expanduser(v)).absolute() if v else None
            if p:
                self._looked.append(f"{var}={p}")
            if p and not _executable(p):
                raise Failed(f"{var}={v}: no such program (it must be an executable file: {p})")
            paths.append(p)
        cli_p, gui_p = paths
        image = next((_appimage(p) for p in paths if p and _appimage(p)), None)
        if image:
            return Install(self, "appimage", where=str(image), appimage=image)
        if cli_p and not gui_p and _executable(cli_p.parent / (self.gui_name + EXE)):
            gui_p = cli_p.parent / (self.gui_name + EXE)
        if gui_p and not cli_p and _executable(gui_p.parent / (self.cli_name + EXE)):
            cli_p = gui_p.parent / (self.cli_name + EXE)
        return Install(self, "native", str(cli_p) if cli_p else None, str(gui_p) if gui_p else None,
                       where=str(cli_p or gui_p))

    def _native(self):
        """Native installs, in the order they are preferred."""
        self._looked.append(f"{self.cli_name} on PATH")
        cli, gui = shutil.which(self.cli_name), shutil.which(self.gui_name)
        for found in (cli, gui):
            if found and _runs_flatpak(found):
                self._notes.append(f"{found} only runs the Flatpak, so it isn't counted")
        cli, gui = (None if not x or _runs_flatpak(x) else x for x in (cli, gui))
        image = next((_appimage(x) for x in (cli, gui) if x and _appimage(x)), None)
        if image:  # `photocraft` on PATH linked to (or renamed from) a release's AppImage
            yield Install(self, "appimage", where=f"{cli or gui} -> {image}", appimage=image)
        elif cli or gui:
            yield Install(self, "native", cli, gui, where=cli or gui)
        if WINDOWS:  # no AppImages or Linux folders there
            yield from self._windows()
            return
        dirs = [Path(os.path.expanduser(d)) for d in SEARCH_DIRS]
        self._looked.append(f"an AppImage ({self.name}*.AppImage, any case) or an unpacked {self.name} or "
                            f"{self.name}-* folder in {', '.join(SEARCH_DIRS)}")
        found = []  # (version, rank, Install): a folder before an AppImage of the same version
        for d in dirs:
            if not d.is_dir():
                continue
            c, g = (x if _executable(x) and not _runs_flatpak(x) else None
                    for x in (d / self.cli_name, d / self.gui_name))
            image = next((_appimage(x) for x in (c, g) if x and _appimage(x)), None)
            if image:
                found.append((_version_key(image.name, self.name), 1,
                              Install(self, "appimage", where=f"{c or g} -> {image}", appimage=image)))
            elif c or g:
                found.append(((), 0, Install(self, "native", str(c) if c else None, str(g) if g else None,
                                             where=str(c or g))))
            try:
                entries = sorted(d.iterdir())
            except OSError:
                continue
            for e in entries:
                low = e.name.lower()
                # photocraft-0.23.1-linux-x86_64.AppImage, PhotoCraft.AppImage, photocraft_0.23.1.appimage,
                # a folder photocraft-0.23.1-linux-x86_64/ or photocraft/; never the macOS CLI zip's folder
                # (only <app>-* was matched, so a renamed AppImage or ~/.local/opt/photocraft/ got a second
                # copy from install.sh: the 2026-12-03 review). Unversioned names sort after versioned ones.
                named = low in (self.name, self.name + ".appimage") or low.startswith((self.name + "-", self.name + "_"))
                if not named or low.startswith(self.cli_name + "-") or \
                        (e.name in (self.cli_name, self.gui_name) and not e.is_dir()):  # the bare binaries: above
                    continue
                ver = _version_key(e.name, self.name)
                if e.is_file() and (low.endswith(".appimage") or _appimage(e)):
                    if os.access(e, os.X_OK):
                        found.append((ver, 1, Install(self, "appimage", where=str(e), appimage=e)))
                    else:
                        self._notes.append(f"{e} isn't executable: chmod +x {e}")
                elif e.is_dir():
                    for b in (e / "bin", e):
                        c, g = b / self.cli_name, b / self.gui_name
                        if _executable(c) or _executable(g):
                            found.append((ver, 0, Install(self, "native", str(c) if _executable(c) else None,
                                                          str(g) if _executable(g) else None, where=str(e))))
                            break
        found.sort(key=lambda t: (t[0], -t[1]), reverse=True)
        yield from (i for _, _, i in found)
        if MACOS:
            yield from self._mac()

    def win_dirs(self) -> list[Path]:
        """The folders a Windows install may be in: each of WIN_DIRS (variables expanded; unset ones
        skipped) with <App>, <App> without spaces or <app>, and any <app>-<version> folder, newest first."""
        roots, seen = [], set()
        for d in WIN_DIRS:
            p = os.path.expanduser(os.path.expandvars(d))
            if "%" in p or not p:
                continue
            key = os.path.normcase(os.path.abspath(p))
            if key not in seen:
                seen.add(key)
                roots.append(Path(p))
        out = []
        for root in roots:
            for n in dict.fromkeys((self.title, self.title.replace(" ", ""), self.name)):
                out.append(root / n)
            try:
                versioned = [e for e in root.iterdir() if e.is_dir() and e.name.lower().startswith(
                    (self.name + "-", self.name + "_")) and not e.name.lower().startswith(self.cli_name + "-")]
            except OSError:
                versioned = []
            out += sorted(versioned, key=lambda e: _version_key(e.name, self.name), reverse=True)
        return out

    def _windows(self):
        """Windows: <app>-cli.exe and <app>.exe in a WIN_DIRS folder (or its bin\\), as the release's
        installer leaves them in C:\\Program Files\\<App>; an install with both first."""
        self._looked.append(f"{self.cli_name}.exe in {self.title} or {self.name}-* under "
                            f"{', '.join(WIN_DIRS)}")
        partial = []
        for d in self.win_dirs():
            for b in (d, d / "bin"):
                c, g = b / (self.cli_name + EXE), b / (self.gui_name + EXE)
                c, g = (str(x) if _executable(x) else None for x in (c, g))
                if c and g:
                    yield Install(self, "native", c, g, where=str(d))
                elif c or g:
                    partial.append(Install(self, "native", c, g, where=str(d)))
        yield from partial

    def _mac(self):
        """macOS (untested: no Mac here): the .dmg's /Applications/<App>.app, and the CLI from its own .zip,
        unzipped to ~/Applications/<app>-cli-<version>-macos-universal/<app>-cli (or on PATH)."""
        self._looked.append(f"{self.title}.app in /Applications or ~/Applications, and {self.cli_name} on PATH "
                            f"or in ~/Applications/{self.cli_name}-*/")
        cli = shutil.which(self.cli_name)
        if not cli:
            zips = []
            for d in MAC_DIRS:
                d = Path(os.path.expanduser(d))
                if d.is_dir():
                    for e in d.glob(f"{self.cli_name}-*"):
                        if _executable(e / self.cli_name):
                            zips.append((_version_key(e.name, self.cli_name), str(e / self.cli_name)))
            cli = max(zips)[1] if zips else None
        for d in MAC_DIRS:
            d = Path(os.path.expanduser(d))
            for bundle in (d / f"{self.title}.app", d / f"{self.title.replace(' ', '')}.app"):
                macos = bundle / "Contents" / "MacOS"
                for exe in (macos / self.gui_name, macos / self.title, macos / self.title.replace(" ", "")):
                    if _executable(exe):
                        yield Install(self, "macos", cli, str(exe), where=str(bundle))
                        return
        if cli:
            yield Install(self, "macos", cli, None, where=cli)

    def get_it(self) -> str:
        """How to install the app, said plainly."""
        if WINDOWS:
            return (f"install it from the ArtCraft launcher, or run the Windows installer from "
                    f"{RELEASES.format(name=self.name)} (it puts {self.gui_name}.exe and {self.cli_name}.exe in "
                    f"Program Files\\{self.title}). Or set {self.env_prefix}_LITE_CLI to its {self.cli_name}.exe")
        return (f"install it with install.sh (the Flatpak), or get a release from {RELEASES.format(name=self.name)}: "
                f"the .AppImage (into ~/Applications, chmod +x), the .deb, .rpm or Arch package, or the .tar.gz "
                f"(unpack it in ~/.local/opt); on macOS the .dmg plus the {self.cli_name} .zip (unzip it in "
                f"~/Applications). Or set {self.env_prefix}_LITE_CLI to its {self.cli_name}")

    def no_cli(self, found: "Install") -> str:
        """The message for an install without the headless CLI. It never sends the user to a plain
        install.sh run, which counts this install and skips the app (the 2026-12-03 review: a loop)."""
        if WINDOWS:
            return (f"found {self.title} at {found.where}, but not its {self.cli_name}.exe, the part the tools "
                    f"run. The Windows release puts it next to {self.gui_name}.exe ({RELEASES.format(name=self.name)}):"
                    f" reinstall it, put it on PATH or set {self.env_prefix}_LITE_CLI to it")
        return (f"found {self.title} at {found.where}, but not its {self.cli_name}, the part the tools run. Every "
                f"release has it ({RELEASES.format(name=self.name)}: the .tar.gz's bin/, the .deb, .rpm and Arch "
                f"package, the AppImage; on macOS its own .zip): put it on PATH or set {self.env_prefix}_LITE_CLI "
                f"to it. Or use the Flatpak: {self.env_prefix}_LITE_INSTALL=flatpak ./install.sh {self.name}-lite")

    def missing(self) -> str:
        """The not-installed message: what was looked for, and how to install it."""
        self.find()
        mode = self.mode()
        looked = "; ".join(self._looked) or "nothing"
        only = f" ({self.env_prefix}_LITE_INSTALL or ARTCRAFT_LITE_INSTALL is {mode}, so only that kind)" if mode else ""
        notes = "".join(f"; {n}" for n in self._notes)
        return f"{self.title} isn't installed: looked for {looked}{only}{notes}. To use it, {self.get_it()}"

    @property
    def install(self) -> Install:
        """The found install, or fail saying what was looked for and how to install it."""
        try:
            found = self.find()
        except Failed as e:
            fail(str(e))
        if found is None:
            fail(self.missing())
        return found

    def installed(self) -> bool:
        """Is there an install with the headless CLI? (Never fails.)"""
        try:
            found = self.find()
        except Failed:
            return False
        return found is not None and found.has_cli

    def sandboxed(self) -> bool:
        """Does the app see only home and /tmp? True for the Flatpak, and when nothing is found (the limits
        stay until an install says otherwise)."""
        try:
            found = self.find()
        except Failed:
            return True
        return found is None or found.sandboxed

    # -- running it --

    def launch(self, *args, gui: bool = False, tool: str | None = None, env: dict | None = None,
               secret_env: dict | None = None, die_with_parent: bool | None = None) -> Launch:
        """A command for the found install: the headless CLI (the default), the app's window (gui=True),
        or a helper program the Flatpak runtime carries (tool="fc-list": natively your system's, Failed
        when it isn't on PATH). env: settings (Flatpak: --env=K=V arguments as well as the process
        environment; natively the process environment). secret_env: tokens, only ever in the process
        environment, never argv (Flatpak passes the environment in). die_with_parent: the Flatpak's
        --die-with-parent, on for the CLI and tools, off for the window (a live app outlives the tool);
        natively there is none, so the tools' own kill paths cover it. Run it as
        subprocess.Popen(run.argv, env=run.env, ...)."""
        return self.install.command(*args, gui=gui, tool=tool, env=env, secret_env=secret_env,
                                    die_with_parent=die_with_parent)

    def version(self) -> Version | None:
        """The found install's version and source commit, from `<cli> --version` (read once)."""
        return self.install.version()

    def stamp(self) -> str:
        """A cheap key that changes when the found install does (see Install.stamp)."""
        return self.install.stamp()

    def cli(self, *args: str, input: str | None = None, timeout: int = 900, ok_codes=(0,),
            env: dict | None = None) -> str:
        """One headless CLI call: its stdout, or fail with its last error line."""
        run = self.launch(*args, env=env)
        try:
            proc = subprocess.run(run.argv, input=input, capture_output=True, text=True, timeout=timeout,
                                  env=run.env)
        except FileNotFoundError:
            fail(f"can't run {run.argv[0]}: {self.missing()}")
        except subprocess.TimeoutExpired:
            fail(f"{self.cli_name} took longer than {timeout} s")
        if proc.returncode not in ok_codes:
            self.check_installed(proc.stderr)
            err = [ln for ln in (proc.stderr or proc.stdout).strip().splitlines() if ln.strip()]
            raise Failed((err[-1] if err else f"{self.cli_name} exited {proc.returncode}").removeprefix("error: "))
        return proc.stdout

    def json(self, *args: str, **kw):
        out = self.cli(*args, **kw)
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            raise Failed(f"{self.cli_name} did not answer in JSON: {out.strip()[:200]}")

    def stopped(self, proc, log) -> None:
        """While waiting for a live app to open: fail at once when the app's own process has exited, with
        the last line of its log. A native app with no display (WSL2 without WSLg) dies at once with
        "cannot open display", and the tools waited 45 s to say it timed out (the 2026-12-03 review). Not
        under Flatpak, where `flatpak run` may hand off and exit by design, nor on exit 0 (a hand-off to a
        window already open, which may still open the port)."""
        if proc.poll() in (None, 0) or self.sandboxed():
            return
        try:
            lines = [ln.strip() for ln in Path(log).read_text(errors="replace").splitlines() if ln.strip()]
        except OSError:
            lines = []
        fail(f"{self.title} stopped at once (exit {proc.returncode})" + (f": {lines[-1]}" if lines else "")
             + f"; see {log}")

    def check_installed(self, stderr: str) -> None:
        """Flatpak's own "not installed" (the app removed since it was found): say so plainly."""
        if self.id in (stderr or "") and "not installed" in stderr:
            self._searched = False
            fail(self.missing())


# ---------- files ----------

def resolve(name: str, base: Path, what: str) -> Path:
    """An input file: ~ expanded, relative to the plan's folder (else the current one), inside the sandbox."""
    p = Path(os.path.expanduser(str(name)))
    if not p.is_absolute():
        p = (base / p) if (base / p).exists() or not (Path.cwd() / p).exists() else Path.cwd() / p
    p = p.resolve()
    if not p.exists():
        raise Failed(f"{what}: no such file: {p}")
    if not in_sandbox(p):
        raise Failed(f"{what}: {p} is outside your home folder and /tmp, which the app can't read: "
                     "copy it into your home folder")
    return p


PLAN_ENDINGS = (".txt", ".plan", ".md")


def plan_and_out(args: list[str], plan_first: bool = True) -> list[str]:
    """`make` takes a PLAN and an OUT; tools differ in which comes first (PLAN OUT, or OUT PLAN
    like `edit IN OUT PLAN`). Models trained on one skill write the other order, so put the two
    first arguments in this tool's order when it's clear which is the plan: lines (a newline) or an
    existing file, opposite a not-yet-existing file name or a folder (no ending); else a file name or
    folder opposite words. A missing file named like a plan (.txt .plan .md) in the plan's place is
    left there, so the tool says "no such file" instead of reading the other file (perhaps the old
    OUT of a --replace remake) as the plan; it moves only opposite plan words, or as an .md OUT
    opposite an existing .txt/.plan file."""
    if len(args) < 2:
        return args
    plan, out = (args[0], args[1]) if plan_first else (args[1], args[0])

    def is_plan(a: str) -> bool:
        return "\n" in a or Path(a).expanduser().is_file()

    def one_word(a: str) -> bool:
        return "\n" not in a and " " not in a

    def file_name(a: str) -> bool:  # out.docx, ~/x/y.png: one word with an ending
        return one_word(a) and bool(re.fullmatch(r"\.[A-Za-z0-9]{1,6}", Path(a).suffix))

    def folder(a: str) -> bool:  # ~/texout, /tmp/x/bricks: one path-like word, no ending
        return one_word(a) and not Path(a).suffix and (a.startswith(("/", "~", ".")) or path_start(a) or path_sep_in(a) or
                                                        Path(a).expanduser().is_dir())

    def words(a: str) -> bool:  # plan text, not a file name or a path
        return "\n" in a or (" " in a and not path_start(a) and not Path(a).exists())

    ending = Path(plan).suffix.lower()
    if one_word(plan) and ending in PLAN_ENDINGS and not Path(plan).expanduser().exists():
        swap = (words(out) and not file_name(out)) or \
               (ending == ".md" and Path(out).suffix.lower() in (".txt", ".plan") and Path(out).expanduser().is_file())
    else:
        swap = (file_name(plan) or folder(plan)) and not is_plan(plan) and \
               (is_plan(out) or (words(out) and not file_name(out)))
    if swap:
        plan, out = out, plan
    return ([plan, out] if plan_first else [out, plan]) + args[2:]


def out_path(out: str, inputs: list[Path], kinds: tuple[str, ...] = ()) -> Path:
    """Where to save: never an input, in an existing folder inside the sandbox, with a known ending."""
    dst = Path(out).expanduser().resolve()
    if dst in inputs:
        fail("OUT is one of the input files: pick a new name, inputs are never overwritten")
    if not dst.parent.is_dir():
        fail(f"no such folder: {dst.parent}")
    if not in_sandbox(dst.parent):
        fail(f"{dst.parent} is outside your home folder and /tmp, where the app can't write")
    if kinds and dst.suffix.lower() not in kinds:
        fail(f"can't save {dst.suffix or 'a file without an ending'}: use {' '.join(kinds)}")
    refuse_existing(dst)
    return dst


def guard_outputs(targets, inputs=()) -> None:
    """EVERY file a job will write (OUT, OUT-1.png, OUT.json, split parts, frame folders...), checked
    before anything is written: none may be an input, even with --replace (inputs: every file the plan
    reads: pictures, decals, inserts, referenced media); then each existing one needs --replace."""
    ins = [Path(p).expanduser().resolve() for p in inputs]
    outs = [Path(t).expanduser().resolve() for t in targets]
    for t in outs:
        if t in ins or (t.exists() and any(i.exists() and os.path.samefile(t, i) for i in ins)):
            fail(f"{t} is one of the input files: pick a new name, inputs are never overwritten")
    for t in outs:
        refuse_existing(t)


def refuse_existing(dst: Path) -> None:
    """An existing OUT (a file, or a folder with files in it) is the user's: refuse unless --replace."""
    busy = dst.is_file() or (dst.is_dir() and any(dst.iterdir()))
    if busy and not REPLACE:
        fail(f"{dst} already exists: pick a new name (or add --replace to replace it)")


def read_plan_text(arg: str, words=()) -> tuple[str, Path]:
    """A plan given as a file name, or as the text itself (one line, or several)."""
    p = Path(arg).expanduser()
    if "\n" in arg or arg.lstrip().startswith(("{", "[")) or not os.path.isfile(p):
        if "\n" not in arg and not arg.lstrip().startswith(("{", "[")) and words and \
                arg.split(" ")[0].lower() not in words and not re.match(r"[a-z]+\.[a-zA-Z.]+", arg):
            fail(f"can't read the plan: no such file: {p.resolve()}")
        return arg, Path.cwd()
    try:
        return p.read_text(), p.resolve().parent
    except (OSError, UnicodeDecodeError) as e:
        fail(f"can't read the plan: {e}")


# ---------- collecting every problem ----------

class Problems:
    """Everything wrong with a plan, gathered so one run reports it all."""

    def __init__(self) -> None:
        self.items: list[str] = []

    def add(self, where: str, msg: str) -> None:
        self.items.append(f"{where}: {msg}")

    def number(self, d: dict, key: str, where: str, default=None, low=None, high=None):
        """A finite number: JSON numbers, numeric text ("1.50" -> 1.5, "007" -> 7, "1e3" -> 1000.0) and
        times (1:05 -> 65.0). NaN and Infinity never pass."""
        v = d.get(key, default)
        if v is None:
            return None
        written = v  # what the plan says, for the message (1e400 is "1e400", not Infinity)
        if isinstance(v, str) and re.fullmatch(r"\d+(:[0-5]?\d){1,2}(\.\d+)?", v):  # 1:05 or 1:02:03.5
            v = sum(float(x) * 60 ** k for k, x in enumerate(reversed(v.split(":"))))
        elif isinstance(v, str) and NUMBER.fullmatch(v.strip()):
            v = int(v) if re.fullmatch(r"\s*[+-]?\d+\s*", v) else float(v)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            self.add(where, f"{key} must be a number, not {json.dumps(written)}")
            return default
        if low is not None and v < low:
            self.add(where, f"{key} must be at least {fmt(low)}")
            return default
        if high is not None and v > high:
            self.add(where, f"{key} must be at most {fmt(high)}")
            return default
        return v

    def flag(self, d: dict, key: str, where: str, default=False) -> bool:
        v = d.get(key, default)
        if not isinstance(v, bool):
            self.add(where, f"{key} must be true or false")
            return default
        return v

    def choice(self, d: dict, key: str, where: str, options, default=None):
        v = d.get(key, default)
        if v is None or v in options:
            return v
        self.add(where, f'{key} must be one of: {", ".join(map(str, options))} (not {json.dumps(v)})'
                        f"{did_you_mean(str(v), options)}")
        return default

    def color(self, d: dict, key: str, where: str, default=None):
        v = d.get(key, default)
        if v is None or (isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v)):
            return v
        self.add(where, f"{key} must look like #ffcc00, not {json.dumps(v)}")
        return default

    def keys(self, d: dict, allowed, where: str, usage: str = "") -> None:
        for k in sorted(set(d) - set(allowed)):
            self.add(where, f'unknown setting "{k}"{did_you_mean(k, allowed)} '
                            + (f"(usage: {usage})" if usage else
                               f'(settings here: {", ".join(sorted(allowed)) or "none"})'))


def did_you_mean(word: str, choices) -> str:
    choices = [str(c) for c in choices]
    low = {c.lower(): c for c in choices}
    near = difflib.get_close_matches(word.lower(), list(low), n=1, cutoff=0.6)
    if not near:
        near = [c for c in low if word and (c.startswith(word.lower()) or word.lower() in c)][:1]
    return f'; did you mean "{low[near[0]]}"?' if near else ""


def report(chk: Problems, then: str = "saved") -> None:
    """Print every problem, sorted by line, and stop; or do nothing when there are none."""
    if not chk.items:
        return
    print(f"FAILED: {len(chk.items)} problem(s) in the plan:")
    line = lambda p: int(m.group(1)) if (m := re.match(r"line (\d+):", p)) else 0  # noqa: E731
    for p in sorted(chk.items, key=line):
        print("  " + p)
    print(f"nothing was {then}; fix these in the plan file and run again. Never write code to repair a plan.")
    sys.exit(1)


# ---------- plan lines ----------

KV = re.compile(r'\s([A-Za-z_][\w.-]*)=("(?:[^"\\]|\\.)*"|\S+)\s*$')
LOOSE = re.compile(r'^(.*)\s([A-Za-z_][\w.-]*)=(\S.*)$')  # the LAST key= takes the rest: text=AMMO 42
NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


class Num(float):
    """A number written in a way JSON would respell (2.50, 1e3, 1.0): a float everywhere (sums, checks,
    isinstance(v, float), json.dumps -> 2.5), whose str() and f"{v}" give back the text as written
    (.raw), so a caption or password made from it keeps every character."""

    def __new__(cls, x: float, raw: str):
        self = super().__new__(cls, x)
        self.raw = raw
        return self

    def __reduce__(self):  # copy, deepcopy and pickle rebuild it with its spelling
        return (type(self), (float(self), self.raw))

    def __str__(self) -> str:
        return self.raw

    def __format__(self, spec: str) -> str:
        return self.raw if not spec else super().__format__(spec)


class Int(int):
    """An integer written in a way JSON would respell (-0): an int everywhere, str() gives .raw."""

    def __new__(cls, x: int, raw: str):
        self = super().__new__(cls, x)
        self.raw = raw
        return self

    def __reduce__(self):
        return (type(self), (int(self), self.raw))

    def __str__(self) -> str:
        return self.raw

    def __format__(self, spec: str) -> str:
        return self.raw if not spec else super().__format__(spec)


def value(v: str):
    """key=value values: JSON when it parses (3.5, true, null, "a b", [1]), else the text itself.
    A number JSON would respell (2.50, 0.50, 1e3, -0) is still a number (a Num or Int: a float/int for
    every check, sum and json.dumps) whose str() is the text as written, so a caption or password
    keeps its spelling. NaN and Infinity stay text (no number check accepts them). true and null still
    become True and None: a tool that wants a setting's exact text uses raw_value().
    A quoted path is taken as written: its \\ are folder separators, never JSON escapes ("C:\\Users\\..."
    kept its quotes, as \\U is no escape; "C:\\temp\\new.txt" became a tab and a newline: 2026-12-10)."""
    if len(v) >= 2 and v[0] == v[-1] == '"' and "\\" in v and path_start(v[1:-1]):
        return v[1:-1]
    try:
        x = json.loads(v)
    except json.JSONDecodeError:
        return v
    if isinstance(x, float) and not math.isfinite(x):
        return v
    if isinstance(x, (int, float)) and not isinstance(x, bool) and json.dumps(x) != v:
        return Num(x, v) if isinstance(x, float) else Int(x, v)
    return x


class Opts(dict):
    """Settings read off a plan line by settings(): a plain dict of values, plus .raw = {key: the text
    exactly as written, quotes taken off}. A copy made with dict(...) loses .raw (raw_value() still
    gives a Num's or Int's spelling)."""

    def __init__(self, *args, **kw) -> None:
        super().__init__(*args, **kw)
        self.raw: dict[str, str] = {}


def raw_value(opts: dict, key: str, default=None):
    """A setting's exact text, for settings that are words, not numbers or flags (passwords, captions,
    text=): `password=1.50` -> "1.50", `text=true` -> "true", `x=null` -> "null". From settings()'s Opts
    it is the text as written (quotes taken off); from any other dict, a Num/Int's own spelling, or the
    value written back as text (True -> "true", None -> "null", 2.5 -> "2.5"). default when the key is
    missing."""
    raw = getattr(opts, "raw", None)
    if isinstance(raw, dict) and key in raw:
        return raw[key]
    if key not in opts:
        return default
    v = opts[key]
    if isinstance(v, (str, Num, Int)):
        return str(v)
    return json.dumps(v, ensure_ascii=False)


def unquote(s: str) -> str:
    s = s.strip()
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'" else s


def settings(s: str) -> tuple[Opts, str]:
    """Peel key=value settings off the end of a line; return them (an Opts: a dict, with each setting's
    exact text in .raw for raw_value()) and what is left."""
    opts = Opts()
    while True:
        if m := KV.search(s):
            if m.group(1) not in opts:
                v = value(m.group(2))
                opts[m.group(1)] = v
                opts.raw[m.group(1)] = v if m.group(2).startswith('"') and isinstance(v, str) else m.group(2)
        elif m := LOOSE.match(s):  # the rest of the line after the last key= is its value (quotes optional)
            if m.group(2) not in opts:
                opts[m.group(2)] = opts.raw[m.group(2)] = unquote(m.group(3))
            s = m.group(1)
            continue
        else:
            return opts, s
        s = s[:m.start()]


def plan_lines(text: str):
    """(where, line) for each meaningful line: bullets, numbering and # comments dropped."""
    for n, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"^\s*(?:[-*]|\d+[.)])\s+", "", raw).strip()
        if line and not line.startswith("#"):
            yield f"line {n}", line


def parse_step(where: str, rest: str, chk: Problems) -> dict | None:
    """`ID key=value ...` or `ID {json}` -> {"_where", "id", "params"}; None (and a problem) if broken."""
    ident, _, params = rest.strip().partition(" ")
    params = params.strip()
    if params.startswith("{"):
        try:
            p = json.loads(params)
        except json.JSONDecodeError as e:
            chk.add(where, f"the step's {{...}} is not valid JSON ({e.msg} at column {e.colno}): rewrite it")
            return None
    else:
        p, left = settings(" " + params)
        if left.strip():
            chk.add(where, f'"{left.strip()}" is not key=value: write params as key=value or one {{...}}')
            return None
    return {"_where": where, "id": ident, "params": p}


def parse_steps(text: str, chk: Problems) -> list[dict]:
    """A step list: lines (an optional leading `step` word), or a JSON list of [command, params]."""
    if text.lstrip().startswith("["):
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as e:
            chk.add("steps", f"not valid JSON (line {e.lineno}, column {e.colno}: {e.msg}); write one step "
                             "per line instead: ID key=value")
            return []
        out = []
        for i, s in enumerate(raw if isinstance(raw, list) else [], 1):
            s = [s, {}] if isinstance(s, str) else s
            if not (isinstance(s, list) and 1 <= len(s) <= 2 and isinstance(s[0], str)):
                chk.add(f"steps[{i}]", f"is not [command, params]: {json.dumps(s)[:80]}")
                continue
            out.append({"_where": f"steps[{i}]", "id": s[0], "params": s[1] if len(s) == 2 else {}})
        return out
    out = []
    for where, line in plan_lines(text):
        if line.split(" ")[0].lower() in ("step", "steps"):
            line = line.partition(" ")[2]
        if s := parse_step(where, line, chk):
            out.append(s)
    return out


def param_names(schema) -> set[str] | None:
    """Parameter names from a command's schema: a JSON-schema dict, a {name: ...} dict, a list of
    {"name"} entries, or a one-line doc string like {"clip":id,"value":num?}. None when unknown."""
    if schema is None:
        return None
    if isinstance(schema, dict):
        if isinstance(schema.get("properties"), dict):
            return set(schema["properties"])
        return set(schema) or None
    if isinstance(schema, list):
        names = {p.get("name") or p.get("id") for p in schema if isinstance(p, dict)}
        return {n for n in names if n} or None
    if isinstance(schema, str):
        quoted = set(re.findall(r'"([A-Za-z_]\w*)"\s*:', schema))
        if quoted:
            return quoted
        return prose_params(schema)
    return None


def prose_params(doc: str) -> set[str] | None:
    """Top-level names of a prose signature such as `{control?: id, value?: number, ids?} — text`, or
    alternatives `{layer?, index?} | {layer?, above?: id}` (every group counts). None when it is
    open-ended (`...`) or not a {...} signature. After a `|` (an alternative value, or `| dir?`)
    only a word marked `name?` or `name:` counts, so `id|null` adds nothing."""
    doc = doc.strip()
    if not doc.startswith("{"):
        return None
    head = re.split(r"\s(?:→|—|->)\s", doc)[0]
    names: set[str] = set()
    depth, piece, after_bar = 0, "", False

    def take():
        pat = r"\s*([A-Za-z_]\w*)(?:\?|(?=\s*:))" if after_bar else r"\s*([A-Za-z_]\w*)\??(?=\s*(?::|\(|\[|$))"
        if m := re.match(pat, piece):
            names.add(m.group(1))

    for ch in head:
        if ch == "{" and depth == 0:
            depth, piece, after_bar = 1, "", False
            continue
        if ch in "{[(":
            depth += 1
        elif ch in "}])":
            depth -= 1
            if depth == 0:
                take()
                piece = ""
            else:
                piece += " "
            continue
        if depth == 1 and ch in ",;|":
            take()
            piece, after_bar = "", ch == "|"
        elif depth >= 1:
            piece += ch if depth == 1 else " "
    if "..." in head or "…" in head:
        return None
    return names or None


# ---------- raw steps that write files ----------

# Command ids are read word by word: parts split on . : /, each part on _ - and camelCase
# (file.export.quickExportAsPng -> [file] [export] [quick export as png]); a lowercase compound is split as
# its camelCase spelling would be (file.autosave -> [file] [auto save], like file.autoSave). The verb is the
# first word of the last part.
STRONG_WRITES = {"export", "exports", "dump", "backup", "serialize"}       # anywhere in the last part
VERB_WRITES = {"publish", "package"}                                       # as the verb only
AMBIGUOUS = {"save", "bounce", "render", "print", "write"}                 # judged by context (see step_files)
# lowercase compounds read as two words: autosave, quicksave, saveas, savecopy, saveall, exportall
COMPOUND = re.compile(r"(auto|quick)(save|export|backup)|(save|export)(as|copy|all)")
# after save/bounce/render/print in the same part: it surely makes a file
TO_FILE = {"as", "copy", "a", "to", "bytes", "version", "frame", "frames", "all", "metadata", "template", "file",
           "files", "pdf", "png", "jpg", "jpeg", "image", "images", "movie", "video", "booklet",
           "sidecar", "sidecars", "disk", "mix", "stems", "audio"}
# where a save/bounce/render keeps its result inside the app (presets, templates, tracks...), when such a
# word comes before the verb (brush.presets.save, track.bounce) or right after it (savePreset)
IN_APP = {"preset", "presets", "template", "templates", "style", "styles", "swatch", "swatches", "workspace",
          "workspaces", "snapshot", "snapshots", "brush", "brushes", "track", "tracks", "selection", "state",
          "states", "bookmark", "bookmarks", "favorite", "favorites", "shortcut", "shortcuts", "layout", "layouts",
          "view", "views", "palette", "palettes", "macro", "macros", "keymap", "preview", "previews", "thumbnail",
          "thumbnails", "clip", "clips", "region", "regions", "cache", "lane", "lanes"}
FILE_AREAS = {"file", "files", "document", "doc", "project", "workbook", "package", "session", "drawing",
              "presentation", "deck", "app", "catalog", "library", "disk"}
# a last part that asks or sets, never writes: export.presets, file.export_formats, export.set, export.add
# (a layer's export settings), getExportPath
QUERIES = {"get", "list", "set", "describe", "inspect", "show", "query", "cancel", "clear", "reset", "estimate",
           "validate", "can", "is", "has", "choose", "pick", "toggle", "enable", "disable", "open", "close",
           "add", "update", "remove", "delete", "check"}
QUERY_ENDS = {"status", "settings", "options", "formats", "format", "info", "list", "presets", "profiles",
              "defaults", "history", "progress", "capabilities", "schema", "path", "paths", "folder", "dir",
              "name", "names", "size", "types", "kinds", "queue", "jobs", "help", "templates", "imports",
              "preferences"}
# an earlier part that holds preferences: pref.autoSave, script.settings.save set options, write no file
PREFS = {"pref", "prefs", "preference", "preferences", "settings", "setting", "config"}
# a word of the last part that reads files (import, place, insertPicture, styles.copyFrom), or asks
READ_VERBS = {"import", "imports", "open", "load", "read", "place", "insert", "inspect", "browse", "relink", "scan",
              "probe", "add", "link", "attach", "embed", "from", "replace", "change", "apply", "bind", "reuse",
              "get", "list", "describe", "show", "query", "find", "check", "estimate", "validate", "compare", "info"}
# a doc sentence that says the command writes a file: "writes a .lccurve JSON file", "replaces an existing
# output", "(writes the contents there)", "saves it to disk", "keeps the steps as <folder>/<name>.json"
WRITE_DOC = re.compile(
    r"\b(?:writes|saves|exports|dumps|renders|bounces|overwrites|engraves)\s(?!\s*(?:nothing|no\b))"
    r"[^.;→\n]{0,60}?"
    r"(?:\bfiles?\b(?!')|\bfolders?\b(?!')|\bsidecars?\b|\bdisk\b|\bthere\b|\bpath\b|(?<![\w.])\.[a-z][a-z0-9]{1,7}\b"
    r"|\b(?:PDF|PNG|JPE?G|TIFF?|DNG|JSON|CSV|SVG|MP4|WAV|ZIP|XML|HTML)\b)"
    r"|\breplaces? an existing (?:output|file)"
    r"|\bkeeps\s[^.;→\n]{0,40}?\bas\s<[^>\s]+>/[^\s.]*\.[a-z][a-z0-9]{1,7}\b"
    r"|\b(?:creates?|moves?|renames?|deletes?|trash(?:es)?|removes?)\s[^.;→\n]{0,60}?(?<!stay )\bon disk\b(?!\s+stay)",
    re.I)
READ_DOC = re.compile(r"\b(?:read|import|open|place|load|inspect|link|embed|relink)(?:s|ing|ed)?\b", re.I)
# the first word of an earlier part that reads files (insert.picture, place.styles)
READ_AREAS = {"import", "open", "load", "read", "place", "insert", "link", "attach", "embed", "relink", "browse"}
# verbs that never make the file or folder they name: a missing one is left for the app to report
NO_NEW_FILE = {"remove", "delete", "forget", "drop", "close", "discard", "unlink", "uninstall", "install", "run",
               "execute", "go", "select", "recover", "use", "restore"}
# verbs that make the file a path/file/dir param names (anim.savePreset path=, brush.saveLibrary path=), whether
# it exists or not
SAVERS = {"save", "bounce", "render", "write"}
# params that may name a file or folder: path, paths, file, filename, out, output, dest, target, dir, xxxPath...
PATH_KEYS = re.compile(r"(?:^|_)(?:paths?|files?|filenames?|out|outputs?|dest|destination|targets?|folders?|"
                       r"dirs?|directory)$|[a-z](?:Paths?|Files?|Filename|Dir|Directory|Folder|Output|Dest|Destination)$")
FILE_KEYS = re.compile(r"(?:^|_)(?:files?|filenames?|out|outputs?|dest|destination)$|[a-z](?:Files?|Filename|Output)$")
# params whose text is a file or folder name, whatever it looks like (mypreset, newproj), unless the doc says the
# param is something else (path|prop, "path (SVG path data)", "file (its id)", "dir: 1|-1"). target, out, output,
# dest and destination are not among them: in the apps' lists they are layers, fill|stroke, in/out points,
# cells ("F2") and frames, so they count only when the doc calls them a path ("output?: path|template").
NAME_KEYS = re.compile(r"(?:^|_)(?:paths?|files?|filenames?|dirs?|director(?:y|ies))$|[a-z](?:Paths?|Files?|Filenames?|"
                       r"Dirs?|Directory)$")
# folder params name a folder on disk only when the doc speaks of files: mostly they are a package's
# Resources folder, a Library or template-browser folder, a track folder
FOLDER_KEYS = re.compile(r"(?:^|_)folders?$|[a-z]Folders?$")
FILEISH = re.compile(r"\b(?:paths?|files?|folders?|director(?:y|ies)|disk|absolute|filename|url)\b"
                     r"|(?<![\w.])\.[a-z][a-z0-9]{1,7}\b"
                     r"|\b(?:GPX|PNG|JPE?G|SVG|PDF|JSON|CSV|XML|WAV|MP4|DXF|DWG)\b", re.I)
# the same, for a folder param: its doc saying "folder" proves nothing (a Library folder, a template-browser folder)
DISKISH = re.compile(FILEISH.pattern.replace("folders?|", ""), re.I)
NOT_FILEISH = re.compile(r"\bpath data\b|\bids?\b|\buid\b|\blayers?\b|\belements?\b|\bnodes?\b|\bcells?\b|\baction\b|"
                         r"\bpropert(?:y|ies)\b|\bkeyframes?\b|\bdirection\b|\bbool\b|\bnumber\b|\bhandles?\b|"
                         r"\btrue\b|\bfalse\b|^[:\s(]*-?\d", re.I)
# a param note that says the step writes there: "(write the preview there as a PNG)", "(save the merged document)"
WRITE_NOTE = re.compile(r"\b(?:write|writes|save|saves|saveas|export|exports|render|renders)\b(?!\.)", re.I)
# a doc that says the folder a param names receives files: "use that folder instead (must ... accept writes)"
WRITES_THERE = re.compile(r"\baccepts? writes\b|\bwhere (?:this|the) \w+ (?:keeps|stores|writes)\b", re.I)
# a param whose name says it is where results go: outputDir, previewPath, savePath, out_file, exportFolder
OUTPUT_KEYS = re.compile(r"(?:^|_)(?:out|output|dest|destination|save|export|render|preview)_?(?:paths?|files?|"
                         r"filenames?|dirs?|directory|folders?)$", re.I)
MEDIA = ("png", "jpg", "jpeg", "gif", "webp", "tif", "tiff", "bmp", "psd", "svg", "pdf", "json", "txt", "md", "csv",
         "tsv", "xml", "html", "mp4", "mov", "mkv", "webm", "wav", "mp3", "flac", "ogg", "m4a", "aif", "aiff", "mid",
         "midi", "zip", "docx", "xlsx", "pptx", "odt", "ods", "odp", "epub", "glb", "gltf", "obj", "stl", "fbx",
         "exr", "hdr", "dng", "avif", "jxl", "cube", "xmp", "ttf", "otf", "dxf", "dwg", "lut", "icc", "gpl", "lrtemplate")


class StepFiles(NamedTuple):
    writes: str | None   # why the step may write or change a file (None: it doesn't, as far as can be told)
    reads: list          # existing files and folders it names, resolved Paths: guard them like inputs


def _words(part: str) -> list[str]:
    """quickExportAsPng -> [quick, export, as, png]; export_png -> [export, png]; PDFExport -> [pdf, export];
    autosave -> [auto, save] (as autoSave)."""
    out = []
    for chunk in re.split(r"[_\-\s]+", part):
        for w in re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", chunk):
            m = COMPOUND.fullmatch(w.lower())
            out += [x for x in m.groups() if x] if m else [w]
    return [w.lower() for w in out]


def _writer_verb(ident: str, doc: str = "") -> str | None:
    """The part of a command id that says it writes a file, as written (keyword.export -> "export",
    file.saveACopy -> "saveACopy", file.export.artboardsToPdf -> "export"), or None. See step_files."""
    raw = [x for x in re.split(r"[.:/]", ident) if x]
    parts = [_words(x) for x in raw]
    if not parts or not parts[-1]:
        return None
    if len(parts) == 1 and len(parts[0]) > 1 and parts[0][0] not in AMBIGUOUS | STRONG_WRITES | VERB_WRITES:
        parts = [parts[0][:1], parts[0][1:]]           # doc_export_text: the first word names the area
        raw = [raw[0], raw[0]]
    last, before = parts[-1], [w for p in parts[:-1] for w in p]
    if last[0] in QUERIES or last[-1] in QUERY_ENDS:
        return None
    if any(w in STRONG_WRITES for w in last):
        return raw[-1]
    if last[0] in VERB_WRITES and not any(x in PREFS for x in before):
        return raw[-1]
    names = param_names(doc) if doc.strip()[:1] == "{" else None
    if doc.strip().startswith("{}"):
        names = set()

    def kept_in_app(area: list[str]) -> bool:
        """No file-ish word before the verb, a known parameter list with no file parameter, and a doc
        that doesn't say it writes one: kept in the app (keyword.saveSet {name}, automation.write_range,
        dimstyle.saveas {handle?, name})."""
        return not any(x in FILE_AREAS for x in area) and names is not None and \
            not any(PATH_KEYS.search(n) for n in names) and not WRITE_DOC.search(doc)

    # one lowercase word (CAD's qsave, exportpdf, tableexport, wblock)
    if len(last) == 1 and (m := re.search(r"export|saveas|savecopy|^q?save$|wblock$", last[0])) and \
            last[0] not in STRONG_WRITES | AMBIGUOUS and not kept_in_app(before):
        return raw[-1].lstrip("-")
    for i, w in enumerate(last):
        if w not in AMBIGUOUS or (i and w in ("print", "render", "write")):
            continue
        nxt = last[i + 1] if i + 1 < len(last) else None
        area = before + last[:i]
        if any(x in PREFS for x in before):
            continue
        if kept_in_app(area):
            continue
        if nxt in TO_FILE and nxt != "template" and w != "write":
            return raw[-1]
        if nxt == "template":
            return raw[-1]
        if nxt in IN_APP or (nxt and w == "print"):
            continue
        # bare (or another word after it): in the app when an in-app word is the object (after the last
        # file-ish word: document.presets.save, file.export.presets.save), else a file
        cut = max((k for k, x in enumerate(area) if x in FILE_AREAS), default=-1)
        if not any(x in IN_APP for x in area[cut + 1:]):
            return raw[-1]
    # export (or saveAs) in an earlier part: file.export.artboardsToPdf, unless an in-app word follows it
    for k, p in enumerate(parts[:-1]):
        if any(w in STRONG_WRITES for w in p):
            later = [w for q in parts[k + 1:] for w in q]
            if not any(w in IN_APP for w in later):
                return raw[k]
    return None


def _param_note(key: str, doc: str) -> tuple[str, set[str]] | None:
    """What a prose signature says about one parameter: (the text after `key?:` / `key (` up to the next
    top-level , ; or }, the names it is an alternative to: path|prop -> {"prop"}). None when the doc
    doesn't name it."""
    m = re.search(r'(?:^|[{,;|(]\s*)"?%s"?\??(?=\s*(?:[:(|,;}\])]|$))' % re.escape(key), doc)
    if not m:
        return None
    alts: set[str] = set()
    if before := re.search(r'(\w+)"?\??\s*\|\s*"?$', doc[:m.start() + m.group(0).find(key)]):
        alts.add(before.group(1))
    rest = doc[m.end():]
    if a := re.match(r'\s*\|\s*"?(\w+)"?\??(?=\s*(?:[:(|,;}\])]|$))', rest):
        alts.add(a.group(1))
        rest = ""  # path|prop, path? | preset?: ...: no words of its own
    depth, note = 0, ""
    for ch in rest:
        if ch in "{[(":
            depth += 1
        elif ch in "}])":
            if depth == 0:
                break
            depth -= 1
        elif ch in ",;" and depth == 0:
            break
        note += ch
    return note.strip(), alts


def _file_param(key: str, v, doc: str, base: Path) -> tuple[bool, bool, bool]:
    """(Is this param value a file or folder name?, does the doc or the key say the step writes there?, is it
    a folder: a folder/dir key, or a note that says so?)
    A name when it looks like one (_looks_like_path), else by what the key and the doc say: path/file/dir/
    xxxPath... keys (NAME_KEYS) take any text (mypreset, newproj); folder keys when the doc speaks of files
    on disk; any path-like key when its doc note does ("output?: path|template"). Never when the doc says
    the param is something else (path|prop, an id, SVG path data, a layer, a handle, "dir: 1|-1")."""
    if not isinstance(v, str) or not v.strip() or "\n" in v:
        return False, False, False
    said = _param_note(key, doc) if doc else None
    note, alts = said if said else ("", set())
    folder = bool(re.search(r"(?i)folder|dir(?:ector(?:y|ies))?s?$", key) or re.search(r"\bfolder\b", note))
    out = bool(OUTPUT_KEYS.search(key) or WRITE_NOTE.search(re.sub(r"\w+(?:\.\w+)+", " ", note)) or
               (folder and WRITES_THERE.search(doc)))
    if _looks_like_path(key, v, doc, base):
        return True, out, folder
    if alts & {"prop", "property", "props", "id", "ids", "layer", "points"} or NOT_FILEISH.search(note):
        return False, False, False
    if note.lstrip(":? ").startswith(("{", "[")) or (re.match(r'[:\s]*"?[\w-]+"?(?:\s*\|\s*"?[\w -]+"?)+\s*$', note)
                                                    and not FILEISH.search(note)):
        return False, False, False  # an object, a list, or one of a few words (dir: left|right, output: main|none)
    if FOLDER_KEYS.search(key):
        own = re.sub(r'(?<![\w.])[`"]?(?:%s)[`"]?\??(?=[\s`"]*(?:[:(|,;}\])]|$))' % "|".join(
            map(re.escape, sorted((param_names(doc) or set()) | {key}, key=len, reverse=True))), " ", doc)
        named = bool(DISKISH.search(own) or OUTPUT_KEYS.search(key))
        return named, out and named, folder
    if FILEISH.search(note) or NAME_KEYS.search(key) or OUTPUT_KEYS.search(key):
        return True, out, folder
    return False, False, False


def _looks_like_path(key: str, v, doc: str, base: Path) -> bool:
    """Does this param value look like a file name? A /, ~ or ./ start, a known file ending (.png, .json...),
    a/b whose folder a exists, or (for file=, out=... keys, or when the doc speaks of files) any short ending.
    transform/position, Frame 1/Circle and layer.opacity are not."""
    if not isinstance(v, str) or not v.strip() or "\n" in v:
        return False
    if path_start(v):
        return True
    end = re.search(r"(?<=[^.\s/])\.([A-Za-z][A-Za-z0-9]{0,11})$", v)
    if end and end.group(1).lower() in MEDIA:
        return True
    if path_sep_in(v):
        try:
            return (base / v).parent.is_dir()
        except (OSError, ValueError):
            return True
    if end and " " not in v:
        return bool(FILE_KEYS.search(key) or re.search(r"\bfiles?\b|(?<![\w.])\.%s\b" % re.escape(end.group(1)),
                                                       doc, re.I))
    return False


def step_files(ident: str, params, doc=None, inputs=(), base: Path | None = None) -> StepFiles:
    """What a raw `step ID key=value` does to files, judged from the app's own command list.

    ident: the command id. params: its params (a dict; anything else is not looked into). doc: the
    command's description or prose signature from the app's own command list (a str), or None.
    inputs: the plan's input files (kept for callers; the judgement doesn't need them). base: the folder
    relative paths are read from (default: the current folder).

    `writes` is a plain reason (no line number, no "leave out") when the step writes a file:
    1. its id says so (words split on . _ - and camelCase, lowercase compounds as their camelCase: autosave
       = autoSave; the verb is the first word of the last part):
       - export/dump/backup/serialize anywhere in the last part (keyword.export, file.export_png,
         layer.quickExportAsPng), or the verb publish/package;
       - export in an earlier part (file.export.artboardsToPdf), unless an in-app word follows it;
       - save/bounce/render (and print as the verb) followed by As/Copy/To/File/Pdf/Template/Mix...
         (saveAs, saveACopy, file.saveTemplate, printPdf, file.bounce_mix), or bare, unless an in-app word
         (preset(s), template(s), style, swatch, workspace, track, selection, view...) is its object:
         before it and after any file-ish word (brush.presets.save, document.presets.save,
         print.template.save, track.bounce), or right after it (savePreset, saveSelection); or unless the
         command clearly keeps it in the app (no file-ish word before it, known params with no file param,
         a doc that doesn't say it writes: dimstyle.saveas {handle?, name}, pattern.saveCopy {name?});
       - never when the last part asks or sets (get/list/set/describe..., or ends in status, settings,
         options, formats, presets, path...: export.presets, file.export_formats, print.set), nor for an
         in-app verb such as archive (a branch set aside) or bake (texture maps, keyframes);
    2. else, for a command whose id doesn't read files, its doc says it writes, saves, exports, renders or
       overwrites a file/folder/.ext/JSON/PDF/sidecar/path/"there", "replaces an existing output", or
       "keeps ... as <folder>/<name>.json";
    3. else a param names a file or folder (_names_a_file: one that looks like a path, or the text of a path/
       file/dir/xxxPath key, a folder key when the doc speaks of files, any key the doc calls a path) that
       doesn't exist, and the command is not a reading one (a verb import/open/load/read/place/insert/
       inspect/browse/relink/scan/probe/add/link/attach/embed/from..., or a doc that says it reads/imports/
       opens/places/loads/inspects/links/embeds): the step would create it.
    Every existing file or folder a step names (once 1 and 2 pass) comes back in `reads`: the step reads it
    (pageLayout.background path=logo.png, file.reimportMesh path=mesh.obj, mediaBrowser.go path=./Videos),
    and the tool guards it as an input. A missing one a reading command names is left for the app to report.
    `writes` is None when nothing above holds. In-app preset/template saves with no file param pass."""
    p = params if isinstance(params, dict) else {}
    doc = doc if isinstance(doc, str) else ""
    base = base or Path.cwd()
    if verb := _writer_verb(ident, doc):
        for key in sorted(k for k in p if PATH_KEYS.search(k)):  # an existing folder it writes into: name it
            named, _, folder = _file_param(key, p[key], doc, base)
            try:
                there = named and folder and (base / os.path.expanduser(p[key])).is_dir()
            except (OSError, ValueError):
                there = False
            if there:
                return StepFiles(f'{key}={p[key]} names a folder the step writes into (its name says "{verb}")', [])
        return StepFiles(f'it writes files (its name says "{verb}")', [])
    words = [w for x in re.split(r"[.:/]", ident) for w in _words(x)]
    last = _words(re.split(r"[.:/]", ident)[-1])
    reading = any(w in READ_VERBS for w in last) or any(w in ("import", "imports") for w in words) or \
        (len(last) == 1 and bool(re.search(r"import|load|attach|insert|open", last[0])))
    if not reading and (m := WRITE_DOC.search(doc)):
        said = re.split(r"\s*(?:→|->|;|\n|\.\s)", doc[m.start():])[0].strip()[:100]
        return StepFiles(f'it writes files (its description: "{said}")', [])
    reading = reading or bool(READ_DOC.search(doc)) or any(x[:1] and x[0] in READ_AREAS for x in
                                                           map(_words, re.split(r"[.:/]", ident)[:-1]))
    saver = next((w for w in last if w in SAVERS), None)
    reads: list[Path] = []
    for key in sorted(p):
        if not PATH_KEYS.search(key):
            continue
        for v in (p[key] if isinstance(p[key], list) else [p[key]]):
            named, out, folder = _file_param(key, v, doc, base)
            if not named:
                continue
            out = out or bool(saver and NAME_KEYS.search(key))  # anim.savePreset path=, brush.saveLibrary path=
            try:
                if "\0" in str(v):  # Windows' exists() says False for a NUL where Linux raises
                    raise ValueError("embedded null character in path")
                f = Path(os.path.expanduser(v))
                f = (f if f.is_absolute() else base / f).resolve()
                there = f.exists()
                folder = folder or f.is_dir()
            except (ValueError, OSError, RuntimeError) as e:  # a NUL in the name, a symlink loop...
                return StepFiles(f"{key}={v!r} is not a usable {'folder' if folder else 'file'} name ({e})", [])
            if folder and (out or not (there or reading or any(w in NO_NEW_FILE for w in last))):
                return StepFiles(f"{key}={v} names a folder the step writes into", [])
            if out and there:
                return StepFiles(f"{key}={v} names a file the step writes over", [])
            if there:
                if f not in reads:
                    reads.append(f)
            elif out or not (reading or any(w in NO_NEW_FILE for w in last)):
                return StepFiles(f"{key}={v} names a file that doesn't exist yet, so the step would write it", [])
    return StepFiles(None, reads)


def step_writes(ident: str, params, doc=None, inputs=(), base: Path | None = None) -> str | None:
    """Why a raw step may write a file, or None: step_files(...).writes (see there for the rules)."""
    return step_files(ident, params, doc, inputs, base).writes


def command_doc(schema) -> str | None:
    """A command's doc text from its entry in an app's command list: a prose signature/description
    string, or a JSON-schema dict's "description". None when there is none."""
    if isinstance(schema, str):
        return schema
    if isinstance(schema, dict) and isinstance(schema.get("description"), str):
        return schema["description"]
    return None


def check_steps(steps: list[dict], commands: dict, chk: Problems, refuse: tuple[str, ...] = (),
                refuse_msg: str = "", lookup: str = "find WORD", hint=None, inputs=None,
                refuse_writes: bool | None = None, base: Path | None = None) -> None:
    """Each step's id against the app's command list ({id: schema}), and its parameter names.
    hint(word, choices) words the did-you-mean (did_you_mean unless a tool knows its names better).

    Files: a step that step_files() says may write or change a file is refused
    (`line N: leave out "ID": REASON; only OUT is saved, and no other file is changed`) and its params
    are not checked further. refuse_writes=None (the default) does this for every command whose doc is
    known (command_doc(): a prose signature string, or a schema's "description"); True for every
    command (an id-only judgement where there is no doc); False never (for a tool that lets raw steps
    write files and guards each one as an output itself, with guard_outputs). inputs: the plan's input
    files; given as a list, the existing files reading steps name are appended to it (resolved Paths, no
    repeats) so the tool can pass it to guard_outputs; a tuple is read but not added to. base: the folder
    relative paths are read from (the plan's folder; default the current one)."""
    hint = hint or did_you_mean
    for s in steps:
        where, ident = s["_where"], s["id"]
        if any(ident == r or ident.startswith(r + ".") or ident.endswith("." + r) for r in refuse):
            chk.add(where, f'leave out "{ident}": {refuse_msg}')
            continue
        if ident not in commands:
            chk.add(where, f'no command "{ident}"{hint(ident, commands) or "; look it up with: " + lookup}')
            continue
        doc = command_doc(commands[ident])
        if refuse_writes or (refuse_writes is None and doc is not None):
            files = step_files(ident, s["params"], doc, inputs or (), base)
            if files.writes:
                chk.add(where, f'leave out "{ident}": {files.writes}; only OUT is saved, and no other file '
                               "is changed")
                continue
            if isinstance(inputs, list):
                inputs.extend(f for f in files.reads if f not in inputs)
        allowed = param_names(commands[ident])
        if allowed and isinstance(s["params"], dict):
            for k in sorted(set(s["params"]) - allowed):
                chk.add(where, f'{ident} has no parameter "{k}"{hint(k, allowed)} '
                               f'(its parameters: {", ".join(sorted(allowed))})')


# ---------- MCP over stdio (most apps' headless server) ----------

class Mcp:
    """An app's MCP server on stdio, one process for a whole job.

    Mcp(cmd, app=None, timeout=900, env=None): cmd is APP.launch(...) (its argv and environment) or an argv
    list run in env; timeout is how many seconds one call may wait for its answer; every
    call (rpc, tool, tool_json, image, tools) also takes timeout= for itself. A call that gets no answer
    in time stops the app and fails plainly, naming the call. The app's stderr is read in the background
    (its last 200 lines kept for messages), so a chatty app never blocks on a full pipe; stdout lines that
    are not JSON-RPC are log noise, skipped (and shown if the app stops). close() ends the process."""

    def __init__(self, cmd, app: App | None = None, timeout: float = 900, env: dict | None = None) -> None:
        self.app, self.timeout = app, timeout
        if isinstance(cmd, Launch):  # Mcp(APP.launch("mcp")): its environment too
            cmd, env = cmd.argv, cmd.env
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         text=True, bufsize=1, errors="replace", env=env)
        except FileNotFoundError:
            fail(f"can't run {cmd[0]}" + (f": {app.missing()}" if app else ""))
        self.n, self.eof = 0, False
        self.err: deque[str] = deque(maxlen=200)
        self.noise: deque[str] = deque(maxlen=50)
        self.lines: queue.Queue = queue.Queue()
        self._err_reader = threading.Thread(target=self._drain, args=(self.proc.stderr, self.err.append), daemon=True)
        self._err_reader.start()
        threading.Thread(target=self._drain, args=(self.proc.stdout, self.lines.put, True), daemon=True).start()
        self.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                "clientInfo": {"name": "artcraft-skills-lite", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _drain(self, stream, put, mark_end: bool = False) -> None:
        try:
            for line in stream:
                put(line.rstrip("\n") if not mark_end else line)
        except (OSError, ValueError):
            pass
        if mark_end:
            self.lines.put(None)

    def send(self, msg: dict) -> None:
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    @staticmethod
    def _what(method: str, params: dict) -> str:
        if method != "tools/call":
            return method
        args = params.get("arguments") or {}
        sub = next((args[k] for k in ("command", "id", "name") if isinstance(args.get(k), str)), "")
        return f"tools/call {params.get('name')}" + (f" ({sub})" if sub else "")

    def _stopped(self) -> None:
        self._err_reader.join(timeout=2)
        err = "\n".join(self.err)
        if self.app:
            self.app.check_installed(err)
        last = next((ln.strip() for ln in reversed(self.err) if ln.strip()), "no message")
        said = f"; its last output: {self.noise[-1]}" if self.noise else ""
        fail(f"the app's MCP server stopped: {last}{said}")

    def rpc(self, method: str, params: dict, timeout: float | None = None) -> dict:
        self.n += 1
        wait = timeout or self.timeout
        deadline = time.monotonic() + wait
        try:
            self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        except (BrokenPipeError, OSError, ValueError):
            self.eof = True
        while not self.eof:
            # checked on every pass: an app that keeps printing log lines never answers by printing them
            left = deadline - time.monotonic()
            try:
                if left <= 0:
                    raise queue.Empty
                line = self.lines.get(timeout=left)
            except queue.Empty:
                self.proc.kill()
                self.eof = True
                fail(f"{self._what(method, params)} got no answer in {fmt(wait)} s, so the app was stopped and "
                     "nothing more was done: try a smaller job")
            if line is None:
                self.eof = True
                break
            try:
                reply = json.loads(line)
            except ValueError:
                reply = None
            if not isinstance(reply, dict):
                if line.strip():
                    self.noise.append(line.strip()[:300])
                continue
            if reply.get("id") == self.n:
                if "error" in reply:
                    err = reply["error"]
                    raise Failed(err.get("message", str(err)) if isinstance(err, dict) else str(err))
                return reply.get("result") or {}
        self._stopped()

    def tool(self, name: str, args: dict, timeout: float | None = None) -> dict:
        res = self.rpc("tools/call", {"name": name, "arguments": args}, timeout)
        res["text"] = "\n".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
        if res.get("isError"):
            raise Failed(res["text"].strip().removeprefix("error: ") or "failed")
        return res

    def tool_json(self, name: str, args: dict, timeout: float | None = None):
        text = self.tool(name, args, timeout)["text"]
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text

    def image(self, name: str, args: dict, timeout: float | None = None) -> bytes:
        for c in self.tool(name, args, timeout).get("content", []):
            if c.get("type") == "image":
                return base64.b64decode(c["data"])
        raise Failed("no picture came back")

    def tools(self, timeout: float | None = None) -> list[dict]:
        return self.rpc("tools/list", {}, timeout).get("tools", [])

    def close(self, wait: float = 10) -> None:
        """End the server: close its stdin, wait up to `wait` seconds, then kill it."""
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


# ---------- the open app's control channel ----------

class Control:
    """JSON lines on 127.0.0.1, the token on every line. State (port, token) lives in a folder that
    `<APP>_LITE_STATE` can move, so tests never drive (or quit) the app the user has open."""

    def __init__(self, name: str, default_port: int) -> None:
        env = f"{name.upper()}_LITE_STATE"
        self.dir = Path(os.environ.get(env) or HOME / ".cache" / f"{name}-lite")
        self.state, self.token_file = self.dir / "state.json", self.dir / "control.token"
        self.default_port = default_port
        self.sock = None

    def port(self) -> int | None:
        try:
            return json.loads(self.state.read_text())["port"]
        except (OSError, ValueError, KeyError):
            return None

    @staticmethod
    def port_open(port: int) -> bool:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return True
        except OSError:
            return False

    def start(self, app: App, args_for_port, token_env: str | None, port: int | None = None,
              token_arg=None, env: dict | None = None) -> None:
        """Launch the app's window with remote control, from whichever install is found. args_for_port(port)
        -> its command-line flags. The token goes through token_env (never argv) unless the app only takes a
        token file (token_arg(path)). env: the app's settings (config folders...), see App.launch. The
        launcher's pid goes in state.json (natively it is the app itself; under Flatpak it is flatpak run)."""
        port = port or self.default_port
        running = self.port()
        if running and self.port_open(running):
            print(f"already running on port {running}")
            return
        if self.port_open(port):
            fail(f"port {port} is busy: pick another with --port N")
        self.dir.mkdir(parents=True, exist_ok=True)
        old = os.umask(0o077)
        self.token_file.write_text(secrets.token_hex(32))
        os.umask(old)
        extra = list(args_for_port(port))
        if token_arg:
            extra += token_arg(str(self.token_file))
        run = app.launch(*extra, gui=True, env=env,
                         secret_env={token_env: self.token_file.read_text()} if token_env else None)
        log = open(self.dir / "app.log", "w")
        proc = subprocess.Popen(run.argv, env=run.env, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, **detached())
        for _ in range(90):
            if self.port_open(port):
                self.state.write_text(json.dumps({"port": port, "pid": proc.pid}))
                print(f"{app.title} is running, remote control on port {port}")
                return
            app.stopped(proc, self.dir / "app.log")
            time.sleep(0.5)
        fail(f"the app did not start in 45 s; see {self.dir / 'app.log'}")

    def connect(self) -> None:
        port = self.port()
        try:
            self.token = self.token_file.read_text().strip()
        except OSError:
            port = None
        if not port:
            fail("the app is not started: run start first")
        try:
            self.sock = socket.create_connection(("127.0.0.1", port), timeout=600)
        except OSError:
            fail("the app is not running: run start")
        self.file = self.sock.makefile("r", encoding="utf-8")
        self.n = 0

    def call(self, method: str, params: dict | None = None, token_key: str | None = "token"):
        """One request. token_key=None sends no token: for apps that take an `auth` frame first."""
        if not self.sock:
            self.connect()
        self.n += 1
        msg = {"id": self.n, "method": method, "params": params or {}}
        if token_key:
            msg[token_key] = self.token
        self.sock.sendall((json.dumps(msg) + "\n").encode())
        line = self.file.readline()
        if not line:
            fail("the app closed the connection")
        reply = json.loads(line)
        if reply.get("ok") is False or "error" in reply and reply.get("error"):
            err = reply.get("error")
            raise Failed(err.get("message", json.dumps(err)) if isinstance(err, dict) else str(err))
        return reply.get("result")

    def forget(self) -> None:
        self.state.unlink(missing_ok=True)


# ---------- pictures without vision ----------

def _png_rows(data: bytes):
    """(w, h, chans, bytes per sample, unfiltered rows) of an 8/16-bit, non-interlaced PNG."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise Failed("not a PNG")
    pos, idat, w = 8, b"", 0
    while pos < len(data):
        n = int.from_bytes(data[pos:pos + 4], "big")
        kind, body = data[pos + 4:pos + 8], data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, ctype, interlace = (int.from_bytes(body[0:4], "big"), int.from_bytes(body[4:8], "big"),
                                             body[8], body[9], body[12])
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    chans = {0: 1, 2: 3, 4: 2, 6: 4}.get(ctype)
    if not w or depth not in (8, 16) or interlace or not chans:
        raise Failed("unsupported PNG (palette, interlaced or under 8 bits)")
    size = depth // 8
    bpp = chans * size
    raw, stride = zlib.decompress(idat), w * bpp
    prev, rows = bytearray(stride), []
    for y in range(h):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b, c = prev[i], prev[i - bpp] if i >= bpp else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        prev = line
        rows.append(bytes(line[::size]) if size == 2 else bytes(line))  # 16-bit: keep the high byte
    return w, h, chans, rows


def decode_png(data: bytes) -> tuple[int, int, list[tuple[int, int, int]]]:
    """8/16-bit grey/grey+alpha/RGB/RGBA PNG, not interlaced -> (w, h, [(r, g, b)...]); alpha is dropped
    over black (16-bit samples keep their high byte). Palette PNGs are refused."""
    w, h, chans, rows = _png_rows(data)
    out = []
    for line in rows:
        for x in range(w):
            p = line[x * chans:(x + 1) * chans]
            if chans < 3:
                k = p[0] * (p[1] if chans == 2 else 255) // 255
                out.append((k, k, k))
            elif chans == 4:
                out.append((p[0] * p[3] // 255, p[1] * p[3] // 255, p[2] * p[3] // 255))
            else:
                out.append((p[0], p[1], p[2]))
    return w, h, out


def png_alphas(data: bytes) -> list[int] | None:
    """Every pixel's alpha (0-255) of an RGBA/grey+alpha PNG, or None when it has no alpha."""
    w, h, chans, rows = _png_rows(data)
    if chans not in (2, 4):
        return None
    return [a for line in rows for a in line[chans - 1::chans]]


def png_alpha(data: bytes) -> float | None:
    """Fraction of fully transparent pixels in an RGBA/grey+alpha PNG (None when it has no alpha)."""
    alphas = png_alphas(data)
    return None if alphas is None else sum(1 for a in alphas if a == 0) / max(1, len(alphas))


def encode_png(w: int, h: int, px: list) -> bytes:
    rows = b"".join(b"\x00" + bytes(v for p in px[y * w:(y + 1) * w] for v in p[:3]) for y in range(h))
    chunk = lambda k, d: len(d).to_bytes(4, "big") + k + d + zlib.crc32(k + d).to_bytes(4, "big")  # noqa: E731
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", w.to_bytes(4, "big") + h.to_bytes(4, "big") + bytes([8, 2, 0, 0, 0]))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def hexcol(c) -> str:
    return "#%02x%02x%02x" % tuple(int(round(v)) for v in c[:3])


def describe(label: str, w: int, h: int, px: list) -> None:
    """`label: brightness N%, average colour #rrggbb`, then a 3x3 grid of average colours."""
    lum = [0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2] for p in px]
    bright = sum(lum) / len(lum) / 2.55
    mean = [sum(p[i] for p in px) / len(px) for i in range(3)]
    note = "  (black)" if bright < 3 else "  (white)" if bright > 97 else ""
    print(f"{label}: brightness {bright:.0f}%, average colour {hexcol(mean)}{note}")
    for gy in range(3):
        row = []
        for gx in range(3):
            cell = [px[y * w + x] for y in range(gy * h // 3, (gy + 1) * h // 3)
                    for x in range(gx * w // 3, (gx + 1) * w // 3)] or [(0, 0, 0)]
            row.append(hexcol([sum(c[i] for c in cell) / len(cell) for i in range(3)]))
        print("  " + "  ".join(row))


def sheet(frames: list[tuple[int, int, list]], cols: int, gap: int = 4) -> tuple[int, int, list]:
    """Tile same-size frames into one picture, left to right, top to bottom."""
    fw, fh = frames[0][0], frames[0][1]
    rows = -(-len(frames) // cols)
    W, H = cols * fw + (cols + 1) * gap, rows * fh + (rows + 1) * gap
    px = [(24, 24, 24)] * (W * H)
    for i, (w, h, f) in enumerate(frames):
        x0, y0 = gap + (i % cols) * (fw + gap), gap + (i // cols) * (fh + gap)
        for y in range(min(h, fh)):
            px[(y0 + y) * W + x0:(y0 + y) * W + x0 + min(w, fw)] = f[y * w:y * w + min(w, fw)]
    return W, H, px


# ---------- sound without ears (16-bit PCM WAV) ----------

WAV_BLOCK = 1 << 16  # frames read at a time


def wav_levels(path: Path, windows: int = 0) -> dict:
    """Length, peak and RMS (dBFS) of a 16/24/32-bit PCM WAV; with windows=N, also N RMS slices
    (each len(samples) // N samples long, every channel's samples counted). Read in blocks of
    WAV_BLOCK frames, so a long file costs little memory: {seconds, rate, channels, bits, peak_db,
    rms_db[, slices_db]}."""
    import array
    import operator
    import wave
    db = lambda x: 20 * math.log10(x) if x > 0 else -120.0  # noqa: E731
    with open(path, "rb") as fh, wave.open(fh, "rb") as f:
        ch, width, rate, n = f.getnchannels(), f.getsampwidth(), f.getframerate(), f.getnframes()
        if width not in (2, 3, 4):
            raise Failed(f"{path.name}: {8 * width}-bit WAV is not supported")
        # the samples there are: the header's count, or fewer when the file is cut short
        there = min(n, max(0, (os.fstat(fh.fileno()).st_size - fh.tell()) // (ch * width))) * ch
        # 24-bit samples are widened to 32 bits (shifted up 8): their ratios to full scale stay exact
        full = float(2 ** (15 if width == 2 else 31))
        kind = "h" if width == 2 else next(t for t in "ilq" if array.array(t).itemsize == 4)
        total_samples = 0
        squares, peak = 0, 0
        step = max(1, there // windows) if windows else 0
        sl_sq = [0] * windows
        sl_len = [0] * windows
        while True:
            raw = f.readframes(WAV_BLOCK)
            if not raw:
                break
            if width == 3:
                raw = raw[:len(raw) - len(raw) % 3]
                wide = bytearray(len(raw) // 3 * 4)
                wide[1::4], wide[2::4], wide[3::4] = raw[0::3], raw[1::3], raw[2::3]
                raw = wide
            else:
                raw = raw[:len(raw) - len(raw) % width]
            a = array.array(kind)
            a.frombytes(bytes(raw))
            if sys.byteorder == "big":
                a.byteswap()
            if not a:
                continue
            peak = max(peak, max(a), -min(a))
            sq = sum(map(operator.mul, a, a))
            squares += sq
            start = total_samples
            total_samples += len(a)
            if windows:
                k = start // step
                while k < windows and k * step < total_samples:
                    lo, hi = max(k * step, start), min((k + 1) * step, total_samples)
                    if lo < hi:
                        part = a[lo - start:hi - start]
                        sl_sq[k] += sq if len(part) == len(a) else sum(map(operator.mul, part, part))
                        sl_len[k] += hi - lo
                    k += 1
    rms = lambda s, c: math.sqrt(s / c) / full if c else 0.0  # noqa: E731
    out = {"seconds": n / rate, "rate": rate, "channels": ch, "bits": 8 * width,
           "peak_db": db(peak / full), "rms_db": db(rms(squares, total_samples))}
    if windows:
        out["slices_db"] = [db(rms(sl_sq[k], sl_len[k])) for k in range(windows)]
    return out


if __name__ == "__main__":
    # `python3 lite.py find <app>` (photocraft, craft-anything...): which install the tools would run, for
    # install.sh and people. Exit 0 with "<kind> <where>" (and the version, with --version), else 1 with
    # the not-installed message.
    # Exit 3: found, but without the CLI the tools run (so install.sh neither counts it as installed nor
    # adds a second copy); 4: a setting (<APP>_LITE_CLI, _INSTALL) is wrong, said instead of quietly
    # installing the Flatpak (the 2026-12-03 review).
    if len(sys.argv) >= 3 and sys.argv[1] == "find":
        _app = App(f"ai.storyteller.{sys.argv[2]}", f"{sys.argv[2]}-cli")
        try:
            _found = _app.find()
        except Failed as e:
            print(f"error: {e}")
            sys.exit(4)
        if _found is None:
            fail(_app.missing())
        if not _found.has_cli:
            print(f"error: {_app.no_cli(_found)}")
            sys.exit(3)
        _ver = _found.version() if "--version" in sys.argv[3:] else None
        print(f"{_found.kind} {_found.where}" + (f" ({_ver.text})" if _ver else ""))
        sys.exit(0)
    print("usage: python3 lite.py find APP [--version]   (APP: photocraft, craft-anything, ...)")
    sys.exit(2)
