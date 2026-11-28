"""Tests for setup_agents.py (python -m pytest tests)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import setup_agents as sa  # noqa: E402


def snapshot(root: Path) -> dict:
    out = {}
    for p in sorted(root.rglob("*")):
        rel = str(p.relative_to(root))
        if p.is_symlink():
            out[rel] = ("link", os.readlink(p))
        elif p.is_file():
            out[rel] = ("file", p.read_text())
    return out


def test_adds_section_and_links_once(tmp_path):
    (tmp_path / "AGENTS.md").write_text("# Our rules\n\nBe careful.\n")
    os.symlink("AGENTS.md", tmp_path / "CLAUDE.md")
    report = sa.apply(tmp_path)
    text = (tmp_path / "AGENTS.md").read_text()
    assert text.startswith("# Our rules\n\nBe careful.\n\n" + sa.START)
    assert text.rstrip().endswith(sa.END)
    assert "### Your name" in text and sa.section_state(text) == "current"
    for name in ("GEMINI.md", "GPT.md"):
        assert (tmp_path / name).is_symlink() and os.readlink(tmp_path / name) == "AGENTS.md"
    assert any("CLAUDE.md: already fine" in line for line in report)
    before = snapshot(tmp_path)
    second = sa.apply(tmp_path)  # running again changes nothing
    assert snapshot(tmp_path) == before
    assert all("already" in line or "up to date" in line for line in second)


def test_updates_outdated_section_in_place(tmp_path):
    old = f"top\n\n{sa.START}\nold text\n{sa.END}\n\nbottom\n"
    (tmp_path / "AGENTS.md").write_text(old)
    assert sa.section_state(old) == "outdated"
    sa.apply(tmp_path)
    text = (tmp_path / "AGENTS.md").read_text()
    assert text.startswith("top\n\n" + sa.START) and text.endswith(sa.END + "\n\nbottom\n")
    assert "old text" not in text and text.count(sa.START) == 1


def test_never_overwrites_own_content(tmp_path):
    (tmp_path / "AGENTS.md").write_text("rules\n")
    (tmp_path / "GEMINI.md").write_text("my own gemini notes\n")
    (tmp_path / "GPT.md").write_text("gpt notes\n\n@AGENTS.md\n")
    report = sa.apply(tmp_path)
    assert (tmp_path / "GEMINI.md").read_text() == "my own gemini notes\n"
    assert any(line.startswith("GEMINI.md: left alone") for line in report)
    assert sa.link_state(tmp_path, "GPT.md")[0] == "ok"  # imports AGENTS.md
    assert sa.link_state(tmp_path, "GEMINI.md")[0] == "differs"


def test_dry_run_writes_nothing(tmp_path):
    (tmp_path / "AGENTS.md").write_text("rules\n")
    before = snapshot(tmp_path)
    report = sa.apply(tmp_path, dry_run=True)
    assert snapshot(tmp_path) == before
    assert all("would" in line for line in report)


def test_creates_agents_md_and_falls_back_without_symlinks(tmp_path, monkeypatch):
    def no_symlinks(*_args, **_kwargs):
        raise OSError("symlinks not permitted")

    monkeypatch.setattr(os, "symlink", no_symlinks)
    sa.apply(tmp_path)
    assert sa.section_state((tmp_path / "AGENTS.md").read_text()) == "current"
    gemini = (tmp_path / "GEMINI.md").read_text()
    assert "`gemini`" in gemini and "@AGENTS.md" in gemini
    assert all(sa.link_state(tmp_path, n)[0] == "ok" for n in sa.LINKS)


def test_missing_workspace(tmp_path):
    with pytest.raises(FileNotFoundError):
        sa.apply(tmp_path / "nope")


def test_installs_skills_links_claude_and_indexes_them(tmp_path):
    (tmp_path / "AGENTS.md").write_text("rules\n")
    sa.apply(tmp_path)
    names = [sk["name"] for sk in sa.skill_list()]
    assert len(names) == 11
    for n in names:
        assert (tmp_path / "skills" / n / "SKILL.md").is_file()
    claude = tmp_path / ".claude" / "skills"
    assert claude.is_symlink() and os.readlink(claude) == "../skills"
    assert (claude / "lean-formalisation" / "SKILL.md").is_file()
    text = (tmp_path / "AGENTS.md").read_text()
    assert "### Skills" in text and all(f"`{n}`" in text for n in names)
    assert dict(sa.skill_states(tmp_path)) == {n: "current" for n in names}


def test_updates_unchanged_skills_but_keeps_edited_ones(tmp_path, monkeypatch):
    import shutil
    src = tmp_path / "src_skills"
    shutil.copytree(sa.SKILLS_SOURCE, src)
    monkeypatch.setattr(sa, "SKILLS_SOURCE", src)
    ws = tmp_path / "ws"
    ws.mkdir()
    sa.apply(ws)
    # the original of one skill changes; the workspace copy of another is edited by the user
    (src / "writing-up" / "SKILL.md").write_text((src / "writing-up" / "SKILL.md").read_text() + "\nNew tip.\n")
    edited = ws / "skills" / "proof-review" / "SKILL.md"
    edited.write_text(edited.read_text() + "\nOur house rule.\n")
    states = dict(sa.skill_states(ws))
    assert states["writing-up"] == "outdated" and states["proof-review"] == "edited"
    report = sa.apply(ws)
    assert "skills/writing-up: updated" in report
    assert any(line.startswith("skills/proof-review: left alone") for line in report)
    assert "New tip." in (ws / "skills" / "writing-up" / "SKILL.md").read_text()
    assert "Our house rule." in edited.read_text()
    # the AGENTS.md section is refreshed too when the skills list changes
    assert sa.section_state((ws / "AGENTS.md").read_text()) == "current"


def test_existing_claude_skills_folder_is_kept(tmp_path):
    own = tmp_path / ".claude" / "skills" / "my-skill"
    own.mkdir(parents=True)
    (own / "SKILL.md").write_text("---\nname: my-skill\ndescription: mine\n---\n")
    sa.apply(tmp_path)
    assert (own / "SKILL.md").read_text().startswith("---\nname: my-skill")
    linked = tmp_path / ".claude" / "skills" / "research-loop"
    assert linked.is_symlink() and (linked / "SKILL.md").is_file()


def test_section_with_old_markers_is_upgraded(tmp_path):
    old_start, old_end = sa.LEGACY_MARKERS[0]
    (tmp_path / "AGENTS.md").write_text(f"top\n\n{old_start}\nold text\n{old_end}\n\nbottom\n")
    assert sa.section_state((tmp_path / "AGENTS.md").read_text()) == "outdated"
    sa.apply(tmp_path)
    text = (tmp_path / "AGENTS.md").read_text()
    assert old_start not in text and text.count(sa.START) == 1
    assert text.startswith("top\n\n" + sa.START) and text.endswith(sa.END + "\n\nbottom\n")
