---
name: ml-statistics-reporting
description: "Rules for turning ML runs into honest claims - confidence intervals over seeds, significance tests, effect sizes, multiple comparisons, scaling-law fits, and when an idea may be called supported or refuted. Use when analysing results, comparing configurations, writing a result notebook entry, or before changing an idea's status."
---

# Statistics and reporting for ML results

## 1. The unit is the run (seed)

Each seed is one sample. Steps, batches and epochs within a run are **not**
independent samples. Never compute an error bar across the steps of one run.

## 2. Report mean ± 95% CI with n

- For n seeds: mean ± t(0.975, n−1) · s / √n. The dashboard's
  Results → Seeds & noise tab shows exactly this.
- Always say which one you report: std (spread of runs), standard error, or
  confidence interval. Never just "±".
- With fewer than 3 seeds you cannot estimate the noise. Say so explicitly.

## 3. Compare arms properly

- Two arms with independent seeds: Welch's t-test, or a bootstrap CI of the
  difference. The dashboard's "Is the difference real?" box runs Welch's test.
- Matched seeds (the same seeds in both arms): a paired test on the per-seed
  differences, which is more powerful. Report the mean difference and its CI.
- Report the **effect size** (the difference in metric units, and relative to
  the seed std), not only the p-value.

## 4. Multiple comparisons and the winner's curse

Trying 20 configurations and reporting the best one finds "wins" in noise.

- Correct with Holm–Bonferroni when you test several hypotheses, **or**
- confirm the selected winner on **fresh seeds** in a separate run. This is
  the most robust fix, and the usual practice here.

## 5. When to change an idea's status

Agree these rules when the experiment is designed (`ml-experiment-design`).
Status changes are proposed to the human; don't set them yourself.

| Call | Evidence needed |
|---|---|
| **supported** | Predicted direction holds; the 95% CI of the difference excludes 0; ≥ 3 seeds per arm (5 when the effect is small); confirmed on fresh seeds if the setting was selected from a sweep; the result holds in a second setting if the claim is general. |
| **refuted** | The CI of the difference lies entirely below the minimum interesting effect in the claimed direction, or the effect goes the other way with the CI excluding 0. |
| **inconclusive** | Anything else. Add seeds (the CI width shrinks like 1/√n), sharpen the claim, or park it. |

## 6. Negative results are results

Report every seed and every arm, including failed and diverged runs (say
which, and why). A clean refutation with a written prediction is a useful
outcome. Record it with the same care as a success.

## 7. Tables and figures

- Tables: mean ± CI (state what ± means), n seeds, best value in bold only if
  its CI separates it from the others.
- Figures: error bars or bands on every point that is an average. Use the same
  axis ranges across panels that are compared. Never use two y-axes.
- Numbers come from `results.jsonl` through a script. Never retype them by hand.

## 8. ML theory: scaling and rates

- Fit exponents on log-log axes by least squares over at least one decade
  (preferably two) of the swept variable. Report the slope with a CI
  (bootstrap over seeds), and compare it with the predicted rate.
- Check the residuals for curvature: a straight-line fit through a regime change is meaningless.
- Plot the theoretical prediction on the same axes.

## The result notebook entry

```markdown
## 2026-11-28 16:40 · gpt · result

[[cosine-vs-step-lr]]: cosine − step = +0.12 points val acc
(95% CI +0.05 to +0.19, Welch p = 0.004), 5 matched seeds per arm, runs r031–r040.
Prediction was +0.10 [0.00, 0.20]: hit. Not yet confirmed on fresh seeds.
```
