"""Tests for workspace.py (run from the dashboard folder: python -m pytest tests)."""

from __future__ import annotations

import json
import os
import random
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import seed_demo  # noqa: E402
import workspace as wsm  # noqa: E402
from workspace import Workspace  # noqa: E402


# ── frontmatter ──────────────────────────────────────────────────────────
def test_parse_frontmatter_shapes():
    text = (
        "---\n"
        'title: "Colon: inside quotes"\n'
        "status: Testing   # trailing comment\n"
        "tags: [a, 'b c', d]\n"
        "reviewers:\n  - gpt\n  - gemini\n"
        "target: [[some-idea]]\n"
        "---\n\nBody [[link-one]] and [[link-two|Label]].\n"
    )
    meta, body = wsm.parse_frontmatter(text)
    assert meta["title"] == "Colon: inside quotes"
    assert meta["status"] == "Testing"
    assert meta["tags"] == ["a", "b c", "d"]
    assert meta["reviewers"] == ["gpt", "gemini"]
    assert meta["target"] == "[[some-idea]]"
    assert body.startswith("Body")
    assert wsm.wikilinks(body) == ["link-one", "link-two"]


def test_no_frontmatter():
    meta, body = wsm.parse_frontmatter("# Just a heading\n")
    assert meta == {} and body == "# Just a heading\n"


def test_set_frontmatter_field_changes_only_that_line(tmp_path):
    p = tmp_path / "idea.md"
    original = "---\r\ntitle: X\r\nstatus: proposed\r\ntags: [a]\r\n---\r\n\r\nBody stays.\r\n"
    p.write_bytes(original.encode())
    wsm.set_frontmatter_field(p, "status", "testing")
    assert p.read_bytes().decode() == original.replace("status: proposed", "status: testing")


def test_set_frontmatter_field_adds_missing_key_and_block(tmp_path):
    p = tmp_path / "a.md"
    p.write_text("---\ntitle: X\n---\nbody\n")
    wsm.set_frontmatter_field(p, "status", "parked")
    assert p.read_text() == "---\ntitle: X\nstatus: parked\n---\nbody\n"
    q = tmp_path / "b.md"
    q.write_text("no frontmatter\n")
    wsm.set_frontmatter_field(q, "status", "a: b")
    assert q.read_text() == '---\nstatus: "a: b"\n---\nno frontmatter\n'


def test_set_frontmatter_field_follows_symlink(tmp_path):
    real = tmp_path / "real.md"
    real.write_text("---\nstatus: proposed\n---\n")
    link = tmp_path / "link.md"
    try:
        link.symlink_to(real.name)
    except OSError:
        pytest.skip("symlinks not available")
    wsm.set_frontmatter_field(link, "status", "testing")
    assert link.is_symlink()
    assert "status: testing" in real.read_text()


# ── notebook ─────────────────────────────────────────────────────────────
def test_parse_notebook():
    text = (
        "# Notebook\n\npreamble ignored\n\n"
        "## 2026-11-27 10:00 · Claude · plan\n\nDo [[x]].\n\n"
        "```\n## 2026-11-27 11:00 · fake · heading-in-code\n```\n\n"
        "## 2026-11-27T12:30:00Z | gpt | result\n\nDone.\n"
    )
    entries = wsm.parse_notebook(text)
    assert [(e.model, e.kind) for e in entries] == [("claude", "plan"), ("gpt", "result")]
    assert entries[0].links == ["x"]
    assert "heading-in-code" in entries[0].body  # stays inside the first entry
    assert entries[0].time == datetime(2026, 11, 27, 10, 0)
    assert entries[1].time is not None and entries[1].line == 13


def test_add_notebook_entry_appends_cleanly(tmp_path):
    ws = Workspace(tmp_path)
    (tmp_path / "notebook.md").write_text("## 2026-01-01 00:00 · gpt · note\n\nno trailing newline")
    ws.add_notebook_entry("me", "decision · odd", "Hello [[a]]")
    entries = wsm.parse_notebook((tmp_path / "notebook.md").read_text())
    assert entries[-1].model == "me" and entries[-1].kind == "decision odd"
    assert entries[-1].body == "Hello [[a]]"
    assert entries[0].body == "no trailing newline"


# ── times ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("value", ["2026-11-28 14:03", "2026-11-28T14:03:00", "2026-11-28T14:03:00Z",
                                   "2026-11-28T14:03:00+0100", "2026-11-28", 1764338580, "1764338580000"])
def test_parse_time_accepts_common_formats(value):
    assert isinstance(wsm.parse_time(value), datetime)


def test_parse_time_rejects_junk():
    assert wsm.parse_time("soon") is None and wsm.parse_time(None) is None


# ── proofs ───────────────────────────────────────────────────────────────
def test_lean_hole_counting_ignores_comments_and_strings(tmp_path):
    src = (
        "-- sorry in a line comment\n"
        "/- block /- nested sorry -/ still comment admit -/\n"
        'def s := "sorry in a string"\n'
        "theorem t : True := by\n  sorry\n"
        "lemma u : True := by admit\n"
        "def sorryNot := 1\n"
    )
    p = tmp_path / "proofs" / "x.lean"
    p.parent.mkdir()
    p.write_text(src)
    pf = Workspace(tmp_path).proofs[0]
    assert pf.counts == {"sorry": 1, "admit": 1}
    assert [h[0] for h in pf.holes] == [5, 6]


