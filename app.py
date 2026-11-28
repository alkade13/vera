"""
app.py: Vera, a research dashboard for a workspace shared by AI models and you.

    streamlit run app.py                         # reads WORKSPACE below
    streamlit run app.py -- ~/research           # or pass a path
    RESEARCH_WORKSPACE=~/research streamlit run app.py

All file reading/writing lives in workspace.py; this file is only UI.
"""

from __future__ import annotations

import functools
import html
import inspect
import json
import os
import random
import re
import signal
import shutil
import subprocess
import sys
import textwrap
import threading
import zlib
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import altair as alt
import pandas as pd
import streamlit as st

import gpu_queue
import lean as leanmod
import setup_agents
import stats as mlstats
from workspace import (WIKILINK, Idea, Workspace, discover_workspaces, parse_time, read_json,
                       workspace_markers, write_json)

# ══════════════════════════════════════════════════════════════════════════
# SETTINGS: edit freely
# ══════════════════════════════════════════════════════════════════════════
# Workspace to read. Leave it "" and the dashboard opens the workspace you picked
# last time (saved in local.json next to this file), or finds one in the folders
# listed in WORKSPACE_SEARCH. Or set a full path ("~/alkade 13") or a folder name
# ("alkade 13", looked for in WORKSPACE_SEARCH). `python launch.py /path` and the
# RESEARCH_WORKSPACE environment variable override it.
WORKSPACE = os.environ.get("RESEARCH_WORKSPACE", "")
WORKSPACE_SEARCH = [
    Path(__file__).resolve().parents[1],    # the folder that holds this dashboard's folder
    Path(__file__).resolve().parents[2],    # ...and the one above it
    "~", "~/Desktop", "~/Documents", "~/Documents/GitHub", "~/GitHub", "~/projects", "~/Projects",
    "~/code", "~/src", "~/dev", "~/repos", "~/research",
    "~/OneDrive", "~/OneDrive/Desktop", "~/OneDrive/Documents",
]

# Live refresh
LIVE_BY_DEFAULT = True
REFRESH_SECONDS = 5
REFRESH_CHOICES = [2, 5, 10, 30, 60]

ME = "me"                                   # your name in notebook entries and new ideas

# Ideas
STATUSES = ["proposed", "testing", "supported", "refuted", "parked"]   # board columns, in order
AWAITING_APPROVAL = "proposed"              # ideas in this status land in "Needs me"
APPROVE_TO = "testing"                      # what "Approve" in the inbox sets
PARK_TO = "parked"                          # what "Park" in the inbox sets
LOG_STATUS_CHANGES = True                   # also append a "decision" entry to notebook.md

# Reviews
VERDICTS = ["holds", "needs-work", "broken"]
ALERT_VERDICTS = ["broken"]                 # these reviews land in "Needs me"...
QUIET_STATUSES = ["refuted", "parked"]      # ...unless their idea already has this status

# Jobs & GPU
STALL_MINUTES = 10                          # running job with a log quiet this long = stalled
FAILED_JOB_HOURS = 48                       # failed jobs stay in "Needs me" for this long
LOG_TAIL_LINES = 40
GPU_MEMORY_GB = 8                           # your card (used if nvidia-smi doesn't report it)
GPU_WARN_FRACTION = 0.90                    # warn above this share of GPU memory
NVIDIA_SMI = "nvidia-smi"

# Notebook
NOTEBOOK_KINDS = ["note", "plan", "observation", "result", "question", "decision", "evidence", "counterexample"]

# Maths (ideas with `type: conjecture`, `problem`, ... in their frontmatter)
MATH_STATUS_LABELS = {"testing": "in progress", "supported": "proved", "refuted": "disproved"}
EVIDENCE_KINDS = ["evidence", "check", "counterexample"]   # notebook kinds shown as evidence
COUNTEREXAMPLE_KINDS = ["counterexample"]                  # these land in "Needs me"...
COUNTEREXAMPLE_DAYS = 14                                   # ...for this many days
LEAN_STATE_COLOURS = {"verified": "#0aac23", "proved": "#7cc68a", "stale": "#7cc68a", "axioms": "#f18a59",
                      "modulo": "#f2a600", "sorry": "#dc3c3d", "build-failed": "#dc3c3d",
                      "missing": "#8c8c8c", "def": "#bdbdbd"}
NOTEBOOK_PAGE_SIZE = 30

# Results & curves
PREFERRED_METRIC = "val_acc"                # default metric in charts (falls back to the first)
ACTIVE_RUN_MINUTES = 10                     # runs with no job file: curve written this recently = active
CURVE_MAX_POINTS = 1500                     # per run; longer curves are thinned for drawing
ACTIVITY_ITEMS = 40

