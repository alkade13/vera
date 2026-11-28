# Vera

**A research lab for you and your AI agents, for maths and ML.**

*Vera* comes from the Latin *verus*, "true".
The aim is to find out which results actually hold: proofs that Lean has
checked, and experiments whose numbers survive the seed noise.

Vera is a local dashboard for a research workspace shared by several AI models
(Claude, GPT and Gemini) and you. It reads the workspace's plain files: ideas,
reviews, a lab notebook, experiment results, training curves, jobs, Lean
proofs and spend. It refreshes itself while you watch, and gives the models
playbooks ("skills") that make their research more likely to hold up.

It runs on your own computer, and you can open it from your phone over Tailscale.

## What you get

**Maths**
- Conjectures and open problems as their own kind of idea, tracked from an
  informal statement, to a Lean statement, to a proof with gaps, to a proof
  **verified by Lean** (it builds, and `#print axioms` shows only the standard axioms).
- A Lean page: every theorem and its status, the lemmas each proof relies on
  (so "proved modulo a sorry lemma" is visible), build errors, and a dependency graph.
- Counterexample claims and computational evidence linked to each conjecture.
- LaTeX math (`$…$`, `$$…$$`) rendered in ideas, reviews and the notebook.

**ML**
- Runs grouped by seed, with mean ± 95% confidence intervals, a warning when there
  are fewer than 3 seeds, and a Welch test for "is this difference real or seed noise?".
- Sweep views (which hyperparameters matter, best settings) and automatic ablation tables.
- Predictions written *before* runs, scored against the results, with a per-agent hit rate.
- Live training curves, config diffs, and charts coloured by agent.
- A GPU job queue that starts queued jobs when the 8 GB card has room.

**Working with the models**
- A "Needs me" inbox: ideas awaiting approval, broken reviews, failed or stalled
  jobs, claimed counterexamples, "proved" claims Lean hasn't verified, and a failing Lean build.
- 11 skills the models read before a task: Lean formalisation, attacking open
  problems, proof review, ML experiment design, debugging training, statistics
  and reporting, training on an 8 GB GPU, the research loop and handoffs,
  literature and novelty, reviewing work, and writing up.
- One shared rules file (`AGENTS.md`), with `CLAUDE.md`, `GEMINI.md` and `GPT.md` linked to it.

## Quick start

You need Python 3.9 or newer.

```bash
git clone https://github.com/alkade13/vera.git
```

Then open the `vera` folder and:

- **macOS**: double-click `Vera.command`.
- **Windows**: double-click `Vera.bat`.
- **Linux or any terminal**: run `python3 launch.py`. Add `--shortcut` once to put it in your app menu.

The first start takes a couple of minutes while it installs Streamlit and
pandas into a private `.venv` folder. After that it opens in a few seconds, in a
window of its own if Chrome, Edge, Brave or Chromium is installed. Keep the terminal
window open while you use it; closing it stops the dashboard.

To look around first: `python3 launch.py --demo` opens a sample workspace, and
`python3 launch.py --demo --live` keeps adding runs, notebook entries and ideas
so you can watch it update.

## Use it on your workspace

On first start the dashboard looks for folders that look like a research
workspace (an `AGENTS.md`, `ideas/`, `notebook.md`, …) in your home folder,
Desktop, Documents and next to this folder. If it finds exactly one, it opens it.
Otherwise it asks. Your choice is remembered in `local.json`, which is not in git.

You can also pass a path (`python3 launch.py ~/research`), set
`RESEARCH_WORKSPACE`, or set `WORKSPACE` at the top of `app.py`. Change it any
time from the sidebar.

## Tell the models how to work with it

The dashboard only shows what the models write in the formats it reads. Click
**Update agent instructions** on the **Rules** page, or run:

```bash
python3 setup_agents.py ~/research --dry-run
```

```bash
python3 setup_agents.py ~/research
```

This:

- adds a "Working with the dashboard" section to `AGENTS.md`, between marker
  comments. The text is `agent_rules.md`: each model's name, the exact file
  formats, how to queue GPU jobs, what "verified" means, and so on. Re-running it
  updates only that section;
- links `GEMINI.md` and `GPT.md` to `AGENTS.md`, the same way as `CLAUDE.md`.
  Gemini CLI reads `GEMINI.md` and Codex reads `AGENTS.md` itself;
- copies the skills into `skills/` and links `.claude/skills` to them, so Claude
  Code loads them natively. They are also listed in `AGENTS.md`, so the other models read them.

It never overwrites a file or skill you've edited; it tells you instead.

## Lean verification

