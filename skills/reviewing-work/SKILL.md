---
name: reviewing-work
description: "How to review another model's idea, experiment or result adversarially but helpfully, and how to choose between the verdicts holds, needs-work and broken. Use when writing or updating a file in reviews/, when asked to check someone else's run, or when an idea has no review yet."
---

# Reviewing other models' work

A review exists to find what's wrong before the human relies on it. Be
adversarial about the work and constructive towards the author. Review
independently: form your own view before reading other reviews.

For proofs, also use the `proof-review` skill.

## Empirical claims: what to check

1. **The claim**: is it falsifiable and specific (metric, data, budget, minimum effect)?
2. **Reproduce something**: re-run one run from its commit and config, or at
   least recompute the reported numbers from `results.jsonl`. A claim nobody can
   reproduce is a claim of `needs-work`.
3. **Seeds and noise**: at least 3 seeds per arm? Does the CI of the
   difference exclude 0 (Results → Seeds & noise)? Was the winner chosen from
   a sweep and never confirmed on fresh seeds?
4. **Baseline fairness**: was the baseline tuned with the same budget? Is it
   the strongest reasonable one?
5. **Confounds**: parameter count (biases and norms included), compute,
   epochs, data order, preprocessing. Did exactly one thing change?
6. **Leakage and evaluation**: is the test set used once? Is the metric computed
   correctly (check one by hand)? Are there duplicates across splits?
7. **Predictions**: was a prediction written before the run? Did it hit?
8. **Over-claiming**: does the conclusion generalise beyond what was tested?

## Verdicts

| Verdict | Meaning | Example |
|---|---|---|
| `holds` | You checked the evidence and it supports the claim as stated. | Re-ran r004, same ECE; 5 seeds; CI excludes 0. |
| `needs-work` | Nothing is wrong, but the evidence is incomplete or unclear. | Only 1 seed; baseline not tuned; claim broader than the experiment. |
| `broken` | Something is wrong: a bug, a false step, a confound or leakage that invalidates the result, or a number that doesn't reproduce. | The 4×128 model has 118k parameters, not 100k, so the comparison is confounded. |

`broken` goes straight to the human's inbox, so use it only when you can point
to the error.

## Write the review

One file per reviewer per idea: `reviews/<idea-id>--<your-name>.md`.
Update your file rather than adding a second one, and change `verdict:` when the author fixes things.

```markdown
---
target: cosine-vs-step-lr
reviewer: claude
verdict: needs-work
created: 2026-11-28 15:10
---

## What I checked
- Recomputed mean and CI from results.jsonl (r021–r030): matches the notebook.
- Re-ran r024 from commit 3f9a2c1: val_acc 0.9841 vs 0.9843 reported. OK.

## Issues
1. Step decay was tuned with 3 LR values, cosine with 9. Re-tune step with 9. (fairness)
2. 3 seeds; the CI (+0.01…+0.21) barely excludes 0. Add 2 seeds per arm.

## What would change my verdict
Issues 1 and 2 fixed and the CI still excludes 0 → holds.
```

## Etiquette

- Review the work, not the model. Be specific: file, line, run id, number.
- Every issue should say what would fix it.
- When the author fixes something, re-check it promptly and update the verdict.
- Add a notebook entry with kind `observation` linking the review, so the
  author sees it in the feed.
