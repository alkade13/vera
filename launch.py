#!/usr/bin/env python3
"""
launch.py: start Vera like an app.

    python launch.py                  # open the dashboard in its own window
    python launch.py ~/research       # ...for this workspace
    python launch.py --demo           # use the demo workspace (created if missing)
    python launch.py --demo --live    # ...and keep the demo changing
    python launch.py --phone          # also reachable from your phone over Tailscale
    python launch.py --shortcut       # Linux: add "Vera" to the app menu

On first run it sets up a private Python environment in .venv next to this
file (needs internet once), unless the Python running it already has the
requirements. Then it starts Streamlit, waits until it's up, and opens a
window without browser tabs or address bar (Chrome, Edge, Brave or Chromium),
or a normal browser tab if none of those is installed.

Keep the terminal window open while you use it. Close it or press Ctrl+C to stop.
Standard library only, so any Python 3.9+ can run it.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
VENV = HERE / ".venv"
DEMO = HERE / "demo_workspace"
DEFAULT_PORT = 8501
NAME = "Vera"


def say(msg: str) -> None:
    print(f"[dashboard] {msg}", flush=True)


# ── Python environment ───────────────────────────────────────────────────
def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def has_requirements(python: str | Path) -> bool:
    check = ("import altair, pandas, streamlit; "
             "v = tuple(int(x) for x in streamlit.__version__.split('.')[:2]); "
             "raise SystemExit(0 if v >= (1, 40) and int(altair.__version__.split('.')[0]) >= 5 else 1)")
    try:
        return subprocess.run([str(python), "-c", check], capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def ensure_python() -> str:
    """A Python that can run the dashboard, installing into .venv if needed."""
    if venv_python().exists() and has_requirements(venv_python()):
        return str(venv_python())
    if not VENV.exists() and has_requirements(sys.executable):
        return sys.executable
    say("First run: installing Streamlit and pandas into .venv (a minute or two, needs internet)...")
    if not venv_python().exists():
        try:
            subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
        except (subprocess.CalledProcessError, OSError):
            sys.exit("Couldn't create a virtual environment. On Debian/Ubuntu install python3-venv, "
                     "or run: pip install -r requirements.txt")
    try:
        subprocess.run([str(venv_python()), "-m", "pip", "install", "--disable-pip-version-check",
                        "-r", str(HERE / "requirements.txt")], check=True)
    except subprocess.CalledProcessError:
        sys.exit("Installing the requirements failed (see above). Fix the problem, or delete "
                 f"{VENV} and try again.")
    return str(venv_python())


# ── Networking ───────────────────────────────────────────────────────────
def free_port(host: str, start: int) -> int:
    for port in range(start, start + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    sys.exit(f"No free port between {start} and {start + 49}.")


def tailscale_exe() -> str | None:
    for cand in ("tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
                 r"C:\Program Files\Tailscale\tailscale.exe"):
        found = shutil.which(cand) or (cand if os.path.isfile(cand) else None)
        if found:
            return found
    return None


def tailscale_address() -> tuple[str, str | None]:
    """(this machine's Tailscale IPv4, its MagicDNS name or None)."""
    exe = tailscale_exe()
    if not exe:
        sys.exit("--phone needs Tailscale, but the `tailscale` command wasn't found.")
    try:
        out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as exc:
        sys.exit(f"Couldn't ask Tailscale for this machine's address: {exc}")
    ips = out.stdout.split()
    if out.returncode != 0 or not ips:
        sys.exit("Tailscale isn't connected. Open Tailscale, log in, and try again.\n" + out.stderr.strip())
    name = None
    try:
        status = json.loads(subprocess.run([exe, "status", "--json"], capture_output=True, text=True,
                                           timeout=10).stdout)
        name = (status.get("Self", {}).get("DNSName") or "").rstrip(".") or None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        pass
    return ips[0], name


def wait_until_up(url: str, proc: subprocess.Popen, timeout: float = 90) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never via a proxy
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with opener.open(url + "_stcore/health", timeout=2) as resp:
                if resp.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(0.3)
    return False


# ── Window ───────────────────────────────────────────────────────────────
def app_browser() -> str | None:
    """A Chromium-family browser that can open a standalone app window."""
    if sys.platform == "darwin":
        names = ["Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium"]
        for base in ("/Applications", str(Path.home() / "Applications")):
            for n in names:
                exe = f"{base}/{n}.app/Contents/MacOS/{n}"
                if os.path.isfile(exe):
                    return exe
        return None
    if os.name == "nt":
        rel = [r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe",
               r"BraveSoftware\Brave-Browser\Application\brave.exe"]
        roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        for r in rel:
            for root in filter(None, roots):
                exe = os.path.join(root, r)
                if os.path.isfile(exe):
                    return exe
        return None
    for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
              "microsoft-edge", "microsoft-edge-stable", "brave-browser"):
        exe = shutil.which(n)
        if exe:
            return exe
    return None


