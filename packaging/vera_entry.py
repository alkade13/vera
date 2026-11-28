"""
vera_entry.py: what Vera.exe runs. Not used when you run Vera from source.

    Vera.exe                    open the dashboard (asks for a workspace the first time)
    Vera.exe C:\\research        ...for this workspace (or drag the folder onto Vera.exe)
    Vera.exe --demo             ...with the demo workspace
    Vera.exe --check            render the dashboard once against a demo workspace and report errors

Vera starts helpers (the GPU queue, Lean checks, demo jobs) as `python some_script.py ...`.
In the packaged app `sys.executable` is Vera.exe itself, so those arrive here as
`Vera.exe some_script.py ...` and run with the bundled Python.
"""

from __future__ import annotations

import argparse
import multiprocessing
import os
import random
import runpy
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))  # app.py and friends
HELPERS = {"gpu_queue.py", "lean.py", "seed_demo.py", "setup_agents.py"}      # always run the bundled copy


def say(msg: str) -> None:
    print(f"[vera] {msg}", flush=True)


def data_dir() -> Path:
    """A per-user folder for remembered settings and the demo workspace."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    path = base / "Vera"
    path.mkdir(parents=True, exist_ok=True)
    return path


def run_script(argv: list[str]) -> None:
    """`Vera.exe script.py args...`: run the script as Python would."""
    script = Path(argv[0])
    if script.name in HELPERS and (BUNDLE / script.name).is_file():
        script = BUNDLE / script.name
    sys.argv = [str(script), *argv[1:]]
    sys.path.insert(0, str(script.resolve().parent))
    runpy.run_path(str(script), run_name="__main__")


def ensure_demo(path: Path) -> None:
    if not path.is_dir():
        import seed_demo
        say("Creating the demo workspace...")
        seed_demo.seed(path, random.Random(7))


def check() -> int:
    """Render the first page once, headless, and fail loudly on any error."""
    from streamlit.testing.v1 import AppTest

    with tempfile.TemporaryDirectory() as tmp:
        ensure_demo(Path(tmp) / "demo")
        os.environ["RESEARCH_WORKSPACE"] = str(Path(tmp) / "demo")
        at = AppTest.from_file(str(BUNDLE / "app.py"), default_timeout=180)
        at.session_state["live"] = False
        at.run()
        if at.exception:
            for exc in at.exception:
                print(exc.value, file=sys.stderr)
            say("Check failed: the dashboard raised an error (above).")
            return 1
        titles = [t.value for t in at.title]
    say(f"Check passed: rendered {titles} with the demo workspace.")
    return 0


def open_when_up(url: str, tab: bool, open_window: bool) -> None:
    """Wait for the server, say where it is, and open a window onto it."""
    import launch

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(300):
        try:
            with opener.open(url + "_stcore/health", timeout=2) as resp:
                if resp.status == 200:
                    break
        except OSError:
            time.sleep(0.3)
    else:
        return
    print(flush=True)
    say(f"Vera is running at {url}")
    say("Keep this window open while you use it. Close it to stop Vera.")
    print(flush=True)
    if open_window:
        launch.open_window(url, tab)


def main() -> int:
    multiprocessing.freeze_support()
    if len(sys.argv) > 1 and sys.argv[1].lower().endswith(".py"):
        run_script(sys.argv[1:])
        return 0

    ap = argparse.ArgumentParser(prog="Vera", description="A research lab for you and your AI agents.")
    ap.add_argument("workspace", nargs="?", help="workspace folder (default: the one you used last)")
    ap.add_argument("--demo", action="store_true", help="open the demo workspace, creating it if missing")
    ap.add_argument("--port", type=int, default=8501, help="first port to try (default 8501)")
    ap.add_argument("--tab", action="store_true", help="open a normal browser tab instead of an app window")
    ap.add_argument("--no-browser", action="store_true", help="don't open a window, just serve")
    ap.add_argument("--check", action="store_true", help="render the dashboard once and report errors")
    args = ap.parse_args()

    os.environ["VERA_DATA_DIR"] = str(data_dir())
    workspace = None
    if args.demo:
        workspace = data_dir() / "demo_workspace"
        ensure_demo(workspace)
    elif args.workspace:
        workspace = Path(args.workspace).expanduser().resolve()
        if not workspace.is_dir():
            say(f"Workspace not found: {workspace}")
            return 1
    os.chdir(BUNDLE)  # so Streamlit finds .streamlit/config.toml (the theme)
    if args.check:
        return check()

    import launch

    port = launch.free_port("127.0.0.1", args.port)
    url = f"http://127.0.0.1:{port}/"
    say("Starting Vera... (the first start can take a little while)")
    threading.Thread(target=open_when_up, args=(url, args.tab, not args.no_browser), daemon=True).start()
    sys.argv = ["streamlit", "run", str(BUNDLE / "app.py"),
                "--global.developmentMode", "false", "--server.address", "127.0.0.1",
                "--server.port", str(port), "--server.headless", "true",
                "--server.fileWatcherType", "none", "--browser.gatherUsageStats", "false"]
    if workspace:
        sys.argv += ["--", str(workspace)]
    from streamlit.web import cli
    return cli.main()


if __name__ == "__main__":
    sys.exit(main())