def test_tex_hole_counting(tmp_path):
    src = "\\newcommand{\\sorry}{[sorry]}\n% sorry in comment\nProof: \\sorry\n50\\% done, admit it\n"
    p = tmp_path / "proofs" / "b.tex"
    p.parent.mkdir()
    p.write_text(src)
    assert Workspace(tmp_path).proofs[0].counts == {"sorry": 1, "admit": 1}


# ── jobs ─────────────────────────────────────────────────────────────────
def test_job_health_and_stall(tmp_path):
    (tmp_path / "jobs").mkdir()
    (tmp_path / "logs").mkdir()
    log = tmp_path / "logs" / "a.log"
    log.write_text("step 1\n")
    old = time.time() - 3600
    os.utime(log, (old, old))
    for jid, status in (("a", "running"), ("b", "Failed"), ("c", "completed"), ("d", "weird")):
        (tmp_path / "jobs" / f"{jid}.json").write_text(json.dumps(
            {"cmd": ["python", "x.py"], "status": status, "agent": "GPT", "log": "logs/a.log",
             "started": "2026-11-28T10:00:00"}))
    jobs = {j.id: j for j in Workspace(tmp_path).jobs}
    assert jobs["a"].cmd == "python x.py" and jobs["a"].agent == "gpt"
    assert jobs["a"].health(stall_seconds=600) == "stalled"
    assert jobs["a"].health(stall_seconds=7200) == "running"
    assert jobs["b"].state == "failed" and jobs["c"].state == "done" and jobs["d"].state == "weird"


def test_bad_job_file_becomes_warning(tmp_path):
    (tmp_path / "jobs").mkdir()
    (tmp_path / "jobs" / "bad.json").write_text("{not json")
    ws = Workspace(tmp_path)
    assert ws.jobs == [] and len(ws.warnings) == 1


# ── jsonl ────────────────────────────────────────────────────────────────
def test_read_jsonl_incremental_partial_and_rewrite(tmp_path):
    p = tmp_path / "m.jsonl"
    p.write_text('{"step": 1}\n{"step": 2}\n{"ste')
    rows, bad = wsm.read_jsonl(p)
    assert [r["step"] for r in rows] == [1, 2] and bad == 0
    with open(p, "a") as fh:
        fh.write('p": 3}\nnot json\n')
    rows, bad = wsm.read_jsonl(p)
    assert [r["step"] for r in rows] == [1, 2, 3] and bad == 1
    p.write_text('{"step": 9}\n')  # rewritten with different content
    rows, _ = wsm.read_jsonl(p)
    assert [r["step"] for r in rows] == [9]


# ── whole workspace (built by seed_demo) ─────────────────────────────────
@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    root = tmp_path_factory.mktemp("ws")
    seed_demo.seed(root, random.Random(1))
    return Workspace(root)


def test_demo_counts(demo):
    assert len(demo.ideas) == len(seed_demo.IDEAS)
    assert len(demo.reviews) == len(seed_demo.REVIEWS)
    assert len(demo.notebook) == len(seed_demo.NOTEBOOK)
    assert len(demo.results_frame) == 24
    assert {"metrics.val_acc", "config.lr"} <= set(demo.results_frame.columns)
    assert demo.warnings == []


def test_demo_linking(demo):
    assert demo.resolve("[[ece-metric-bug]]") == ("idea", "ece-metric-bug")
    assert demo.resolve("Mixup helps small MLPs generalise") == ("idea", "mixup-small-mlp")
    assert demo.resolve("interpolation") == ("proof", "Proofs/Interpolation.lean")
    assert demo.resolve("ideas/adam-eps.md") == ("idea", "adam-eps")
    assert demo.resolve("nope") is None
    review = next(r for r in demo.reviews if r.id == "ece-metric-bug--claude")
    assert demo.review_target(review) == "ece-metric-bug"  # target written as [[...]]
    kinds = {b["kind"] for b in demo.backlinks("idea", "label-smoothing-calibration")}
    assert kinds == {"idea", "notebook"}
    assert len(demo.runs_for("label-smoothing-calibration")) == 6


def test_demo_jobs_and_curves(demo):
    health = {j.id: j.health(600) for j in demo.jobs}
    assert health["j-r027"] == "stalled" and health["j-r028"] == "failed"
    assert health["j-r025"] == "running" and health["j-r029"] == "queued"
    curve = demo.curve("r025")
    assert not curve.empty and {"step", "val_acc"} <= set(curve.columns)


def test_demo_search_activity_usage_rules(demo):
    hits = demo.search("OutOfMemoryError")
    assert any(h.kind == "job" and h.ref == "j-r028" for h in hits)
    with pytest.raises(ValueError):
        demo.search("(", regex=True)
    assert demo.activity(10)
    usage = demo.usage_frame
    assert set(usage["model"]) == {"claude", "gpt", "gemini"} and usage["cost_usd"].sum() > 0
    text, aliases = demo.rules()
    assert "Shared rules" in text
    assert [(a, s) for a, s, _ in aliases] == [("CLAUDE.md", "ok"), ("GEMINI.md", "ok"), ("GPT.md", "ok")]


def test_create_idea_never_overwrites(tmp_path):
    ws = Workspace(tmp_path)
    a = ws.create_idea("Same title", "one", ["x", "y"])
    b = ws.create_idea("Same title", "two")
    assert a.name == "same-title.md" and b.name == "same-title-2.md"
    idea = Workspace(tmp_path).idea_by_id["same-title"]
    assert idea.status == "proposed" and idea.proposed_by == "me" and idea.tags == ["x", "y"]