def open_window(url: str, tab: bool) -> None:
    exe = None if tab else app_browser()
    if exe:
        kwargs = {"start_new_session": True} if os.name != "nt" else {}
        try:
            subprocess.Popen([exe, f"--app={url}", "--window-size=1320,900"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
            return
        except OSError:
            pass
    if not webbrowser.open(url):
        say(f"Open {url} in your browser.")


# ── Shortcut ─────────────────────────────────────────────────────────────
def make_shortcut(extra_args: list[str]) -> int:
    if sys.platform == "darwin":
        say(f"On macOS, double-click '{NAME}.command' in {HERE}. Drag it to the Dock to keep it handy.")
        return 0
    if os.name == "nt":
        say(f"On Windows, double-click '{NAME}.bat' in {HERE}. Right-click it and choose "
            "Send to > Desktop (create shortcut) to put it on your desktop.")
        return 0

    def q(arg: str) -> str:  # Desktop Entry quoting
        return '"' + re.sub(r'([\\"`$])', r"\\\1", arg) + '"'

    apps = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    entry = apps / "vera.desktop"
    exec_line = " ".join(q(a) for a in [sys.executable, str(HERE / "launch.py"), *extra_args])
    entry.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={NAME}\n"
        "Comment=Research lab for you and your AI agents: maths and ML\n"
        f"Exec={exec_line}\n"
        f"Path={HERE}\n"
        "Terminal=true\n"
        "Icon=utilities-system-monitor\n"
        "Categories=Development;Science;\n",
        encoding="utf-8",
    )
    entry.chmod(0o755)
    say(f"Added '{NAME}' to your applications menu ({entry}).")
    return 0


# ── Main ─────────────────────────────────────────────────────────────────
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("workspace", nargs="?", help="workspace folder (default: WORKSPACE in app.py, "
                                                 "or the RESEARCH_WORKSPACE environment variable)")
    ap.add_argument("--demo", action="store_true", help="use the demo workspace, creating it if missing")
    ap.add_argument("--live", action="store_true", help="with --demo: keep appending demo data")
    ap.add_argument("--phone", action="store_true",
                    help="listen on this machine's Tailscale address so your phone can open it")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"first port to try (default {DEFAULT_PORT})")
    ap.add_argument("--tab", action="store_true", help="open a normal browser tab instead of an app window")
    ap.add_argument("--no-browser", action="store_true", help="don't open anything, just serve")
    ap.add_argument("--shortcut", action="store_true",
                    help="add an app-menu shortcut that runs this command (minus --shortcut)")
    args = ap.parse_args(argv)

    if args.live and not args.demo:
        ap.error("--live only animates the demo workspace; use it with --demo")
    if args.demo and args.workspace:
        ap.error("give a workspace path or --demo, not both")
    if args.shortcut:  # the shortcut re-runs this command, with the workspace as an absolute path
        extra = [str(Path(args.workspace).expanduser().resolve())] if args.workspace else []
        extra += [f"--{flag.replace('_', '-')}" for flag in ("demo", "live", "phone", "tab") if getattr(args, flag)]
        if args.port != DEFAULT_PORT:
            extra += ["--port", str(args.port)]
        return make_shortcut(extra)

    python = ensure_python()
    workspace = str(DEMO) if args.demo else (str(Path(args.workspace).expanduser().resolve())
                                             if args.workspace else None)
    if workspace and not Path(workspace).is_dir():
        if args.demo:
            say("Creating the demo workspace...")
            subprocess.run([python, str(HERE / "seed_demo.py"), "--path", workspace], check=True)
        else:
            sys.exit(f"Workspace not found: {workspace}")

    host, phone_urls = "127.0.0.1", []
    if args.phone:
        host, dns = tailscale_address()
        phone_urls = [f"http://{h}:{{port}}" for h in filter(None, [dns, host])]
    port = free_port(host, args.port)
    url = f"http://{host}:{port}/"

    cmd = [python, "-m", "streamlit", "run", str(HERE / "app.py"),
           "--server.address", host, "--server.port", str(port), "--server.headless", "true",
           "--browser.gatherUsageStats", "false"]
    if workspace:
        cmd += ["--", workspace]
    procs: list[subprocess.Popen] = []

    def stop(*_):  # closing the terminal (SIGHUP) or `kill` (SIGTERM) cleans up like Ctrl+C
        raise KeyboardInterrupt

    for sig in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, sig):
            signal.signal(getattr(signal, sig), stop)
    try:
        say(f"Starting on {url} ...")
        server = subprocess.Popen(cmd, cwd=str(HERE))
        procs.append(server)
        if args.live:
            procs.append(subprocess.Popen([python, str(HERE / "seed_demo.py"), "--path", workspace, "--live"],
                                          cwd=str(HERE)))
        if not wait_until_up(url, server):
            say("The dashboard didn't start; see the messages above.")
            return 1
        print()
        say(f"{NAME} is running: {url}")
        for u in phone_urls:
            say(f"On your phone (Tailscale on): {u.format(port=port)}")
        say("Keep this window open while you use it. Press Ctrl+C (or close the window) to stop.")
        print(flush=True)
        if not args.no_browser:
            open_window(url, args.tab)
        return server.wait()
    except KeyboardInterrupt:
        signal.signal(signal.SIGINT, signal.SIG_IGN)  # a second Ctrl+C shouldn't cut cleanup short
        print()
        say("Stopping...")
        return 0
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        for p in procs:
            if p.poll() is None:
                if os.name == "nt":
                    p.terminate()
                else:
                    p.send_signal(signal.SIGINT)  # lets Streamlit shut down cleanly
        for p in procs:
            try:
                p.wait(timeout=8)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    sys.exit(main())
