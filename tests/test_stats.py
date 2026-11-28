"""Tests for stats.py (python -m pytest tests)."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import stats  # noqa: E402


@pytest.mark.parametrize("df,expected", [(1, 12.706), (2, 4.303), (5, 2.571), (10, 2.228), (30, 2.042), (1000, 1.962)])
def test_t_quantiles_match_tables(df, expected):
    assert stats.t_ppf(0.975, df) == pytest.approx(expected, abs=2e-3)


def test_mean_ci_and_welch():
    ci = stats.mean_ci([1.0, 2.0, 3.0])
    assert ci["mean"] == 2 and ci["std"] == 1
    assert ci["low"] == pytest.approx(2 - 4.303 / math.sqrt(3), abs=1e-3)
    assert math.isnan(stats.mean_ci([5.0])["low"])
    same = stats.welch([0.98, 0.981, 0.979], [0.9801, 0.9799, 0.980])
    assert same["p"] > 0.5
    differ = stats.welch([0.99, 0.991, 0.989, 0.990], [0.97, 0.971, 0.969, 0.970])
    assert differ["p"] < 1e-5 and differ["low"] > 0
    assert math.isnan(stats.welch([1.0], [2.0, 3.0])["p"])
    assert stats.verdict(same, "val_acc").startswith("within seed noise")
    assert stats.verdict(differ, "val_acc").startswith("better")
    assert stats.verdict(differ, "val_loss").startswith("worse")


def test_direction():
    assert stats.direction("metrics.val_acc") == "max"
    assert stats.direction("val_loss") == "min" and stats.direction("ece") == "min"


def runs() -> pd.DataFrame:
    rows = []
    n = 0
    for lr, base in ((0.001, 0.980), (0.003, 0.985)):
        for sched in ("cosine", "step"):
            for seed in range(3):
                n += 1
                acc = base + (0.002 if sched == "cosine" else 0) + 0.0005 * (seed - 1)
                rows.append({"run_id": f"r{n:02d}", "agent": "gpt", "idea": "lr", "time": pd.Timestamp(2026, 1, 1, n),
                             "config.lr": lr, "config.schedule": sched, "config.seed": seed, "metrics.val_acc": acc})
    rows.append({"run_id": "r99", "agent": "claude", "idea": "other", "time": pd.Timestamp(2026, 1, 2),
                 "config.lr": 0.001, "config.schedule": "cosine", "config.seed": 0, "metrics.val_acc": 0.9})
    return pd.DataFrame(rows)


def test_seed_groups_sensitivity_ablations():
    df = runs()
    g = stats.seed_groups(df, "metrics.val_acc")
    lr = g[g["idea"] == "lr"]
    assert len(lr) == 4 and set(lr["n"]) == {3}
    assert lr.iloc[0]["setting"] == "lr=0.003, schedule=cosine"  # best first
    assert lr.iloc[0]["mean"] == pytest.approx(0.987)
    assert g[g["idea"] == "other"].iloc[0]["setting"] == "all runs"
    sens = stats.sensitivity(df[df["idea"] == "lr"], "metrics.val_acc")
    assert list(sens["setting"]) == ["lr", "schedule"]
    assert sens.iloc[0]["spread"] == pytest.approx(0.005)
    base = lr.iloc[0]["group"]
    abl = stats.ablations(df, g, base, "metrics.val_acc")
    assert sorted(abl["changed"]) == ["lr", "schedule"]
    row = abl[abl["changed"] == "schedule"].iloc[0]
    assert row["from"] == "cosine" and row["to"] == "step" and row["delta"] == pytest.approx(-0.002)
    assert row["reading"].startswith("worse")


def test_score_predictions():
    df = runs()
    preds = [
        {"time": "2025-12-31T00:00", "agent": "gpt", "run_id": "r01", "metric": "val_acc", "low": 0.98, "high": 0.985},
        {"time": "2025-12-31T00:00", "agent": "gpt", "idea": "lr", "metric": "val_acc", "expected": 0.99,
         "interval": [0.985, 0.995]},
        {"time": "2026-06-01T00:00", "agent": "claude", "run_id": "r99", "metric": "val_acc", "expected": 0.9,
         "low": 0.89, "high": 0.91},
        {"time": "2026-01-01T00:00", "agent": "gemini", "run_id": "nope", "metric": "val_acc", "expected": 0.5},
    ]
    s = stats.score_predictions(preds, df)
    assert list(s["hit"]) == [True, False, True, None]
    assert s.iloc[1]["run_id"] == "r01" and s.iloc[1]["matched by"] == "next run of the idea"
    assert s.iloc[1]["error"] == pytest.approx(0.9815 - 0.99)
    assert s.iloc[2]["in time"] is False or s.iloc[2]["in time"] == False  # noqa: E712 (made after the run)
    summ = stats.prediction_summary(s).set_index("agent")
    assert summ.loc["gpt", "hits"] == 1 and summ.loc["gpt", "scored"] == 2
    assert summ.loc["claude", "made after the result"] == 1
