"""Tests for lean.py (python -m pytest tests). Lean itself isn't needed: a stand-in
`lake` prints Lean's output format."""

from __future__ import annotations

import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import lean  # noqa: E402

COLLATZ = '''import Proofs.Basic

namespace Collatz

/-- One Collatz step. Not a sorry: this docstring says sorry. -/
def step (n : Nat) : Nat := if n % 2 = 0 then n / 2 else 3 * n + 1

def iter : Nat → Nat → Nat
  | 0, n => n
  | k + 1, n => iter k (step n)

/-- The Collatz conjecture, still open. -/
theorem conjecture (n : Nat) (h : 0 < n) : ∃ k, iter k n = 1 := by
  sorry

@[simp] theorem step_even (n : Nat) (h : n % 2 = 0) : step n = n / 2 := by
  simp [step, h]

lemma helper (n : Nat) : step (2 * n) = n := by
  -- sorry in a comment does not count
  sorry

theorem uses_helper (n : Nat) : step (2 * (n + 1)) = n + 1 := helper (n + 1)

noncomputable section
def noisy : Nat := 3
end

end Collatz

theorem top_level : 1 + 1 = 2 := rfl
example : 2 + 2 = 4 := by decide
'''


@pytest.fixture()
def ws(tmp_path):
    root = tmp_path / "proofs"
    (root / "Proofs").mkdir(parents=True)
    (root / "lakefile.toml").write_text('name = "proofs"\n[[lean_lib]]\nname = "Proofs"\n')
    (root / "lean-toolchain").write_text("leanprover/lean4:v4.22.0\n")
    (root / "Proofs" / "Basic.lean").write_text("theorem basic_fact : True := trivial\n")
    (root / "Proofs" / "Collatz.lean").write_text(COLLATZ)
    (root / ".lake" / "packages" / "x").mkdir(parents=True)
    (root / ".lake" / "packages" / "x" / "Ignored.lean").write_text("theorem ignored : True := sorry\n")
    return tmp_path


def test_static_analysis(ws):
    p = lean.load_project(ws)
    assert p.root == ws / "proofs"
    names = set(p.decls)
    assert {"Collatz.step", "Collatz.iter", "Collatz.conjecture", "Collatz.step_even", "Collatz.helper",
            "Collatz.uses_helper", "Collatz.noisy", "top_level", "basic_fact"} <= names
    assert "ignored" not in names  # .lake is skipped
    assert p.status("Collatz.conjecture") == "sorry"
    assert p.status("Collatz.step_even") == "proved"
    assert p.status("Collatz.helper") == "sorry"
    assert p.status("Collatz.uses_helper") == "modulo"
    assert p.sorry_deps("Collatz.uses_helper") == ["Collatz.helper"]
    assert p.status("top_level") == "proved"
    assert p.find("uses_helper").name == "Collatz.uses_helper"
    assert p.find("Collatz.conjecture").line == 13
    assert "Collatz.step" in p.decls["Collatz.iter"].refs


def test_formal_status_without_and_with_check(ws):
    p = lean.load_project(ws)
    assert lean.formal_status(p, {}, "nope")[0] == "missing"
    assert lean.formal_status(p, {}, "conjecture")[0] == "sorry"
    assert lean.formal_status(p, {}, "uses_helper")[0] == "modulo"
    assert lean.formal_status(p, {}, "step_even")[0] == "proved"
    later = time.time() + 60
    check = {"build_ok": True, "time_epoch": later, "time": "now",
             "axioms": {"Collatz.step_even": ["propext"], "top_level": [],
                        "Collatz.tricky": ["Lean.ofReduceBool"]}}
    assert lean.formal_status(p, check, "step_even")[0] == "verified"
    assert lean.formal_status(p, check, "top_level")[0] == "verified"
    assert lean.formal_status(p, dict(check, time_epoch=0), "step_even")[0] == "stale"
    assert lean.formal_status(p, dict(check, build_ok=False), "step_even")[0] == "build-failed"


