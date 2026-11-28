"""
workspace.py: read (and make small edits to) a multi-model research workspace.

No Streamlit imports here, only the standard library and pandas, so you can
reuse it from scripts, notebooks or tests:

    from workspace import Workspace
    ws = Workspace("~/research")
    for idea in ws.ideas:
        print(idea.status, idea.title)

Parsing is tolerant: a malformed file or JSON line is skipped and noted in
`ws.warnings` instead of raising. Results are cached per file (keyed on
mtime + size), so calling these functions every few seconds is cheap.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from pathlib import Path
from typing import Any, Callable, Iterable

import pandas as pd

# ══════════════════════════════════════════════════════════════════════════
# LAYOUT: where things live, relative to the workspace root
# ══════════════════════════════════════════════════════════════════════════
IDEAS_DIR = "ideas"                    # ideas/*.md
REVIEWS_DIR = "reviews"                # reviews/*.md
NOTEBOOK_FILE = "notebook.md"          # "## <timestamp> · <model> · <kind>"
RESULTS_FILE = "results.jsonl"
PREDICTIONS_FILE = "predictions.jsonl"  # expected results, written before the run
RUNS_DIR = "runs"                      # runs/<id>/metrics.jsonl
RUN_METRICS_FILE = "metrics.jsonl"
JOBS_DIR = "jobs"                      # jobs/<id>.json
PROOFS_DIR = "proofs"
PROOF_SUFFIXES = (".lean", ".tex")
PROOF_HOLES = ("sorry", "admit")       # words counted as unfinished proof steps
SKIP_DIRS = {".lake", "lake-packages", ".git", "build", "node_modules", "__pycache__", ".vera"}
# Ideas whose frontmatter `type` is one of these are maths (conjectures, open problems).
MATH_TYPES = {"conjecture", "problem", "open-problem", "open problem", "theorem", "lemma", "question"}
USAGE_FILE = "usage.jsonl"
RULES_FILE = "AGENTS.md"
RULES_ALIASES = ("CLAUDE.md", "GEMINI.md", "GPT.md")   # expected to be links to RULES_FILE

# A folder counts as a research workspace if it has any of these.
WORKSPACE_MARKERS = (IDEAS_DIR, "notebook.md", "results.jsonl", REVIEWS_DIR, JOBS_DIR, RULES_FILE)

# Format used when this module writes timestamps (new notebook entries, ideas).
TIME_FORMAT = "%Y-%m-%d %H:%M"

# Job "status" values are normalised into these groups (case-insensitive).
JOB_RUNNING = {"running", "started", "starting", "active", "in_progress", "in-progress"}
JOB_QUEUED = {"queued", "pending", "waiting", "scheduled"}
JOB_DONE = {"done", "finished", "complete", "completed", "success", "succeeded", "ok"}
JOB_FAILED = {"failed", "failure", "error", "errored", "crashed", "killed", "oom"}  # "cancelled" stays itself

# Notebook entry heading. "·" is the separator; "|" is accepted as well.
NOTEBOOK_HEADING = re.compile(
    r"^##\s+(?P<ts>[^·|]+?)\s*[·|]\s*(?P<model>[^·|]+?)\s*[·|]\s*(?P<kind>.+?)\s*$"
)
# [[target]], [[target|label]], [[target#section]], [[target#section|label]]
WIKILINK = re.compile(r"\[\[([^\[\]|#]+)(#[^\[\]|]*)?(?:\|([^\[\]]+))?\]\]")


# ══════════════════════════════════════════════════════════════════════════
# Small helpers
# ══════════════════════════════════════════════════════════════════════════
def parse_time(value: Any) -> datetime | None:
    """Best-effort timestamp parser. Returns a naive datetime in local time.

    Accepts ISO 8601 (with or without 'Z' / offset), "YYYY-MM-DD HH:MM",
    plain dates, and epoch seconds / milliseconds.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        secs = value / 1000 if value > 1e11 else value
        try:
            return datetime.fromtimestamp(secs)
        except (OverflowError, OSError, ValueError):
            return None
    else:
        s = str(value).strip()
        if re.fullmatch(r"\d{9,13}(\.\d+)?", s):
            return parse_time(float(s))
        if s.endswith(("Z", "z")):
            s = s[:-1] + "+00:00"
        s = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", s)  # +0100 -> +01:00
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            try:
                dt = pd.Timestamp(s).to_pydatetime()
            except Exception:  # noqa: BLE001 (any parse failure means "no time")
                return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return s[:60].strip("-") or "untitled"


def who(value: Any) -> str:
    """Normalise a model / agent / reviewer name."""
    return str(value).strip().lower() if value not in (None, "") else ""


def as_list(value: Any) -> list[str]:
    """Tags etc. may be a YAML list, "a, b" or "a b"; always return list[str]."""
    if value in (None, ""):
        return []
    if isinstance(value, (list, tuple, set)):
        items = [str(v) for v in value]
    else:
        items = re.split(r"[,\s]+", str(value))
    return [i.strip().lstrip("#") for i in items if i.strip().lstrip("#")]


