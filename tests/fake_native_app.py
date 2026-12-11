"""A fake native install of an ArtCraft app (no window, no real app): `<app>` and `<app>-cli` scripts in a
temp folder, named to the tools by <APP>_LITE_INSTALL=native and <APP>_LITE_CLI/_GUI. The window
listens on `--control PORT`, answers every JSON line (`app.quit` ends it, unless FAKE_IGNORE_QUIT=1),
and writes what it was started with (argv, pid, the variables asked for) to FAKE_RECORD. With
FAKE_TOKEN_DIR it makes its own token file there, `<app>-control-<port>.token`, and logs its path, as
CADCraft does (not with FAKE_TOKEN_QUIET=1). Tests of the tools' native start and quit use it
(2026-12-03: the tools run any install).

    env = fake_native_app.install(tmp, "cadcraft")   # the environment to run the tool in
"""
import os
import sys
from pathlib import Path

WINDOW = r'''#!PYTHON
import json, os, secrets, socket, sys, threading
args = sys.argv[1:]
port = int(args[args.index("--control") + 1])
name = os.path.basename(sys.argv[0]).removesuffix(".py")
keep = {k: v for k, v in os.environ.items() if k.startswith(name.upper() + "_")}
with open(os.environ["FAKE_RECORD"], "w") as f:
    json.dump({"argv": sys.argv, "pid": os.getpid(), "env": keep}, f)
srv = socket.socket()
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", port))
srv.listen(4)
if os.environ.get("FAKE_TOKEN_DIR"):
    path = os.path.join(os.environ["FAKE_TOKEN_DIR"], f"{name}-control-{port}.token")
    old = os.umask(0o077)
    with open(path, "w") as f:
        f.write(secrets.token_hex(32))
    os.umask(old)
    if not os.environ.get("FAKE_TOKEN_QUIET"):
        print(f"control token in {path}", file=sys.stderr, flush=True)
def serve(conn):  # each connection on its own thread, as the apps do: a held one blocks no other
    for line in conn.makefile("r"):
        msg = json.loads(line)
        conn.sendall((json.dumps({"id": msg.get("id"), "ok": True, "result": {}}) + "\n").encode())
        if msg.get("method") == "app.quit" and not os.environ.get("FAKE_IGNORE_QUIT"):
            os._exit(0)
    conn.close()
while True:
    threading.Thread(target=serve, args=(srv.accept()[0],), daemon=True).start()
'''

CLI = r'''#!/bin/sh
echo "NAME-cli 0.0.1 (0123456789abcdef0123456789abcdef01234567)"
'''


def install(tmp: Path, name: str) -> dict:
    """Write the fake <name> and <name>-cli into tmp/bin; the environment that makes a tool use them."""
    bin_ = Path(tmp) / "bin"
    bin_.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":  # no shebangs: a .cmd runs each (the window's code in <name>.py)
        script = bin_ / f"{name}.py"
        script.write_text(WINDOW.replace("#!PYTHON\n", "", 1))
        gui, cli = bin_ / f"{name}.cmd", bin_ / f"{name}-cli.cmd"
        gui.write_text(f'@"{sys.executable}" "{script}" %*\r\n')
        cli.write_text(f"@echo {name}-cli 0.0.1 (0123456789abcdef0123456789abcdef01234567)\r\n")
        prefix = name.upper().replace("-", "_")
        return {**os.environ, f"{prefix}_LITE_INSTALL": "native", f"{prefix}_LITE_CLI": str(cli),
                f"{prefix}_LITE_GUI": str(gui), "FAKE_RECORD": str(Path(tmp) / "record.json")}
    gui, cli = bin_ / name, bin_ / f"{name}-cli"
    gui.write_text(WINDOW.replace("PYTHON", sys.executable, 1))
    cli.write_text(CLI.replace("NAME", name))
    for f in (gui, cli):
        f.chmod(0o755)
    prefix = name.upper().replace("-", "_")
    return {**os.environ, f"{prefix}_LITE_INSTALL": "native", f"{prefix}_LITE_CLI": str(cli),
            f"{prefix}_LITE_GUI": str(gui), "FAKE_RECORD": str(Path(tmp) / "record.json")}


def running(pid: int) -> bool:
    """Is pid alive (and not a zombie)?"""
    if sys.platform == "win32":  # tasklist (os.kill(pid, 0) would end it there)
        import subprocess
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                             text=True).stdout
        return f'"{pid}"' in out
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(") ")[-1][:1] not in ("Z", "X")
    except OSError:
        return False
