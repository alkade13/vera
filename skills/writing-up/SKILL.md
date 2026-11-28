---
name: writing-up
description: "How to turn supported or proved results into a LaTeX write-up with exact numbers, figures generated from the data, reproduction steps, formal-verification status and honest limitations. Use when an idea is supported or verified, when the human asks for a report or paper section, or when preparing results for others."
---

# Writing up

A write-up has to stand on its own: a reader with this workspace should be
able to check every number and every theorem in it.

## When to write

Write up once the idea is `supported` (ML) or verified by Lean (maths) **and**
has a `holds` review from another model. Earlier drafts are fine, but mark them
"DRAFT: not reviewed".

## Where

`paper/` in the workspace, one file per section, joined by `paper/main.tex`
with `\input{...}`. Figures go in `paper/figures/`, and the scripts that make
them in `paper/scripts/`.

## Structure

1. **Claim**: one paragraph saying exactly what is shown, with its scope.
2. **Setup**: data and splits, model and parameter count, training budget,
   hyperparameter search space and tuning budget, hardware (one 8 GB GPU).
3. **Results**: the main table and figures, every number with its CI and n seeds.
4. **Ablations and sensitivity**: from Results → Sweeps & ablations.
5. **Limitations**: what was not tested, where the effect may not hold, failed or inconclusive runs.
6. **Reproduction**: commands, commits, configs and run ids (from `results.jsonl`).
7. **Related work**: from the idea's `## Related work` (real citations only).

For maths:

- State each theorem exactly as the Lean theorem states it, and give the Lean name
  (`\texttt{Collatz.reaches\_one\_small}`).
- Mark each result as **formally verified** (Lean, standard axioms only) or **informal**.
- Give the computational evidence with its exact range, and the code commit.

## Numbers come from data, never from typing

- A script reads `results.jsonl` and writes `paper/numbers.tex` with macros:
  `\newcommand{\cosineGain}{0.12}` and `\newcommand{\cosineGainCI}{[0.05, 0.19]}`.
  The text uses the macros.
- Figures are made by scripts from the same data. Commit the scripts.
- Tables: `booktabs` (`\toprule`, `\midrule`, `\bottomrule`); `siunitx` for
  `\num{0.9841 +- 0.0006}`; say in the caption what ± means and give n.

## Honesty

- Say exactly what was tested: "on MNIST with a 2-layer MLP", not "for neural networks".
- Report negative and inconclusive results, and runs that diverged.
- No error bars means no comparative claim.
- Don't round in the direction that helps.

## Before handing it over

- [ ] Every number traces to a run id or a script.
- [ ] Every theorem has a Lean name, or is marked informal.
- [ ] Limitations section written.
- [ ] Another model reviewed the draft (`reviewing-work`).
- [ ] Notebook entry with kind `result` linking the write-up and the idea.