def wikilinks(text: str) -> list[str]:
    """Raw targets of all [[wikilinks]] in text, in order, de-duplicated."""
    seen: dict[str, None] = {}
    for m in WIKILINK.finditer(text or ""):
        seen.setdefault(m.group(1).strip(), None)
    return list(seen)


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def atomic_write(path: Path, text: str) -> None:
    """Write via temp file + rename so readers never see a half-written file."""
    path = path.resolve()  # follow symlinks: edit the target, keep the link
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        try:
            os.chmod(tmp, path.stat().st_mode & 0o777)
        except FileNotFoundError:
            pass
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def tail_lines(path: Path, n: int = 200, max_bytes: int = 512_000) -> str:
    """Last `n` lines of a (possibly huge) text file without reading all of it."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            start = max(0, size - max_bytes)
            fh.seek(start)
            data = fh.read()
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if start > 0 and lines:
        lines = lines[1:]  # first line is probably partial
    return "\n".join(lines[-n:])


# ── per-file cache: re-parse only when (mtime, size) changes ──────────────
_CACHE: dict[tuple[str, str], tuple[int, int, Any]] = {}


def _cached(kind: str, path: Path, parser: Callable[[Path], Any]) -> Any:
    st = path.stat()
    key = (kind, str(path))
    hit = _CACHE.get(key)
    if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
        return hit[2]
    value = parser(path)
    _CACHE[key] = (st.st_mtime_ns, st.st_size, value)
    return value


# Incremental JSONL reader: appended lines are parsed, old ones are reused.
_JSONL: dict[str, tuple[int, bytes, list[dict], int]] = {}  # path -> (offset, head, rows, bad)


def read_jsonl(path: Path) -> tuple[list[dict], int]:
    """Return (rows, number_of_bad_lines). Handles files that are being appended to:
    a trailing partial line is left for the next call."""
    key = str(path)
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return [], 0
    offset, head, rows, bad = _JSONL.get(key, (0, b"", [], 0))
    with open(path, "rb") as fh:
        cur_head = fh.read(256)
        if size < offset or cur_head[: len(head)] != head:
            offset, rows, bad = 0, [], 0  # truncated / rewritten: start over
        if size == offset:
            _JSONL[key] = (offset, cur_head, rows, bad)
            return rows, bad
        fh.seek(offset)
        chunk = fh.read(size - offset)
    end = chunk.rfind(b"\n")
    if end < 0:
        return rows, bad  # only a partial line so far
    new_rows = list(rows)
    for raw in chunk[: end + 1].splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            bad += 1
            continue
        if isinstance(obj, dict):
            new_rows.append(obj)
        else:
            bad += 1
    _JSONL[key] = (offset + end + 1, cur_head, new_rows, bad)
    return new_rows, bad


# ══════════════════════════════════════════════════════════════════════════
# Frontmatter
# ══════════════════════════════════════════════════════════════════════════
_KEY_LINE = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_\-]*)\s*:(?:\s+(.*)|\s*)$")


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        inner = s[1:-1]
        if s[0] == "'":
            return inner.replace("''", "'")
        # YAML double-quoted escapes: \\ \" \n \t
        return re.sub(r'\\(["\\/nt])', lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), inner)
    # strip trailing " # comment" from unquoted scalars
    return re.sub(r"\s+#.*$", "", s)


def _split_inline_list(s: str) -> list[str]:
    out, buf, quote = [], "", ""
    for ch in s:
        if quote:
            buf += ch
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
            buf += ch
        elif ch == ",":
            out.append(buf)
            buf = ""
        else:
            buf += ch
    out.append(buf)
    return [_unquote(x) for x in out if x.strip()]


def _frontmatter_bounds(lines: list[str]) -> tuple[int, int] | None:
    """(start, end) line indexes of the opening and closing '---', or None."""
    if not lines or lines[0].lstrip("\ufeff").strip() != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].strip() in ("---", "..."):
            return 0, i
    return None


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split a markdown file into (metadata, body).

    Understands the YAML subset these files use: `key: value`, quoted strings,
    inline lists `[a, b]` and block lists (`- a`). Keys are lower-cased.
    """
    lines = text.splitlines()
    bounds = _frontmatter_bounds(lines)
    if bounds is None:
        return {}, text
    meta: dict[str, Any] = {}
    key = None
    for line in lines[bounds[0] + 1 : bounds[1]]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _KEY_LINE.match(line)
        if m and not line[:1].isspace():
            key = m.group(1).lower()
            raw = (m.group(2) or "").strip()
            if raw.startswith("[") and raw.endswith("]") and not raw.startswith("[["):
                meta[key] = _split_inline_list(raw[1:-1])
            else:
                meta[key] = _unquote(raw)
        elif key and re.match(r"^\s*-\s+", line):
            item = _unquote(re.sub(r"^\s*-\s+", "", line))
            if not isinstance(meta.get(key), list):
                meta[key] = [] if meta.get(key) in ("", None) else [meta[key]]
            meta[key].append(item)
        elif key and line[:1].isspace() and isinstance(meta.get(key), str):
            meta[key] = (meta[key] + " " + line.strip()).strip()
    body = "\n".join(lines[bounds[1] + 1 :]).lstrip("\n")
    return meta, body


def yaml_scalar(value: str) -> str:
    """Quote a value only if a YAML reader would otherwise misread it."""
    s = str(value).replace("\n", " ").strip()
    if s == "" or re.search(r"(^[\s\-?:,\[\]{}#&*!|>'\"%@`])|(:\s)|(\s#)|(:$)", s):
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return s


