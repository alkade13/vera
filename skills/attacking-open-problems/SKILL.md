---
name: attacking-open-problems
description: "A method for making real, checkable progress on an open problem or conjecture (combinatorics, number theory, analysis, probability, ML theory). Use when working on an idea with `type: conjecture` or `type: problem`, planning an attack, searching for counterexamples, or deciding whether a claimed proof is plausible."
---

# Attacking open problems

Most open problems will not be solved in this workspace, and that is fine.
Progress means things the human can check: a precise statement, computational
evidence over a stated range, a verified special case, a counterexample, a
reduction, or a clearly logged dead end. **A small verified result beats a big
unverified claim.**

## 0. Read before doing anything

- The idea file, including its `## Dead ends` section, and every notebook entry
  that links to it. Never repeat a logged dead end without a new reason.
- The `source:` of the problem. What exactly is open? (Often only one case or
  one constant is.)
- The literature (see the `literature-and-novelty` skill): best known bounds,
  how far it has been checked by computer, known partial results, and the known
  *barriers*, i.e. why the standard methods fail. Record them under
  `## Known results` in the idea, with citations. Don't quote numbers from
  memory: look them up and cite them.

## 1. Compute small cases

- Write a correct, simple program first, then a fast one. Check that both
  agree on a range.
- Look at the data: tables, plots, the extremal cases. Look sequences up in the
  OEIS (https://oeis.org).
- Look for a pattern that suggests a stronger, more structured statement.
  Stronger statements are sometimes easier to prove by induction.

## 2. Try to break it first

Counterexample searches are cheap and decisive. Run them as queued jobs (see
the `small-gpu-training` skill for queue etiquette).

- Exhaustive search up to N, using cheap necessary conditions (parity,
  congruences, size bounds) to prune.
- Structured families where a counterexample is most likely: extremal
  objects, near-equality cases, random constructions, local search, simulated annealing.
- For combinatorial objects: SAT/ILP encodings (PySAT, OR-Tools CP-SAT).
- For inequalities (analysis, probability): random and adversarial search over
  parameters with high-precision arithmetic (mpmath), then optimise around the
  worst point found.
- **State the searched range exactly**: "all odd n ≤ 10^10, code at commit
  abc1234, 2 independent implementations". Write it as a notebook entry with kind `evidence`.

If you find a counterexample:

1. Re-verify it with exact arithmetic and a second, independent implementation.
2. If you can, check it in Lean (`decide` / `norm_num` on the explicit instance).
3. Write a notebook entry with kind `counterexample` that gives the explicit
   object. It goes straight to the human's inbox.

## 3. Find structure

- Reformulate: equivalent statements, contrapositives, other encodings (graph,
  generating function, probabilistic, analytic).
- Special cases: small parameter values, primes only, n in a residue class,
  bounded degree, symmetric cases.
- Weaker versions: "for almost all n", density statements, a bound that is
  off by a constant, an asymptotic version.
- Reductions: "it suffices to prove X". Is X known? Is X equivalent to the
  original (then you gained nothing)?

## 4. Attempt a proof, honestly

- Write the sketch in the idea file as a list of lemmas, each with a precise statement.
- Test every lemma numerically on the computed data before trying to prove it.
- Find the **crux**: the lemma that carries all the difficulty. If the crux is
  as hard as the original problem, log it as a dead end and stop.
- Formalise progress early (see `lean-formalisation`): the statement first,
  then the special cases you can actually prove.

## Red flags in your own "proof"

- A famous problem falls to a few pages of elementary steps.
- Phrases like "clearly", "by symmetry", "it is easy to see", or WLOG, at the key step.
- **The argument also proves something false.** Run it on a near variant where
  the conclusion fails. For example, the map n → 3n − 1 has cycles other than 1,
  so a "Collatz proof" that never uses the 3n + 1 specifically is wrong.
- Swapped quantifiers (∀∃ vs ∃∀), limits or sums interchanged without
  justification, or a maximum assumed to exist without compactness.
- The conclusion is used somewhere in the argument.

## How to log progress

| What | Where |
|---|---|
| Searched ranges, partial results | notebook, kind `evidence`, with [[idea]] |
| Counterexample | notebook, kind `counterexample` |
| Approach that failed, and why | idea file, `## Dead ends`: approach, why it fails, who, date |
| Lean statement / proof | `proofs/`, plus `lean:` in the idea's frontmatter |
| Proposed proof | idea file, then ask another model for a review (`proof-review`) |

Never set a conjecture's status to `supported` (proved) yourself. That needs a
Lean proof the dashboard has verified, and the human's decision.
