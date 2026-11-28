"""Smoke test: the dashboard's first page renders against the demo workspace without errors."""

from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import seed_demo  # noqa: E402

APP = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture()
def demo(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    seed_demo.seed(root, random.Random(3))
    monkeypatch.setenv("RESEARCH_WORKSPACE", str(root))
    return root


def test_overview_renders(demo):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["live"] = False
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert [t.value for t in at.title] == ["Overview"]
    text = " ".join(m.value for m in at.markdown)
    assert "Needs me" in text and "claims a counterexample" in text  # the demo's inbox


def test_approve_from_inbox_edits_the_file(demo):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(APP), default_timeout=60)
    at.session_state["live"] = False
    at.run()
    approve = [b for b in at.button if b.label == "Approve"]
    assert approve
    approve[0].click().run()
    assert not at.exception
    statuses = [p.read_text() for p in (demo / "ideas").glob("*.md")]
    assert sum("status: testing" in s for s in statuses) >= 1
    assert "· me · decision" in (demo / "notebook.md").read_text()
