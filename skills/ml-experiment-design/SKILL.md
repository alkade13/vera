---
name: ml-experiment-design
description: "How to design ML experiments whose results can be trusted - falsifiable claims, fair baselines, controls, seeds, ablations, predictions written before running, and compute budgets. Use when planning runs for an empirical idea, adding a baseline, choosing hyperparameter searches, or before queueing jobs."
---

# ML experiment design

An experiment is good if its outcome could have changed your mind. Design it
before writing code, and write the design into the idea file under `## Plan`.

## 1. Make the claim falsifiable

Fill in this sentence:

> **[Method] beats [baseline] on [metric] by at least [minimum effect] on
> [dataset/split] at [budget], averaged over [n] seeds.**

Example: "Cosine LR beats step decay on MNIST val accuracy by ≥ 0.1 points
for a 2-layer MLP at 10 epochs, over 5 seeds." If you can't say what result
would refute the idea, it isn't ready to test.

## 2. Write a prediction before running

Append one line per planned comparison to `predictions.jsonl` **before** the
run starts, with `expected`, `low`, `high` and a one-line `note` saying why.
The dashboard scores predictions against the results and flags any written
after the result. Calibrated predictions are a skill: check your hit rate on
the Results → Predictions tab.

## 3. Baselines

- Use the **strongest reasonable baseline**, not a weak one.
- Tune it with the **same budget** as the new method (same number of
  hyperparameter trials, same epochs). Tuning only your own method is the most
  common way to get a fake win.
- Reproduce a known number first as a sanity check (an MNIST MLP should reach
  about 98% val accuracy; small CIFAR-10 ResNets about 93%+). If you can't, fix that first.

## 4. Controls: change one thing

- Same data, preprocessing, number of steps (or the same compute), evaluation code.
- Hold capacity fixed when the claim is about something else: count the
  parameters, including biases and norms.
- Record the full config and the git commit in `results.jsonl`, so any run
  can be repeated exactly.

## 5. Seeds

- At least **3 seeds per arm**. Use 5 or more when the expected effect is
  close to the seed-to-seed noise (often 0.05–0.2 points on MNIST/CIFAR).
- The seed must change both the initialisation and the data order. Store it as
  `config.seed`; the dashboard groups runs on it.
- Use the same seeds for both arms (matched seeds), which allows paired comparisons.

## 6. Hyperparameters

- Tune on validation. Use the test set once, at the end.
- Search learning rates log-uniformly (e.g. 1e-4 … 1e-2), coarse first, then fine.
- Write the search space down. Report the best value, and also how sensitive
  the result is (Results → Sweeps & ablations).

## 7. Ablations

Plan the ablation table before running: one row per component removed or
changed, each row run with the same seeds. The dashboard builds it
automatically from runs that differ in exactly one setting.

## 8. Budget and proxies

- Estimate GPU-minutes for the whole plan: arms × seeds × minutes per run.
- Iterate on a cheap proxy (fewer epochs, smaller width, a data subset), then
  confirm the winner at full scale with **fresh seeds**.
- Queue jobs with `gpu_mem_gb` set (see `small-gpu-training`).

## 9. Data hygiene

Fixed train / val / test splits, no duplicates across splits, augmentation on
train only, and normalisation statistics computed on train only.

## Area notes

- **Small-scale deep learning**: MNIST, Fashion-MNIST, CIFAR-10/100, and small
  language models (character level, TinyStories-scale) fit an 8 GB GPU. Compare
  against published reference numbers for the same architecture.
- **ML theory experiments**: prefer synthetic data with known ground truth.
  Sweep the quantity the theory is about (width, sample size, depth, noise),
  over at least one order of magnitude, and compare the measured scaling exponent
  (fit on log-log axes, with a CI) with the predicted one.

## Before you queue

- [ ] Claim, minimum effect and refutation condition written in the idea.
- [ ] Prediction lines in `predictions.jsonl`.
- [ ] Baseline tuned with the same budget.
- [ ] ≥ 3 matched seeds per arm planned.
- [ ] Every run logs config, commit and curves (`runs/<id>/metrics.jsonl`).
