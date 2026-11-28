"""
setup_agents.py: tell all three models how the dashboard reads the workspace.

    python setup_agents.py ~/research             # make the changes
    python setup_agents.py ~/research --dry-run   # only show what would change

It does two things in the workspace:

1. Adds (or updates) a "Working with the dashboard" section in AGENTS.md,
   between marker comments. The text comes from agent_rules.md next to this
   script; edit that file and re-run to change it. The rest of AGENTS.md is
   left as it is.
2. Makes CLAUDE.md, GEMINI.md and GPT.md links to AGENTS.md, so each model
   reads the same rules: Claude Code reads CLAUDE.md, Gemini CLI reads
   GEMINI.md, and Codex reads AGENTS.md itself (GPT.md is there for any other
   GPT tool you point at it). Where symlinks aren't allowed (Windows without
   developer mode) it writes a one-line file that imports AGENTS.md instead.

3. Copies the research skills (skills/<name>/SKILL.md next to this script) into
   the workspace's skills/ folder, links .claude/skills to it so Claude Code
   loads them natively, and lists them in the AGENTS.md section so Codex and
   Gemini read them too. A skill you edited in the workspace is never
   overwritten; unchanged ones are updated when the originals change.

It never overwrites a file that has its own content; it tells you instead.
Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

RULES_FILE = "AGENTS.md"
START = "<!-- vera:start -->"
END = "<!-- vera:end -->"
# Markers used by earlier versions; a section between these is replaced by the current one.
LEGACY_MARKERS = [("<!-- verum:start -->", "<!-- verum:end -->"),
                  ("<!-- research-dashboard:start -->", "<!-- research-dashboard:end -->")]
NOTE = ("<!-- Managed by Vera (setup_agents.py): edit agent_rules.md in Vera and re-run it, "
        "rather than editing here. -->")
SECTION_SOURCE = Path(__file__).resolve().with_name("agent_rules.md")
# instruction file -> (model, name it uses in the workspace)
LINKS = {"CLAUDE.md": ("Claude", "claude"), "GEMINI.md": ("Gemini", "gemini"), "GPT.md": ("GPT", "gpt")}
IMPORT_LINE = "@AGENTS.md"  # Claude Code and Gemini CLI both inline files referenced like this
SKILLS_SOURCE = Path(__file__).resolve().with_name("skills")
SKILLS_DIR = "skills"                   # in the workspace
SKILLS_MANIFEST = ".installed.json"     # hashes of what was installed, to spot local edits


# ── skills ───────────────────────────────────────────────────────────────
def skill_list(source: Path | None = None) -> list[dict]:
    """[{name, description, dir}] from each skills/<name>/SKILL.md frontmatter."""
    out = []
    for f in sorted((source or SKILLS_SOURCE).glob("*/SKILL.md")):
        meta, lines = {}, f.read_text(encoding="utf-8").splitlines()
        if lines and lines[0].strip() == "---":
            for line in lines[1:]:
                if line.strip() == "---":
                    break
                if ":" in line:
                    k, v = line.split(":", 1)
                    v = v.strip()
                    if len(v) >= 2 and v[0] == v[-1] == '"':  # YAML double-quoted string
                        v = v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
                    meta[k.strip()] = v
        out.append({"name": meta.get("name", f.parent.name), "description": meta.get("description", ""),
                    "dir": f.parent})
    return out


def _tree_hash(d: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(p for p in d.rglob("*") if p.is_file()):
        h.update(str(f.relative_to(d)).encode())
        h.update(f.read_bytes())
    return h.hexdigest()


def skill_states(root: Path) -> list[tuple[str, str]]:
    """[(name, state)] with state 'current', 'outdated' (unchanged here, newer original),
    'edited' (changed in the workspace: left alone) or 'missing'."""
    root = Path(root)
    manifest = _read_manifest(root)
    out = []
    for sk in skill_list():
        dest = root / SKILLS_DIR / sk["name"]
        if not dest.is_dir():
            out.append((sk["name"], "missing"))
            continue
        here, src = _tree_hash(dest), _tree_hash(sk["dir"])
        if here == src:
            out.append((sk["name"], "current"))
        elif manifest.get(sk["name"]) == here:
            out.append((sk["name"], "outdated"))
        else:
            out.append((sk["name"], "edited"))
    return out


def _read_manifest(root: Path) -> dict:
    try:
        return json.loads((Path(root) / SKILLS_DIR / SKILLS_MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _link_or_copy(target_rel: str, link: Path, source_dir: Path) -> str:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(target_rel, link, target_is_directory=True)
        return "linked"
    except (OSError, NotImplementedError):
        shutil.copytree(source_dir, link, dirs_exist_ok=True)
        return "copied (symlinks not allowed here)"


def install_skills(root: Path, dry_run: bool = False) -> list[str]:
    root = Path(root)
    report, manifest = [], _read_manifest(root)
    states = dict(skill_states(root))
    for sk in skill_list():
        name, dest = sk["name"], root / SKILLS_DIR / sk["name"]
        state = states[name]
        if state == "current":
            continue
        if state == "edited":
            report.append(f"skills/{name}: left alone, it was edited in the workspace")
            continue
        report.append(f"skills/{name}: " + ("would " if dry_run else "") +
                      ("install" if state == "missing" else "update") + ("" if dry_run else "d"))
        if not dry_run:
            shutil.copytree(sk["dir"], dest, dirs_exist_ok=True)
            manifest[name] = _tree_hash(dest)
    if not dry_run and manifest:
        (root / SKILLS_DIR).mkdir(exist_ok=True)
        (root / SKILLS_DIR / SKILLS_MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if not report:
        report.append(f"skills: all {len(states)} up to date")
    # Claude Code loads project skills from .claude/skills/<name>/SKILL.md
    claude = root / ".claude" / "skills"
    if claude.is_symlink() or not claude.exists():
        if claude.is_symlink() and claude.resolve() == (root / SKILLS_DIR).resolve():
            pass
        elif not claude.exists() and not claude.is_symlink():
            report.append(".claude/skills: " + ("would link to skills/" if dry_run else
                                                _link_or_copy(f"../{SKILLS_DIR}", claude, root / SKILLS_DIR)))
    else:  # a real folder with the user's own skills: add ours beside them
        for sk in skill_list():
            if not (claude / sk["name"]).exists():
                report.append(f".claude/skills/{sk['name']}: " + ("would link" if dry_run else _link_or_copy(
                    f"../../{SKILLS_DIR}/{sk['name']}", claude / sk["name"], root / SKILLS_DIR / sk["name"])))
    return report


def skills_index() -> str:
    rows = "\n".join(f"| `{sk['name']}` | {sk['description']} |" for sk in skill_list())
    return ("### Skills\n\n"
            "Playbooks for doing this research well. Before starting a task of one of these kinds, "
            "read `skills/<name>/SKILL.md` and follow it. (Claude Code also loads them by itself from "
            "`.claude/skills`.)\n\n| Skill | Use it when |\n|---|---|\n" + rows)


def section_text() -> str:
    body = SECTION_SOURCE.read_text(encoding="utf-8").strip()
    if skill_list():
        body += "\n\n" + skills_index()
    return f"{START}\n{NOTE}\n\n{body}\n\n{END}"


def section_state(agents_text: str) -> str:
    """'current', 'outdated' or 'missing' for the dashboard section in AGENTS.md."""
    span = _section_span(agents_text)
    if span is None:
        return "missing"
    return "current" if agents_text[span[0]:span[1]] == section_text() else "outdated"


def _section_span(text: str) -> tuple[int, int] | None:
    """(start, end) of the managed section, current or older markers."""
    for start_mark, end_mark in [(START, END), *LEGACY_MARKERS]:
        a, b = text.find(start_mark), text.find(end_mark)
        if a >= 0 and b > a:
            return a, b + len(end_mark)
    return None


def link_state(root: Path, name: str) -> tuple[str, str]:
    """('ok' | 'missing' | 'differs', description) for an instruction file."""
    main, path = root / RULES_FILE, root / name
    if path.is_symlink():
        target = os.readlink(path)
        if main.exists() and path.resolve() == main.resolve():
            return "ok", f"link to {target}"
        return "differs", f"link to {target}, not to {RULES_FILE}"
    if path.is_file():
        text = path.read_text(encoding="utf-8", errors="replace")
        if main.is_file() and text == main.read_text(encoding="utf-8", errors="replace"):
            return "ok", f"identical copy of {RULES_FILE}"
        if any(line.strip() == IMPORT_LINE for line in text.splitlines()):
            return "ok", f"imports {RULES_FILE}"
        return "differs", f"has its own content and doesn't import {RULES_FILE}"
    return "missing", "missing"


def _write(path: Path, text: str) -> None:
    path = path.resolve()  # follow symlinks: write the target, keep the link
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _stub(model: str, name: str) -> str:
    return (f"# Instructions for {model}\n\n"
            f"Your name in this workspace is `{name}`. The shared rules are in {RULES_FILE}, "
            f"imported below. If your tool didn't load them, read {RULES_FILE} now.\n\n"
            f"{IMPORT_LINE}\n")


def apply(root: str | Path, dry_run: bool = False) -> list[str]:
    """Make the changes (or, with dry_run, describe them). Returns one line per file."""
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"workspace not found: {root}")
    report = []
    def verb(present: str, past: str) -> str:
        return f"would {present}" if dry_run else past

    main = root / RULES_FILE
    section = section_text()
    if not main.exists():
        new = f"# Shared rules for all agents\n\n{section}\n"
        report.append(f"{RULES_FILE}: {verb('create it with the dashboard section', 'created it with the dashboard section')}")
    else:
        old = main.read_text(encoding="utf-8")
        state = section_state(old)
        if state == "current":
            new = None
            report.append(f"{RULES_FILE}: dashboard section already up to date")
        elif state == "outdated":
            start, end = _section_span(old)
            new = old[:start] + section + old[end:]
            report.append(f"{RULES_FILE}: {verb('update the dashboard section', 'updated the dashboard section')}")
        else:
            new = old.rstrip("\n") + "\n\n" + section + "\n"
            report.append(f"{RULES_FILE}: {verb('add the dashboard section at the end', 'added the dashboard section at the end')}")
    if new is not None and not dry_run:
        _write(main, new)

    for name, (model, who) in LINKS.items():
        state, desc = link_state(root, name)
        if state == "ok":
            report.append(f"{name}: already fine ({desc})")
        elif state == "differs":
            report.append(f"{name}: left alone, it {desc}. Add a line `{IMPORT_LINE}` to it, "
                          f"or delete it and run this again.")
        elif dry_run:
            report.append(f"{name}: would link to {RULES_FILE}")
        else:
            try:
                os.symlink(RULES_FILE, root / name)
                report.append(f"{name}: linked to {RULES_FILE}")
            except (OSError, NotImplementedError):
                (root / name).write_text(_stub(model, who), encoding="utf-8")
                report.append(f"{name}: symlinks not allowed here, wrote a file that imports {RULES_FILE}")
    report += install_skills(root, dry_run)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("workspace", type=Path, help="path to the research workspace")
    ap.add_argument("--dry-run", action="store_true", help="show what would change without writing")
    args = ap.parse_args(argv)
    try:
        for line in apply(args.workspace, dry_run=args.dry_run):
            print(line)
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
