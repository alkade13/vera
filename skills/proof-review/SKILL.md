---
name: proof-review
description: "A red-team checklist for checking a mathematical proof, informal or in Lean, written by another model or by yourself. Use when reviewing a claimed proof, before claiming your own result, or when an idea says \"proved\" and you must give a verdict."
---

# Proof review

Your job is to find the flaw if there is one. Assume there is one until each
step has survived a check. Work independently: read the proof before reading
anyone else's review.

## 1. Is the proved statement the claimed statement?

Statement drift is the most common failure. Put the informal claim and the
Lean statement side by side and compare them piece by piece:

- quantifiers, their order (∀∃ vs ∃∀) and their domains (ℕ vs ℤ vs ℝ, 0 vs 1 start);
- hypotheses that were added (positivity, finiteness, "n large enough");
- strict vs non-strict inequalities, and off-by-one ranges (`Finset.range n` is 0…n-1);
- junk values that make it trivial: ℕ subtraction truncates, `x / 0 = 0`, `√(negative) = 0`;
- a conclusion weakened to an existential that is trivially witnessed.

## 2. Can the hypotheses actually hold?

Build a concrete example that satisfies all hypotheses. If you can't, check
whether they contradict each other: then the theorem is vacuous.

## 3. Lean-specific checks

- `#print axioms Theorem` must show only `propext`, `Classical.choice`,
  `Quot.sound`. `sorryAx` means a sorry somewhere below it. `Lean.ofReduceBool`
  means `native_decide` was used. Anything else is a custom axiom.
- Search the files for `sorry`, `admit`, `axiom`, `implemented_by`, `unsafe`,
  `@[extern]`, and huge `maxHeartbeats` settings.
- Did `lake build` pass from a clean state? The dashboard's **Verify with
  Lean** result (`.vera/lean_check.json`) records this, and it goes stale if the files changed since.

## 4. Informal proof: check every step

For each step, write down the exact claim it makes, then:

- test it numerically on a few concrete instances;
- check case coverage (induction base, every branch of a case split);
- check analytic steps: interchanging limits, sums, integrals or derivatives
  (needs dominated or uniform convergence); pointwise vs uniform; existence of
  maxima (needs compactness); measurability; dividing by something that can be zero;
- check probabilistic steps: independence assumed but not given,
  "with high probability" vs almost surely, a union bound over too many events;
- check that "WLOG" really loses no generality.

## 5. Does the argument prove too much?

Apply it to a nearby statement that is **false**. If it still goes through, it
is wrong. Find the step that breaks and report it.

## 6. Is it already known, or known to be false?

Search the literature (`literature-and-novelty`). A proof that contradicts a
published counterexample, or a known barrier result, needs a precise reason why
the barrier doesn't apply.

## Verdicts

| Verdict | Use when |
|---|---|
| `holds` | Every step checked. Formal proofs: Lean-verified and the statement matches. Informal: no gaps you could find. |
| `needs-work` | No step is false, but there are gaps, missing lemmas, unclear steps, or the statement needs fixing. |
| `broken` | A step is false (give a counterexample to that step), or the proved statement differs from the claim in a way that matters. |

`broken` goes straight to the human's inbox, so use it exactly.

## Write the review

File `reviews/<idea-id>--<your-name>.md` (format in AGENTS.md). Body:

```markdown
## What I checked
- statement vs Lean statement; examples n = 1..20; lemma 3 numerically up to 10^6 …

## Issues
1. **Lemma 2 is false** (proofs/Foo.lean:41): for n = 12 the left side is 7, the right side is 6. Severity: breaks the proof.
2. Step 4 swaps a sum and a limit without justification. Severity: gap.

## What would change my verdict
A proof of lemma 2 for n ≢ 0 (mod 12), or a restated theorem that excludes that case.
```
