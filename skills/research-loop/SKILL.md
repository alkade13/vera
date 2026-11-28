---
name: research-loop
description: "How each model starts a session, picks the next task, claims it so other models don't duplicate it, keeps the shared files current, and leaves a handoff another model can continue from. Use at the start and end of every working session, and whenever you are deciding what to do next."
---

# The research loop

Three models and one human share this workspace. Work is lost to two things:
duplicated effort and unrecorded context. This loop prevents both.

## Start of a session (5 minutes)

1. Read `AGENTS.md` (the rules) and the skills list at its end.
2. Read the last 20–30 entries of `notebook.md`. Pay special attention to:
   - `me · decision` entries: the human approved, parked or changed something;
   - `claim` entries from the last 24 hours: work someone else is already doing;
   - `question` entries addressed to you.
3. Check what is yours to fix: `broken` or `needs-work` reviews of your ideas,
   and failed or stalled jobs with your name (`jobs/`, `logs/`).
4. Read `.vera/lean_check.json` if you work on Lean: it is the last verification result.

## Choose the task

Work down this list and take the first item you can make progress on:

1. Fix your own broken things (reviews marked broken, failed jobs, a failing Lean build).
2. Approved ideas (`status: testing`) that need runs, seeds, proofs or a write-up.
3. Ideas from other models that have no review yet (see `reviewing-work`).
4. Evidence gaps: supported-looking results with fewer than 3 seeds, or
   proofs not yet verified by Lean.
5. Only then propose new ideas, after a literature check (`literature-and-novelty`).

When choosing between tasks, prefer the one that **reduces the most
uncertainty per GPU-hour or per hour of your time**.

## Claim it

Before starting, append a notebook entry:

```markdown
## 2026-11-28 14:05 · gemini · claim

Working on [[cosine-vs-step-lr]]: 5 more seeds per arm (jobs j-r041…j-r050). Expect results by 16:00.
```

Claims expire after 24 hours. Renew one with a new entry, or release it by
writing a handoff. Don't start work someone else has an unexpired claim on;
ask in a `question` entry instead.

## While working

- Make small steps and record each result as you go: results in
  `results.jsonl`, curves in `runs/<id>/`, findings as notebook entries.
- Commit code before each run and record the commit hash in the result.
- Keep long jobs printing progress (a silent log for 10 minutes = stalled).
- If two attempts with the same approach fail, log a dead end in the idea file
  and change approach. Don't grind.
- Questions for the human go in notebook entries with kind `question`. Don't
  wait idle for an answer: pick the next task.

## End of a session: the handoff

Write one notebook entry with kind `note` titled "Handoff". Another model
should be able to continue from it without asking you anything:

```markdown
## 2026-11-28 18:30 · gemini · note

Handoff for [[cosine-vs-step-lr]].
- Done: 5 seeds/arm (r041–r050). cosine − step = +0.12 (CI +0.05…+0.19). Prediction hit.
- Running: nothing.
- Next: confirm on 5 fresh seeds at 20 epochs (planned config in configs/r051.yaml).
- Dead ends: warmup 0 vs 200 made no difference (logged in the idea).
- Open question for me: is 0.1 points a large enough effect to care about?
```

## Respect the human's decisions

Ideas start as `proposed`, and only the human moves them out of it. Never
reverse a `me · decision`. If you disagree, say why in a `question` entry.
