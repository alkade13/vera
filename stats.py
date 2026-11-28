"""
stats.py: statistics for ML results. No Streamlit, no SciPy (pandas only).

- seed_groups(): runs that differ only by their seed, with mean ± 95% CI
- welch(): are two groups really different, or is it seed noise?
- sensitivity(): which hyperparameter moves the metric most within an idea
- ablations(): settings that differ from a baseline in exactly one value
- score_predictions(): predictions.jsonl against what the runs found
"""

from __future__ import annotations

import math
from typing import Any, Iterable

import pandas as pd

from workspace import parse_time

# ══════════════════════════════════════════════════════════════════════════
# Settings
# ══════════════════════════════════════════════════════════════════════════
SEED_KEYS = ("seed", "random_seed", "rng_seed", "torch_seed", "data_seed")
# Metric names containing one of these are "lower is better"; everything else is higher.
LOWER_IS_BETTER = ("loss", "error", "err", "ece", "nll", "perplexity", "ppl", "time", "wall", "mse", "mae",
                   "rmse", "regret", "bpd", "latency", "memory", "mem")
ALPHA = 0.05       # significance level for "within noise"
MIN_SEEDS = 3      # fewer seeds than this: say the estimate is weak


def direction(metric: str) -> str:
    name = metric.rsplit(".", 1)[-1].lower()
    return "min" if any(k in name for k in LOWER_IS_BETTER) else "max"


# ══════════════════════════════════════════════════════════════════════════
# Student t distribution (enough for CIs and Welch's test)
# ══════════════════════════════════════════════════════════════════════════
def _betacf(a: float, b: float, x: float) -> float:
    tiny, eps = 1e-300, 3e-14
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > tiny else tiny)
        c = 1 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > tiny else tiny)
        c = 1 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1) < eps:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta function I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return bt * _betacf(a, b, x) / a
    return 1 - bt * _betacf(b, a, 1 - x) / b


def t_sf(t: float, df: float) -> float:
    """P(T > t) for Student's t with df degrees of freedom."""
    p = 0.5 * betainc(df / 2, 0.5, df / (df + t * t))
    return p if t > 0 else 1 - p


def t_ppf(q: float, df: float) -> float:
    """Quantile of Student's t (q in (0, 1))."""
    lo, hi = -1e4, 1e4
    for _ in range(200):
        mid = (lo + hi) / 2
        if 1 - t_sf(mid, df) < q:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def mean_ci(values: Iterable[float], level: float = 0.95) -> dict:
    """mean, 95% CI (Student t), sample std and n. CI is NaN for a single value."""
    xs = [float(v) for v in values if v is not None and not (isinstance(v, float) and math.isnan(v))]
    n = len(xs)
    if n == 0:
        return {"n": 0, "mean": math.nan, "low": math.nan, "high": math.nan, "std": math.nan}
    mean = sum(xs) / n
    if n < 2:
        return {"n": 1, "mean": mean, "low": math.nan, "high": math.nan, "std": math.nan}
    std = math.sqrt(sum((x - mean) ** 2 for x in xs) / (n - 1))
    half = t_ppf(1 - (1 - level) / 2, n - 1) * std / math.sqrt(n)
    return {"n": n, "mean": mean, "low": mean - half, "high": mean + half, "std": std}


def welch(a: Iterable[float], b: Iterable[float]) -> dict:
    """Welch's t-test for mean(a) - mean(b): difference, its 95% CI and the p-value.
    p is NaN when either side has fewer than 2 values."""
    a, b = [float(x) for x in a], [float(x) for x in b]
    out = {"diff": math.nan, "low": math.nan, "high": math.nan, "p": math.nan, "df": math.nan}
    if not a or not b:
        return out
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    out["diff"] = ma - mb
    if len(a) < 2 or len(b) < 2:
        return out
    va = sum((x - ma) ** 2 for x in a) / (len(a) - 1)
    vb = sum((x - mb) ** 2 for x in b) / (len(b) - 1)
    sa, sb = va / len(a), vb / len(b)
    se = math.sqrt(sa + sb)
    if se == 0:
        out.update(low=out["diff"], high=out["diff"], p=1.0 if out["diff"] == 0 else 0.0, df=len(a) + len(b) - 2)
        return out
    df = (sa + sb) ** 2 / (sa ** 2 / (len(a) - 1) + sb ** 2 / (len(b) - 1))
    t = out["diff"] / se
    half = t_ppf(0.975, df) * se
    out.update(low=out["diff"] - half, high=out["diff"] + half, p=min(1.0, 2 * t_sf(abs(t), df)), df=df)
    return out