def set_frontmatter_field(path: Path, key: str, value: str) -> None:
    """Change one `key: value` line in a file's frontmatter, leaving every other
    byte of the file as it was. Adds the key (or a frontmatter block) if missing."""
    with open(path, encoding="utf-8", newline="") as fh:
        text = fh.read()
    lines = text.splitlines(keepends=True)
    nl = "\r\n" if "\r\n" in text else "\n"
    new_line = f"{key}: {yaml_scalar(value)}"
    bounds = _frontmatter_bounds([ln.rstrip("\r\n") for ln in lines])
    if bounds is None:
        text = f"---{nl}{new_line}{nl}---{nl}" + text
    else:
        start, end = bounds
        pat = re.compile(rf"^{re.escape(key)}\s*:", re.IGNORECASE)
        for i in range(start + 1, end):
            if pat.match(lines[i]):
                ending = lines[i][len(lines[i].rstrip("\r\n")) :] or nl
                lines[i] = new_line + ending
                # drop block-list items that belonged to the old value
                j = i + 1
                while j < end and re.match(r"^\s+-\s+|^\s{2,}\S", lines[j]):
                    del lines[j]
                    end -= 1
                break
        else:
            lines.insert(end, new_line + nl)
        text = "".join(lines)
    atomic_write(path, text)


# ══════════════════════════════════════════════════════════════════════════
# Records
# ══════════════════════════════════════════════════════════════════════════
@dataclass
class Idea:
    id: str
    path: Path
    title: str
    status: str
    proposed_by: str
    tags: list[str]
    created: datetime | None
    body: str
    meta: dict[str, Any]
    links: list[str]
    mtime: float
    type: str = ""                 # e.g. "conjecture"; empty for ordinary (empirical) ideas
    lean: list[str] = field(default_factory=list)   # Lean theorem names that formalise it
    source: str = ""               # where an open problem comes from

    @property
    def is_math(self) -> bool:
        return self.type in MATH_TYPES


@dataclass
class Review:
    id: str
    path: Path
    target: str          # raw value from frontmatter
    reviewer: str
    verdict: str
    body: str
    meta: dict[str, Any]
    links: list[str]
    mtime: float
    created: datetime | None = None


@dataclass
class NotebookEntry:
    index: int           # position in the file (0 = first)
    line: int            # 1-based line number of the heading
    time: datetime | None
    time_raw: str
    model: str
    kind: str
    body: str
    links: list[str]


@dataclass
class Job:
    id: str
    path: Path
    cmd: str
    status: str          # as written in the file
    agent: str
    started: datetime | None
    finished: datetime | None
    log_path: Path | None
    meta: dict[str, Any]
    mtime: float
    log_mtime: float | None = None
    log_size: int | None = None

    @property
    def state(self) -> str:
        """Normalised status: running / queued / done / failed / <raw>."""
        s = self.status.lower()
        for name, group in (("running", JOB_RUNNING), ("queued", JOB_QUEUED),
                            ("done", JOB_DONE), ("failed", JOB_FAILED)):
            if s in group:
                return name
        return s or "unknown"

    def last_sign_of_life(self) -> float:
        if self.log_mtime is not None:
            return self.log_mtime
        if self.started is not None:
            return self.started.timestamp()
        return self.mtime

    def quiet_seconds(self, now: float | None = None) -> float:
        return max(0.0, (now or time.time()) - self.last_sign_of_life())

    def health(self, stall_seconds: float, now: float | None = None) -> str:
        """Like `state`, but a running job whose log has gone quiet is 'stalled'."""
        st = self.state
        if st == "running" and self.quiet_seconds(now) > stall_seconds:
            return "stalled"
        return st

    @property
    def run_id(self) -> str:
        return str(self.meta.get("run_id") or self.meta.get("run") or "")

    @property
    def idea(self) -> str:
        return str(self.meta.get("idea") or "")


@dataclass
class ProofFile:
    id: str              # path relative to proofs/, e.g. "interpolation.lean"
    path: Path
    kind: str            # "lean" | "tex"
    lines: int
    counts: dict[str, int]          # {"sorry": 2, "admit": 1}
    holes: list[tuple[int, str, str]]  # (line_no, word, line_text)
    mtime: float

    @property
    def total(self) -> int:
        return sum(self.counts.values())


@dataclass
class Hit:
    kind: str            # idea / review / notebook / proof / rules / job / run
    ref: str             # id to open
    title: str
    line: int            # 1-based, 0 if not meaningful
    text: str            # the matching line (trimmed)
    spans: list[tuple[int, int]] = field(default_factory=list)
    time: datetime | None = None


# ══════════════════════════════════════════════════════════════════════════
# Parsers (pure functions of a path)
# ══════════════════════════════════════════════════════════════════════════
def _parse_idea(path: Path) -> Idea:
    meta, body = parse_frontmatter(_read_text(path))
    title = str(meta.get("title") or "").strip()
    if not title:
        m = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
        title = m.group(1).strip() if m else path.stem.replace("-", " ")
    return Idea(
        id=path.stem,
        path=path,
        title=title,
        status=str(meta.get("status") or "").strip().lower(),
        proposed_by=who(meta.get("proposed_by") or meta.get("author")),
        tags=as_list(meta.get("tags")),
        created=parse_time(meta.get("created") or meta.get("date")),
        body=body,
        meta=meta,
        links=wikilinks(body),
        mtime=path.stat().st_mtime,
        type=str(meta.get("type") or "").strip().lower(),
        lean=as_list(meta.get("lean")),
        source=str(meta.get("source") or "").strip(),
    )


