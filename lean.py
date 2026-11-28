"""
lean.py: what the dashboard knows about a workspace's Lean 4 code. No Streamlit.

Static analysis (no Lean install needed):
  - every theorem / lemma / def with its full name, file and line
  - whether its proof uses `sorry` / `admit`
  - which other declarations of the project it uses, so "proved, but only
    modulo lemma X which is still sorry" can be shown

Verification (needs Lean + Lake on this machine), run as a background job:

    python lean.py verify <workspace> [--job <job-id>]

runs `lake build`, then `#print axioms` for every theorem, and writes the
result to <workspace>/.vera/lean_check.json. A theorem counts as
*verified* when the build succeeded and it depends only on Lean's standard
axioms (no `sorryAx`, no `native_decide` axiom, no custom axioms).

The static analysis is a fast approximation (it reads the text, it doesn't
elaborate it); the verification is the ground truth.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from workspace import PROOF_HOLES, PROOFS_DIR, atomic_write, read_json, strip_comments, write_json

# ══════════════════════════════════════════════════════════════════════════
# Settings
# ══════════════════════════════════════════════════════════════════════════
CHECK_FILE = ".vera/lean_check.json"     # verification result, inside the workspace
STANDARD_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
SKIP_DIRS = {".lake", "lake-packages", ".git", "build", ".vera"}
PROOF_KINDS = {"theorem", "lemma", "example", "instance"}
DECL_KINDS = PROOF_KINDS | {"def", "abbrev", "structure", "inductive", "class", "axiom", "opaque"}
BUILD_TIMEOUT_S = 6 * 3600

_MODIFIERS = r"(?:(?:private|protected|noncomputable|partial|unsafe|nonrec|scoped)\s+)*"
DECL_RE = re.compile(
    r"^(?P<indent>[ \t]*)(?:@\[[^\]]*\]\s*)?" + _MODIFIERS
    + r"(?P<kind>" + "|".join(sorted(DECL_KINDS, key=len, reverse=True)) + r")\b[ \t]*"
    r"(?P<name>[^\s:({\[⦃]+)?"
)
SCOPE_RE = re.compile(r"^(?:noncomputable\s+)?(?P<cmd>namespace|section|mutual|end)\b[ \t]*(?P<name>[^\s]*)")
IDENT_RE = re.compile(r"[A-Za-z_À-ɏͰ-Ͽ][\w'!?.À-ɏͰ-Ͽ₀-₉]*")
DIAG_RE = re.compile(
    r"^(?:(?P<sev1>error|warning|info):\s*)?(?P<file>[^\s:][^:\n]*\.lean):(?P<line>\d+):(?P<col>\d+):\s*"
    r"(?:(?P<sev2>error|warning|info):\s*)?(?P<msg>.*)$"
)
AXIOMS_RE = re.compile(r"'(?P<name>[^']+)' depends on axioms: \[(?P<ax>[^\]]*)\]", re.S)
NO_AXIOMS_RE = re.compile(r"'(?P<name>[^']+)' does not depend on any axioms")


# ══════════════════════════════════════════════════════════════════════════
# Static analysis
# ══════════════════════════════════════════════════════════════════════════
@dataclass
class Decl:
    name: str            # full name, e.g. Collatz.reaches_one
    kind: str            # theorem / lemma / def / ...
    file: str            # path relative to the workspace
    line: int            # 1-based
    end_line: int
    holes: int           # sorry/admit count in its own text
    refs: set = field(default_factory=set)   # full names of project declarations it uses
    statement: str = ""  # the first lines, for display

    @property
    def short(self) -> str:
        return self.name.rsplit(".", 1)[-1]

    @property
    def is_proof(self) -> bool:
        return self.kind in PROOF_KINDS


@dataclass
class Project:
    workspace: Path
    root: Path | None        # folder with lakefile.lean / lakefile.toml, if any
    files: list[Path]
    decls: dict[str, Decl]

    # ── lookups ──────────────────────────────────────────────────────────
    def find(self, name: str) -> Decl | None:
        """By full name, or by a unique suffix (`reaches_one`, `Collatz.reaches_one`)."""
        name = name.strip().strip("`")
        if name in self.decls:
            return self.decls[name]
        hits = [d for n, d in self.decls.items() if n.endswith("." + name)]
        return hits[0] if len(hits) == 1 else None

    def sorry_deps(self, name: str) -> list[str]:
        """Declarations with sorry that `name` relies on, directly or not (excluding itself)."""
        start = self.decls.get(name)
        if start is None:
            return []
        seen, stack, out = {name}, list(start.refs), []
        while stack:
            n = stack.pop()
            if n in seen or n not in self.decls:
                continue
            seen.add(n)
            d = self.decls[n]
            if d.holes:
                out.append(n)
            stack.extend(d.refs)
        return sorted(out)

    def status(self, name: str) -> str:
        """'missing', 'sorry' (its own proof has sorry), 'modulo' (uses a lemma that
        does) or 'proved' (no sorry anywhere it reaches)."""
        d = self.decls.get(name)
        if d is None:
            return "missing"
        if d.holes:
            return "sorry"
        return "modulo" if self.sorry_deps(name) else "proved"


def find_lake_root(workspace: Path) -> Path | None:
    """The shallowest folder (within 3 levels) holding a lakefile."""
    workspace = Path(workspace)
    for depth in range(4):
        for lakefile in sorted(workspace.glob("/".join(["*"] * depth + ["lakefile.*"]))):
            if lakefile.name in ("lakefile.lean", "lakefile.toml") and not (set(lakefile.parts) & SKIP_DIRS):
                return lakefile.parent
    return None


def lean_files(workspace: Path, root: Path | None) -> list[Path]:
    base = root or (Path(workspace) / PROOFS_DIR)
    if not base.is_dir():
        return []
    out = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        out += [Path(dirpath) / f for f in sorted(filenames) if f.endswith(".lean") and f != "lakefile.lean"
                and not f.startswith(".")]
    return out


def parse_file(path: Path, rel: str) -> list[Decl]:
    """Declarations in one file, with their own-text sorry counts and identifier tokens
    (refs hold raw tokens here; resolve_refs turns them into project names)."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    code = strip_comments(raw, "lean").splitlines()
    raw_lines = raw.splitlines()
    scopes: list[tuple[str, str]] = []   # (namespace|section, name)
    starts: list[tuple[int, str, str]] = []  # (line index, kind, full name)
    for i, line in enumerate(code):
        m = SCOPE_RE.match(line)
        if m:
            cmd, nm = m.group("cmd"), m.group("name")
            if cmd == "namespace" and nm:
                scopes.append(("namespace", nm))
            elif cmd in ("section", "mutual"):
                scopes.append((cmd, nm))
            elif cmd == "end" and scopes:
                scopes.pop()
            starts.append((i, "_scope", ""))
            continue
        m = DECL_RE.match(line)
        if m and not m.group("indent"):
            kind, nm = m.group("kind"), m.group("name") or ""
            if kind == "example" or (kind == "instance" and not nm):
                nm = f"{kind}@{rel}:{i + 1}"
            ns = ".".join(n for k, n in scopes if k == "namespace")
            full = nm[len("_root_."):] if nm.startswith("_root_.") else (f"{ns}.{nm}" if ns else nm)
            starts.append((i, kind, full))
        elif line[:1].strip() and not line.startswith(("|", "where", "deriving", "termination_by",
                                                         "decreasing_by", "@[")):
            starts.append((i, "_other", ""))  # another top-level command ends the previous decl
    hole_re = re.compile(r"\b(" + "|".join(map(re.escape, PROOF_HOLES)) + r")\b")
    decls = []
    for k, (i, kind, full) in enumerate(starts):
        if kind.startswith("_"):
            continue
        j = starts[k + 1][0] if k + 1 < len(starts) else len(code)
        body = "\n".join(code[i:j])
        statement = "\n".join(raw_lines[i:min(j, i + 6)]).split(":=")[0].strip()
        decls.append(Decl(name=full, kind=kind, file=rel, line=i + 1, end_line=j,
                          holes=len(hole_re.findall(body)), refs=set(IDENT_RE.findall(body)),
                          statement=statement))
    return decls