def verdict(cmp: dict, metric: str) -> str:
    """Plain-language reading of welch(new, baseline)."""
    if math.isnan(cmp["p"]):
        return "too few seeds to tell"
    if cmp["p"] > ALPHA:
        return f"within seed noise (p={cmp['p']:.2f})"
    better = (cmp["diff"] > 0) == (direction(metric) == "max")
    return f"{'better' if better else 'worse'} (p={cmp['p']:.3f})"


# ══════════════════════════════════════════════════════════════════════════
# Grouping runs
# ══════════════════════════════════════════════════════════════════════════
def _fmt(v: Any) -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "–"
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def config_columns(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if c.startswith("config.") and c.split(".", 1)[1] not in SEED_KEYS]


def seed_groups(df: pd.DataFrame, metric: str) -> pd.DataFrame:
    """One row per (idea, config without seed): n, mean, 95% CI, std, runs, and a label
    naming only the settings that vary within that idea."""
    cols = ["group", "idea", "setting", "n", "mean", "low", "high", "std", "runs", "agents", "config"]
    if df.empty or metric not in df.columns:
        return pd.DataFrame(columns=cols)
    cfg = config_columns(df)
    d = df.copy()
    # Series.map, not DataFrame.map: the latter needs pandas >= 2.1
    d["_key"] = d["idea"].astype(str) + "‖" + (d[cfg].apply(lambda col: col.map(_fmt)).agg("‖".join, axis=1)
                                                if cfg else "")
    rows = []
    for idea, sub in d.groupby("idea", sort=True):
        varying = [c for c in cfg if sub[c].map(_fmt).nunique() > 1]
        for key, g in sub.groupby("_key", sort=False):
            first = g.iloc[0]
            setting = ", ".join(f"{c.split('.', 1)[1]}={_fmt(first[c])}" for c in varying) or "all runs"
            ci = mean_ci(g[metric])
            rows.append({"group": key, "idea": idea, "setting": setting, **ci, "runs": list(g["run_id"]),
                         "agents": ", ".join(sorted({a for a in g["agent"] if a})),
                         "config": {c.split(".", 1)[1]: first[c] for c in cfg}})
    out = pd.DataFrame(rows, columns=cols)
    best_first = direction(metric) == "min"
    return out.sort_values(["idea", "mean"], ascending=[True, best_first]).reset_index(drop=True)


def group_values(df: pd.DataFrame, groups: pd.DataFrame, group: str, metric: str) -> list[float]:
    runs = groups.loc[groups["group"] == group, "runs"]
    if runs.empty:
        return []
    return [float(v) for v in df.loc[df["run_id"].isin(runs.iloc[0]), metric].dropna()]


def sensitivity(df: pd.DataFrame, metric: str) -> pd.DataFrame:
    """For each setting that varies (within one idea's runs): how far apart the metric's
    mean is between its values, averaging over everything else. A rough guide to what matters."""
    cols = ["setting", "values", "spread", "best value", "best mean"]
    if df.empty or metric not in df.columns:
        return pd.DataFrame(columns=cols)
    rows = []
    for c in config_columns(df):
        vals = df[c].map(_fmt)
        if vals.nunique() < 2:
            continue
        means = df.groupby(vals)[metric].mean().dropna()
        if len(means) < 2:
            continue
        best = means.idxmin() if direction(metric) == "min" else means.idxmax()
        rows.append({"setting": c.split(".", 1)[1], "values": len(means), "spread": float(means.max() - means.min()),
                     "best value": best, "best mean": float(means[best])})
    return pd.DataFrame(rows, columns=cols).sort_values("spread", ascending=False).reset_index(drop=True)