# Colours (hex). The first three agent colours stay distinguishable for
# colour-blind viewers; "me" is neutral grey. Unlisted agents get a fallback.
AGENT_COLOURS = {"claude": "#257de0", "gpt": "#f47230", "gemini": "#00b894", "me": "#666666"}
FALLBACK_COLOURS = ["#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
STATUS_COLOURS = {"proposed": "#6a4ce2", "testing": "#f2a600", "supported": "#0aac23",
                  "refuted": "#dc3c3d", "parked": "#8c8c8c"}
VERDICT_COLOURS = {"holds": "#0aac23", "needs-work": "#fbb315", "broken": "#dc3c3d"}
JOB_COLOURS = {"running": "#0aac23", "stalled": "#f18a59", "failed": "#dc3c3d",
               "done": "#8c8c8c", "queued": "#6a4ce2", "cancelled": "#8c8c8c"}
JOB_ICONS = {"running": "🟢", "stalled": "🟠", "failed": "🔴", "done": "✅", "queued": "⏳", "cancelled": "⏹"}

# GPU queue (gpu_queue.py): what "Start queue" on the Jobs page uses
QUEUE_MAX_PARALLEL = 1
QUEUE_RESERVE_GB = 0.5         # always leave this much GPU memory free
QUEUE_DEFAULT_GB = 4           # for queued jobs that don't give gpu_mem_gb
QUEUE_INTERVAL_S = 15
OTHER_COLOUR = "#8c8c8c"

# Look: blue ink on paper. Keep these in step with [theme] in .streamlit/config.toml.
INK = "#1d2d4f"          # text
INK_MUTED = "#5a6f93"    # secondary text
RULE = "#b7c8df"         # borders
PAPER = "#f2f6fb"        # page background
PANEL = "#f9fbfe"        # panels
BAR = "#e6edf6"          # panel title bars (top of the gradient)
BAR_LOW = "#d8e3f0"      # panel title bars (bottom of the gradient)
LINK = "#2c5aa0"         # links and the selected tab
HIGHLIGHT = "#dae6f5"    # current page in the sidebar, selected pills
SIGNAL = "#d1342f"       # the small ■ markers
GOOGLE_FONTS = True      # load IBM Plex Mono/Sans from Google Fonts; False = use fonts on this computer
# ══════════════════════════════════════════════════════════════════════════

PAGES: dict[str, Any] = {}  # filled in main(); used for in-app navigation
# Where Vera keeps its own files: next to this file, or a per-user folder for the packaged app.
DATA_DIR = Path(os.environ.get("VERA_DATA_DIR") or Path(__file__).parent)
DEMO_PATH = DATA_DIR / "demo_workspace"
LOCAL_FILE = DATA_DIR / "local.json"  # your remembered choices; not in git
KIND_ICONS = {"idea": "◇", "review": "✎", "notebook": "¶", "proof": "∀", "run": "↗",
              "job": "▸", "rules": "§", "file": "▤", "git": "±", "counterexample": "✗",
              "unverified": "∀", "lean": "∀"}


# ══════════════════════════════════════════════════════════════════════════
# Small helpers
# ══════════════════════════════════════════════════════════════════════════
def wide(fn: Callable) -> dict:
    """Full-width kwarg for both old (use_container_width) and new (width=) Streamlit."""
    p = inspect.signature(fn).parameters.get("width")
    if p is not None and "Width" in str(p.annotation):
        return {"width": "stretch"}
    return {"use_container_width": True}


# Streamlit < 1.42 has no "tertiary" (borderless) buttons.
TERTIARY = "tertiary" if "tertiary" in str(inspect.signature(st.button).parameters["type"].annotation) else "secondary"


def current_ws() -> Workspace:
    return Workspace(st.session_state.ws_path or DEMO_PATH / "__none__")


def ink(hex_colour: str) -> str:
    """Readable text colour on top of a background colour."""
    h = hex_colour.lstrip("#")
    try:
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return "#ffffff"
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#0b0b0b" if lum > 0.55 else "#ffffff"


def agent_colour(name: str) -> str:
    if name in AGENT_COLOURS:
        return AGENT_COLOURS[name]
    return FALLBACK_COLOURS[zlib.crc32(name.encode()) % len(FALLBACK_COLOURS)]


def badge(text: str, colour: str) -> str:
    """A small square-cornered tag: a coloured ■, the text in ink, a tint of the colour behind."""
    tint = f"{colour}1f" if re.fullmatch(r"#[0-9a-fA-F]{6}", colour) else "transparent"
    return (f'<span class="v-badge" style="border-color:{colour};background:{tint}">'
            f'<span style="color:{colour}">■</span>&nbsp;{html.escape(text)}</span>')


def dot(text: str, colour: str) -> str:
    return f'<span style="color:{colour}">■</span>&nbsp;{html.escape(text)}'


def status_badge(s: str, math: bool = False) -> str:
    label = MATH_STATUS_LABELS.get(s, s) if math else s
    return badge(label or "no status", STATUS_COLOURS.get(s, OTHER_COLOUR))


def verdict_badge(v: str) -> str:
    return badge(v or "no verdict", VERDICT_COLOURS.get(v, OTHER_COLOUR))


def job_badge(h: str) -> str:
    return badge(h, JOB_COLOURS.get(h, OTHER_COLOUR))


def muted(text: str) -> str:
    return f'<span style="color:{INK_MUTED}">{html.escape(text)}</span>'


def html_md(s: str) -> None:
    st.markdown(s, unsafe_allow_html=True)


def stats(items: list[tuple[str, Any, str]]) -> None:
    """A row of headline numbers that wraps on narrow (phone) screens.
    items: (label, value, note); note is shown small under the value, in red."""
    cells = []
    for label, value, note in items:
        extra = f'<div class="v-stat-note">{html.escape(note)}</div>' if note else ""
        cells.append(f'<div class="v-stat"><div class="v-stat-label">{html.escape(label)}</div>'
                     f'<div class="v-stat-value">{html.escape(str(value))}</div>{extra}</div>')
    html_md(f'<div class="v-stats v-mono">{"".join(cells)}</div>')


def ago(t: datetime | float | None) -> str:
    if t is None or (isinstance(t, float) and pd.isna(t)):
        return "never"
    if isinstance(t, (int, float)):
        t = datetime.fromtimestamp(t)
    if isinstance(t, pd.Timestamp):
        t = t.to_pydatetime()
    s = (datetime.now() - t).total_seconds()
    if s < 0:
        return "in the future"
    return "just now" if s < 10 else f"{duration(s)} ago"


def duration(s: float) -> str:
    s = int(s)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h {s % 3600 // 60}m"
    return f"{s // 86400}d {s % 86400 // 3600}h"


def fmt_time(t: datetime | None) -> str:
    if t is None or pd.isna(t):
        return "?"
    return t.strftime("%b %d %H:%M")


def link_for(w: Workspace, kind: str, ref: str) -> str | None:
    """Relative link that opens an item inside the dashboard: `./?open=idea:adam-eps`.
    It goes through the main URL because Streamlit 1.40 shows a bogus "Page not found"
    dialog when a page URL such as `ideas?idea=x` is loaded directly, and it has a single
    parameter because 1.40's graph renderer breaks on `&` in node links."""
    if kind in ("idea", "review", "run", "job", "proof"):
        return "./?open=" + quote(f"{kind}:{ref}", safe=":")
    if kind in ("notebook", "rules"):
        return f"./?open={kind}"
    return None


def open_target(w: Workspace, target: str) -> tuple[str, dict] | None:
    """Where a link made by link_for() goes: (page, query params)."""
    kind, _, ref = target.partition(":")
    if kind == "idea":
        return "ideas", {"idea": ref}
    if kind == "review":
        r = next((r for r in w.reviews if r.id == ref), None)
        tgt = w.review_target(r) if r else None
        return ("ideas", {"idea": tgt, "review": ref}) if tgt else ("ideas", {})
    if kind in ("run", "job", "proof"):
        page, key = {"run": ("results", "run"), "job": ("jobs", "job"), "proof": ("proofs", "file")}[kind]
        return page, {key: ref}
    if kind in ("notebook", "rules"):
        return kind, {}
    return None


def a_tag(url: str, label: str) -> str:
    """Same-tab link (Streamlit opens plain markdown links in a new tab)."""
    return f'<a href="{html.escape(url)}" target="_self">{html.escape(label)}</a>'


# Spans left exactly as written: code, and LaTeX math ($...$, $$...$$), which
# Streamlit renders with KaTeX. [[x]] inside math (e.g. a commutator) is not a link.
_CODE = re.compile(
    r"(?ms)^[ \t]*(```|~~~).*?^[ \t]*\1[^\n]*$"     # fenced code block
    r"|(`+)(?:(?!\2).)+?\2"                          # inline code
    r"|\$\$.+?\$\$"                                   # display math
    r"|\\\[.+?\\\]"                                   # display math \[ ... \]
    r"|(?<![\\$])\$(?![\s$])[^$\n]+?(?<![\s\\])\$(?!\d)"  # inline math
)
_TAG_START = re.compile(r"<(?!(?:https?|mailto):)(?=[A-Za-z/!?])")


def render_links(text: str, w: Workspace) -> str:
    """Markdown from workspace files, made safe for unsafe_allow_html=True:
    raw HTML outside code is escaped, and [[wikilinks]] become same-tab links."""

    def link(m: re.Match) -> str:
        target, label = m.group(1).strip(), (m.group(3) or m.group(1)).strip()
        hit = w.resolve(target)
        url = link_for(w, *hit) if hit else None
        if url:
            return a_tag(url, label)
        return f'<span style="opacity:0.6" title="no such page">{html.escape(label)}?</span>'

    def prose(chunk: str) -> str:
        chunk = re.sub(r"<!--.*?-->", "", chunk, flags=re.S)  # comments are invisible in markdown anyway
        return WIKILINK.sub(link, _TAG_START.sub("&lt;", chunk))

    text, out, pos = text or "", [], 0
    for m in _CODE.finditer(text):
        out += [prose(text[pos:m.start()]), m.group(0)]
        pos = m.end()
    out.append(prose(text[pos:]))
    return "".join(out)


def show_md(text: str, w: Workspace) -> None:
    st.markdown(render_links(text, w), unsafe_allow_html=True)


def plain_links(text: str) -> str:
    """[[target|label]] -> label (for one-line summaries)."""
    return WIKILINK.sub(lambda m: (m.group(3) or m.group(1)).strip(), text or "")


def flash(msg: str, icon: str = "✅") -> None:
    st.session_state.setdefault("_flash", []).append((msg, icon))


def show_flash() -> None:
    for msg, icon in st.session_state.pop("_flash", []):
        st.toast(msg, icon=icon)


def goto(page: str, **params: str) -> None:
    """Switch page and open something there (params become query params)."""
    st.session_state[f"_goto_{page}"] = params
    st.switch_page(PAGES[page])


def apply_goto(page: str) -> None:
    params = st.session_state.pop(f"_goto_{page}", None)
    if params:
        st.query_params.clear()
        for k, v in params.items():
            st.query_params[k] = v


def sync_choice(key: str, options: list, default: Any, wanted: Any = None, multi: bool = False) -> None:
    """Keep a keyed select widget's value valid when its options change, and apply
    a value requested by a link (query param) once."""
    ss = st.session_state
    if wanted and ss.get(f"_wanted_{key}") != wanted:
        ss[key] = wanted
    ss[f"_wanted_{key}"] = wanted
    if multi:
        ss[key] = [v for v in ss.get(key, default) if v in options]
    elif ss.get(key) not in options:
        ss[key] = default if default in options else (options[0] if options else None)


def change_status(w: Workspace, idea: Idea, new: str) -> None:
    w.set_idea_status(idea.id, new)
    if LOG_STATUS_CHANGES:
        w.add_notebook_entry(ME, "decision", f"Moved [[{idea.id}]] from {idea.status or '?'} to **{new}**.")
    flash(f"{idea.title} → {new}")


def live(body: Callable[[Workspace], None]) -> None:
    """Run `body` inside a fragment that re-runs itself while live refresh is on."""
    every = st.session_state.refresh if st.session_state.live else None

    @st.fragment(run_every=every)
    def _live() -> None:
        if not st.session_state.ws_path:
            workspace_picker()
            return
        w = current_ws()
        if not w.exists():
            st.error(f"Workspace not found: `{w.root}`.")
            workspace_picker()
            return
        body(w)
        if w.warnings:
            with st.expander(f"⚠️ {len(w.warnings)} file(s) couldn't be read"):
                for msg in w.warnings:
                    st.text(msg)

    _live()


def metric_columns(df: pd.DataFrame) -> list[str]:
    cols = [c for c in df.columns if c.startswith("metrics.")
            and pd.api.types.is_numeric_dtype(df[c])]
    pref = f"metrics.{PREFERRED_METRIC}"
    return sorted(cols, key=lambda c: (c != pref, c))


def agent_scale(names) -> alt.Scale:
    names = sorted({n for n in names if isinstance(n, str)})
    return alt.Scale(domain=names, range=[agent_colour(n) for n in names])


def run_meta(w: Workspace) -> dict[str, dict]:
    """run_id -> {agent, idea}, from results.jsonl and jobs/*.json."""
    meta: dict[str, dict] = {}
    for j in w.jobs:
        rid = j.run_id or j.id
        meta[rid] = {"agent": j.agent, "idea": j.idea}
    for r in w.results:
        rid = str(r.get("run_id", ""))
        meta[rid] = {"agent": str(r.get("agent", "")).lower(), "idea": str(r.get("idea", ""))}
    return meta


def active_runs(w: Workspace) -> list[str]:
    """Runs whose job is running; for runs without a job file, curves written
    in the last ACTIVE_RUN_MINUTES."""
    job_health = {(j.run_id or j.id): j.health(STALL_MINUTES * 60) for j in w.jobs}
    now = datetime.now().timestamp()
    out = []
    for rid in w.curve_run_ids():
        if rid in job_health:
            if job_health[rid] == "running":
                out.append(rid)
            continue
        try:
            if now - w.curve_path(rid).stat().st_mtime < ACTIVE_RUN_MINUTES * 60:
                out.append(rid)
        except OSError:
            pass
    return out


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


# ── maths helpers ──
STATE_ORDER = ["missing", "sorry", "build-failed", "modulo", "axioms", "stale", "proved", "verified"]


def lean_info(w: Workspace) -> tuple[leanmod.Project, dict]:
    return leanmod.load_project(w.root), leanmod.load_check(w.root)


def idea_formal(idea: Idea, project: leanmod.Project, check: dict) -> list[tuple[str, str, str]]:
    """[(lean name, state, explanation)] for each theorem an idea names in `lean:`."""
    return [(name, *leanmod.formal_status(project, check, name)) for name in idea.lean]


def formal_summary(rows: list[tuple[str, str, str]]) -> tuple[str, str, str]:
    """The weakest link among an idea's theorems: (state, icon, label)."""
    state = min((r[1] for r in rows), key=STATE_ORDER.index) if rows else "none"
    icon, label = leanmod.STATE_LABELS[state]
    return state, icon, label


def verify_job(w: Workspace) -> Any:
    """The Lean verification job that is running now, if any."""
    return next((j for j in w.jobs if j.id.startswith("lean-verify") and j.state == "running"
                 and j.quiet_seconds() < 3600), None)


def spawn(cmd: list[str], log: Path, cwd: Path) -> int:
    """Start a background process that outlives this page, and reap it when it ends
    (otherwise every finished process lingers as a zombie until the server stops)."""
    with open(log, "a", encoding="utf-8") as fh:
        proc = subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                cwd=str(cwd), **gpu_queue.detach_kwargs())
    threading.Thread(target=proc.wait, daemon=True).start()
    return proc.pid


def start_verify(w: Workspace) -> str:
    """Run `python lean.py verify <workspace>` in the background as a job."""
    job_id = "lean-verify-" + datetime.now().strftime("%Y%m%d-%H%M%S")
    log = w.path("logs", f"{job_id}.log")
    log.parent.mkdir(parents=True, exist_ok=True)
    job_path = w.path("jobs", f"{job_id}.json")
    job = {"id": job_id, "cmd": "lake build && #print axioms (started from the dashboard)", "status": "running",
           "agent": ME, "started": datetime.now().isoformat(timespec="seconds"), "log": f"logs/{job_id}.log"}
    write_json(job_path, job)
    pid = spawn([sys.executable, str(Path(__file__).with_name("lean.py")), "verify", str(w.root), "--job", job_id],
                log, Path(__file__).parent)
    write_json(job_path, {**read_json(job_path), "pid": pid})
    return job_id


def verify_button(w: Workspace, project: leanmod.Project, key: str) -> None:
    if project.root is None:
        st.caption("No Lake project (lakefile.lean / lakefile.toml) in this workspace, so Lean can't check proofs here.")
        return
    running = verify_job(w)
    if running:
        st.info(f"Lean is checking the project now (job `{running.id}`, started {ago(running.started)}).", icon="⏳")
        return
    if st.button("Verify with Lean", key=key, type="primary", icon=":material/verified:",
                 help="Runs `lake build`, then `#print axioms` for every theorem, as a background job."):
        flash(f"Started {start_verify(w)}; see Jobs for the log", icon="⏳")
        st.rerun()


# ══════════════════════════════════════════════════════════════════════════
# Overview
# ══════════════════════════════════════════════════════════════════════════
def build_inbox(w: Workspace) -> list[dict]:
    items = []
    stall = STALL_MINUTES * 60
    now = datetime.now()
    for j in w.jobs:
        h = j.health(stall)
        if h == "stalled":
            items.append({"rank": 0, "kind": "job", "ref": j.id, "time": j.last_sign_of_life(),
                          "title": f"Job {j.id} looks stalled",
                          "detail": f"{j.agent or '?'} · log quiet for {duration(j.quiet_seconds())} · `{j.cmd[:80]}`"})
        elif h == "failed":
            ended = j.finished or datetime.fromtimestamp(j.mtime)
            if now - ended < timedelta(hours=FAILED_JOB_HOURS):
                items.append({"rank": 0, "kind": "job", "ref": j.id, "time": ended.timestamp(),
                              "title": f"Job {j.id} failed",
                              "detail": f"{j.agent or '?'} · {ago(ended)} · `{j.cmd[:80]}`"})
    for r in w.reviews:
        if r.verdict not in ALERT_VERDICTS:
            continue
        tgt = w.review_target(r)
        idea = w.idea_by_id.get(tgt) if tgt else None
        if idea and idea.status in QUIET_STATUSES:
            continue
        items.append({"rank": 1, "kind": "review", "ref": r.id, "idea": tgt, "time": r.mtime,
                      "title": f"{r.reviewer or '?'} says **{r.verdict}**: {idea.title if idea else r.target}",
                      "detail": next((ln for ln in r.body.splitlines() if ln.strip()), "")[:160]})
    for i in w.ideas:
        if i.status == AWAITING_APPROVAL:
            items.append({"rank": 2, "kind": "idea", "ref": i.id, "time": (i.created or datetime.fromtimestamp(i.mtime)).timestamp(),
                          "title": f"Approve? {i.title}",
                          "detail": f"proposed by {i.proposed_by or '?'} · {ago(i.created or i.mtime)}"
                                    + (f" · {' '.join('#' + t for t in i.tags)}" if i.tags else "")})
    math_ideas = [i for i in w.ideas if i.is_math]
    if math_ideas or leanmod.find_lake_root(w.root):
        project, check = lean_info(w)
        for i in math_ideas:
            if i.status == "supported" and i.lean:
                state, _icon, label = formal_summary(idea_formal(i, project, check))
                if state != "verified":
                    items.append({"rank": 1, "kind": "unverified", "ref": i.id, "idea": i.id, "time": i.mtime,
                                  "title": f"Marked proved, but not verified by Lean: {i.title}", "detail": label})
        if check and project.root and not check.get("build_ok", True):
            errs = [d for d in check.get("diagnostics", []) if d.get("severity") == "error"]
            first = f"{errs[0]['file']}:{errs[0]['line']} {errs[0]['message']}" if errs else check.get("note", "")
            items.append({"rank": 1, "kind": "lean", "ref": "build", "time": check.get("time_epoch", 0),
                          "title": f"Lean build is failing ({plural(len(errs), 'error')})", "detail": first[:160]})
    cutoff = now - timedelta(days=COUNTEREXAMPLE_DAYS)
    for e in w.notebook:
        if e.kind not in COUNTEREXAMPLE_KINDS or not e.time or e.time < cutoff:
            continue
        for t in e.links:
            hit = w.resolve(t)
            idea = w.idea_by_id.get(hit[1]) if hit and hit[0] == "idea" else None
            if idea and idea.status != "refuted":
                items.append({"rank": 1, "kind": "counterexample", "ref": f"{e.index}-{idea.id}", "idea": idea.id,
                              "time": e.time.timestamp(),
                              "title": f"{e.model} claims a counterexample to: {idea.title}",
                              "detail": next((ln for ln in e.body.splitlines() if ln.strip()), "")[:160]})
    _, aliases = w.rules()
    for alias, state, desc in aliases:
        if state == "differs" and w.path("AGENTS.md").exists():
            items.append({"rank": 1, "kind": "rules", "ref": alias, "time": 0,
                          "title": f"{alias} no longer points at AGENTS.md", "detail": desc})
    items.sort(key=lambda x: (x["rank"], -x["time"]))
    return items


# ══════════════════════════════════════════════════════════════════════════
# Look and guide
# ══════════════════════════════════════════════════════════════════════════
# key: (title, what the page is for, how to use it). Titles are also the sidebar names.
PAGE_INFO: dict[str, tuple[str, str, list[str]]] = {
    "guide": ("start here", "What Vera is, a five-minute tour, and what every label means.", []),
    "overview": ("overview", "What's waiting on you, and what changed recently.", [
        "**Needs me** lists only things that wait on you: ideas to approve, broken reviews, failed or "
        "stalled jobs, claimed counterexamples, and proofs called \"proved\" that Lean hasn't checked.",
        f"**Approve** moves an idea to *{APPROVE_TO}* and **Park** to *{PARK_TO}*. "
        "Both are written to the idea's file and logged in the notebook.",
        "**Recent activity** merges notebook entries, reviews, runs, jobs and git commits, newest first.",
    ]),
    "ideas": ("ideas", "Every claim being worked on, in a column for each status.", [
        "Narrow the board with **Filter**, **Proposed by** and **Tags**. "
        "**Columns** hides statuses you don't need, and **Show** splits experiments from maths.",
        "**Open** on a card shows its runs, reviews, evidence and Lean status, "
        "and has buttons to move it to another status.",
        "**[+ new idea]** writes a markdown file into `ideas/`, as if an agent had proposed it.",
    ]),
    "notebook": ("notebook", "The lab notebook every model and you write in.", [
        "Pick one or more **Model** and **Kind** pills to filter, or type in **Contains**.",
        "**[+ add an entry]** appends to `notebook.md` under your name. "
        "`[[idea-id]]` links to an idea.",
    ]),
    "results": ("results", "Did the experiment work, and is the difference bigger than seed noise?", [
        "**Agents** and **Ideas** at the top filter every tab.",
        "**Seeds & noise** shows each config's mean with a 95% confidence interval, warns below 3 seeds, "
        "and runs a Welch test between any two configs.",
        "**Sweeps & ablations** shows which hyperparameters matter. **Predictions** scores the guesses "
        "agents wrote before running. **Training curves** updates while runs are going.",
    ]),
    "jobs": ("jobs & gpu", "What's running on the GPU, what's queued, and the logs.", [
        "**Start queue** starts queued jobs, in priority order, when the GPU has room. "
        "It keeps going after you close Vera.",
        f"A job is **stalled** when its log has been quiet for {STALL_MINUTES} minutes.",
        "The queue runs each job's command on this computer. Only start it for workspaces you trust.",
    ]),
    "proofs": ("lean & proofs", "Which theorems Lean has actually checked, and what each proof relies on.", [
        "**Verify with Lean** runs `lake build` and `#print axioms` in the background. "
        "It needs Lean installed. Without it you still see which proofs contain `sorry`.",
        "*verified* means the build passed and the proof uses only the standard axioms. "
        "*modulo* means it relies on a lemma that still has a `sorry`.",
        "**Dependency graph** shows the lemmas under any theorem.",
    ]),
    "graph": ("graph", "Ideas, reviews, runs and theorems as one map.", [
        "Click any box to open it. Toggle **Reviews** and **Runs**, or pick **Statuses**, to thin it out.",
    ]),
    "search": ("search", "Find anything in ideas, reviews, the notebook, proofs and job logs.", [
        "Type plain words, or turn on **Regex** for patterns. **In** limits where it looks.",
    ]),
    "spend": ("spend", "What each model has cost, per day.", [
        "Reads `usage.jsonl` in the workspace. It's optional: models append a line per session.",
    ]),
    "rules": ("agent rules", "What your AI agents are told, and whether it's up to date.", [
        "**Update agent instructions** writes Vera's section into `AGENTS.md` and installs the skills. "
        "Run it after updating Vera.",
        "If a page stays empty, this is the first place to look: "
        "the models only show up in Vera if they write in the formats it reads.",
    ]),
}
NAV_SECTIONS = {"start": ["guide", "overview"], "research": ["ideas", "notebook", "graph", "search"],
                "experiments": ["results", "jobs", "spend"], "maths": ["proofs"], "setup": ["rules"]}


def theme_css() -> str:
    fonts = ("@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600;700"
             "&family=IBM+Plex+Sans:wght@400;500;600&display=swap');" if GOOGLE_FONTS else "")
    buttons = "[data-testid^='stBaseButton-{0}'],[kind^='{0}']"
    return fonts + f"""
:root {{
  --v-ink:{INK}; --v-muted:{INK_MUTED}; --v-rule:{RULE}; --v-paper:{PAPER}; --v-panel:{PANEL};
  --v-bar:{BAR}; --v-bar-low:{BAR_LOW}; --v-link:{LINK}; --v-hi:{HIGHLIGHT}; --v-signal:{SIGNAL};
  --v-mono:'IBM Plex Mono',ui-monospace,SFMono-Regular,Menlo,Consolas,'Source Code Pro',monospace;
  --v-sans:'IBM Plex Sans',system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;
}}
.stApp {{ background:var(--v-paper); color:var(--v-ink); }}
[data-testid="stHeader"] {{ background:transparent; }}
[data-testid="stMainBlockContainer"] {{ padding-top:3.2rem; padding-bottom:4rem; }}

/* Reading text in sans; the interface in mono. */
[data-testid="stMain"] [data-testid="stMarkdownContainer"] :is(p,li,td,th,blockquote) {{ font-family:var(--v-sans); }}
.stApp :is(h1,h2,h3,h4,h5,h6,button,input,textarea,summary,label),
.stApp :is(button,summary,label) p, [data-testid="stWidgetLabel"] p,
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] *,
[data-baseweb="select"] *, [data-baseweb="tag"] *, .stApp [role="tab"] p, [data-baseweb="popover"] li,
[data-testid="stSidebar"] :is(p,span,a,div,li,code):not([data-testid="stIconMaterial"]),
[data-testid="stPageLink"] p, [data-testid="stToast"] p, .v-mono, .v-mono * {{
  font-family:var(--v-mono) !important;
}}
.stApp a {{ color:var(--v-link); }}

/* Headings: page titles big and bold; section titles as panel bars. */
.stApp h1 {{ font-weight:700; font-size:2.05rem; letter-spacing:-0.02em; line-height:1.15;
  color:var(--v-ink); padding:0.2rem 0 0.15rem; }}
.stApp h2 {{ font-size:1.3rem; font-weight:600; }}
[data-testid="stMain"] h3 {{ font-size:0.92rem; font-weight:600; line-height:1.4; text-transform:lowercase;
  color:var(--v-ink); background:linear-gradient(var(--v-bar),var(--v-bar-low));
  border:1px solid var(--v-rule); border-radius:2px; padding:0.3rem 0.65rem; margin:0.5rem 0 0.35rem; }}
[data-testid="stMain"] h3::before {{ content:"⋮"; color:var(--v-muted); margin-right:0.55rem; }}
.v-blurb {{ font-size:0.86rem; color:var(--v-muted); margin:-0.4rem 0 0.8rem; }}

/* Labels, buttons, tabs: lowercase, like the rest of the chrome. */
[data-testid="stWidgetLabel"] p, .stApp [role="tab"] p,
.stApp button:is({buttons.format('secondary')},{buttons.format('primary')},{buttons.format('tertiary')}) p {{
  text-transform:lowercase;
}}
[data-testid="stWidgetLabel"] p {{ color:var(--v-muted); font-size:0.82rem; }}

.stApp button:is({buttons.format('secondary')}) {{
  background:linear-gradient(#fdfeff,#e8eff8); border:1px solid var(--v-rule); color:var(--v-ink);
  border-radius:2px; box-shadow:inset 0 1px 0 #fff;
}}
.stApp button:is({buttons.format('secondary')}):hover {{ border-color:var(--v-link); color:var(--v-link); }}
.stApp button:is({buttons.format('primary')}) {{
  background:var(--v-ink); border:1px solid var(--v-ink); color:#fff; border-radius:2px;
}}
.stApp button:is({buttons.format('primary')}):hover {{ background:var(--v-link); border-color:var(--v-link); }}
.stApp button:is({buttons.format('primary')}):disabled {{ background:var(--v-ink); color:#fff; opacity:0.85; }}
.stApp button:is({buttons.format('tertiary')}) {{ color:var(--v-link); }}
.stApp [data-testid="stButtonGroup"] button {{ border-radius:2px; border-color:var(--v-rule); background:var(--v-panel); }}
.stApp [data-testid="stButtonGroup"] button:is([aria-pressed="true"],[aria-checked="true"],[data-selected="true"],[kind$='Active']) {{
  background:var(--v-hi); border-color:var(--v-link); color:var(--v-ink);
}}

/* Inputs */
.stApp [data-baseweb="input"], .stApp [data-baseweb="textarea"], .stApp [data-baseweb="select"] > div {{
  border-radius:2px; background:#fbfdff;
}}

/* Tabs as folder tabs */
.stApp [role="tablist"] {{ gap:0; border-bottom:1px solid var(--v-rule); }}
.stApp [role="tab"] {{ padding:0.35rem 0.9rem; margin:0 0 -1px; height:auto; background:transparent;
  border:1px solid transparent; border-bottom:none; border-radius:3px 3px 0 0; }}
.stApp [role="tab"] p {{ color:var(--v-muted); font-size:0.86rem; }}
.stApp [role="tab"]:hover p {{ color:var(--v-link); }}
.stApp [role="tab"][aria-selected="true"] {{ background:var(--v-panel); border-color:var(--v-rule);
  box-shadow:inset 0 2px 0 var(--v-link); }}
.stApp [role="tab"][aria-selected="true"] p {{ color:var(--v-ink); font-weight:600; }}
.stApp :is([data-baseweb="tab-highlight"],[data-baseweb="tab-border"],.react-aria-SelectionIndicator) {{ display:none; }}

/* Expanders as panels with a title bar */
[data-testid="stExpander"] details {{ border:1px solid var(--v-rule); border-radius:2px; background:var(--v-panel); overflow:hidden; }}
[data-testid="stExpander"] summary {{ background:linear-gradient(var(--v-bar),var(--v-bar-low)); padding:0.4rem 0.7rem; }}
[data-testid="stExpander"] details[open] > summary {{ border-bottom:1px solid var(--v-rule); }}
[data-testid="stExpander"] summary p {{ font-weight:600; font-size:0.88rem; }}
[data-testid="stExpander"] summary:hover p {{ color:var(--v-link); }}

/* Sidebar */
[data-testid="stSidebar"] {{ background:#e9f0f8; border-right:1px solid var(--v-rule); }}
[data-testid="stSidebarNavLink"] {{ border-radius:2px; }}
[data-testid="stSidebarNavLink"] p {{ color:var(--v-ink); font-size:0.88rem; }}
[data-testid="stSidebarNavLink"][aria-current="page"] {{ background:var(--v-hi); box-shadow:inset 2px 0 0 var(--v-link); }}
[data-testid="stSidebarNavLink"] [data-testid="stIconMaterial"] {{ color:var(--v-muted); }}
[data-testid="stNavSectionHeader"] {{ font-family:var(--v-mono) !important; font-size:0.72rem !important;
  color:var(--v-muted) !important; text-transform:lowercase; letter-spacing:0.02em; }}
[data-testid="stNavSectionHeader"]::before {{ content:"// "; }}

/* Vera's own pieces */
.v-badge {{ font-family:var(--v-mono) !important; font-size:0.76em; padding:0 0.4em; border:1px solid;
  border-radius:2px; color:var(--v-ink); white-space:nowrap; }}
.v-sq {{ color:var(--v-signal); }}
.v-topbar {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:0.2rem 1rem;
  font-size:0.8rem; color:var(--v-ink); background:linear-gradient(#f8fbff,#e3ebf5);
  border:1px solid var(--v-rule); border-radius:2px; padding:0.3rem 0.7rem; margin:0 0 0.8rem; }}
.v-topbar b {{ font-weight:600; }}
.v-topbar .v-dim {{ color:var(--v-muted); }}
.v-bar {{ font-size:0.85rem; font-weight:600; background:linear-gradient(var(--v-bar),var(--v-bar-low));
  border:1px solid var(--v-rule); border-radius:2px; padding:0.25rem 0.6rem; margin:0.4rem 0 0.5rem; }}
.v-stats {{ display:flex; flex-wrap:wrap; border:1px solid var(--v-rule); border-radius:2px;
  background:var(--v-panel); margin:0 0 0.9rem; }}
.v-stat {{ flex:1 1 7.5rem; padding:0.45rem 0.85rem; border-right:1px dotted var(--v-rule); }}
.v-stat:last-child {{ border-right:none; }}
.v-stat-label {{ font-size:0.74rem; color:var(--v-muted); text-transform:lowercase; }}
.v-stat-value {{ font-size:1.55rem; font-weight:600; line-height:1.25; color:var(--v-ink); }}
.v-stat-note {{ font-size:0.74rem; color:var(--v-signal); }}
.v-banner {{ position:relative; height:86px; overflow:hidden; margin:0.1rem 0 1rem;
  border:1px solid var(--v-rule); border-radius:2px; background:var(--v-panel); }}
.v-banner svg {{ position:absolute; inset:0; width:100%; height:100%; }}
.v-readout {{ position:absolute; font-size:0.68rem; letter-spacing:0.04em; color:var(--v-ink); }}
.v-readout.v-left {{ left:1.6rem; bottom:0.5rem; background:var(--v-panel); border:1px solid var(--v-rule); padding:0 0.4rem; }}
.v-readout.v-right {{ right:1.6rem; top:0.45rem; background:var(--v-panel); padding:0 0.3rem; }}
.v-corner {{ position:absolute; font-size:0.8rem; line-height:1; color:var(--v-ink); }}
.v-step {{ font-family:var(--v-mono); color:var(--v-muted); margin-right:0.4rem; }}
@media (max-width: 640px) {{
  .stApp h1 {{ font-size:1.6rem; }}
  .v-banner {{ height:64px; }}
  .v-readout.v-right {{ display:none; }}
}}
"""


def top_bar() -> None:
    """The strip above every page: which workspace, and whether it's refreshing on its own."""
    ss = st.session_state
    name = Path(ss.ws_path).name if ss.ws_path else "no workspace"
    state = (f'<span class="v-sq">■</span> live · {ss.refresh}s' if ss.live
             else '<span class="v-dim">□ paused</span>')
    html_md(f'<style>{theme_css()}</style>'
            f'<div class="v-topbar v-mono"><span>▣ <b>vera</b> &nbsp;{state}</span>'
            f'<span><span class="v-dim">workspace</span> {html.escape(name)}</span></div>')


@functools.lru_cache(maxsize=4)
def halftone_svg(seed: int, width: int = 1200, height: int = 86) -> str:
    """Clouds drawn as halftone dots over a dotted horizon."""
    rng = random.Random(seed)
    clouds = [(rng.uniform(0.04, 0.96) * width, rng.uniform(0.25, 0.55) * height,
               rng.uniform(50, 120), rng.uniform(10, 18)) for _ in range(7)]
    step, dots = 5, []
    for row, y in enumerate(range(4, height - 14, step)):
        for x in range((row % 2) * step // 2, width, step):
            v = max((1 - ((x - cx) / rx) ** 2 - ((y - cy) / ry) ** 2 for cx, cy, rx, ry in clouds), default=0)
            if v > 0.04:
                dots.append(f'<circle cx="{x}" cy="{y}" r="{0.45 + 1.75 * v ** 0.8:.2f}"/>')
    horizon = height - 18
    return (f'<svg viewBox="0 0 {width} {height}" preserveAspectRatio="xMidYMid slice" aria-hidden="true">'
            f'<g fill="{INK}">{"".join(dots)}</g>'
            f'<line x1="0" y1="{horizon}" x2="{width}" y2="{horizon}" stroke="{INK}" stroke-width="1.6" '
            f'stroke-dasharray="1.6 4.4"/>'
            f'<line x1="0" y1="{horizon + 6}" x2="{width}" y2="{horizon + 6}" stroke="{RULE}" stroke-width="1" '
            f'stroke-dasharray="1 3"/></svg>')


def banner(left: str, right: str, seed: int = 7) -> None:
    corners = "".join(f'<span class="v-corner" style="{pos}">⊞</span>'
                      for pos in ("left:4px;top:4px", "right:4px;top:4px", "left:4px;bottom:4px", "right:4px;bottom:4px"))
    html_md(f'<div class="v-banner v-mono">{halftone_svg(seed)}{corners}'
            f'<span class="v-readout v-left">{html.escape(left)}</span>'
            f'<span class="v-readout v-right"><span class="v-sq">■</span> {html.escape(right)}</span></div>')


def page_header(key: str) -> None:
    """Title, one line on what the page is for, and a folded 'how to use this page'."""
    title, blurb, tips = PAGE_INFO[key]
    st.title(title)
    html_md(f'<div class="v-blurb v-mono">{html.escape(blurb)}</div>')
    if tips:
        with st.expander("how to use this page"):
            st.markdown("\n".join(f"- {t}" for t in tips))
            st.page_link(PAGES["guide"], label="the full guide", icon=":material/menu_book:")


def page_guide() -> None:
    page_header("guide")
    st.session_state["_seen_guide"] = True
    banner("2-minute read", datetime.now().strftime("%Y.%m.%d"), seed=11)
    st.markdown(
        "Vera is a dashboard for a research folder that you share with AI models (Claude, GPT and Gemini). "
        "The models write ideas, reviews, notebook entries, results and Lean proofs into that folder as plain files. "
        "Vera reads them, refreshes while you watch, and shows which results actually hold up. "
        "It only changes your files when you click a button that says so.")

    st.subheader("first five minutes")
    steps = [
        ("Check the workspace", "The sidebar shows which folder Vera is reading. Change it there if it's wrong, "
         "or try the demo workspace first.", None),
        ("Tell the models about Vera", "On **agent rules**, click **Update agent instructions**. The models then write "
         "in the formats Vera reads, and get its research skills.", "rules"),
        ("See what needs you", "**overview** lists the things waiting on you, with buttons to deal with each.", "overview"),
        ("Approve or park ideas", "**ideas** is a board of every claim. Open one to see its evidence and move it on.", "ideas"),
        ("Check the evidence", "**results** tells you if an experiment beat seed noise. **lean & proofs** tells you if "
         "Lean has checked a proof.", "results"),
    ]
    for n, (head, text, key) in enumerate(steps, 1):
        with st.container(border=True):
            c1, c2 = st.columns([4, 1], vertical_alignment="center")
            c1.markdown(f'<span class="v-step">{n}/5</span> **{head}**  \n{text}', unsafe_allow_html=True)
            if key:
                c2.page_link(PAGES[key], label=PAGE_INFO[key][0], icon=":material/arrow_forward:")

    st.subheader("where to find things")
    questions = [
        ("What do I need to deal with?", "overview"), ("What are the models working on?", "ideas"),
        ("What did a model try, and why?", "notebook"), ("Did an experiment work?", "results"),
        ("Is a difference real or just seed noise?", "results"), ("Is a training run stuck?", "jobs"),
        ("Has Lean checked this proof?", "proofs"), ("How do the ideas connect?", "graph"),
        ("Where did someone mention X?", "search"), ("How much have the models cost?", "spend"),
        ("Why isn't a model showing up?", "rules"),
    ]
    cols = st.columns(2, gap="medium")
    for n, (q, key) in enumerate(questions):
        with cols[n % 2]:
            st.page_link(PAGES[key], label=f"{q}  →  {PAGE_INFO[key][0]}")

    st.subheader("what the labels mean")
    idea_meaning = {"proposed": "suggested, waiting for you to approve", "testing": "approved and being worked on",
                    "supported": "the evidence (or proof) holds", "refuted": "the evidence (or a counterexample) says no",
                    "parked": "on hold"}
    verdict_meaning = {"holds": "the reviewer found no problems", "needs-work": "fixable problems",
                       "broken": "a serious flaw: it lands in Needs me"}
    job_meaning = {"queued": "waiting for the GPU", "running": "its log is still being written",
                   "stalled": f"its log has been quiet for {STALL_MINUTES} min", "failed": "ended with an error",
                   "done": "finished", "cancelled": "stopped by you"}
    lean_order = ["verified", "proved", "stale", "modulo", "sorry", "axioms", "build-failed", "missing"]

    def legend(rows: list[tuple[str, str]]) -> None:
        html_md("<br>".join(f"{b} &nbsp;{html.escape(text)}" for b, text in rows))

    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown("**Ideas**")
        legend([(status_badge(s), idea_meaning.get(s, "")) for s in STATUSES])
        st.caption("Maths ideas show proposed / in progress / proved / disproved instead.")
        st.markdown("**Reviews**")
        legend([(verdict_badge(v), verdict_meaning.get(v, "")) for v in VERDICTS])
        st.markdown("**Jobs**")
        legend([(job_badge(h), job_meaning[h]) for h in job_meaning])
    with c2:
        st.markdown("**Lean**")
        legend([(badge(s, LEAN_STATE_COLOURS.get(s, OTHER_COLOUR)), leanmod.STATE_LABELS[s][1])
                for s in lean_order if s in leanmod.STATE_LABELS])
        st.caption("Only *verified* means Lean itself checked it: the build passed and the proof uses "
                   "nothing beyond the standard axioms.")

    st.subheader("good to know")
    st.markdown(
        "- **Live refresh** (sidebar) re-reads the folder every few seconds. Turn it off while you're typing a long note.\n"
        "- Every page has a **how to use this page** panel under its title.\n"
        "- On a phone: start Vera with `python3 launch.py --phone` and open the address it prints (needs Tailscale).\n"
        "- Everything Vera shows is a plain file in your workspace, so you can always open the file itself.")


def page_overview() -> None:
    show_flash()
    page_header("overview")
    if not st.session_state.get("_seen_guide"):
        st.page_link(PAGES["guide"], label="New here? Read the 2-minute guide", icon=":material/help:")
    live(overview_body)


def overview_body(w: Workspace) -> None:
    ideas, jobs = w.ideas, w.jobs
    counts = Counter(i.status for i in ideas)
    health = Counter(j.health(STALL_MINUTES * 60) for j in jobs)
    inbox = build_inbox(w)
    res = w.results_frame
    day_ago = datetime.now() - timedelta(days=1)
    runs_24h = int((res["time"] >= day_ago).sum()) if not res.empty else 0
    holes = sum(p.total for p in w.proofs)
    usage = w.usage_frame
    today = pd.Timestamp(datetime.now().date())
    spend_today = float(usage.loc[usage["day"] == today, "cost_usd"].sum()) if not usage.empty else None

    when = datetime.now().strftime("%H:%M:%S")
    banner(f"refreshed {when}" + (f" · every {st.session_state.refresh}s" if st.session_state.live else ""),
           f"{len(inbox)} waiting on you // {datetime.now():%Y.%m.%d}")
    stats([
        ("Needs me", len(inbox), ""),
        ("Ideas", len(ideas), ""),
        ("Runs, 24h", runs_24h, ""),
        ("Jobs running", health.get("running", 0), f"{health['stalled']} stalled" if health.get("stalled") else ""),
        ("sorry/admit", holes, ""),
        ("Spend today", f"${spend_today:,.2f}" if spend_today is not None else "–", ""),
    ])
    html_md(" &nbsp;".join(f"{status_badge(s)}&nbsp;{counts.get(s, 0)}" for s in STATUSES))
    st.write("")

    left, right = st.columns([3, 2], gap="large")
    with left:
        st.subheader(f"Needs me ({len(inbox)})")
        if not inbox:
            st.success("Nothing waiting on you.")
        for n, item in enumerate(inbox):
            inbox_item(w, item, n)
    with right:
        st.subheader("Recent activity")
        activity_list(w)


def inbox_item(w: Workspace, item: dict, n: int) -> None:
    # Only one level of st.columns here: Streamlit 1.40 refuses deeper nesting.
    with st.container(border=True):
        detail = plain_links(item["detail"]).replace("[", "(").replace("]", ")")
        st.markdown(f"{KIND_ICONS.get(item['kind'], '•')} {item['title']}"
                    + (f"  \n:gray[{detail}]" if detail else ""))
        key = f"inbox-{n}-{item['kind']}-{item['ref']}"
        if item["kind"] == "idea":
            b1, b2, b3, _ = st.columns([1, 1, 1, 1.5])
            idea = w.idea_by_id[item["ref"]]
            if b1.button("Approve", key=key + "-ok", type="primary", help=f"set status to {APPROVE_TO}",
                         **wide(st.button)):
                change_status(w, idea, APPROVE_TO)
                st.rerun()
            if b2.button("Park", key=key + "-park", help=f"set status to {PARK_TO}", **wide(st.button)):
                change_status(w, idea, PARK_TO)
                st.rerun()
            if b3.button("Open", key=key + "-open", **wide(st.button)):
                goto("ideas", idea=idea.id)
        elif item["kind"] == "review":
            if st.button("Open idea", key=key) and item.get("idea"):
                goto("ideas", idea=item["idea"], review=item["ref"])
        elif item["kind"] == "job":
            if st.button("Open log", key=key):
                goto("jobs", job=item["ref"])
        elif item["kind"] == "rules":
            if st.button("Rules", key=key):
                goto("rules")
        elif item["kind"] in ("counterexample", "unverified"):
            if st.button("Open idea", key=key):
                goto("ideas", idea=item["idea"])
        elif item["kind"] == "lean":
            if st.button("Lean page", key=key):
                goto("proofs")


def activity_list(w: Workspace) -> None:
    events = w.activity(ACTIVITY_ITEMS)
    if not events:
        st.info("No activity yet.")
        return
    lines = []
    for e in events:
        who_ = dot(e["who"], agent_colour(e["who"])) + " · " if e["who"] else ""
        what = render_links(html.escape(e["what"], quote=False), w)
        lines.append(f"{KIND_ICONS.get(e['source'], '•')} {muted(ago(e['time']))} · {who_}{what}")
    with st.container(height=560):
        html_md("  \n".join(lines))


# ══════════════════════════════════════════════════════════════════════════
# Ideas
# ══════════════════════════════════════════════════════════════════════════
def page_ideas() -> None:
    apply_goto("ideas")
    show_flash()
    selected = st.query_params.get("idea")
    if selected:
        live(lambda w: idea_detail(w, selected))
        return
    page_header("ideas")
    with st.expander("[+ new idea]"):
        new_idea_form()
    w0 = current_ws()
    ideas = w0.ideas if w0.exists() else []
    known = STATUSES + (["other"] if any(i.status not in STATUSES for i in ideas) else [])
    f = st.columns([2, 1.2, 1.2])
    q = f[0].text_input("Filter", key="ideas_q", placeholder="words in title, text or tags")
    by = f[1].multiselect("Proposed by", sorted({i.proposed_by for i in ideas if i.proposed_by}), key="ideas_by")
    tags = f[2].multiselect("Tags", sorted({t for i in ideas for t in i.tags}), key="ideas_tags")
    c1, c2 = st.columns([3, 1])
    cols = c1.pills("Columns", known, selection_mode="multi", default=known, key="ideas_cols")
    kinds = c2.pills("Show", ["experiments", "maths"], selection_mode="multi", key="ideas_kinds")
    live(lambda w: idea_board(w, q, by, tags, cols or known, kinds))


def new_idea_form() -> None:
    with st.form("new_idea", clear_on_submit=True):
        title = st.text_input("Title", placeholder="One-sentence claim you could test")
        c1, c2 = st.columns(2)
        tags = c1.text_input("Tags", placeholder="comma, separated")
        status = c2.selectbox("Status", STATUSES, index=STATUSES.index(AWAITING_APPROVAL)
                              if AWAITING_APPROVAL in STATUSES else 0)
        body = st.text_area("Details (markdown, [[wikilinks]] work)", height=160)
        if st.form_submit_button("Create idea", type="primary"):
            if not title.strip():
                st.error("A title is required.")
                return
            path = current_ws().create_idea(title, body, tags.split(","), proposed_by=ME, status=status)
            flash(f"Created {path.name}")
            st.query_params["idea"] = path.stem
            st.rerun()


def idea_board(w: Workspace, q: str, by: list[str], tags: list[str], cols: list[str],
               kinds: list[str] | None = None) -> None:
    ideas = w.ideas
    if kinds and len(kinds) == 1:
        ideas = [i for i in ideas if i.is_math == (kinds[0] == "maths")]
    if q:
        ql = q.lower()
        ideas = [i for i in ideas if ql in i.title.lower() or ql in i.body.lower()
                 or any(ql in t.lower() for t in i.tags)]
    if by:
        ideas = [i for i in ideas if i.proposed_by in by]
    if tags:
        ideas = [i for i in ideas if set(tags) & set(i.tags)]
    reviews_by_idea: dict[str, list] = {}
    for r in w.reviews:
        tgt = w.review_target(r)
        if tgt:
            reviews_by_idea.setdefault(tgt, []).append(r)
    res = w.results_frame
    runs_by_idea: Counter = Counter()
    if not res.empty:
        for v in res["idea"]:
            hit = w.resolve(v)
            if hit and hit[0] == "idea":
                runs_by_idea[hit[1]] += 1
    project, check = lean_info(w) if any(i.is_math for i in ideas) else (None, {})
    columns = st.columns(len(cols)) if cols else []
    for col, status in zip(columns, cols):
        if status == "other":
            items = [i for i in ideas if i.status not in STATUSES]
        else:
            items = [i for i in ideas if i.status == status]
        items.sort(key=lambda i: i.created or datetime.fromtimestamp(i.mtime), reverse=True)
        with col:
            html_md(f"{status_badge(status)} **{len(items)}**")
            for idea in items:
                formal = formal_summary(idea_formal(idea, project, check)) if idea.is_math else None
                idea_card(idea, reviews_by_idea.get(idea.id, []), runs_by_idea[idea.id], formal)
    st.caption(f"{len(ideas)} of {len(w.ideas)} ideas · refreshed {datetime.now():%H:%M:%S}")


def idea_card(idea: Idea, reviews: list, n_runs: int, formal: tuple | None = None) -> None:
    with st.container(border=True):
        st.markdown(f"**{idea.title}**")
        if formal:
            state, icon, label = formal
            html_md(f'<div style="font-size:0.85em">∀ {html.escape(idea.type)} · {icon} {html.escape(label)}</div>')
        bits = [dot(idea.proposed_by or "?", agent_colour(idea.proposed_by)), html.escape(ago(idea.created or idea.mtime))]
        if n_runs:
            bits.append(f"{n_runs} run{'s' * (n_runs != 1)}")
        if reviews:
            bad = sum(r.verdict in ALERT_VERDICTS for r in reviews)
            bits.append(f"{len(reviews)} review{'s' * (len(reviews) != 1)}"
                        + (f' <span style="color:{VERDICT_COLOURS.get("broken", "#dc3c3d")}">({bad} {ALERT_VERDICTS[0]})</span>' if bad else ""))
        if idea.status not in STATUSES and idea.status:
            bits.append(status_badge(idea.status))
        html_md(f'<div style="font-size:0.85em">{" · ".join(bits)}</div>')
        if idea.tags:
            st.caption(" ".join(f"#{t}" for t in idea.tags))
        if st.button("Open", key=f"open-{idea.id}", type=TERTIARY, icon=":material/open_in_full:"):
            st.query_params["idea"] = idea.id
            st.rerun()


def idea_detail(w: Workspace, idea_id: str) -> None:
    if st.button("All ideas", icon=":material/arrow_back:", key="back"):
        st.query_params.clear()
        st.rerun()
    idea = w.idea_by_id.get(idea_id)
    if idea is None:
        st.warning(f"No idea called `{idea_id}` (it may have been renamed or deleted).")
        return
    st.title(idea.title)
    meta = [status_badge(idea.status, idea.is_math), dot(idea.proposed_by or "?", agent_colour(idea.proposed_by))]
    if idea.is_math:
        meta.insert(1, html.escape(f"∀ {idea.type}"))
    if idea.created:
        meta.append(html.escape(f"created {fmt_time(idea.created)}"))
    meta += [html.escape("#" + t) for t in idea.tags]
    meta.append(muted(f"{w.rel(idea.path)} · edited {ago(idea.mtime)}"))
    html_md(" &nbsp; ".join(meta))

    st.write("")
    st.caption("Move to")
    options = STATUSES + ([idea.status] if idea.status and idea.status not in STATUSES else [])
    bcols = st.columns(len(options))
    for col, s in zip(bcols, options):
        current = s == idea.status
        label = MATH_STATUS_LABELS.get(s, s) if idea.is_math else s
        if col.button(f"✓ {label}" if current else label, key=f"set-{s}", disabled=current,
                      type="primary" if current else "secondary", **wide(st.button)):
            change_status(w, idea, s)
            st.rerun()

    body_col, side = st.columns([3, 2], gap="large")
    with body_col:
        if idea.body.strip():
            show_md(idea.body, w)
        else:
            st.caption("No details written yet.")
    with side:
        if idea.is_math:
            math_panel(w, idea)
        runs = w.runs_for(idea.id)
        st.subheader(f"Runs ({len(runs)})")
        if runs.empty:
            st.caption("No runs in results.jsonl for this idea.")
        else:
            mcols = metric_columns(runs)[:3]
            view = runs.sort_values("time", ascending=False)[["run_id", "agent", "time"] + mcols]
            view = view.rename(columns={c: c.split(".", 1)[1] for c in mcols})
            st.dataframe(view, hide_index=True, height=min(38 + 35 * len(view), 280), **wide(st.dataframe),
                         column_config={"time": st.column_config.DatetimeColumn("time", format="MMM D HH:mm")})
            if mcols:
                g = mlstats.seed_groups(runs, mcols[0])
                best = g.iloc[0]
                st.caption(f"Best setting by {mcols[0].split('.', 1)[1]}: {best['setting']}, "
                           f"{fmt_ci(best['mean'], best['low'], best['high'])} over {plural(int(best['n']), 'seed')}.")
                if idea.status == "supported" and not idea.is_math and best["n"] < mlstats.MIN_SEEDS:
                    st.warning(f"Marked supported, but the best setting has only {plural(int(best['n']), 'seed')}: "
                               "seed noise can't be ruled out.", icon="⚠️")
            if st.button("Compare these runs", icon=":material/compare_arrows:", key="cmp"):
                goto("results", runs=",".join(view["run_id"].head(6)))

        reviews = w.reviews_for(idea.id)
        st.subheader(f"Reviews ({len(reviews)})")
        if not reviews:
            st.caption("No reviews yet.")
        focus = st.query_params.get("review")
        for r in sorted(reviews, key=lambda r: r.mtime, reverse=True):
            html_md(f"{verdict_badge(r.verdict)} &nbsp; {dot(r.reviewer or '?', agent_colour(r.reviewer))} "
                    f"&nbsp; {muted(ago(r.created or r.mtime))}")
            with st.expander(r.id, expanded=(r.id == focus or r.verdict in ALERT_VERDICTS)):
                show_md(r.body, w)

        back = w.backlinks("idea", idea.id)
        st.subheader(f"Linked from ({len(back)})")
        if not back:
            st.caption("Nothing links here with [[" + idea.id + "]] yet.")
        for b in back:
            url = link_for(w, b["kind"], b["ref"])
            html_md(f"{KIND_ICONS.get(b['kind'], '•')} {a_tag(url, b['title']) if url else html.escape(b['title'])}")

        out = [(t, w.resolve(t)) for t in idea.links]
        if out:
            st.subheader(f"Links to ({len(out)})")
            for t, hit in out:
                url = link_for(w, *hit) if hit else None
                label = w.idea_by_id[hit[1]].title if hit and hit[0] == "idea" else t
                html_md(f"{KIND_ICONS.get(hit[0], '•')} {a_tag(url, label)}" if url
                        else muted(f"{t} (no such page)"))


def math_panel(w: Workspace, idea: Idea) -> None:
    project, check = lean_info(w)
    st.subheader("Formal status")
    if idea.source:
        st.caption(f"Source: {idea.source}")
    rows = idea_formal(idea, project, check)
    if not rows:
        st.caption("Not formalised yet. Once there is a Lean statement, add `lean: Namespace.theorem_name` "
                   "to this idea's frontmatter.")
    for name, state, why in rows:
        icon, label = leanmod.STATE_LABELS[state]
        st.markdown(f"{icon} **`{name}`**: {label}")
        st.caption(why)
        d = project.find(name)
        if d:
            with st.expander(f"lean statement · {d.file}:{d.line}"):
                st.code(d.statement, language=None)
    if rows and idea.status == "supported" and formal_summary(rows)[0] != "verified":
        st.warning("This is marked proved, but Lean hasn't verified it.", icon="⚠️")
    if rows:
        verify_button(w, project, key="verify-idea")
    evidence = [e for e in w.notebook if e.kind in EVIDENCE_KINDS
                and any(w.resolve(t) == ("idea", idea.id) for t in e.links)]
    st.subheader(f"Evidence ({len(evidence)})")
    if not evidence:
        st.caption("No `evidence` or `counterexample` notebook entries link here yet.")
    for e in sorted(evidence, key=lambda e: e.time or datetime.min, reverse=True):
        mark = "🧮 **counterexample**" if e.kind in COUNTEREXAMPLE_KINDS else f"*{e.kind}*"
        st.markdown(f"{mark} · {e.model} · {e.time_raw}")
        show_md(e.body, w)


# ══════════════════════════════════════════════════════════════════════════
# Notebook
# ══════════════════════════════════════════════════════════════════════════
def page_notebook() -> None:
    show_flash()
    page_header("notebook")
    with st.expander(f"[+ add an entry as {ME}]"):
        with st.form("note", clear_on_submit=True):
            c1, c2 = st.columns(2)
            kind = c1.selectbox("Kind", NOTEBOOK_KINDS)
            custom = c2.text_input("…or another kind", placeholder="optional")
            text = st.text_area("Entry (markdown, [[wikilinks]] work)", height=140)
            if st.form_submit_button("Append to notebook.md", type="primary"):
                if text.strip():
                    current_ws().add_notebook_entry(ME, custom.strip() or kind, text)
                    flash("Added to notebook")
                    st.rerun()
                else:
                    st.error("Write something first.")
    w0 = current_ws()
    entries = w0.notebook if w0.exists() else []
    c1, c2 = st.columns(2)
    models = c1.pills("Model", sorted({e.model for e in entries}), selection_mode="multi", key="nb_models")
    kinds = c2.pills("Kind", sorted({e.kind for e in entries}), selection_mode="multi", key="nb_kinds")
    c3, c4 = st.columns([3, 1], vertical_alignment="bottom")
    q = c3.text_input("Contains", key="nb_q", placeholder="filter text")
    newest_first = c4.toggle("Newest first", value=True, key="nb_order")
    live(lambda w: notebook_feed(w, models, kinds, q, newest_first))


def notebook_feed(w: Workspace, models: list[str], kinds: list[str], q: str, newest_first: bool) -> None:
    entries = w.notebook
    if models:
        entries = [e for e in entries if e.model in models]
    if kinds:
        entries = [e for e in entries if e.kind in kinds]
    if q:
        entries = [e for e in entries if q.lower() in e.body.lower()]
    entries = sorted(entries, key=lambda e: (e.time or datetime.min, e.index), reverse=newest_first)
    limit = st.session_state.setdefault("nb_limit", NOTEBOOK_PAGE_SIZE)
    st.caption(f"{len(entries)} of {len(w.notebook)} entries · refreshed {datetime.now():%H:%M:%S}")
    for e in entries[:limit]:
        with st.container(border=True):
            html_md(f"{badge(e.model or '?', agent_colour(e.model))} &nbsp; **{html.escape(e.kind)}** &nbsp; "
                    f"{muted(e.time_raw + ' · ' + ago(e.time))}")
            show_md(e.body or "_(empty)_", w)
    if len(entries) > limit and st.button(f"Show {NOTEBOOK_PAGE_SIZE} more", key="nb_more"):
        st.session_state.nb_limit = limit + NOTEBOOK_PAGE_SIZE
        st.rerun(scope="fragment")


# ══════════════════════════════════════════════════════════════════════════
# Results
# ══════════════════════════════════════════════════════════════════════════
def page_results() -> None:
    apply_goto("results")
    show_flash()
    page_header("results")
    w0 = current_ws()
    if not w0.exists():
        live(lambda w: None)
        return
    res = w0.results_frame
    focus = st.query_params.get("run")
    preset = [r for r in (st.query_params.get("runs") or "").split(",") if r]

    if focus:
        live(lambda w: run_card(w, focus))

    f1, f2 = st.columns(2)
    agents = f1.multiselect("Agents", sorted(a for a in res["agent"].unique() if a), key="res_agents")
    ideas = f2.multiselect("Ideas", sorted(i for i in res["idea"].unique() if i), key="res_ideas")

    tabs = st.tabs(["Runs", "Metric charts", "Seeds & noise", "Sweeps & ablations", "Predictions",
                    "Compare configs", "Training curves"])
    t_runs, t_chart, t_seeds, t_sweeps, t_preds, t_cmp, t_curves = tabs
    mcols = metric_columns(res)
    with t_runs:
        live(lambda w: results_table(w, agents, ideas))
    with t_seeds:
        seeds_controls(w0, agents, ideas, mcols)
    with t_sweeps:
        sweep_controls(w0, agents, ideas, mcols)
    with t_preds:
        live(predictions_view)
    with t_chart:
        if not mcols:
            st.info("No numeric metrics in results.jsonl yet.")
        else:
            c1, c2 = st.columns(2)
            metric = c1.selectbox("Metric", mcols, format_func=lambda c: c.split(".", 1)[1], key="res_metric")
            xopts = ["time", "run order"] + [c for c in res.columns if c.startswith("config.")
                                             and pd.api.types.is_numeric_dtype(res[c])]
            xaxis = c2.selectbox("X axis", xopts, format_func=lambda c: c.replace("config.", "config: "), key="res_x")
            live(lambda w: results_charts(w, agents, ideas, metric, xaxis))
    with t_cmp:
        ordered = res.sort_values("time", ascending=False)["run_id"].tolist()
        sync_choice("cmp_runs", ordered, ordered[:2], wanted=preset or ([focus] if focus else None), multi=True)
        picked = st.multiselect("Runs to compare", ordered, key="cmp_runs")
        only_diff = st.toggle("Only fields that differ", value=True, key="cmp_diff")
        live(lambda w: config_diff(w, picked, only_diff))
    with t_curves:
        curve_controls(w0, focus, preset)


def metric_select(mcols: list[str], key: str, label: str = "Metric") -> str:
    return st.selectbox(label, mcols, key=key, format_func=lambda c: f"{c.split('.', 1)[1]} "
                        f"({'higher' if mlstats.direction(c) == 'max' else 'lower'} is better)")


def fmt_ci(mean: float, low: float, high: float) -> str:
    if pd.isna(mean):
        return "–"
    if pd.isna(low):
        return f"{mean:.4g} (1 run)"
    return f"{mean:.4g} ± {(high - low) / 2:.2g}"


def seeds_controls(w0: Workspace, agents: list[str], ideas: list[str], mcols: list[str]) -> None:
    if not mcols:
        st.info("No numeric metrics in results.jsonl yet.")
        return
    st.caption("Runs that differ only in their seed are grouped, so each setting shows a mean with a 95% "
               f"confidence interval. Fewer than {mlstats.MIN_SEEDS} seeds is flagged: the noise can't be judged.")
    metric = metric_select(mcols, "seed_metric")
    groups = mlstats.seed_groups(filtered_results(w0, agents, ideas), metric)
    live(lambda w: seeds_view(w, agents, ideas, metric))
    if len(groups) >= 2:
        st.markdown("**Is the difference real?** Compare two settings with Welch's t-test.")
        labels = {g: f"{i} · {s} (n={n})" for g, i, s, n in zip(groups["group"], groups["idea"], groups["setting"], groups["n"])}
        keys = list(labels)
        c1, c2 = st.columns(2)
        sync_choice("seed_a", keys, keys[0])
        sync_choice("seed_b", keys, keys[1])
        a = c1.selectbox("Setting A", keys, key="seed_a", format_func=labels.get)
        b = c2.selectbox("Setting B (baseline)", keys, key="seed_b", format_func=labels.get)
        live(lambda w: seed_compare(w, agents, ideas, metric, a, b))


def seeds_view(w: Workspace, agents: list[str], ideas: list[str], metric: str) -> None:
    df = filtered_results(w, agents, ideas)
    g = mlstats.seed_groups(df, metric)
    if g.empty:
        st.info("No runs with this metric.")
        return
    name = metric.split(".", 1)[1]
    view = pd.DataFrame({"idea": g["idea"], "setting": g["setting"], "seeds": g["n"],
                         name: [fmt_ci(m, lo, hi) for m, lo, hi in zip(g["mean"], g["low"], g["high"])],
                         "std": g["std"], "agents": g["agents"],
                         "note": ["" if n >= mlstats.MIN_SEEDS else f"⚠ only {plural(n, 'seed')}" for n in g["n"]]})
    st.dataframe(view, hide_index=True, **wide(st.dataframe),
                 column_config={"std": st.column_config.NumberColumn("std", format="%.2g")})
    shown = g.head(40).assign(label=lambda d: d["idea"] + " · " + d["setting"])
    base = alt.Chart(shown).encode(y=alt.Y("label:N", title=None, sort=None, axis=alt.Axis(labelLimit=360)))
    bars = base.mark_rule(strokeWidth=2, color="#9c9c9c").encode(x=alt.X("low:Q", title=name, scale=alt.Scale(zero=False)), x2="high:Q")
    pts = base.mark_point(filled=True, size=70, color=AGENT_COLOURS.get("claude", "#257de0")).encode(
        x="mean:Q", tooltip=["idea", "setting", alt.Tooltip("n:Q", title="seeds"),
                             alt.Tooltip("mean:Q", format=".4f"), alt.Tooltip("low:Q", format=".4f"),
                             alt.Tooltip("high:Q", format=".4f")])
    st.altair_chart((bars + pts).properties(height=alt.Step(26), title=f"{name}: mean and 95% CI per setting"),
                    **wide(st.altair_chart))
    st.caption(f"{plural(len(g), 'setting')} · refreshed {datetime.now():%H:%M:%S}")


def seed_compare(w: Workspace, agents: list[str], ideas: list[str], metric: str, a: str, b: str) -> None:
    df = filtered_results(w, agents, ideas)
    g = mlstats.seed_groups(df, metric)
    va, vb = mlstats.group_values(df, g, a, metric), mlstats.group_values(df, g, b, metric)
    if not va or not vb:
        st.info("Pick two settings that still exist.")
        return
    cmp = mlstats.welch(va, vb)
    reading = mlstats.verdict(cmp, metric)
    text = f"A − B = **{cmp['diff']:+.4g}**"
    if not pd.isna(cmp["low"]):
        text += f" (95% CI {cmp['low']:+.4g} to {cmp['high']:+.4g})"
    (st.success if reading.startswith("better") else st.warning if reading.startswith(("worse", "too few"))
     else st.info)(f"{text}: {reading}.")


def sweep_controls(w0: Workspace, agents: list[str], ideas: list[str], mcols: list[str]) -> None:
    df = filtered_results(w0, agents, ideas)
    swept = [i for i in df["idea"].value_counts().index if i and len(mlstats.config_columns(df[df["idea"] == i])) and
             any(df.loc[df["idea"] == i, c].map(mlstats._fmt).nunique() > 1 for c in mlstats.config_columns(df))]
    if not mcols or not swept:
        st.info("No idea has runs with different settings yet.")
        return
    c1, c2 = st.columns(2)
    sync_choice("sweep_idea", swept, swept[0])
    idea = c1.selectbox("Idea", swept, key="sweep_idea")
    with c2:
        metric = metric_select(mcols, "sweep_metric")
    sub = df[df["idea"] == idea]
    varying = [c for c in mlstats.config_columns(sub) if sub[c].map(mlstats._fmt).nunique() > 1]
    live(lambda w: sweep_view(w, agents, ideas, idea, metric))
    if varying:
        sync_choice("sweep_param", varying, varying[0])
        param = st.selectbox("Plot against", varying, key="sweep_param", format_func=lambda c: c.split(".", 1)[1])
        live(lambda w: sweep_param_chart(w, agents, ideas, idea, metric, param))
    groups = mlstats.seed_groups(sub, metric)
    if len(groups) >= 2:
        st.markdown("**Ablations**: settings that change exactly one thing from a baseline.")
        labels = dict(zip(groups["group"], groups["setting"] + " (n=" + groups["n"].astype(str) + ")"))
        keys = list(labels)
        sync_choice("ablation_base", keys, keys[0])
        base = st.selectbox("Baseline (default: the best setting)", keys, key="ablation_base", format_func=labels.get)
        live(lambda w: ablation_view(w, agents, ideas, idea, metric, base))


def sweep_view(w: Workspace, agents: list[str], ideas: list[str], idea: str, metric: str) -> None:
    sub = filtered_results(w, agents, ideas)
    sub = sub[sub["idea"] == idea]
    name = metric.split(".", 1)[1]
    sens = mlstats.sensitivity(sub, metric)
    left, right = st.columns(2)
    with left:
        st.markdown("**Which settings matter most**")
        if sens.empty:
            st.caption("Only one setting was tried.")
        else:
            chart = alt.Chart(sens).mark_bar(cornerRadiusEnd=3, color=AGENT_COLOURS.get("claude", "#257de0")).encode(
                x=alt.X("spread:Q", title=f"spread of mean {name} across its values"),
                y=alt.Y("setting:N", sort="-x", title=None),
                tooltip=["setting", "values", alt.Tooltip("spread:Q", format=".4g"), "best value",
                         alt.Tooltip("best mean:Q", format=".4f")])
            st.altair_chart(chart.properties(height=alt.Step(28)), **wide(st.altair_chart))
            st.caption("Marginal means: other settings are averaged over, so a setting that was only tried "
                       "together with another can look more important than it is.")
    with right:
        st.markdown("**Best settings**")
        g = mlstats.seed_groups(sub, metric).head(5)
        st.dataframe(pd.DataFrame({"setting": g["setting"], "seeds": g["n"],
                                   name: [fmt_ci(m, lo, hi) for m, lo, hi in zip(g["mean"], g["low"], g["high"])]}),
                     hide_index=True, **wide(st.dataframe))


def sweep_param_chart(w: Workspace, agents: list[str], ideas: list[str], idea: str, metric: str, param: str) -> None:
    sub = filtered_results(w, agents, ideas)
    sub = sub[sub["idea"] == idea].dropna(subset=[metric])
    if sub.empty:
        return
    numeric = pd.api.types.is_numeric_dtype(sub[param])
    d = pd.DataFrame({"value": sub[param] if numeric else sub[param].map(mlstats._fmt), "metric": sub[metric],
                      "agent": sub["agent"].replace("", "?"), "run": sub["run_id"]})
    x = alt.X("value:Q" if numeric else "value:N", title=param.split(".", 1)[1],
              scale=alt.Scale(type="log" if numeric and (d["value"] > 0).all() and d["value"].max() / max(d["value"].min(), 1e-300) > 50 else "linear"))
    pts = alt.Chart(d).mark_circle(size=70, opacity=0.8).encode(
        x=x, y=alt.Y("metric:Q", title=metric.split(".", 1)[1], scale=alt.Scale(zero=False)),
        color=alt.Color("agent:N", scale=agent_scale(d["agent"]), legend=alt.Legend(orient="bottom", title=None)),
        tooltip=["run", "agent", "value", alt.Tooltip("metric:Q", format=".4f")])
    line = alt.Chart(d).mark_line(color="#9c9c9c").encode(x=x, y="mean(metric):Q")
    st.altair_chart((line + pts).properties(height=300), **wide(st.altair_chart))


def ablation_view(w: Workspace, agents: list[str], ideas: list[str], idea: str, metric: str, base: str) -> None:
    sub = filtered_results(w, agents, ideas)
    sub = sub[sub["idea"] == idea]
    g = mlstats.seed_groups(sub, metric)
    abl = mlstats.ablations(sub, g, base, metric)
    if abl.empty:
        st.caption("No setting differs from this baseline in exactly one value.")
        return
    name = metric.split(".", 1)[1]
    st.dataframe(pd.DataFrame({"changed": abl["changed"], "from": abl["from"], "to": abl["to"], "seeds": abl["n"],
                               name: [fmt_ci(m, lo, hi) for m, lo, hi in zip(abl["mean"], abl["low"], abl["high"])],
                               "Δ vs baseline": abl["delta"], "reading": abl["reading"]}),
                 hide_index=True, **wide(st.dataframe),
                 column_config={"Δ vs baseline": st.column_config.NumberColumn(format="%+.4g")})


def predictions_view(w: Workspace) -> None:
    preds = w.predictions
    if not preds:
        st.info("No predictions yet. Before a run, an agent appends a line to `predictions.jsonl`, e.g. "
                '`{"time": "2026-11-28T14:00", "agent": "gpt", "run_id": "r031", "idea": "cosine-vs-step-lr", '
                '"metric": "val_acc", "expected": 0.984, "low": 0.982, "high": 0.986, "note": "why"}`.')
        return
    scored = mlstats.score_predictions(preds, w.results_frame)
    summ = mlstats.prediction_summary(scored)
    st.markdown("**How well each agent predicts**")
    st.dataframe(summ, hide_index=True, **wide(st.dataframe),
                 column_config={"hit rate": st.column_config.ProgressColumn("hit rate", min_value=0, max_value=1, format="%.2f"),
                                "mean |error|": st.column_config.NumberColumn(format="%.4g")})
    view = scored.copy()
    view["hit"] = view["hit"].map({True: "✅ inside", False: "❌ outside"}).fillna("not scored yet")
    view["in time"] = view["in time"].map({True: "✓", False: "⚠ after the result"}).fillna("")
    st.markdown("**All predictions**")
    st.dataframe(view.sort_values("time", ascending=False), hide_index=True, **wide(st.dataframe),
                 column_config={"time": st.column_config.DatetimeColumn("time", format="MMM D HH:mm"),
                                "error": st.column_config.NumberColumn(format="%+.4g")})
    st.caption("A prediction is matched to its run by run_id, otherwise to the next run of the same idea. "
               f"“after the result” means it was written after the run finished. Refreshed {datetime.now():%H:%M:%S}")


def run_card(w: Workspace, run_id: str) -> None:
    rows = [r for r in w.results if str(r.get("run_id")) == run_id]
    job = next((j for j in w.jobs if (j.run_id or j.id) == run_id), None)
    with st.container(border=True):
        st.markdown(f"### Run `{run_id}`")
        if rows:
            r = rows[-1]
            html_md(f"{dot(str(r.get('agent', '?')), agent_colour(str(r.get('agent', '')).lower()))} · "
                    f"{html.escape(str(r.get('idea', '')))} · commit `{html.escape(str(r.get('commit', '')))}` · "
                    f"{html.escape(fmt_time(parse_time(r.get('time'))))}")
            c1, c2 = st.columns(2)
            c1.caption("metrics")
            c1.json(r.get("metrics") or {})
            c2.caption("config")
            c2.json(r.get("config") or {}, expanded=False)
        elif job:
            st.caption(f"Not in results.jsonl yet; job {job.id} is {job.health(STALL_MINUTES * 60)}.")
        else:
            st.caption("Not found in results.jsonl.")
        if st.button("Close", key="close_run"):
            st.query_params.clear()
            st.rerun()


def filtered_results(w: Workspace, agents: list[str], ideas: list[str]) -> pd.DataFrame:
    df = w.results_frame
    if agents:
        df = df[df["agent"].isin(agents)]
    if ideas:
        df = df[df["idea"].isin(ideas)]
    return df


def results_table(w: Workspace, agents: list[str], ideas: list[str]) -> None:
    df = filtered_results(w, agents, ideas).sort_values("time", ascending=False)
    if df.empty:
        st.info("No runs match." if not w.results_frame.empty else "results.jsonl is empty or missing.")
        return
    last = df["time"].max()
    st.caption(f"{len(df)} runs · latest {ago(last)} · refreshed {datetime.now():%H:%M:%S}")
    view = df.copy()
    view["commit"] = view["commit"].str[:7]
    cfg = {c: st.column_config.NumberColumn(c.split(".", 1)[1], format="%.4g") for c in metric_columns(view)}
    cfg.update({c: c.replace("config.", "cfg.") for c in view.columns if c.startswith("config.")})
    cfg["time"] = st.column_config.DatetimeColumn("time", format="MMM D HH:mm")
    st.dataframe(view, hide_index=True, column_config=cfg, height=420, **wide(st.dataframe))


def results_charts(w: Workspace, agents: list[str], ideas: list[str], metric: str, xaxis: str) -> None:
    df = filtered_results(w, agents, ideas).sort_values("time")
    if metric not in df.columns or df.empty:
        st.info("No data for this metric.")
        return
    name = metric.split(".", 1)[1]
    d = pd.DataFrame({"run_id": df["run_id"], "agent": df["agent"].replace("", "?"), "idea": df["idea"],
                      "time": df["time"], "value": df[metric]})
    if xaxis == "time":
        d["x"], xenc = df["time"], alt.X("x:T", title="time")
    elif xaxis == "run order":
        d["x"], xenc = range(1, len(df) + 1), alt.X("x:Q", title="run #")
    else:
        d["x"], xenc = df[xaxis], alt.X("x:Q", title=xaxis.replace("config.", ""), scale=alt.Scale(zero=False))
    d = d.dropna(subset=["value", "x"])
    tooltip = [alt.Tooltip("run_id:N", title="run"), "agent:N", "idea:N",
               alt.Tooltip("value:Q", title=name, format=".4f"), alt.Tooltip("time:T", format="%b %d %H:%M")]
    scatter = alt.Chart(d).mark_circle(size=90, opacity=0.9, stroke="white", strokeWidth=1).encode(
        x=xenc, y=alt.Y("value:Q", title=name, scale=alt.Scale(zero=False)),
        color=alt.Color("agent:N", scale=agent_scale(d["agent"]), legend=alt.Legend(orient="bottom", title=None)),
        tooltip=tooltip,
    ).properties(height=340, title=f"{name} per run").interactive()
    st.altair_chart(scatter, **wide(st.altair_chart))

    strip = alt.Chart(d).mark_tick(thickness=3, size=18).encode(
        x=alt.X("value:Q", title=name, scale=alt.Scale(zero=False)),
        y=alt.Y("idea:N", title=None, sort="-x"),
        color=alt.Color("agent:N", scale=agent_scale(d["agent"]), legend=None),
        tooltip=tooltip,
    ).properties(height=alt.Step(28), title=f"{name} by idea")
    st.altair_chart(strip, **wide(st.altair_chart))


def config_diff(w: Workspace, picked: list[str], only_diff: bool) -> None:
    df = w.results_frame
    if len(picked) < 2:
        st.info("Pick at least two runs.")
        return
    sub = df[df["run_id"].isin(picked)].drop_duplicates("run_id", keep="last").set_index("run_id")
    sub = sub.reindex([p for p in picked if p in sub.index])
    fields = ["agent", "idea", "commit"] + [c for c in df.columns if c.startswith("config.")]
    rows = {}
    for f in fields:
        vals = [sub.at[r, f] if f in sub.columns else None for r in sub.index]
        txt = ["" if v is None or (isinstance(v, float) and pd.isna(v)) else
               json.dumps(v) if isinstance(v, (dict, list)) else
               f"{v:g}" if isinstance(v, float) else str(v) for v in vals]
        differs = len(set(txt)) > 1
        if differs or not only_diff:
            rows[("≠ " if differs else "   ") + f.replace("config.", "")] = txt
    table = pd.DataFrame(rows, index=list(sub.index)).T
    st.markdown("**Config**")
    if table.empty:
        st.success("Identical configs (agent, idea and commit included).")
    else:
        st.dataframe(table, **wide(st.dataframe))
    mcols = metric_columns(df)
    if mcols:
        m = sub[mcols].T
        m.index = [c.split(".", 1)[1] for c in m.index]
        st.markdown("**Metrics**")
        st.dataframe(m.style.format("{:.4g}", na_rep=""), **wide(st.dataframe))


def curve_controls(w0: Workspace, focus: str | None, preset: list[str]) -> None:
    ids = w0.curve_run_ids()
    if not ids:
        st.info("No per-step curves yet (runs/<id>/metrics.jsonl).")
        return
    meta = run_meta(w0)
    label = lambda r: f"{r} · {meta.get(r, {}).get('agent', '?')} · {meta.get(r, {}).get('idea', '')}"  # noqa: E731
    c1, c2 = st.columns([1, 2], vertical_alignment="bottom")
    explicit = [r for r in (preset or ([focus] if focus else [])) if r in ids]
    if explicit and st.session_state.get("_curve_explicit") != explicit:
        st.session_state.curve_follow = False  # opened from a link: show those runs
    st.session_state._curve_explicit = explicit
    st.session_state.setdefault("curve_follow", True)
    follow = c1.toggle("Follow active runs", key="curve_follow",
                       help=f"Show runs whose curve file changed in the last {ACTIVE_RUN_MINUTES} min, "
                            "updating as runs start and finish.")
    sync_choice("curve_runs", ids, active_runs(w0) or ids[-3:], wanted=explicit or None, multi=True)
    picked = c2.multiselect("Runs", list(reversed(ids)), format_func=label, disabled=follow,
                            key="curve_runs", max_selections=12)
    metrics: list[str] = []
    for rid in ids[-5:]:
        sample = w0.curve(rid)
        metrics += [c for c in sample.columns if c != "step" and c not in metrics
                    and pd.api.types.is_numeric_dtype(sample[c])]
    metrics = metrics or ["step"]
    c3, c4, c5, c6 = st.columns([2, 2, 1.4, 1], vertical_alignment="bottom")
    metric = c3.selectbox("Metric", metrics, index=metrics.index(PREFERRED_METRIC) if PREFERRED_METRIC in metrics else 0,
                          key="curve_metric")
    smooth = c4.slider("Smoothing", 0.0, 0.95, 0.0, 0.05, key="curve_smooth")
    colour_by = c5.segmented_control("Colour by", ["agent", "run"], default="run", key="curve_colour") or "run"
    logy = c6.toggle("Log y", key="curve_log")
    live(lambda w: curves(w, active_runs(w) if follow else picked, metric, smooth, colour_by, logy))


def curves(w: Workspace, run_ids: list[str], metric: str, smooth: float, colour_by: str, logy: bool) -> None:
    if not run_ids:
        st.info("No active runs right now. Turn off “Follow active runs” to pick runs.")
        return
    meta = run_meta(w)
    frames = []
    for rid in run_ids:
        df = w.curve(rid)
        if metric not in df.columns or df.empty:
            continue
        d = df[["step", metric]].dropna().sort_values("step")
        if smooth > 0:
            d[metric] = d[metric].ewm(alpha=1 - smooth).mean()
        if len(d) > CURVE_MAX_POINTS:
            k = -(-len(d) // CURVE_MAX_POINTS)
            d = pd.concat([d.iloc[::k], d.iloc[[-1]]]).drop_duplicates("step")
        d = d.assign(run=rid, agent=meta.get(rid, {}).get("agent") or "?")
        frames.append(d)
    if not frames:
        st.info(f"None of the selected runs log `{metric}`.")
        return
    data = pd.concat(frames, ignore_index=True).rename(columns={metric: "value"})
    if colour_by == "agent":
        colour = alt.Color("agent:N", scale=agent_scale(data["agent"]), legend=alt.Legend(orient="bottom", title=None))
    else:
        order = list(dict.fromkeys(data["run"]))
        palette = list(AGENT_COLOURS.values())[:3] + FALLBACK_COLOURS
        colour = alt.Color("run:N", scale=alt.Scale(domain=order, range=[palette[i % len(palette)] for i in range(len(order))]),
                           legend=alt.Legend(orient="bottom", title=None))
    y = alt.Y("value:Q", title=metric, scale=alt.Scale(type="log" if logy else "linear", zero=False))
    base = alt.Chart(data).encode(x=alt.X("step:Q", title="step"), y=y, color=colour)
    nearest = alt.selection_point(nearest=True, on="mouseover", fields=["step"], empty=False)
    lines = base.mark_line(strokeWidth=2).encode(detail="run:N")
    hover = alt.Chart(data).mark_point(opacity=0).encode(x="step:Q").add_params(nearest)
    points = base.mark_point(filled=True, size=60).encode(
        opacity=alt.condition(nearest, alt.value(1), alt.value(0)),
        tooltip=[alt.Tooltip("run:N"), alt.Tooltip("agent:N"), alt.Tooltip("step:Q"),
                 alt.Tooltip("value:Q", title=metric, format=".4f")])
    rule = alt.Chart(data).mark_rule(color="#9c9c9c").encode(x="step:Q").transform_filter(nearest)
    chart = alt.layer(lines, hover, points, rule).properties(height=380)
    st.altair_chart(chart, **wide(st.altair_chart))
    latest = data.sort_values("step").groupby("run").tail(1)
    act = set(active_runs(w))
    st.caption(" · ".join(f"{'● ' if r in act else ''}{r}: step {int(s)}, {metric} {v:.4f}"
                          for r, s, v in zip(latest["run"], latest["step"], latest["value"]))
               + f" · refreshed {datetime.now():%H:%M:%S}")


# ══════════════════════════════════════════════════════════════════════════
# Jobs & GPU
# ══════════════════════════════════════════════════════════════════════════
HEALTH_ORDER = {"stalled": 0, "failed": 1, "running": 2, "queued": 3, "done": 4}


def page_jobs() -> None:
    apply_goto("jobs")
    show_flash()
    page_header("jobs")
    live(jobs_table)
    st.subheader("Queue")
    live(queue_panel)
    st.subheader("GPU")
    live(lambda w: gpu_panel(w))
    st.subheader("Log")
    w0 = current_ws()
    jobs = sorted(w0.jobs, key=lambda j: j.started or datetime.fromtimestamp(j.mtime), reverse=True) if w0.exists() else []
    options = ["(latest active)"] + [j.id for j in jobs]
    sync_choice("job_sel", options, options[0], wanted=st.query_params.get("job"))
    c1, c2 = st.columns([3, 1])
    sel = c1.selectbox("Job", options, key="job_sel")
    line_choices = sorted({40, 100, 300, 1000, LOG_TAIL_LINES})
    n = c2.selectbox("Lines", line_choices, index=line_choices.index(LOG_TAIL_LINES), key="log_lines")
    live(lambda w: job_log(w, None if sel == options[0] else sel, n))


def queue_state(w: Workspace) -> tuple[dict, bool]:
    """(last state the queue wrote, whether it is running now)."""
    state = read_json(w.path(gpu_queue.STATE_FILE))
    alive = (bool(state) and not state.get("stopped") and gpu_queue.pid_alive(state.get("pid"))
             and datetime.now().timestamp() - state.get("time_epoch", 0) < 3 * state.get("interval", 15) + 30)
    return state, alive


def queue_panel(w: Workspace) -> None:
    state, alive = queue_state(w)
    queued = gpu_queue.queued_jobs([(j.path, {**j.meta, "id": j.id}) for j in w.jobs])
    c1, c2 = st.columns([4, 1], vertical_alignment="center")
    if alive:
        gpus = state.get("gpus") or []
        free = ", ".join(f"GPU {g['index']}: {g['free_gb']:.1f} GB free" for g in gpus) or state.get("note", "")
        c1.success(f"Queue running (checked {ago(state.get('time_epoch'))}, up to {state.get('max_parallel')} "
                   f"job(s) at once). {free}" + (f" · waiting: {state['waiting_for']}" if state.get("waiting_for") else ""),
                   icon="▶️")
        if c2.button("Stop queue", key="queue_stop", help="Jobs it already started keep running."):
            try:
                os.kill(int(state["pid"]), signal.SIGTERM)
                flash("Stopping the queue; running jobs continue", icon="⏹")
            except (OSError, ValueError, KeyError) as exc:
                flash(f"Couldn't stop the queue: {exc}", icon="⚠️")
            st.rerun()
    else:
        c1.info(("Queue not running. " if queued else "Queue not running, and nothing is queued. ")
                + "When it runs, it starts jobs with `\"status\": \"queued\"` as soon as the GPU has room.", icon="⏸")
        if c2.button("Start queue", key="queue_start", type="primary",
                     help="Runs gpu_queue.py in the background; it keeps going after you close the dashboard."):
            log = w.path("logs", "gpu-queue.log")
            log.parent.mkdir(parents=True, exist_ok=True)
            spawn([sys.executable, str(Path(__file__).with_name("gpu_queue.py")), str(w.root),
                   "--max-parallel", str(QUEUE_MAX_PARALLEL), "--reserve-gb", str(QUEUE_RESERVE_GB),
                   "--default-gb", str(QUEUE_DEFAULT_GB), "--interval", str(QUEUE_INTERVAL_S),
                   "--nvidia-smi", NVIDIA_SMI], log, w.root)
            flash("Queue started", icon="▶️")
            st.rerun()
    if not queued:
        return
    rows = [{"#": n + 1, "job": j["id"], "agent": j.get("agent", ""), "needs GB": gpu_queue.estimate_gb(j, QUEUE_DEFAULT_GB),
             "priority": j.get("priority", 0), "idea": j.get("idea", ""), "queued": ago(p.stat().st_mtime),
             "cmd": j.get("cmd", "")} for n, (p, j) in enumerate(queued)]
    st.dataframe(pd.DataFrame(rows), hide_index=True, **wide(st.dataframe),
                 column_config={"cmd": st.column_config.TextColumn("cmd", width="large")})
    ids = [j["id"] for _p, j in queued]
    c1, c2, c3 = st.columns([2, 1, 1], vertical_alignment="bottom")
    pick = c1.selectbox("Queued job", ids, key=f"queue_pick_{len(ids)}")
    path = next(p for p, j in queued if j["id"] == pick)
    if c2.button("Run next", key="queue_first", help="Move it to the front of the queue"):
        top = max(float(j.get("priority", 0) or 0) for _p, j in queued)
        write_json(path, {**read_json(path), "priority": top + 1})
        flash(f"{pick} moved to the front", icon="⏫")
        st.rerun()
    if c3.button("Cancel", key="queue_cancel"):
        write_json(path, {**read_json(path), "status": "cancelled", "finished": datetime.now().isoformat(timespec="seconds")})
        flash(f"{pick} cancelled", icon="⏹")
        st.rerun()
    st.caption("The queue runs each queued job's `cmd` on this computer, from the workspace folder.")


def jobs_table(w: Workspace) -> None:
    jobs = w.jobs
    if not jobs:
        st.info("No jobs/*.json files.")
        return
    stall = STALL_MINUTES * 60
    h = Counter(j.health(stall) for j in jobs)
    stats([(name.capitalize(), h.get(name, 0), "") for name in ("running", "stalled", "failed", "queued")])
    rows = []
    for j in jobs:
        hl = j.health(stall)
        end = j.finished.timestamp() if j.finished else (datetime.now().timestamp() if hl in ("running", "stalled") else None)
        rows.append({
            "status": f"{JOB_ICONS.get(hl, '⚪')} {hl}", "id": j.id, "agent": j.agent, "cmd": j.cmd,
            "started": fmt_time(j.started) if j.started else "",
            "runtime": duration(end - j.started.timestamp()) if (j.started and end) else "",
            "log quiet": "" if hl not in ("running", "stalled") else
                         duration(j.quiet_seconds()) if j.log_mtime else "no log yet",
            "run": j.run_id, "idea": j.idea, "_order": (HEALTH_ORDER.get(hl, 5), -(j.started.timestamp() if j.started else j.mtime)),
        })
    df = pd.DataFrame(rows).sort_values("_order").drop(columns="_order")
    st.dataframe(df, hide_index=True, **wide(st.dataframe),
                 column_config={"cmd": st.column_config.TextColumn("cmd", width="large")})
    st.caption(f"refreshed {datetime.now():%H:%M:%S} · stalled = running and log silent for > {STALL_MINUTES} min")


def job_log(w: Workspace, job_id: str | None, n: int) -> None:
    jobs = w.jobs
    if not jobs:
        return
    stall = STALL_MINUTES * 60
    if job_id is None:
        pool = [j for j in jobs if j.health(stall) in ("running", "stalled")] or jobs
        job = max(pool, key=lambda j: j.last_sign_of_life())
    else:
        job = next((j for j in jobs if j.id == job_id), None)
        if job is None:
            st.warning(f"No job `{job_id}`.")
            return
    hl = job.health(stall)
    html_md(f"{job_badge(hl)} &nbsp; **{html.escape(job.id)}** &nbsp; {dot(job.agent or '?', agent_colour(job.agent))}"
            + (f" &nbsp; {muted('started ' + fmt_time(job.started))}" if job.started else ""))
    st.code(job.cmd or "(no cmd)", language="bash")
    if job.log_path is None:
        st.caption("This job has no log path.")
        return
    if job.log_mtime is None:
        st.caption(f"Log `{w.rel(job.log_path)}` does not exist yet.")
        return
    msg = f"`{w.rel(job.log_path)}` · {job.log_size:,} bytes · last write {ago(job.log_mtime)}"
    if hl == "stalled":
        st.warning(f"Log has been quiet for {duration(job.quiet_seconds())}. {msg}", icon="🟠")
    else:
        st.caption(msg)
    st.code(w.log_tail(job, n) or "(empty)", language=None)


@st.cache_data(ttl=2, show_spinner=False)
def nvidia_smi(cmd: str) -> tuple[list[dict], list[dict], str | None]:
    exe = shutil.which(cmd)
    if not exe:
        return [], [], f"`{cmd}` not found: no NVIDIA driver on this machine, or it isn't on PATH."
    fields = ["index", "name", "memory.used", "memory.total", "utilization.gpu", "temperature.gpu",
              "power.draw", "power.limit"]
    try:
        out = subprocess.run([exe, f"--query-gpu={','.join(fields)}", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5)
        procs = subprocess.run([exe, "--query-compute-apps=pid,process_name,used_memory",
                                "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], [], f"nvidia-smi failed: {exc}"
    if out.returncode != 0:
        return [], [], f"nvidia-smi failed: {out.stderr.strip() or out.stdout.strip()}"

    def num(s: str) -> float | None:
        try:
            return float(s)
        except ValueError:
            return None  # "[N/A]" etc.

    gpus = []
    for line in out.stdout.strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) >= len(fields):
            gpus.append({"index": p[0], "name": p[1], "mem_used": num(p[2]), "mem_total": num(p[3]),
                         "util": num(p[4]), "temp": num(p[5]), "power": num(p[6]), "power_limit": num(p[7])})
    plist = []
    for line in procs.stdout.strip().splitlines() if procs.returncode == 0 else []:
        p = [x.strip() for x in line.split(",")]
        if len(p) >= 3:
            plist.append({"pid": p[0], "process": p[1], "MiB": num(p[2])})
    return gpus, plist, None


def gpu_panel(w: Workspace) -> None:
    gpus, procs, err = nvidia_smi(NVIDIA_SMI)
    if err:
        st.info(err)
        return
    if not gpus:
        st.info("nvidia-smi reported no GPUs.")
        return
    for g in gpus:
        total = g["mem_total"] or GPU_MEMORY_GB * 1024
        used = g["mem_used"] or 0
        frac = min(used / total, 1.0) if total else 0
        with st.container(border=True):
            st.markdown(f"**GPU {g['index']}** · {g['name']}")
            st.progress(frac, text=f"memory {used / 1024:.1f} / {total / 1024:.1f} GB ({frac:.0%})")
            if g["util"] is not None:
                st.progress(min(g["util"] / 100, 1.0), text=f"utilisation {g['util']:.0f}%")
            bits = []
            if g["temp"] is not None:
                bits.append(f"{g['temp']:.0f} °C")
            if g["power"] is not None:
                bits.append(f"{g['power']:.0f} W" + (f" / {g['power_limit']:.0f} W" if g["power_limit"] else ""))
            if bits:
                st.caption(" · ".join(bits))
            if frac >= GPU_WARN_FRACTION:
                st.warning(f"Over {GPU_WARN_FRACTION:.0%} of GPU memory is in use. New jobs may run out of memory.")
    if procs:
        pid_to_job = {str(j.meta.get("pid")): j.id for j in w.jobs if j.meta.get("pid")}
        df = pd.DataFrame(procs)
        df["job"] = df["pid"].map(pid_to_job).fillna("")
        st.dataframe(df, hide_index=True, **wide(st.dataframe))
    else:
        st.caption("No compute processes on the GPU.")


# ══════════════════════════════════════════════════════════════════════════
# Proofs
# ══════════════════════════════════════════════════════════════════════════
PROOF_STATES = ["verified", "stale", "proved", "axioms", "modulo", "sorry", "build-failed"]


def page_proofs() -> None:
    apply_goto("proofs")
    show_flash()
    page_header("proofs")
    live(lean_overview)
    w0 = current_ws()
    if not w0.exists():
        return
    files = [w0.rel(f) for f in lean_and_tex_files(w0)]
    wanted = st.query_params.get("file")
    if wanted and wanted not in files:  # links use paths relative to proofs/
        wanted = next((f for f in files if f.endswith("/" + wanted) or f == wanted), None)
    if wanted:
        live(lambda w: proof_view(w, wanted, closable=True))
    project = leanmod.load_project(w0.root)
    t_thm, t_graph, t_files = st.tabs(["Theorems", "Dependency graph", "Files"])
    with t_thm:
        c1, c2 = st.columns([3, 2])
        states = c1.pills("Status", PROOF_STATES, selection_mode="multi", key="lean_states",
                          format_func=lambda s: " ".join(leanmod.STATE_LABELS[s]))
        q = c2.text_input("Name contains", key="lean_q")
        live(lambda w: theorem_table(w, states, q))
    with t_graph:
        names = sorted(n for n, d in project.decls.items() if d.is_proof and "@" not in n)
        options = ["(whole project)"] + names
        sync_choice("lean_focus", options, options[0])
        c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
        focus = c1.selectbox("Centre on", options, key="lean_focus")
        defs = c2.toggle("Include definitions", key="lean_defs")
        live(lambda w: dependency_graph(w, None if focus == options[0] else focus, defs))
    with t_files:
        if not files:
            st.info("No .lean or .tex files yet.")
        else:
            sync_choice("proof_sel", files, files[0])
            sel = st.selectbox("File", files, key="proof_sel")
            live(lambda w: proof_view(w, sel))


def lean_and_tex_files(w: Workspace) -> list[Path]:
    project = leanmod.load_project(w.root)
    seen = {f.resolve() for f in project.files}
    return sorted(project.files) + [p.path for p in w.proofs if p.path.resolve() not in seen]


def lean_overview(w: Workspace) -> None:
    project, check = lean_info(w)
    proofs = [d for d in project.decls.values() if d.is_proof and "@" not in d.name]
    if not project.files and not w.proofs:
        st.info("No Lean files yet. Put a Lake project (lakefile.toml + lean-toolchain) in the workspace, "
                "or .lean files in proofs/.")
        return
    states = Counter(leanmod.formal_status(project, check, d.name)[0] for d in proofs)
    stats([("Theorems", len(proofs), ""), ("Verified by Lean", states["verified"], ""),
           ("No sorry", states["verified"] + states["stale"] + states["proved"], ""),
           ("Modulo sorry", states["modulo"], ""), ("sorry", states["sorry"], ""),
           ("Files", len(project.files), "")])
    if project.root:
        where = f"Lean project: `{w.rel(project.root)}`"
        if check:
            errs = [d for d in check.get("diagnostics", []) if d.get("severity") == "error"]
            odd = sorted({a for ax in (check.get("axioms") or {}).values() for a in ax}
                         - leanmod.STANDARD_AXIOMS - {"sorryAx"})
            where += (f" · last check {check.get('time', '?')}: build "
                      + ("✅ ok" if check.get("build_ok") else f"🔴 failed ({plural(len(errs), 'error')})")
                      + f", {plural(len(check.get('axioms') or {}), 'theorem')} checked for axioms"
                      + (f", non-standard axioms used: {', '.join(odd)}" if odd else ""))
            if states["stale"]:
                where += " · files changed since"
        st.caption(where)
        if check.get("note"):
            st.caption(check["note"])
        errs = [d for d in check.get("diagnostics", []) if d.get("severity") == "error"]
        if errs:
            with st.expander(f"{plural(len(errs), 'Lean error')} from the last check", expanded=len(errs) <= 5):
                st.dataframe(pd.DataFrame(errs)[["file", "line", "message"]], hide_index=True, **wide(st.dataframe))
    verify_button(w, project, key="verify-top")


def theorem_table(w: Workspace, states: list[str], q: str) -> None:
    project, check = lean_info(w)
    ideas_by_thm: dict[str, list[str]] = {}
    for i in w.ideas:
        for n in i.lean:
            d = project.find(n)
            if d:
                ideas_by_thm.setdefault(d.name, []).append(i.id)
    rows = []
    for d in sorted(project.decls.values(), key=lambda d: (d.file, d.line)):
        if not d.is_proof or "@" in d.name or (q and q.lower() not in d.name.lower()):
            continue
        state, why = leanmod.formal_status(project, check, d.name)
        if states and state not in states:
            continue
        ax = (check.get("axioms") or {}).get(d.name)
        rows.append({"status": " ".join(leanmod.STATE_LABELS[state]), "theorem": d.name, "kind": d.kind,
                     "where": f"{d.file}:{d.line}", "sorry below": len(project.sorry_deps(d.name)),
                     "axioms": ", ".join(ax) if ax else ("none" if ax == [] else ""),
                     "ideas": ", ".join(ideas_by_thm.get(d.name, [])), "why": why})
    if not rows:
        st.info("No theorems match." if project.decls else "No theorems found in the Lean files.")
        return
    st.dataframe(pd.DataFrame(rows), hide_index=True, **wide(st.dataframe),
                 column_config={"why": st.column_config.TextColumn("why", width="large")})
    st.caption("“sorry below” counts lemmas with sorry that a theorem relies on. Statuses come from reading the "
               f"text; only “verified” comes from Lean itself. Refreshed {datetime.now():%H:%M:%S}")


def show_graph(dot_src: str) -> None:
    # Old Streamlit (< 1.46) draws nothing with use_container_width=True, so only
    # stretch the graph where the newer width= API exists.
    opts = wide(st.graphviz_chart)
    st.graphviz_chart(dot_src, **(opts if "width" in opts else {}))


def dependency_graph(w: Workspace, focus: str | None, defs: bool) -> None:
    project, check = lean_info(w)
    keep = lambda d: (d.is_proof or defs) and "@" not in d.name  # noqa: E731
    if focus:
        nodes, stack = set(), [focus]
        while stack:
            n = stack.pop()
            if n in nodes or n not in project.decls:
                continue
            nodes.add(n)
            stack += [r for r in project.decls[n].refs if keep(project.decls[r])]
    else:
        nodes = {n for n, d in project.decls.items() if keep(d)}
    if not nodes:
        st.info("Nothing to draw.")
        return
    if len(nodes) > 150:
        nodes = {n for n in nodes if project.status(n) != "proved"}
        st.caption("Large project: showing only declarations that still involve sorry. Centre on a theorem to see all of its dependencies.")
    out = ['digraph L { graph [rankdir=LR, bgcolor=transparent, nodesep=0.2, ranksep=0.45]; '
           'node [fontname="Helvetica", fontsize=10, style="filled,rounded", shape=box, penwidth=0]; '
           'edge [color="#9c9c9c", arrowsize=0.5];']
    for n in sorted(nodes):
        d = project.decls[n]
        state, why = leanmod.formal_status(project, check, n) if d.is_proof else ("def", d.kind)
        col = LEAN_STATE_COLOURS.get(state, OTHER_COLOUR)
        label = d.short + ("" if d.is_proof else f"\n({d.kind})")
        pen = ", penwidth=3, color=\"#191919\"" if n == focus else ""
        out.append(f'{_q(n)} [label={_q(label)}, fillcolor={_q(col)}, fontcolor={_q(ink(col))}, '
                   f'tooltip={_q(n + ": " + why)}{pen}];')
    for n in sorted(nodes):
        for r in sorted(project.decls[n].refs):
            if r in nodes:
                out.append(f"{_q(n)} -> {_q(r)};")
    out.append("}")
    show_graph("\n".join(out))
    html_md(" &nbsp; ".join(badge(leanmod.STATE_LABELS[s][1], LEAN_STATE_COLOURS[s])
                            for s in ["verified", "proved", "modulo", "sorry"]) + " &nbsp; "
            + badge("definition", LEAN_STATE_COLOURS["def"]))
    st.caption("An arrow points from a theorem to what its proof uses. Hover a box for details.")


def proof_view(w: Workspace, rel: str, closable: bool = False) -> None:
    path = w.root / rel
    pf = w.proof_file(path) if path.exists() else None
    if pf is None:
        st.warning(f"{rel} no longer exists.")
        return
    with st.container(border=closable):
        st.markdown(f"**{rel}** · {pf.lines} lines · edited {ago(pf.mtime)}")
        if pf.kind == "lean":
            project, check = lean_info(w)
            here = [d for d in project.decls.values() if d.file == rel and d.is_proof and "@" not in d.name]
            if here:
                st.markdown(" · ".join(f"{leanmod.STATE_LABELS[leanmod.formal_status(project, check, d.name)[0]][0]} "
                                       f"`{d.short}` (line {d.line})" for d in sorted(here, key=lambda d: d.line)))
        elif pf.kind == "tex":
            text = path.read_text(encoding="utf-8", errors="replace")
            sections = re.findall(r"\\(?:sub)*section\*?\{([^}]*)\}", text)
            todos = len(re.findall(r"\\todo\b|\bTODO\b", text))
            if sections or todos:
                st.caption("Sections: " + " · ".join(sections[:20]) + (f" · {plural(todos, 'TODO')}" if todos else ""))
        if pf.holes:
            st.markdown("**Open steps:** " + " · ".join(f"line {ln}: `{word}`" for ln, word, _ in pf.holes))
        else:
            st.success("No sorry or admit in this file.")
        lang = {"lean": "haskell", "tex": "latex"}.get(pf.kind)  # haskell highlighting suits Lean reasonably well
        st.code(path.read_text(encoding="utf-8", errors="replace"), language=lang, line_numbers=True)
        if closable and st.button("Close", key="close_file"):
            st.query_params.clear()
            st.rerun()


# ══════════════════════════════════════════════════════════════════════════
# Graph
# ══════════════════════════════════════════════════════════════════════════
def page_graph() -> None:
    show_flash()
    page_header("graph")
    c1, c2, c3, c4 = st.columns(4)
    show_reviews = c1.toggle("Reviews", value=True, key="g_reviews")
    show_runs = c2.toggle("Runs", value=True, key="g_runs")
    max_runs = c3.number_input("Runs per idea", 1, 50, 4, key="g_maxruns", disabled=not show_runs)
    direction = c4.segmented_control("Layout", ["LR", "TB"], default="LR", key="g_dir") or "LR"
    statuses = st.pills("Statuses", STATUSES, selection_mode="multi", default=STATUSES, key="g_status") or STATUSES
    live(lambda w: graph(w, show_reviews, show_runs, int(max_runs), direction, statuses))


def _q(s: str) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_dot(w: Workspace, show_reviews: bool, show_runs: bool, max_runs: int, direction: str,
              statuses: list[str]) -> tuple[str, int]:
    ideas = [i for i in w.ideas if i.status in statuses or i.status not in STATUSES]
    keep = {i.id for i in ideas}
    out = [f"digraph G {{ graph [rankdir={direction}, bgcolor=transparent, nodesep=0.25, ranksep=0.5, "
           'fontname="Helvetica"]; node [fontname="Helvetica", fontsize=11, style="filled,rounded", '
           'shape=box, penwidth=0]; edge [color="#9c9c9c", arrowsize=0.6];']
    project, check = lean_info(w) if any(i.is_math for i in ideas) else (None, {})
    for i in ideas:
        col = STATUS_COLOURS.get(i.status, OTHER_COLOUR)
        label = ("∀ " if i.is_math else "") + "\n".join(textwrap.wrap(i.title.replace("$", ""), 28)[:4])
        status = MATH_STATUS_LABELS.get(i.status, i.status) if i.is_math else i.status
        out.append(f'{_q("idea:" + i.id)} [label={_q(label)}, fillcolor={_q(col)}, fontcolor={_q(ink(col))}, '
                   f'URL={_q(link_for(w, "idea", i.id))}, target="_top", tooltip={_q(status + " · " + i.title)}];')
        for name, state, why in (idea_formal(i, project, check) if i.is_math else []):
            tcol = LEAN_STATE_COLOURS.get(state, OTHER_COLOUR)
            out.append(f'{_q("thm:" + name)} [label={_q("⊢ " + name.rsplit(".", 1)[-1])}, shape=component, '
                       f'style=filled, fillcolor={_q(tcol)}, fontcolor={_q(ink(tcol))}, fontsize=9, '
                       f'tooltip={_q(name + ": " + why)}];')
            out.append(f'{_q("idea:" + i.id)} -> {_q("thm:" + name)} [style=dotted, color={_q(tcol)}];')
    for i in ideas:
        for t in i.links:
            hit = w.resolve(t)
            if hit and hit[0] == "idea" and hit[1] in keep and hit[1] != i.id:
                out.append(f'{_q("idea:" + i.id)} -> {_q("idea:" + hit[1])} [style=dashed];')
            elif hit and hit[0] == "proof":
                out.append(f'{_q("proof:" + hit[1])} [label={_q("∀ " + hit[1])}, shape=component, '
                           f'fillcolor="#e7e7e7", fontcolor="#191919", URL={_q(link_for(w, *hit))}, target="_top"];')
                out.append(f'{_q("idea:" + i.id)} -> {_q("proof:" + hit[1])} [style=dotted];')
    if show_reviews:
        for r in w.reviews:
            tgt = w.review_target(r)
            if tgt not in keep:
                continue
            col = VERDICT_COLOURS.get(r.verdict, OTHER_COLOUR)
            out.append(f'{_q("review:" + r.id)} [label={_q(f"{r.reviewer}: {r.verdict}")}, shape=note, '
                       f'style=filled, fillcolor={_q(col)}, fontcolor={_q(ink(col))}, fontsize=9, '
                       f'URL={_q(link_for(w, "review", r.id))}, target="_top"];')
            out.append(f'{_q("review:" + r.id)} -> {_q("idea:" + tgt)} [color={_q(col)}];')
    n_runs = 0
    if show_runs and not w.results_frame.empty:
        df = w.results_frame.sort_values("time", ascending=False)
        mcol = (metric_columns(df) or [None])[0]
        per: Counter = Counter()
        for _, row in df.iterrows():
            hit = w.resolve(row["idea"])
            if not hit or hit[0] != "idea" or hit[1] not in keep or per[hit[1]] >= max_runs:
                continue
            per[hit[1]] += 1
            n_runs += 1
            col = agent_colour(row["agent"])
            val = f"\n{mcol.split('.', 1)[1]} {row[mcol]:.4g}" if mcol and pd.notna(row[mcol]) else ""
            out.append(f'{_q("run:" + row["run_id"])} [label={_q(row["run_id"] + val)}, shape=ellipse, '
                       f'style=filled, fillcolor={_q(col)}, fontcolor={_q(ink(col))}, fontsize=9, '
                       f'URL={_q(link_for(w, "run", row["run_id"]))}, target="_top", tooltip={_q(row["agent"])}];')
            out.append(f'{_q("run:" + row["run_id"])} -> {_q("idea:" + hit[1])} [color={_q(col)}];')
    out.append("}")
    return "\n".join(out), n_runs


def graph(w: Workspace, show_reviews: bool, show_runs: bool, max_runs: int, direction: str, statuses: list[str]) -> None:
    dot_src, n_runs = build_dot(w, show_reviews, show_runs, max_runs, direction, statuses)
    show_graph(dot_src)
    legend = [status_badge(s) for s in statuses] + [
        f"⊢ {badge(leanmod.STATE_LABELS[s][1], LEAN_STATE_COLOURS[s])}" for s in ("verified", "modulo", "sorry")]
    if show_reviews:
        legend += [f"📝 {verdict_badge(v)}" for v in VERDICTS]
    if show_runs:
        agents = sorted({a for a in w.results_frame["agent"] if a}) if not w.results_frame.empty else []
        legend += [f"⬭ {dot(a, agent_colour(a))}" for a in agents]
    html_md(" &nbsp; ".join(legend))
    st.caption("Boxes are ideas (colour = status), notes are reviews, ovals are runs (colour = agent). "
               "Dashed arrows are [[wikilinks]]. Click a node to open it. "
               f"refreshed {datetime.now():%H:%M:%S}")
    with st.expander("dot source"):
        st.code(dot_src, language="dot")


# ══════════════════════════════════════════════════════════════════════════
# Search
# ══════════════════════════════════════════════════════════════════════════
SEARCH_KINDS = ["idea", "review", "notebook", "run", "job", "proof", "rules"]


def page_search() -> None:
    show_flash()
    page_header("search")
    q = st.text_input("Search everything", key="search_q", placeholder="e.g. ECE, OOM, sorry, lottery")
    c1, c2 = st.columns([1, 4], vertical_alignment="center")
    regex = c1.toggle("Regex", key="search_regex")
    kinds = c2.pills("In", SEARCH_KINDS, selection_mode="multi", key="search_kinds")
    if q.strip():
        live(lambda w: search_results(w, q, regex, kinds or SEARCH_KINDS))


def highlight(text: str, spans: list[tuple[int, int]], width: int = 220) -> str:
    start = max(0, spans[0][0] - 60) if spans else 0
    end = min(len(text), start + width)
    out, pos = [], start
    for a, b in spans:
        if a < start or b > end:
            continue
        out.append(html.escape(text[pos:a]))
        out.append(f"<mark>{html.escape(text[a:b])}</mark>")
        pos = b
    out.append(html.escape(text[pos:end]))
    return ("… " if start else "") + "".join(out) + (" …" if end < len(text) else "")


def search_results(w: Workspace, q: str, regex: bool, kinds: list[str]) -> None:
    try:
        hits = [h for h in w.search(q, regex=regex) if h.kind in kinds]
    except ValueError as exc:
        st.error(str(exc))
        return
    if not hits:
        st.info("No matches.")
        return
    groups: dict[tuple[str, str], list] = {}
    for h in hits:
        groups.setdefault((h.kind, h.ref), []).append(h)
    st.caption(f"{plural(len(hits), 'matching line')} in {plural(len(groups), 'item')} · "
               + " · ".join(f"{k} {v}" for k, v in Counter(h.kind for h in hits).most_common()))
    for (kind, ref), hs in groups.items():
        with st.container(border=True):
            title = hs[0].title
            url = link_for(w, kind, ref)
            when = f" · {ago(hs[0].time)}" if hs[0].time else ""
            html_md(f"{KIND_ICONS.get(kind, '•')} <b>{a_tag(url, title) if url else html.escape(title)}</b> "
                    f"{muted(kind + when)}")
            html_md("<br>".join(f'<span style="opacity:0.6">{h.line}:</span> {highlight(h.text, h.spans)}'
                                for h in hs))


# ══════════════════════════════════════════════════════════════════════════
# Spend
# ══════════════════════════════════════════════════════════════════════════
def page_spend() -> None:
    show_flash()
    page_header("spend")
    c1, c2 = st.columns(2)
    window = c1.segmented_control("Range", ["7 days", "14 days", "30 days", "All"], default="14 days",
                                  key="spend_range") or "14 days"
    measure = c2.segmented_control("Measure", ["Cost (USD)", "Tokens"], default="Cost (USD)",
                                   key="spend_measure") or "Cost (USD)"
    live(lambda w: spend(w, window, measure))


def spend(w: Workspace, window: str, measure: str) -> None:
    df = w.usage_frame
    if df.empty:
        st.info("No usage.jsonl (it's optional). Lines look like "
                '`{"time": "2026-11-28T10:00:00", "model": "claude", "tokens": 12000, "cost_usd": 0.18}`.')
        return
    col = "cost_usd" if measure.startswith("Cost") else "tokens"
    undated = int(df["day"].isna().sum())
    dated = df.dropna(subset=["day"])
    today = pd.Timestamp(datetime.now().date())
    if window != "All":
        days = int(window.split()[0])
        dated = dated[dated["day"] > today - timedelta(days=days)]
    fmt = (lambda v: f"${v:,.2f}") if col == "cost_usd" else (lambda v: f"{v:,.0f}")
    total = dated[col].sum()
    n_days = max(dated["day"].nunique(), 1)
    by_model = dated.groupby("model")[col].sum().sort_values(ascending=False)
    stats([(f"Total, {window.lower()}", fmt(total), ""),
           ("Today", fmt(dated.loc[dated["day"] == today, col].sum()), ""),
           ("Per active day", fmt(total / n_days), ""),
           ("Biggest", f"{by_model.index[0]} {fmt(by_model.iloc[0])}" if len(by_model) else "–", "")])
    daily = dated.groupby(["day", "model"], as_index=False)[col].sum()
    title = "USD" if col == "cost_usd" else "tokens"
    chart = alt.Chart(daily).mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3, stroke="white", strokeWidth=1).encode(
        x=alt.X("yearmonthdate(day):O", title=None, axis=alt.Axis(format="%b %d", labelAngle=-45)),
        y=alt.Y(f"sum({col}):Q", title=title, stack="zero"),
        color=alt.Color("model:N", scale=agent_scale(daily["model"]), legend=alt.Legend(orient="bottom", title=None)),
        tooltip=[alt.Tooltip("yearmonthdate(day):T", title="day", format="%a %b %d"), "model:N",
                 alt.Tooltip(f"{col}:Q", title=title, format=",.2f" if col == "cost_usd" else ",.0f")],
    ).properties(height=320)
    st.altair_chart(chart, **wide(st.altair_chart))
    pivot = daily.pivot_table(index="day", columns="model", values=col, aggfunc="sum", fill_value=0)
    pivot["total"] = pivot.sum(axis=1)
    pivot = pivot.sort_index(ascending=False)
    pivot.index = pivot.index.strftime("%a %b %d")
    st.dataframe(pivot.style.format("{:,.2f}" if col == "cost_usd" else "{:,.0f}"), **wide(st.dataframe))
    if undated:
        st.caption(f"{undated} usage record(s) have no timestamp and are left out of the daily view.")


# ══════════════════════════════════════════════════════════════════════════
# Rules
# ══════════════════════════════════════════════════════════════════════════
def page_rules() -> None:
    show_flash()
    page_header("rules")
    live(rules_body)


def rules_body(w: Workspace) -> None:
    text, aliases = w.rules()
    section = setup_agents.section_state(text)
    st.markdown("**What each model reads**")
    for alias, state, desc in aliases:
        if state == "ok":
            st.success(f"`{alias}`: {desc}", icon="🔗")
        elif state == "missing":
            st.info(f"`{alias}`: missing", icon="➖")
        else:
            st.warning(f"`{alias}`: {desc}", icon="⚠️")
    if section == "current":
        st.success("AGENTS.md has the current “Working with the dashboard” section.", icon="✅")
    else:
        st.warning("AGENTS.md is missing the “Working with the dashboard” section." if section == "missing"
                   else "The dashboard section in AGENTS.md is older than agent_rules.md.", icon="⚠️")
    skills = setup_agents.skill_states(w.root)
    counts = Counter(state for _n, state in skills)
    if skills:
        parts = [f"{counts[k]} {label}" for k, label in (("current", "up to date"), ("outdated", "with a newer version"),
                                                          ("edited", "edited here (kept)"), ("missing", "not installed"))
                 if counts[k]]
        (st.success if counts["current"] + counts["edited"] == len(skills) else st.warning)(
            f"Skills: {', '.join(parts)}.", icon="🧭")
    if (section != "current" or any(state == "missing" for _, state, _ in aliases)
            or counts["missing"] or counts["outdated"]):
        if st.button("Update agent instructions", type="primary", key="setup_agents"):
            for line in setup_agents.apply(w.root):
                flash(line, icon="📜")
            st.rerun()
        st.caption("Writes the section from agent_rules.md into AGENTS.md (between marker comments), links any "
                   "missing CLAUDE.md / GEMINI.md / GPT.md to it, and installs the research skills into skills/ "
                   "(linked from .claude/skills). Files and skills you edited are left alone.")
    if skills:
        with st.expander("read the skills"):
            for sk in setup_agents.skill_list():
                installed = w.path("skills", sk["name"], "SKILL.md")
                src = installed if installed.is_file() else sk["dir"] / "SKILL.md"
                state = dict(skills).get(sk["name"], "")
                st.markdown(f"**{sk['name']}** · :gray[{state}]  \n{sk['description']}")
                body = src.read_text(encoding="utf-8", errors="replace").split("---", 2)[-1]
                with st.popover(f"Open {sk['name']}"):
                    show_md(body, w)
    if not text:
        st.info("No AGENTS.md in this workspace.")
        return
    st.caption(f"AGENTS.md · edited {ago(w.path('AGENTS.md').stat().st_mtime)}")
    with st.container(border=True):
        show_md(text, w)


# ══════════════════════════════════════════════════════════════════════════
# App shell
# ══════════════════════════════════════════════════════════════════════════
def is_bare_name(spec: str) -> bool:
    return len(Path(spec).parts) == 1 and not spec.startswith(("~", "."))


def candidate_workspaces() -> list[Path]:
    return discover_workspaces(WORKSPACE_SEARCH, exclude=[Path(__file__).parent, DEMO_PATH])


def use_workspace(path: str | Path) -> None:
    """Switch to a workspace and remember it for next time."""
    path = str(Path(path).expanduser().resolve())
    st.session_state.ws_path = path
    write_json(LOCAL_FILE, {**read_json(LOCAL_FILE), "workspace": path})


def workspace_picker() -> None:
    st.subheader("Which workspace should the dashboard open?")
    found = candidate_workspaces()
    if found:
        st.caption("Found these folders that look like research workspaces:")
        for n, path in enumerate(found[:12]):
            c1, c2 = st.columns([5, 1], vertical_alignment="center")
            c1.markdown(f"**{path.name}**  \n:gray[`{path}` · has {', '.join(workspace_markers(path))}]")
            if c2.button("Open", key=f"pick-{n}"):
                use_workspace(path)
                st.rerun(scope="app")
    else:
        st.caption("No research workspaces found in the usual places (your home folder, Desktop, Documents, …).")
    with st.form("pick_path"):
        typed = st.text_input("Or type its full path", placeholder=str(Path.home() / "alkade 13"))
        if st.form_submit_button("Open this folder"):
            target = Path(typed.strip()).expanduser()
            if typed.strip() and target.is_dir():
                use_workspace(target)
                st.rerun(scope="app")
            else:
                st.error(f"No folder at `{target}`.")
    if st.button("Try the demo workspace", key="open_demo"):
        if not DEMO_PATH.is_dir():
            import random
            import seed_demo
            seed_demo.seed(DEMO_PATH.resolve(), random.Random(7))
        st.session_state.ws_path = str(DEMO_PATH.resolve())
        st.rerun(scope="app")
    st.caption("Your choice is remembered in `local.json` next to the dashboard's code.")


def find_workspace(spec: str) -> Path:
    """A path is used as is (relative to the current folder); a bare folder name that
    isn't there is looked for in WORKSPACE_SEARCH."""
    direct = Path(spec).expanduser()
    if not is_bare_name(spec) or direct.is_dir():
        return direct.resolve()
    for base in WORKSPACE_SEARCH:
        candidate = Path(base).expanduser() / spec
        if candidate.is_dir():
            return candidate
    return Path.home() / spec  # not found: the page says where it looked


def default_workspace() -> str:
    """Command line > RESEARCH_WORKSPACE / WORKSPACE > last one used > the only one found."""
    started_as_app = Path(sys.argv[0]).name == Path(__file__).name  # not, e.g., under pytest
    args = [a for a in sys.argv[1:] if not a.startswith("-")] if started_as_app else []
    if args or WORKSPACE:
        return str(find_workspace(args[0] if args else WORKSPACE))
    remembered = read_json(LOCAL_FILE).get("workspace")
    if remembered and Path(remembered).is_dir():
        return remembered
    research = [p for p in candidate_workspaces()
                if set(workspace_markers(p)) - {"AGENTS.md"}]  # more than just an AGENTS.md
    if len(research) == 1:
        write_json(LOCAL_FILE, {**read_json(LOCAL_FILE), "workspace": str(research[0])})
        return str(research[0])
    return ""  # the page asks


def sidebar() -> None:
    with st.sidebar:
        html_md('<div class="v-bar v-mono">⋮ settings</div>')
        st.toggle("Live refresh", key="live", help="Re-read the workspace every few seconds.")
        choices = sorted(set(REFRESH_CHOICES) | {REFRESH_SECONDS})
        st.select_slider("Refresh every", choices, key="refresh", format_func=lambda s: f"{s}s",
                         disabled=not st.session_state.live)
        st.caption(f"workspace `{st.session_state.ws_path or 'none chosen'}`")
        with st.expander("change workspace"):
            new = st.text_input("Path", value=st.session_state.ws_path, key="ws_input")
            if st.button("Open", key="ws_open"):
                if Path(new).expanduser().is_dir():
                    use_workspace(new)
                    st.rerun()
                else:
                    st.error("No folder there.")
            if st.button("Choose from a list", key="ws_list"):
                st.session_state.ws_path = ""
                st.rerun()


def main() -> None:
    st.set_page_config(page_title="Vera", page_icon="🧪", layout="wide")
    ss = st.session_state
    ss.setdefault("live", LIVE_BY_DEFAULT)
    ss.setdefault("refresh", REFRESH_SECONDS)
    ss.setdefault("ws_path", default_workspace())
    pages = {  # key: (function, icon, url path)
        "guide": (page_guide, "menu_book", "guide"), "overview": (page_overview, "dashboard", None),
        "ideas": (page_ideas, "lightbulb", "ideas"), "notebook": (page_notebook, "edit_note", "notebook"),
        "graph": (page_graph, "hub", "graph"), "search": (page_search, "search", "search"),
        "results": (page_results, "monitoring", "results"), "jobs": (page_jobs, "memory", "jobs"),
        "spend": (page_spend, "payments", "spend"), "proofs": (page_proofs, "function", "proofs"),
        "rules": (page_rules, "gavel", "rules"),
    }
    for key, (fn, icon, path) in pages.items():
        extra = {"url_path": path} if path else {"default": True}
        PAGES[key] = st.Page(fn, title=PAGE_INFO[key][0], icon=f":material/{icon}:", **extra)
    nav = st.navigation({section: [PAGES[k] for k in keys] for section, keys in NAV_SECTIONS.items()})
    target = st.query_params.get("open")
    route = open_target(current_ws(), target) if target else None
    if route:  # a link made by link_for(): open that page with those params
        goto(route[0], **route[1])
    top_bar()
    sidebar()
    nav.run()


main()
