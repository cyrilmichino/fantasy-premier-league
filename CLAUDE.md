# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

An FPL (Fantasy Premier League) transfer-planning tool: given a manager's team ID, it imports their squad, loads predicted points, and recommends this gameweek's transfers (or "roll"). Spec: [`docs/prd.md`](docs/prd.md); deferred ideas: [`docs/later.md`](docs/later.md). The old notebooks/scripts prototype lives on the `legacy-2024-25` tag, not on `main`.

## Backend (`backend/`)

```
cd backend
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest                                    # full suite
.venv/bin/pytest tests/test_x.py::test_y -v         # single test
.venv/bin/ruff check .
```

## Package layout (`backend/fpl_solver/`)

- `rules.py` — FPL rule constants (squad quota, XI bounds, club limit, transfers, chips).
- `domain.py` — `Player`, `Gameweek`, `OwnedPlayer`, `SquadState`, `Prediction`.
- `fpl_api.py` / `squad.py` — FPL API client and squad/chip/selling-price derivation.
- `sources/` — one module per prediction source; each normalises to a `Prediction` record.
- `optimiser/model.py` — `solve()`, the single PuLP ILP solve.
- `optimiser/plans.py` — `plan_options()`, builds the roll baseline + top-N plans from `solve()`.

## Conventions

Prices and bank are `int` tenths of £1m everywhere (FPL's `now_cost`); only format as £m at the CLI edge.

## How we build

- **Specs and plans** live in `docs/`: `prd.md` is the v1 spec, `later.md` holds deferred ideas, and `plans/` holds implementation plans.
- **Execution:** run a plan with `superpowers:subagent-driven-development`. A fresh subagent builds each task, then a spec review and a code-quality review run before the next task. Implementers follow `superpowers:test-driven-development` and `superpowers:verification-before-completion`.
- **PRs:** one branch and one PR per function, cut from `main`. Each PR has an outcome someone can verify before merge (plans mark these as PR checkpoints). Its description gives the verify command and the expected result.
- **Green** means CI passes on the PR (`.github/workflows/ci.yml`: `pytest` + `ruff`).
- **Review, then merge:**
  1. Run `/code-review high --comment` on the PR as soon as it opens.
  2. Fix the real findings and push. Reply on each comment with what was fixed, or why the code stays as it is.
  3. Once CI is green, squash-merge it yourself with `gh pr merge --squash --delete-branch`.
  4. Start the next PR from the updated `main`.

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

Rules:
- For codebase questions, first run `graphify query "<question>"` when graphify-out/graph.json exists. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