def resolve_refs(decls: dict[str, Decl]) -> None:
    by_short: dict[str, list[str]] = {}
    for n in decls:
        parts = n.split(".")
        for k in range(len(parts)):
            by_short.setdefault(".".join(parts[k:]), []).append(n)
    for d in decls.values():
        ns = d.name.rsplit(".", 1)[0] if "." in d.name else ""
        resolved = set()
        for tok in d.refs:
            cands = by_short.get(tok, [])
            if len(cands) > 1 and ns:
                cands = [c for c in cands if c.startswith(ns + ".")] or cands
            if len(cands) == 1 and cands[0] != d.name:
                resolved.add(cands[0])
        d.refs = resolved


_PROJECT_CACHE: dict[str, tuple[tuple, Project]] = {}


def load_project(workspace: str | Path) -> Project:
    """Parse the workspace's Lean files (cached until a file changes)."""
    workspace = Path(workspace).resolve()
    root = find_lake_root(workspace)
    files = lean_files(workspace, root)
    sig = tuple((str(f), f.stat().st_mtime_ns, f.stat().st_size) for f in files if f.exists())
    hit = _PROJECT_CACHE.get(str(workspace))
    if hit and hit[0] == sig:
        return hit[1]
    decls: dict[str, Decl] = {}
    for f in files:
        try:
            rel = str(f.relative_to(workspace))
        except ValueError:
            rel = str(f)
        try:
            for d in parse_file(f, rel):
                decls.setdefault(d.name, d)
        except OSError:
            continue
    resolve_refs(decls)
    project = Project(workspace=workspace, root=root, files=files, decls=decls)
    _PROJECT_CACHE[str(workspace)] = (sig, project)
    return project