def _parse_review(path: Path) -> Review:
    meta, body = parse_frontmatter(_read_text(path))
    target = meta.get("target") or ""
    if isinstance(target, list):
        target = target[0] if target else ""
    return Review(
        id=path.stem,
        path=path,
        target=str(target).strip(),
        reviewer=who(meta.get("reviewer") or meta.get("author")),
        verdict=str(meta.get("verdict") or "").strip().lower(),
        body=body,
        meta=meta,
        links=wikilinks(body),
        mtime=path.stat().st_mtime,
        created=parse_time(meta.get("created") or meta.get("date")),
    )


def parse_notebook(text: str) -> list[NotebookEntry]:
    entries: list[NotebookEntry] = []
    head: tuple[int, re.Match] | None = None
    body: list[str] = []
    in_code = False

    def flush() -> None:
        if head is None:
            return
        lineno, m = head
        text_ = "\n".join(body).strip("\n")
        entries.append(NotebookEntry(
            index=len(entries), line=lineno, time=parse_time(m.group("ts")),
            time_raw=m.group("ts").strip(), model=who(m.group("model")),
            kind=m.group("kind").strip().lower(), body=text_, links=wikilinks(text_),
        ))

    for lineno, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith(("```", "~~~")):
            in_code = not in_code
        m = None if in_code else NOTEBOOK_HEADING.match(line)
        if m:
            flush()
            head, body = (lineno, m), []
        elif head is not None:
            body.append(line)
    flush()
    return entries


def _parse_notebook_file(path: Path) -> list[NotebookEntry]:
    return parse_notebook(_read_text(path))


def _parse_job(path: Path, root: Path) -> Job:
    meta = json.loads(_read_text(path))
    if not isinstance(meta, dict):
        raise ValueError("job file is not a JSON object")
    cmd = meta.get("cmd") or meta.get("command") or ""
    if isinstance(cmd, list):
        cmd = " ".join(str(c) for c in cmd)
    log = meta.get("log") or meta.get("log_path") or meta.get("logfile")
    log_path = None
    if log:
        log_path = Path(str(log)).expanduser()
        if not log_path.is_absolute():
            log_path = root / log_path
    return Job(
        id=str(meta.get("id") or path.stem),
        path=path,
        cmd=str(cmd),
        status=str(meta.get("status") or "").strip(),
        agent=who(meta.get("agent") or meta.get("model")),
        started=parse_time(meta.get("started") or meta.get("start_time")),
        finished=parse_time(meta.get("finished") or meta.get("ended") or meta.get("end_time")),
        log_path=log_path,
        meta=meta,
        mtime=path.stat().st_mtime,
    )


def strip_comments(text: str, kind: str) -> str:
    """Blank out comments (keeping newlines, so line numbers survive)."""
    blank = lambda m: re.sub(r"[^\n]", " ", m.group(0))  # noqa: E731
    if kind == "lean":
        out, i, depth, start = [], 0, 0, 0
        n = len(text)
        while i < n:
            if text.startswith("/-", i):
                if depth == 0:
                    out.append(text[start:i])
                    start = i
                depth += 1
                i += 2
            elif depth and text.startswith("-/", i):
                depth -= 1
                i += 2
                if depth == 0:
                    out.append(re.sub(r"[^\n]", " ", text[start:i]))
                    start = i
            elif depth == 0 and text.startswith("--", i):
                j = text.find("\n", i)
                j = n if j < 0 else j
                out.append(text[start:i])
                out.append(" " * (j - i))
                start = i = j
            elif depth == 0 and text[i] == '"':  # blank string literals too
                j = i + 1
                while j < n and text[j] != '"':
                    j += 2 if text[j] == "\\" else 1
                j = min(j + 1, n)
                out.append(text[start:i])
                out.append(re.sub(r"[^\n]", " ", text[i:j]))
                start = i = j
            else:
                i += 1
        tail = text[start:]
        out.append(re.sub(r"[^\n]", " ", tail) if depth else tail)
        return "".join(out)
    if kind == "tex":
        text = re.sub(r"\\begin\{comment\}.*?\\end\{comment\}", blank, text, flags=re.S)
        text = re.sub(r"(?<!\\)%.*", blank, text)
        # a macro definition such as \newcommand{\sorry}{...} is not a hole
        return re.sub(r"^\s*\\(?:re|provide)?(?:newcommand|def)\b.*$", blank, text, flags=re.M)
    return text


def _parse_proof(path: Path, rel: str) -> ProofFile:
    raw = _read_text(path)
    kind = path.suffix.lstrip(".").lower()
    code = strip_comments(raw, kind)
    pat = re.compile(r"\b(" + "|".join(map(re.escape, PROOF_HOLES)) + r")\b")
    counts = {w: 0 for w in PROOF_HOLES}
    holes = []
    raw_lines = raw.splitlines()
    for i, line in enumerate(code.splitlines(), 1):
        for m in pat.finditer(line):
            counts[m.group(1)] += 1
            holes.append((i, m.group(1), raw_lines[i - 1].strip() if i <= len(raw_lines) else ""))
    return ProofFile(id=rel, path=path, kind=kind, lines=len(raw_lines), counts=counts,
                     holes=holes, mtime=path.stat().st_mtime)


