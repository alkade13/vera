# Contributing to Vera

Thanks for helping. Forks are welcome: change anything you like in your own
copy. Pull requests here are reviewed before they're merged, so nothing you do
in a fork changes this repository.

## Setup

```bash
git clone https://github.com/alkade13/vera.git
```

```bash
cd vera
```

```bash
pip install -r requirements.txt pytest pyflakes
```

```bash
python launch.py --demo
```

## How the code is organised

| File | Rule |
|---|---|
| `app.py` | All Streamlit UI. Settings live at the top. |
| `workspace.py`, `lean.py`, `stats.py` | Reading and analysing workspace files. **No Streamlit imports**, so they stay testable and reusable. |
| `launch.py`, `setup_agents.py`, `gpu_queue.py`, `seed_demo.py` | **Standard library only**: they must run before the requirements are installed. |
| `agent_rules.md`, `skills/*/SKILL.md` | Text the AI agents read. Keep it short, concrete and true. |

Keep compatibility with **Streamlit 1.40** (the minimum) and the latest
release, and with Python 3.9+. The CI runs both.

## Before opening a pull request

```bash
python -m pyflakes *.py tests/*.py
```

```bash
python -m pytest -q
```

If you changed the UI, run `python launch.py --demo` and click through the pages you touched.

## Adding a skill

Create `skills/<name>/SKILL.md` with a `name` and a double-quoted
`description` (what it covers and when to use it) in the frontmatter.
`setup_agents.py` installs it into workspaces and lists it in their `AGENTS.md`.