# ══════════════════════════════════════════════════════════════════════════
# Verification results and formal status
# ══════════════════════════════════════════════════════════════════════════
def load_check(workspace: str | Path) -> dict:
    """The last verification result ({} if never run)."""
    return read_json(Path(workspace) / CHECK_FILE)


def formal_status(project: Project, check: dict, name: str) -> tuple[str, str]:
    """(state, explanation) for a theorem named in an idea's `lean:` field.

    States, worst to best: missing, sorry, modulo, build-failed, axioms, stale,
    proved (no sorry in the text, not yet checked by Lean), verified.
    """
    d = project.find(name)
    if d is None:
        return "missing", f"no declaration named `{name}` in the Lean files"
    st = project.status(d.name)
    if st == "sorry":
        return "sorry", f"statement formalised in {d.file}:{d.line}; the proof is still `sorry`"
    if st == "modulo":
        deps = project.sorry_deps(d.name)
        return "modulo", f"proved modulo {len(deps)} lemma(s) with sorry: " + ", ".join(f"`{x}`" for x in deps[:5])
    # no sorry in the text: what did Lean say?
    if not check:
        return "proved", "no sorry in the text; not checked by Lean yet (press Verify)"
    checked_at = check.get("time_epoch", 0)
    mtime = max((f.stat().st_mtime for f in project.files if f.exists()), default=0)
    axioms = (check.get("axioms") or {}).get(d.name)
    if not check.get("build_ok", False):
        return "build-failed", "the last `lake build` failed, so this isn't verified"
    if axioms is None:
        return "proved", "no sorry in the text; the last check didn't cover it (press Verify)"
    bad = [a for a in axioms if a not in STANDARD_AXIOMS]
    if "sorryAx" in axioms:
        return "sorry", "Lean says it depends on `sorryAx` (a sorry somewhere below it)"
    if bad:
        return "axioms", "Lean accepts it but it relies on non-standard axioms: " + ", ".join(f"`{a}`" for a in bad)
    if mtime > checked_at:
        return "stale", "verified by Lean, but Lean files changed since (press Verify)"
    return "verified", f"checked by Lean on {check.get('time', '?')}: builds, only standard axioms"


STATE_LABELS = {
    "verified": ("✅", "verified by Lean"), "stale": ("🔄", "verified, files changed since"),
    "proved": ("🟢", "no sorry (not checked by Lean)"), "axioms": ("🟠", "uses non-standard axioms"),
    "build-failed": ("🔴", "Lean build failing"), "modulo": ("🟡", "proved modulo sorry lemmas"),
    "sorry": ("🔴", "proof is sorry"), "missing": ("⚪", "Lean name not found"), "none": ("⚪", "not formalised"),
}


# ══════════════════════════════════════════════════════════════════════════
# Verification run (CLI)
# ══════════════════════════════════════════════════════════════════════════
def module_name(path: Path, root: Path) -> str:
    return ".".join(path.relative_to(root).with_suffix("").parts)


def src_dir(root: Path) -> str:
    """The `srcDir` a lakefile sets (module names are relative to it), default '.'."""
    for name, pat in (("lakefile.toml", r'^\s*srcDir\s*=\s*"([^"]+)"'),
                      ("lakefile.lean", r'srcDir\s*:=\s*"([^"]+)"')):
        f = root / name
        if f.is_file():
            m = re.search(pat, f.read_text(encoding="utf-8", errors="replace"), re.M)
            if m:
                return m.group(1)
    return "."


def parse_diagnostics(text: str, root: Path | None = None) -> list[dict]:
    out = []
    for line in text.splitlines():
        m = DIAG_RE.match(line.strip())
        if m:
            sev = m.group("sev1") or m.group("sev2") or "error"
            out.append({"severity": sev, "file": m.group("file").lstrip("./"), "line": int(m.group("line")),
                        "col": int(m.group("col")), "message": m.group("msg").strip()})
    return out


def parse_axioms(text: str) -> dict[str, list[str]]:
    out = {m.group("name"): [a.strip() for a in m.group("ax").replace("\n", " ").split(",") if a.strip()]
           for m in AXIOMS_RE.finditer(text)}
    out.update({m.group("name"): [] for m in NO_AXIOMS_RE.finditer(text)})
    return out