# ══════════════════════════════════════════════════════════════════════════
# Workspace
# ══════════════════════════════════════════════════════════════════════════
class Workspace:
    """Read-mostly view of a workspace directory.

    Create a fresh instance whenever you want fresh data: each list is
    computed once per instance, while file parsing is cached globally.
    """

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.warnings: list[str] = []

    # ── paths ────────────────────────────────────────────────────────────
    def path(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)

    def exists(self) -> bool:
        return self.root.is_dir()

    def rel(self, path: Path | str) -> str:
        try:
            return str(Path(path).resolve().relative_to(self.root))
        except ValueError:
            return str(path)

    def _files(self, sub: str, suffixes: Iterable[str], recursive: bool = False) -> list[Path]:
        d = self.path(sub)
        if not d.is_dir():
            return []
        sfx = tuple(suffixes)
        if not recursive:
            return sorted(p for p in d.iterdir() if p.is_file() and p.suffix.lower() in sfx
                          and not p.name.startswith("."))
        out = []
        for dirpath, dirnames, filenames in os.walk(d):  # prune .lake etc. (Mathlib is huge)
            dirnames[:] = [n for n in dirnames if n not in SKIP_DIRS and not n.startswith(".")]
            out += [Path(dirpath) / f for f in filenames
                    if f.lower().endswith(sfx) and not f.startswith(".") and f != "lakefile.lean"]
        return sorted(out)

    def _load(self, kind: str, path: Path, parser: Callable[[Path], Any]) -> Any:
        try:
            return _cached(kind, path, parser)
        except FileNotFoundError:
            return None  # deleted between listing and reading
        except Exception as exc:  # noqa: BLE001 (one bad file must not break the rest)
            self.warnings.append(f"{self.rel(path)}: {type(exc).__name__}: {exc}")
            return None

    # ── ideas & reviews ──────────────────────────────────────────────────
    @cached_property
    def ideas(self) -> list[Idea]:
        out = [self._load("idea", p, _parse_idea) for p in self._files(IDEAS_DIR, [".md"])]
        return [i for i in out if i is not None]

    @cached_property
    def reviews(self) -> list[Review]:
        out = [self._load("review", p, _parse_review) for p in self._files(REVIEWS_DIR, [".md"])]
        return [r for r in out if r is not None]

    @cached_property
    def idea_by_id(self) -> dict[str, Idea]:
        return {i.id: i for i in self.ideas}

    # ── notebook ─────────────────────────────────────────────────────────
    @cached_property
    def notebook(self) -> list[NotebookEntry]:
        p = self.path(NOTEBOOK_FILE)
        if not p.is_file():
            return []
        return self._load("notebook", p, _parse_notebook_file) or []

    # ── results & curves ─────────────────────────────────────────────────
    @cached_property
    def results(self) -> list[dict]:
        p = self.path(RESULTS_FILE)
        if not p.is_file():
            return []
        rows, bad = read_jsonl(p)
        if bad:
            self.warnings.append(f"{RESULTS_FILE}: skipped {bad} malformed line(s)")
        return rows

    @cached_property
    def predictions(self) -> list[dict]:
        p = self.path(PREDICTIONS_FILE)
        if not p.is_file():
            return []
        rows, bad = read_jsonl(p)
        if bad:
            self.warnings.append(f"{PREDICTIONS_FILE}: skipped {bad} malformed line(s)")
        return rows

    @cached_property
    def results_frame(self) -> pd.DataFrame:
        """One row per run: run_id, time, agent, idea, commit, config.*, metrics.*"""
        p = self.path(RESULTS_FILE)
        if not p.is_file():
            return _results_frame([])
        return self._load("results_df", p, lambda path: _results_frame(read_jsonl(path)[0]))

    def curve_run_ids(self) -> list[str]:
        d = self.path(RUNS_DIR)
        if not d.is_dir():
            return []
        return sorted(p.name for p in d.iterdir() if (p / RUN_METRICS_FILE).is_file())

    def curve_path(self, run_id: str) -> Path:
        return self.path(RUNS_DIR, run_id, RUN_METRICS_FILE)

    def curve(self, run_id: str) -> pd.DataFrame:
        """Per-step metrics for one run. Always has a numeric 'step' column."""
        p = self.curve_path(run_id)
        if not p.is_file():
            return pd.DataFrame(columns=["step"])

        def build(path: Path) -> pd.DataFrame:
            rows, _bad = read_jsonl(path)
            df = pd.json_normalize(rows, sep=".") if rows else pd.DataFrame()
            if "step" not in df.columns:
                df["step"] = range(len(df))
            df["step"] = pd.to_numeric(df["step"], errors="coerce")
            return df

        df = self._load("curve", p, build)
        return df if df is not None else pd.DataFrame(columns=["step"])

    # ── jobs ─────────────────────────────────────────────────────────────
    @cached_property
    def jobs(self) -> list[Job]:
        out = []
        for p in self._files(JOBS_DIR, [".json"]):
            job = self._load("job", p, lambda path: _parse_job(path, self.root))
            if job is None:
                continue
            if job.log_path is not None:
                try:
                    st = job.log_path.stat()
                    job.log_mtime, job.log_size = st.st_mtime, st.st_size
                except OSError:
                    job.log_mtime, job.log_size = None, None
            out.append(job)
        return out

    def log_tail(self, job: Job, n: int = 200) -> str:
        if job.log_path is None:
            return ""
        return tail_lines(job.log_path, n)

    # ── proofs ───────────────────────────────────────────────────────────
    def proof_file(self, path: Path) -> ProofFile | None:
        """sorry/admit counts for any .lean or .tex file (cached)."""
        return self._load("proof_ws", path, lambda p: _parse_proof(p, self.rel(p)))

    @cached_property
    def proofs(self) -> list[ProofFile]:
        base = self.path(PROOFS_DIR)
        out = []
        for p in self._files(PROOFS_DIR, PROOF_SUFFIXES, recursive=True):
            rel = str(p.relative_to(base))
            pf = self._load("proof", p, lambda path, rel=rel: _parse_proof(path, rel))
            if pf is not None:
                out.append(pf)
        return out

    # ── usage / spend ────────────────────────────────────────────────────
    @cached_property
    def usage_frame(self) -> pd.DataFrame:
        """Columns: time, day, model, tokens, cost_usd (plus anything else present)."""
        p = self.path(USAGE_FILE)
        cols = ["time", "day", "model", "tokens", "cost_usd"]
        if not p.is_file():
            return pd.DataFrame(columns=cols)
        _rows, bad = read_jsonl(p)
        if bad:
            self.warnings.append(f"{USAGE_FILE}: skipped {bad} malformed line(s)")

        def build(path: Path) -> pd.DataFrame:
            rows, recs = read_jsonl(path)[0], []
            for r in rows:
                t = None
                for k in ("time", "timestamp", "ts", "date", "created"):
                    if r.get(k) not in (None, ""):
                        t = parse_time(r[k])
                        break
                tokens = r.get("tokens")
                if tokens is None:
                    parts = [r.get(k) for k in ("input_tokens", "output_tokens",
                                                "prompt_tokens", "completion_tokens")]
                    nums = [x for x in parts if isinstance(x, (int, float))]
                    tokens = sum(nums) if nums else None
                recs.append({
                    "time": t,
                    "model": who(r.get("model")) or "unknown",
                    "tokens": pd.to_numeric(tokens, errors="coerce"),
                    "cost_usd": pd.to_numeric(r.get("cost_usd", r.get("cost")), errors="coerce"),
                })
            df = pd.DataFrame(recs, columns=["time", "model", "tokens", "cost_usd"])
            df["time"] = pd.to_datetime(df["time"], errors="coerce")
            df["day"] = df["time"].dt.normalize()
            df["tokens"] = pd.to_numeric(df["tokens"], errors="coerce").fillna(0)
            df["cost_usd"] = pd.to_numeric(df["cost_usd"], errors="coerce").fillna(0.0)
            return df[cols]

        df = self._load("usage_df", p, build)
        return df if df is not None else pd.DataFrame(columns=cols)

    # ── rules ────────────────────────────────────────────────────────────
    def rules(self) -> tuple[str, list[tuple[str, str, str]]]:
        """(AGENTS.md text, [(alias, state, description), ...]) where state is
        'ok' (links to / imports AGENTS.md), 'missing' or 'differs'."""
        from setup_agents import link_state  # stdlib-only helper shared with the CLI

        main = self.path(RULES_FILE)
        text = _read_text(main) if main.is_file() else ""
        return text, [(alias, *link_state(self.root, alias)) for alias in RULES_ALIASES]

    # ── git ──────────────────────────────────────────────────────────────
    def git_log(self, n: int = 30) -> list[dict]:
        """Recent commits touching the workspace (empty if not a git repo)."""
        if not (self.root / ".git").exists() and not _inside_git(self.root):
            return []
        fmt = "%H%x1f%an%x1f%aI%x1f%s"
        try:
            out = subprocess.run(
                ["git", "-C", str(self.root), "log", f"-n{n}", f"--pretty=format:{fmt}", "--", "."],
                capture_output=True, text=True, timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            return []
        if out.returncode != 0:
            return []
        commits = []
        for line in out.stdout.splitlines():
            parts = line.split("\x1f")
            if len(parts) == 4:
                commits.append({"hash": parts[0], "author": parts[1],
                                "time": parse_time(parts[2]), "subject": parts[3]})
        return commits

    # ── linking ──────────────────────────────────────────────────────────
    @cached_property
    def _link_index(self) -> dict[str, tuple[str, str]]:
        idx: dict[str, tuple[str, str]] = {}

        def add(key: str, val: tuple[str, str]) -> None:
            idx.setdefault(key.lower(), val)

        for i in self.ideas:
            add(i.id, ("idea", i.id))
        for i in self.ideas:
            add(i.title, ("idea", i.id))
            add(slugify(i.title), ("idea", i.id))
        for r in self.reviews:
            add(r.id, ("review", r.id))
        for rid in {str(r.get("run_id")) for r in self.results if r.get("run_id")} | set(self.curve_run_ids()):
            add(rid, ("run", rid))
        for j in self.jobs:
            add(j.id, ("job", j.id))
        for p in self.proofs:
            add(p.id, ("proof", p.id))
            add(Path(p.id).stem, ("proof", p.id))
        return idx

    def resolve(self, target: str) -> tuple[str, str] | None:
        """Map a wikilink / reference to (kind, id): kinds are idea, review, run, job, proof."""
        t = str(target or "").strip()
        m = WIKILINK.fullmatch(t)
        if m:
            t = m.group(1)
        t = t.strip().strip("[]").strip().strip("/")
        if not t:
            return None
        idx = self._link_index
        candidates = [t, Path(t).name, Path(t).stem if Path(t).suffix in (".md", ".json", ".jsonl") else t]
        for c in candidates:
            hit = idx.get(c.lower())
            if hit:
                return hit
        return None

    def review_target(self, review: Review) -> str | None:
        hit = self.resolve(review.target)
        return hit[1] if hit and hit[0] == "idea" else None

    def reviews_for(self, idea_id: str) -> list[Review]:
        return [r for r in self.reviews if self.review_target(r) == idea_id]

    def runs_for(self, idea_id: str) -> pd.DataFrame:
        df = self.results_frame
        if df.empty:
            return df
        resolved = df["idea"].map(lambda v: (self.resolve(v) or ("", ""))[1])
        return df[resolved == idea_id]

    def backlinks(self, kind: str, ref: str) -> list[dict]:
        """Everything that links to (kind, ref) via [[wikilinks]]."""
        out = []
        want = (kind, ref)
        for i in self.ideas:
            if any(self.resolve(t) == want for t in i.links) and (kind, i.id) != want:
                out.append({"kind": "idea", "ref": i.id, "title": i.title, "time": i.created})
        for r in self.reviews:
            if any(self.resolve(t) == want for t in r.links):
                out.append({"kind": "review", "ref": r.id,
                            "title": f"review by {r.reviewer or '?'} ({r.verdict or '?'})",
                            "time": r.created})
        for e in self.notebook:
            if any(self.resolve(t) == want for t in e.links):
                out.append({"kind": "notebook", "ref": str(e.index),
                            "title": f"{e.model} · {e.kind} · {e.time_raw}", "time": e.time})
        return out

    # ── activity ─────────────────────────────────────────────────────────
    def activity(self, limit: int = 40) -> list[dict]:
        """Recent events from file changes, notebook entries, runs and git."""
        ev: list[dict] = []

        def add(t, source, who_, what, kind="", ref=""):
            if isinstance(t, (int, float)):
                t = datetime.fromtimestamp(t)
            if t is not None:
                ev.append({"time": t, "source": source, "who": who_, "what": what,
                           "kind": kind, "ref": ref})

        for i in self.ideas:
            add(i.mtime, "file", "", f"idea **{i.title}** · {i.status or '?'}", "idea", i.id)
        for r in self.reviews:
            tgt = self.review_target(r)
            title = self.idea_by_id[tgt].title if tgt else r.target
            add(r.mtime, "file", r.reviewer, f"review of **{title}** · {r.verdict or '?'}",
                "idea" if tgt else "", tgt or "")
        for j in self.jobs:
            add(j.mtime, "file", j.agent, f"job **{j.id}** · {j.state}", "job", j.id)
        for p in self.proofs:
            add(p.mtime, "file", "", f"proof **{p.id}** · {p.total} open", "proof", p.id)
        rules = self.path(RULES_FILE)
        if rules.is_file():
            add(rules.stat().st_mtime, "file", "", f"**{RULES_FILE}** edited")
        for e in self.notebook[-limit:]:
            first = next((ln for ln in e.body.splitlines() if ln.strip()), "")
            add(e.time, "notebook", e.model, f"*{e.kind}*: {first[:140]}", "notebook", str(e.index))
        for r in self.results[-limit:]:
            metrics = r.get("metrics") or {}
            m = ", ".join(f"{k}={_fmt_num(v)}" for k, v in list(metrics.items())[:2])
            add(parse_time(r.get("time")), "run", who(r.get("agent")),
                f"run **{r.get('run_id', '?')}** on {r.get('idea', '?')} · {m}", "run",
                str(r.get("run_id", "")))
        for c in self.git_log(limit):
            add(c["time"], "git", who(c["author"]), f"`{c['hash'][:7]}` {c['subject']}")
        ev.sort(key=lambda e: e["time"], reverse=True)
        return ev[:limit]

    # ── search ───────────────────────────────────────────────────────────
    def search(self, query: str, regex: bool = False, limit: int = 300,
               per_doc: int = 5) -> list[Hit]:
        if not query.strip():
            return []
        try:
            pat = re.compile(query if regex else re.escape(query), re.IGNORECASE)
        except re.error as exc:
            raise ValueError(f"bad regex: {exc}") from exc
        hits: list[Hit] = []

        def scan(kind, ref, title, text, line_offset=0, t=None):
            n = 0
            for lineno, line in enumerate(text.splitlines(), 1):
                spans = [m.span() for m in pat.finditer(line) if m.end() > m.start()]
                if spans:
                    hits.append(Hit(kind, ref, title, lineno + line_offset, line, spans, t))
                    n += 1
                    if n >= per_doc:
                        break
            return n

        for i in self.ideas:
            scan("idea", i.id, i.title, _read_text(i.path), t=i.created)
        for r in self.reviews:
            tgt = self.review_target(r) or r.target
            scan("review", r.id, f"review of {tgt} by {r.reviewer}", _read_text(r.path), t=r.created)
        for e in self.notebook:
            head = f"## {e.time_raw} · {e.model} · {e.kind}"
            scan("notebook", str(e.index), f"{e.model} · {e.kind} · {e.time_raw}",
                 head + "\n" + e.body, line_offset=e.line - 1, t=e.time)
        for p in self.proofs:
            scan("proof", p.id, p.id, _read_text(p.path))
        rules = self.path(RULES_FILE)
        if rules.is_file():
            scan("rules", RULES_FILE, RULES_FILE, _read_text(rules))
        for j in self.jobs:
            scan("job", j.id, f"job {j.id}", json.dumps(j.meta, indent=1, default=str))
            if j.log_path is not None:  # the end of the log is usually what matters
                scan("job", j.id, f"job {j.id} log", tail_lines(j.log_path, 2000))
        for r in self.results:
            scan("run", str(r.get("run_id", "")), f"run {r.get('run_id', '?')}",
                 json.dumps(r, default=str), t=parse_time(r.get("time")))
        hits.sort(key=lambda h: (h.time is None, -(h.time.timestamp() if h.time else 0)))
        return hits[:limit]

    # ── writes ───────────────────────────────────────────────────────────
    def set_idea_status(self, idea_id: str, status: str) -> None:
        idea = self.idea_by_id.get(idea_id)
        if idea is None:
            raise KeyError(f"no idea '{idea_id}'")
        set_frontmatter_field(idea.path, "status", status)

    def create_idea(self, title: str, body: str = "", tags: Iterable[str] = (),
                    proposed_by: str = "me", status: str = "proposed") -> Path:
        d = self.path(IDEAS_DIR)
        d.mkdir(parents=True, exist_ok=True)
        base = slugify(title)
        path, n = d / f"{base}.md", 2
        while path.exists():
            path, n = d / f"{base}-{n}.md", n + 1
        tag_list = ", ".join(yaml_scalar(t) for t in as_list(list(tags)))
        text = (
            "---\n"
            f"title: {yaml_scalar(title)}\n"
            f"status: {yaml_scalar(status)}\n"
            f"proposed_by: {yaml_scalar(proposed_by)}\n"
            f"tags: [{tag_list}]\n"
            f"created: {datetime.now().strftime(TIME_FORMAT)}\n"
            "---\n\n"
            f"{body.strip()}\n"
        )
        with open(path, "x", encoding="utf-8") as fh:  # "x": never overwrite
            fh.write(text)
        return path

    def add_notebook_entry(self, model: str, kind: str, text: str,
                           when: datetime | None = None) -> None:
        clean = lambda s: re.sub(r"\s*[·|\n\r]+\s*", " ", s).strip()  # noqa: E731
        stamp = (when or datetime.now()).strftime(TIME_FORMAT)
        p = self.path(NOTEBOOK_FILE)
        prefix = ""
        if p.exists() and p.stat().st_size > 0:
            with open(p, "rb") as fh:
                fh.seek(-1, os.SEEK_END)
                prefix = "\n" if fh.read(1) == b"\n" else "\n\n"
        entry = f"{prefix}## {stamp} · {clean(model)} · {clean(kind) or 'note'}\n\n{text.strip()}\n"
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(entry)


# ══════════════════════════════════════════════════════════════════════════
# Finding workspaces
# ══════════════════════════════════════════════════════════════════════════
def workspace_markers(path: Path) -> list[str]:
    """Which WORKSPACE_MARKERS a folder has (empty list: not a workspace)."""
    try:
        return [m for m in WORKSPACE_MARKERS if (path / m).exists()]
    except OSError:
        return []


def discover_workspaces(bases: Iterable[str | Path], exclude: Iterable[str | Path] = ()) -> list[Path]:
    """Folders directly inside `bases` that look like research workspaces,
    most recently modified first."""
    skip = set()
    for e in exclude:
        try:
            skip.add(Path(e).expanduser().resolve())
        except OSError:
            pass
    found: dict[Path, float] = {}
    for base in bases:
        b = Path(base).expanduser()
        try:
            children = [c for c in b.iterdir() if c.is_dir() and not c.name.startswith(".")]
        except OSError:
            continue
        for c in children:
            try:
                r = c.resolve()
            except OSError:
                continue
            if r in found or r in skip or not workspace_markers(r):
                continue
            found[r] = r.stat().st_mtime
    return sorted(found, key=found.get, reverse=True)


def read_json(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path: Path, data: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    atomic_write(Path(path), json.dumps(data, indent=2, default=str) + "\n")


# ══════════════════════════════════════════════════════════════════════════
def _inside_git(path: Path) -> bool:
    for parent in [path, *path.parents]:
        if (parent / ".git").exists():
            return True
    return False


def _fmt_num(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:.4g}"
    return str(v)


def _results_frame(rows: list[dict]) -> pd.DataFrame:
    base = ["run_id", "time", "agent", "idea", "commit"]
    if not rows:
        return pd.DataFrame(columns=base)
    df = pd.json_normalize(rows, sep=".")
    for c in base:
        if c not in df.columns:
            df[c] = None
    df["run_id"] = [str(v) if v not in (None, "") and not pd.isna(v) else f"row{i}"
                    for i, v in enumerate(df["run_id"])]
    df["time"] = pd.to_datetime([parse_time(v) for v in df["time"]], errors="coerce")
    df["agent"] = [who(v) if isinstance(v, str) else "" for v in df["agent"]]
    df["idea"] = df["idea"].map(lambda v: "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v))
    df["commit"] = df["commit"].map(lambda v: "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v))
    rest = [c for c in df.columns if c not in base]
    cfg = sorted(c for c in rest if c.startswith("config."))
    met = sorted(c for c in rest if c.startswith("metrics."))
    other = [c for c in rest if c not in cfg and c not in met]
    return df[base + met + cfg + other]
