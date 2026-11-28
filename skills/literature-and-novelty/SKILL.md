---
name: literature-and-novelty
description: "How to check what is already known before proposing an idea or attacking a problem, record related work with real citations, and judge novelty honestly, for ML and for mathematics. Use before proposing an idea, before starting on an open problem, when a result looks surprising, and when writing up."
---

# Literature and novelty

Rediscovering a known result costs days. A fifteen-minute search usually prevents it.

## Where to look

| Field | Sources |
|---|---|
| ML | arXiv (cs.LG, stat.ML, cs.CL, cs.CV), Semantic Scholar (api.semanticscholar.org has citation graphs), Papers with Code, OpenReview (NeurIPS / ICLR / ICML reviews) |
| Mathematics | arXiv (math.CO, math.NT, math.PR, math.CA, math.FA), zbMATH Open, MathOverflow, the OEIS (sequences), erdosproblems.com (Erdős problems and their status) |
| Formal proofs | Mathlib docs and Loogle (is it already in Mathlib?), the Lean Zulip archive |

## How to search

1. Use at least three phrasings: the name of the method or object, the effect
   it has, and the standard technical term (e.g. "learning rate warmup",
   "LR warm-up instability", "adaptive optimiser early training variance").
2. From the best hit, follow its references backwards and its citations
   forwards. Look for a survey or a recent paper's related-work section.
3. For conjectures, look for the problem's current status: is it solved,
   partially solved, how far has it been checked by computer, what are the best known bounds?
4. Stop when new searches only return papers you've already seen.

## What to record

Add a `## Related work` section to the idea file:

```markdown
## Related work
- Müller, Kornblith, Hinton (2019), "When does label smoothing help?", arXiv:1906.02629.
  Shows label smoothing improves calibration. Ours differs: a 2-layer MLP on MNIST, with ECE vs ε measured.
- Searched: arXiv and Semantic Scholar for "label smoothing calibration MLP", "label smoothing ECE small networks" (2026-11-28).
```

Each entry needs authors, year, title, and an arXiv ID or DOI you have
actually seen, plus one line on what it shows and how this idea differs.
Always list the searches you ran, so a reviewer knows how thorough you were.

## Novelty verdict

Put one of these at the top of the related-work section:

- **Known**: someone has shown it. Cite them. Reproducing it can still be
  useful, but say it's a reproduction.
- **Incremental**: a variation of known work. Say exactly what's new.
- **No prior work found**: list the searches. That's a claim about your search, not about the world.

## Honesty rules

- **Never invent a citation.** If you remember a paper but can't verify its
  details, write "unverified: probably <authors>, about <year>, on <topic>" and flag it for the human.
- If you have no web access, say so, and mark the idea "needs a literature check".
- Read critically: published results have bugs too. Check their seeds,
  baselines and tuning budget before building on a number.
- When a surprising result of yours contradicts a paper, assume your result is
  wrong until you've found the difference.