def _update_job(workspace: Path, job_id: str | None, **fields) -> None:
    if not job_id:
        return
    p = workspace / "jobs" / f"{job_id}.json"
    data = read_json(p)
    data.update(fields)
    write_json(p, data)


def verify(workspace: str | Path, job_id: str | None = None, log=None) -> dict:
    """Run lake build + #print axioms; write and return the result."""
    log = log or sys.stdout
    workspace = Path(workspace).resolve()
    project = load_project(workspace)
    started = time.time()
    result = {"time": datetime.now().strftime("%Y-%m-%d %H:%M"), "time_epoch": started,
              "project": str(project.root or ""), "build_ok": False, "diagnostics": [], "axioms": {},
              "unknown": [], "note": ""}

    def say(msg: str) -> None:
        print(msg, file=log, flush=True)

    def run(cmd: list[str]) -> tuple[int, str]:
        say("$ " + " ".join(cmd))
        proc = subprocess.Popen(cmd, cwd=str(project.root), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, bufsize=1)
        lines = []
        for line in proc.stdout:  # stream to the log so the job never looks stalled
            lines.append(line)
            log.write(line)
            log.flush()
        return proc.wait(timeout=BUILD_TIMEOUT_S), "".join(lines)

    try:
        if project.root is None:
            result["note"] = "No lakefile.lean / lakefile.toml found in the workspace, so there's nothing to build."
            say(result["note"])
            return _finish(workspace, result, job_id, ok=False)
        say(f"Lean project: {project.root}")
        code, out = run(["lake", "build"])
        result["diagnostics"] = parse_diagnostics(out)
        result["build_ok"] = code == 0
        if code != 0:
            result["note"] = f"`lake build` exited with code {code}."
        theorems = [d for d in project.decls.values() if d.is_proof and "@" not in d.name]
        src = project.root / src_dir(project.root)
        modules = sorted({module_name((workspace / d.file).resolve(), src) for d in theorems
                          if (workspace / d.file).resolve().is_relative_to(src)})
        if theorems and modules:
            check_file = project.root / ".vera_axioms.lean"
            body = "".join(f"import {m}\n" for m in modules) + "\n" + "".join(
                f"#print axioms {d.name}\n" for d in theorems)
            atomic_write(check_file, body)
            try:
                _code, out = run(["lake", "env", "lean", check_file.name])
            finally:
                check_file.unlink(missing_ok=True)
            result["axioms"] = parse_axioms(out)
            result["unknown"] = [d.name for d in theorems if d.name not in result["axioms"]]
            result["diagnostics"] += [x for x in parse_diagnostics(out) if ".vera_axioms" not in x["file"]]
        return _finish(workspace, result, job_id, ok=result["build_ok"])
    except FileNotFoundError:
        result["note"] = "`lake` isn't installed or isn't on PATH (install Lean with elan)."
        say(result["note"])
        return _finish(workspace, result, job_id, ok=False)
    except Exception as exc:  # noqa: BLE001 (record any failure in the job)
        result["note"] = f"{type(exc).__name__}: {exc}"
        say(result["note"])
        return _finish(workspace, result, job_id, ok=False)


def _finish(workspace: Path, result: dict, job_id: str | None, ok: bool) -> dict:
    write_json(workspace / CHECK_FILE, result)
    _update_job(workspace, job_id, status="done" if ok else "failed",
                finished=datetime.now().isoformat(timespec="seconds"), exit_code=0 if ok else 1)
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify", help="lake build + #print axioms, results in .vera/lean_check.json")
    v.add_argument("workspace", type=Path)
    v.add_argument("--job", help="job id to mark done/failed when finished")
    s = sub.add_parser("status", help="print every theorem's status (static analysis)")
    s.add_argument("workspace", type=Path)
    args = ap.parse_args(argv)
    if args.cmd == "verify":
        res = verify(args.workspace, args.job)
        n_ok = sum(1 for ax in res["axioms"].values() if set(ax) <= STANDARD_AXIOMS)
        print(f"\nbuild {'ok' if res['build_ok'] else 'FAILED'}; {n_ok}/{len(res['axioms'])} theorems use only "
              f"standard axioms; {sum(d['severity'] == 'error' for d in res['diagnostics'])} errors")
        return 0 if res["build_ok"] else 1
    project = load_project(args.workspace)
    check = load_check(args.workspace)
    for d in sorted(project.decls.values(), key=lambda d: (d.file, d.line)):
        if d.is_proof:
            st, why = formal_status(project, check, d.name)
            print(f"{STATE_LABELS[st][0]} {d.name:50s} {d.file}:{d.line}  {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