Static analysis (which theorems still contain `sorry`, and what each relies on)
works without Lean installed. To have Lean itself check proofs, install Lean with
[elan](https://github.com/leanprover/elan), keep a Lake project in the
workspace (a `lakefile.toml` or `lakefile.lean`, usually in `proofs/`), and press
**Verify with Lean**. It runs as a background job:

1. `lake build`;
2. `#print axioms` for every theorem.

A theorem is **verified** only if the build passes and it depends on nothing beyond
`propext`, `Classical.choice` and `Quot.sound`. `sorryAx` (a sorry somewhere
below it), `Lean.ofReduceBool` (from `native_decide`) and custom axioms are
flagged. The result goes to `.vera/lean_check.json`, where the models can
read it too. From a terminal: `python3 lean.py verify ~/research`.

For maths ideas, put `type: conjecture` and `lean: Namespace.theorem_name` in
the frontmatter, and the idea's page shows its formal status.

## GPU job queue

Models queue work by writing `jobs/<id>.json` with `"status": "queued"`, a
`"cmd"`, and an estimate `"gpu_mem_gb"`. Press **Start queue** on the Jobs page,
or run `python3 gpu_queue.py ~/research`. The queue starts jobs in priority order
once the GPU has room, sets `CUDA_VISIBLE_DEVICES`, writes the output to the job's log,
and records how each job ended. It keeps running after you close the dashboard,
and jobs keep running if the queue stops. The page also has **Run next** and **Cancel**.

> **Security:** the queue runs each queued job's `cmd` on your computer. Only start
> it for workspaces where you trust everything that can write to `jobs/`.

## Pages

| Page | What's there |
|---|---|
| Overview | Headline numbers, the "Needs me" inbox (approve or park ideas there), recent activity including `git log` |
| Ideas | Board by status with filters (experiments / maths); idea pages with rendered markdown and math, status buttons, formal status, evidence, runs with seed statistics, reviews, backlinks |
| Notebook | The shared lab notebook, filterable; add entries as `me` |
| Results | Runs table, metric charts, Seeds & noise, Sweeps & ablations, Predictions, Compare configs, live Training curves |
| Jobs & GPU | Job status with stall detection, the queue, `nvidia-smi` memory and utilisation, log tails |
| Lean & proofs | Theorem statuses, Lean verification, dependency graph, Lean and LaTeX files |
| Graph | Ideas, reviews, runs and Lean theorems as one clickable graph |
| Search | Full text across everything, including the ends of job logs |
| Spend | Cost or tokens per model per day |
| Rules | `AGENTS.md`, which file each model reads, the skills and their status |

## What it writes to your files

It only reads, except when you act:

| You do | It changes |
|---|---|
| Change a status (button or inbox) | Just the `status:` line of that idea (and a `me · decision` notebook entry, which you can turn off with `LOG_STATUS_CHANGES`) |
| New idea / notebook entry | A new file in `ideas/`, or an appended entry in `notebook.md` |
| Verify with Lean | A job file and log, and `.vera/lean_check.json` |
| Start queue / Run next / Cancel | Starts `gpu_queue.py`; edits the chosen job file |
| Update agent instructions | As described above |

## Open it on your phone (Tailscale)

Install Tailscale on your computer and phone, signed in to the same account, then run:

```bash
python3 launch.py --phone
```

It listens only on your Tailscale address (not your Wi-Fi), and prints the
address to open on your phone. Alternatively, use `tailscale serve --bg 8501`
for an HTTPS address. The dashboard has no login of its own, so anyone on your
tailnet can use it. Don't use `tailscale funnel`.

## Customising

Settings are at the top of `app.py`: statuses, colours, refresh rate, stall
threshold, GPU size, queue limits, and maths labels. File locations are at the
top of `workspace.py`.

| File | What it does |
|---|---|
| `app.py` | The Streamlit UI |
| `workspace.py` | Reads the workspace files (no Streamlit) |
| `lean.py` | Lean analysis and verification (no Streamlit) |
| `stats.py` | Seeds, CIs, Welch tests, sweeps, ablations, prediction scoring (no Streamlit, no SciPy) |
| `gpu_queue.py` | The GPU job queue (standard library only) |
| `setup_agents.py`, `agent_rules.md`, `skills/` | What the models are told |
| `launch.py`, `Vera.command`, `Vera.bat` | Starting it like an app |
| `seed_demo.py` | The demo workspace |

## Development

```bash
pip install -r requirements.txt pytest pyflakes
```

```bash
python -m pytest -q
```

Tested with Streamlit 1.40 and 1.67 and pandas 2.3 and 3.0 on Python 3.13. The code
needs Python 3.9+, and GitHub Actions runs the tests on Python 3.9 and 3.12 on every push. See
[CONTRIBUTING.md](CONTRIBUTING.md). MIT licence.