def ablations(df: pd.DataFrame, groups: pd.DataFrame, baseline: str, metric: str) -> pd.DataFrame:
    """Groups of the same idea that change exactly one setting from `baseline`."""
    cols = ["changed", "from", "to", "n", "mean", "low", "high", "delta", "p", "reading", "group"]
    base = groups[groups["group"] == baseline]
    if base.empty:
        return pd.DataFrame(columns=cols)
    base = base.iloc[0]
    base_vals = group_values(df, groups, baseline, metric)
    rows = []
    for _, g in groups[(groups["idea"] == base["idea"]) & (groups["group"] != baseline)].iterrows():
        diff = [k for k in base["config"] if _fmt(base["config"][k]) != _fmt(g["config"].get(k))]
        if len(diff) != 1:
            continue
        k = diff[0]
        cmp = welch(group_values(df, groups, g["group"], metric), base_vals)
        rows.append({"changed": k, "from": _fmt(base["config"][k]), "to": _fmt(g["config"].get(k)), "n": g["n"],
                     "mean": g["mean"], "low": g["low"], "high": g["high"], "delta": cmp["diff"], "p": cmp["p"],
                     "reading": verdict(cmp, metric), "group": g["group"]})
    return pd.DataFrame(rows, columns=cols)


# ══════════════════════════════════════════════════════════════════════════
# Predictions
# ══════════════════════════════════════════════════════════════════════════
def _num(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return math.nan


def score_predictions(predictions: list[dict], results: pd.DataFrame) -> pd.DataFrame:
    """Match each prediction to a run (by run_id, else the next run of the same idea after
    the prediction) and score it: inside the predicted range? how far off? made in time?"""
    cols = ["time", "agent", "idea", "metric", "expected", "low", "high", "run_id", "actual", "hit",
            "error", "in time", "note", "matched by"]
    rows = []
    for p in predictions:
        metric = str(p.get("metric") or "")
        col = metric if metric.startswith("metrics.") else f"metrics.{metric}"
        t = parse_time(p.get("time"))
        lo, hi = _num(p.get("low")), _num(p.get("high"))
        if isinstance(p.get("interval"), (list, tuple)) and len(p["interval"]) == 2:
            lo, hi = _num(p["interval"][0]), _num(p["interval"][1])
        exp = _num(p.get("expected"))
        match, how = None, ""
        if not results.empty and p.get("run_id"):
            m = results[results["run_id"] == str(p["run_id"])]
            if not m.empty:
                match, how = m.iloc[-1], "run_id"
        if match is None and not results.empty and p.get("idea") and t is not None:
            m = results[(results["idea"] == str(p["idea"])) & (results["time"] > pd.Timestamp(t))]
            if p.get("agent"):
                m = m[m["agent"] == str(p["agent"]).lower()]
            if not m.empty:
                match, how = m.sort_values("time").iloc[0], "next run of the idea"
        actual = _num(match[col]) if match is not None and col in results.columns else math.nan
        hit = None
        if not math.isnan(actual) and not (math.isnan(lo) or math.isnan(hi)):
            hit = bool(lo <= actual <= hi)
        rt = match["time"] if match is not None else None
        in_time = None
        if t is not None and rt is not None and not pd.isna(rt):
            in_time = bool(pd.Timestamp(t) < rt)
        rows.append({"time": t, "agent": str(p.get("agent") or "").lower(), "idea": str(p.get("idea") or ""),
                     "metric": metric.replace("metrics.", ""), "expected": exp, "low": lo, "high": hi,
                     "run_id": match["run_id"] if match is not None else str(p.get("run_id") or ""),
                     "actual": actual, "hit": hit,
                     "error": actual - exp if not (math.isnan(actual) or math.isnan(exp)) else math.nan,
                     "in time": in_time, "note": str(p.get("note") or ""), "matched by": how})
    return pd.DataFrame(rows, columns=cols)


def prediction_summary(scored: pd.DataFrame) -> pd.DataFrame:
    """Per agent: how many predictions, how many could be scored, hit rate, mean |error|."""
    cols = ["agent", "predictions", "scored", "hits", "hit rate", "mean |error|", "made after the result"]
    if scored.empty:
        return pd.DataFrame(columns=cols)
    rows = []
    for agent, g in scored.groupby("agent"):
        s = g[g["hit"].notna()]
        hits = int(s["hit"].sum()) if len(s) else 0
        rows.append({"agent": agent or "?", "predictions": len(g), "scored": len(s), "hits": hits,
                     "hit rate": hits / len(s) if len(s) else math.nan,
                     "mean |error|": float(g["error"].abs().mean()) if g["error"].notna().any() else math.nan,
                     "made after the result": int((g["in time"] == False).sum())})  # noqa: E712
    return pd.DataFrame(rows, columns=cols)