def test_parsers():
    out = ("warning: Proofs/Collatz.lean:14:8: declaration uses 'sorry'\n"
           "error: ./Proofs/Bad.lean:3:2: unknown identifier 'foo'\n"
           "Proofs/Other.lean:1:0: error: unexpected token\n"
           "'Collatz.step_even' depends on axioms: [propext,\n Classical.choice]\n"
           "'top_level' does not depend on any axioms\n"
           "'Collatz.conjecture' depends on axioms: [sorryAx]\n")
    diags = lean.parse_diagnostics(out)
    assert [(d["severity"], d["file"], d["line"]) for d in diags] == [
        ("warning", "Proofs/Collatz.lean", 14), ("error", "Proofs/Bad.lean", 3), ("error", "Proofs/Other.lean", 1)]
    ax = lean.parse_axioms(out)
    assert ax == {"Collatz.step_even": ["propext", "Classical.choice"], "top_level": [],
                  "Collatz.conjecture": ["sorryAx"]}


def fake_lake(bin_dir: Path, build_code: int = 0) -> None:
    """A stand-in for Lake: `lake build` and `lake env lean FILE` with Lean's output format."""
    script = bin_dir / "lake"
    script.write_text(f'''#!{sys.executable}
import re, sys
args = sys.argv[1:]
if args == ["build"]:
    print("Build completed successfully." if {build_code} == 0 else "error: Proofs/Collatz.lean:3:0: boom")
    print("warning: Proofs/Collatz.lean:14:8: declaration uses 'sorry'")
    sys.exit({build_code})
if args[:2] == ["env", "lean"]:
    for name in re.findall(r"#print axioms (\\S+)", open(args[2]).read()):
        if name in ("Collatz.conjecture", "Collatz.helper", "Collatz.uses_helper"):
            print(f"'{{name}}' depends on axioms: [sorryAx]")
        else:
            print(f"'{{name}}' depends on axioms: [propext]")
    print("imports:", re.findall(r"^import (\\S+)", open(args[2]).read(), re.M))
''')
    script.chmod(script.stat().st_mode | stat.S_IEXEC)


def test_verify_with_fake_lake(ws, tmp_path, monkeypatch, capsys):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_lake(bin_dir)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    (ws / "jobs").mkdir()
    (ws / "jobs" / "lean-verify-1.json").write_text(json.dumps({"id": "lean-verify-1", "status": "running"}))
    res = lean.verify(ws, job_id="lean-verify-1")
    out = capsys.readouterr().out
    assert res["build_ok"] is True
    assert "imports: ['Proofs.Basic', 'Proofs.Collatz']" in out
    assert res["axioms"]["Collatz.step_even"] == ["propext"]
    assert res["axioms"]["Collatz.conjecture"] == ["sorryAx"]
    assert res["unknown"] == []
    assert not (ws / "proofs" / ".vera_axioms.lean").exists()
    saved = lean.load_check(ws)
    assert saved["build_ok"] is True and "Collatz.top_level" not in saved["axioms"]
    job = json.loads((ws / "jobs" / "lean-verify-1.json").read_text())
    assert job["status"] == "done" and job["exit_code"] == 0
    p = lean.load_project(ws)
    assert lean.formal_status(p, saved, "step_even")[0] == "verified"
    assert lean.formal_status(p, saved, "conjecture")[0] == "sorry"


def test_verify_reports_missing_lake_and_failed_build(ws, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    res = lean.verify(ws, log=open(os.devnull, "w"))
    assert res["build_ok"] is False and "isn't installed" in res["note"]
    bin_dir = tmp_path / "bin2"
    bin_dir.mkdir()
    fake_lake(bin_dir, build_code=1)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    res = lean.verify(ws, log=open(os.devnull, "w"))
    assert res["build_ok"] is False and any(d["severity"] == "error" for d in res["diagnostics"])


def test_no_lake_project_falls_back_to_proofs_dir(tmp_path):
    (tmp_path / "proofs").mkdir()
    (tmp_path / "proofs" / "a.lean").write_text("theorem a : True := by\n  sorry\n")
    p = lean.load_project(tmp_path)
    assert p.root is None and p.status("a") == "sorry"
    assert lean.verify(tmp_path, log=open(os.devnull, "w"))["note"].startswith("No lakefile")
