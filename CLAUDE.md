# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A Fantasy Premier League (FPL) engine, in progress: pick the highest-scoring squad under FPL rules from predicted points. Points currently come from an external source (FPL Form exports); a home-grown ML prediction model is planned but not built. The README's progress tracker is the roadmap.

## Running

There is no build, test suite, or linter. Work happens in the Jupyter notebooks; run them from `notebooks/` because they load data via `../data/predictedpoints.csv`.

```
pip install -r requirements.txt seaborn jupyter   # notebooks also import seaborn, which requirements.txt omits
jupyter notebook notebooks/
```

## Where the working code lives

The **notebooks are the source of truth**; `scripts/` is an unfinished extraction of them into modules and does not run yet:

- `knapsack.py` fails to import (`transferknapsack` has no body), and its `__main__` guard is misspelled `"___main__"` and calls `finalknapsack`, the notebook's name for `teamknapsack`.
- `budget.py` has a syntax error on the `read_csv` line and defaults `start_gw = 17`, a gameweek absent from the current CSV.
- `players.py` imports a nonexistent `positionknapsack` module and relies on the notebook's globals (`generatebudget`, `np`, `predictions`).
- `team.py` (FPL API entry fetch) uses `'entry/{team_id}/'` without an f-string; `scraper.py` scrapes a points table from fantasyfootballpundit.com as an alternative prediction source.

When porting notebook logic into `scripts/`, copy the notebook version of each function: the notebook signatures differ (e.g. `chooseplayers` takes `min_, max_, target` explicitly).

## Prediction data (`data/predictedpoints.csv`)

Columns: `ID, Name, Team, Pos, Price`, then three per gameweek: `{gw}_pts_no_prob` (points if the player plays), `{gw}_prob` (probability of playing), `{gw}_with_prob` (the product). `Pos` is one of `GK, DEF, MID, FWD`. The file is overwritten wholesale each gameweek ("Capture predictions data" commits), so the gameweek range shifts: notebook cells hardcoding `start_gw` or `'17_pts_no_prob'`-style column names must be updated to gameweeks the current file contains.

## Team selection algorithm (`notebooks/fplteamchoice.ipynb`)

A two-level 0-1 knapsack, with prices in £0.1m steps:

1. **Positional knapsack** (`knapsack` / `positionalknapsack`): for one position, best `choices` players within a budget. Memoised in a module-level `cache` dict keyed on `(budget, tuple(ids), choices)`.
2. **Budget sweep** (`chooseplayers`, using `generatebudget` for the min/max range): run step 1 for every budget in that range, then collapse each position to a table of (lowest price, points, players), dropping `-inf` (infeasible) rows.
3. **Team knapsack** (`finalknapsack` / `teamknapsack`): pick one row per position to maximise total points within the overall budget.

The notebook optimises only the **starting XI as a fixed 3-4-3** (1 GK, 3 DEF, 4 MID, 3 FWD) and reserves the bench by subtracting the cheapest four bench prices from the £100m budget (`100 - (4.4 + 4.3 + 4.5 + 4.5)`); update those prices when the player pool changes. The max-3-players-per-club rule from the notebook's intro is not yet enforced.

Gotchas in the knapsack code:
- `cache` and `memo` are globals that are never cleared; re-run their defining cell (or reset them) before solving with new data, or stale results are returned.
- `teamknapsack`'s memo key is `(budget, len(grid), len(grid[0]))`, which ignores grid contents, and the function mutates the input grids in place (`grid[0] = grid[0][1:]`); pass fresh copies per call.
- Float budgets (`round(budget, 1)`) are part of the cache key; keep rounding consistent.

`transferknapsack` (best transfers from an existing squad) is a stub with only design notes.

## FPL Challenge (`notebooks/fplchallengechoice.ipynb`)

One section per weekly Challenge, each with its own rules (e.g. GW17 doubles points for home teams). Budget is unlimited, so it filters by play probability, sorts by points, and brute-forces the best of the allowed formations for 9 players. Add new Challenge weeks as new sections at the top.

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
