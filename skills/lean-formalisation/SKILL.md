---
name: lean-formalisation
description: "How to state and prove theorems in Lean 4 with Mathlib without fooling yourself. Use when writing a Lean statement for a conjecture or theorem, proving one, searching for Mathlib lemmas, fixing Lean build errors, or before claiming anything is formally proved."
---

# Lean formalisation

The goal is a Lean theorem whose **statement means what the idea claims** and
whose proof Lean accepts using only the standard axioms. A proof of the wrong
statement is worse than no proof, because it looks like success.

## 1. Pin down the statement before writing Lean

Write the informal statement in the idea file first, fully explicit:

- Every quantifier and its domain: ℕ, ℤ, ℚ, ℝ or ℂ? Does `n` start at 0 or 1?
- Every hypothesis, including the "obvious" ones (non-empty, finite, positive, prime).
- Edge cases: n = 0, the empty set, x = 0 in a division, degenerate shapes.

## 2. Formal statement first, proof `sorry`

```lean
/-- Erdős–Straus: 4/n is a sum of three unit fractions for every n ≥ 2. -/
theorem erdos_straus (n : ℕ) (hn : 2 ≤ n) :
    ∃ x y z : ℕ, 0 < x ∧ 0 < y ∧ 0 < z ∧ (4 : ℚ) / n = 1 / x + 1 / y + 1 / z := by
  sorry
```

Then **test the statement** before proving anything:

- Prove small instances, e.g. for n = 5:
  `example : ∃ x y z : ℕ, 0 < x ∧ 0 < y ∧ 0 < z ∧ (4 : ℚ) / 5 = 1 / x + 1 / y + 1 / z := ⟨2, 4, 20, by norm_num⟩`.
- Check that the hypotheses can be satisfied (construct an example). Hypotheses
  that contradict each other make the theorem vacuously true.
- Check that the statement isn't trivially true because of junk values.
- Ask whether the negation is "obviously false". If it isn't, you may have the statement wrong.

### Mis-formalisation traps (check every one)

| Trap | What happens | Fix |
|---|---|---|
| ℕ subtraction | `2 - 5 = 0` | work in ℤ, or add `h : b ≤ a` |
| ℕ / ℤ division | `7 / 2 = 3` | cast: `(7 : ℚ) / 2` |
| Division by zero | `x / 0 = 0` in fields | add `hx : x ≠ 0` |
| `Real.sqrt` | `√(-1) = 0` | add `0 ≤ x` |
| `Finset.range n` | means {0, …, n-1} | check the off-by-one in sums |
| Casts | `((a - b : ℕ) : ℝ)` ≠ `(a : ℝ) - b` | cast early, `push_cast` |
| Limits | "→ L" written informally | `Filter.Tendsto f Filter.atTop (nhds L)` |
| "for large n" | dropped silently | `∀ᶠ n in Filter.atTop, P n` |
| Probability | an informal "random" | an explicit `MeasureTheory.Measure` with `IsProbabilityMeasure` |

## 3. Prove sorry-first, top-down

1. Write the main proof from named lemmas, each stated with `sorry`. Get
   **the main theorem compiling** before proving any lemma.
2. Fill the lemmas from smallest to largest, compiling after each one.
3. Keep proofs short and readable: `have` steps with the intermediate claim
   written out, and `calc` chains for inequalities.

## 4. Finding Mathlib lemmas

- In-editor: `exact?`, `apply?`, `rw?`, `simp?` (then replace with the
  `simp only [...]` it suggests), `#check @lemma_name`, `#print`.
- Guess names from the convention: `mul_comm`, `add_le_add`, `Nat.succ_le_iff`,
  `abs_sub_lt_iff`, `_of_` for implications, `_iff_` for equivalences.
- Search: Loogle (https://loogle.lean-lang.org) by pattern, e.g.
  `Real.sqrt (_ * _)` or `Finset.sum _ _ ≤ _`. Natural-language search:
  LeanSearch / Moogle.
- Check that something isn't already in Mathlib before formalising it yourself.

## 5. Tactics that pay off

- Arithmetic: `norm_num`, `ring`, `field_simp`, `linarith`, `nlinarith [sq_nonneg (a - b)]`,
  `positivity`, `gcongr`, `omega` (linear ℕ/ℤ), `decide` (small decidable goals).
- Structure: `induction n with | zero => … | succ k ih => …`, `rcases h with ⟨x, hx⟩`,
  `obtain`, `use`, `constructor`, `ext`, `funext`, `by_contra h`, `push_neg`, `contrapose!`.
- Case splits: `interval_cases n`, `fin_cases i`, `rcases Nat.even_or_odd n with h | h`.
- Combinatorics and number theory: `Finset.card_*`, `Nat.Prime`, `ZMod n`, `Nat.ModEq`,
  `Nat.factorization`, `decide` for small finite checks.
- Analysis and probability: `fun_prop`, `continuity`, `measurability`, `Metric.tendsto_atTop`,
  `MeasureTheory.integral_*`, `ProbabilityTheory.IndepFun`, `ProbabilityTheory.variance`.
- **Avoid `native_decide` in final proofs.** It adds the axiom `Lean.ofReduceBool`,
  which the dashboard flags as non-standard. It's fine for exploring.

## 6. When Lean complains

- *unsolved goals*: read the goal state shown, then add the missing step as a `have`.
- *failed to synthesize instance*: add the typeclass hypothesis
  (`[Fintype α]`, `[DecidableEq α]`) or use `classical`.
- *deterministic timeout*: split the proof, replace `simp` with `simp only [...]`,
  avoid `decide` on large numbers. Raising `maxHeartbeats` is a last resort,
  and must be noted in the notebook.
- Mathlib builds slowly. Run `lake exe cache get` after changing the Mathlib version.

## 7. Before you say "proved"

All of these must hold:

1. There is no `sorry`, `admit`, `axiom` or `native_decide` anywhere the theorem depends on.
2. `#print axioms YourTheorem` lists only `propext`, `Classical.choice`, `Quot.sound`.
3. `lake build` passes.
4. The Lean statement still matches the informal claim (re-read section 1).

Then add `lean: Namespace.theorem_name` to the idea's frontmatter and write a
`result` notebook entry. Don't set the idea's status yourself: the human checks it,
and the dashboard's **Verify with Lean** button runs Lean to confirm.

## Never

- Change a statement to make it provable without saying so. A weaker version
  gets a new name (`erdos_straus_mod_24`) and its own note in the idea.
- Add `axiom` declarations, or leave `sorry` in a lemma you call "done".
- Delete a failing lemma to make the build pass.
