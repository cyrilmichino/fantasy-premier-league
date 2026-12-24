# Phase 1: Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A tested Python engine that imports a manager's squad by FPL team ID, loads predicted points from the launch sources, and returns the roll baseline plus up to 5 transfer plans, usable today through a CLI.

**Architecture:** Pure-Python package `backend/fpl_solver/` with no web layer yet. The FPL API client returns raw JSON, and small parsers turn it into frozen dataclasses. Each prediction source normalises to one `Prediction` record. The optimiser is a single PuLP integer programme that `plans.py` re-solves with no-good cuts to get distinct alternatives. Phase 2 wraps this in FastAPI and Postgres without changing these interfaces.

**Tech Stack:** Python ≥3.11, httpx, PuLP (bundled CBC), pytest, ruff, GitHub Actions. Local env via `venv` + pip (no uv or Docker on the dev machine yet).

**Workflow:** follow `## How we build` in `CLAUDE.md`. This plan ships as three PRs, each cut from `main` after the previous one merges; the PR checkpoints below name the branch, the scope and the verify step.

**Spec:** [`docs/prd.md`](../prd.md)

## Global Constraints

- Prices and bank are `int` tenths of £1m everywhere (FPL's `now_cost`); format as £m only at the CLI edge.
- Positions are `"GK" | "DEF" | "MID" | "FWD"` (FPL `element_type` 1–4; skip any other type).
- Chips use FPL API names: `"wildcard" | "freehit" | "bboost" | "3xc"`.
- Rules constants (in `fpl_solver/rules.py`): squad quota GK 2 / DEF 5 / MID 5 / FWD 3; XI GK exactly 1, DEF 3–5, MID 2–5, FWD 1–3; club limit 3; max free transfers 5; hit cost 4; captain ×2, Triple Captain ×3; second half-season starts GW20; last gameweek 38.
- Settings defaults: horizon 5 (allowed 1–6), decay 0.9, hits off, max hits 1, minimum gain 1.0, minimum play probability 0.75, 5 plans.
- FPL API base URL `https://fantasy.premierleague.com/api/`; send a descriptive `User-Agent`; never call it in tests (use `httpx.MockTransport`).
- If a third-party source needs a login or forbids automated access, stop that task and report back. Don't work around it.

## Review Focus

- **Free Hit played in the latest gameweek:** the picks endpoint shows the Free Hit team. The import must return the pre-Free Hit squad and bank. Test lives in Task 4.
- **Transfers already made for the upcoming gameweek:** the import must apply them to squad and bank rather than showing the stale squad. Test lives in Task 4.
- **Price fell below purchase price:** selling price is the current price, not the purchase price; a rise of 3 sells for +1 (half, rounded down). Test lives in Task 4.
- **Ambiguous third-party names** (two players called "Gabriel", accents like "Gyökeres" vs "Gyokeres"): match within team and position, never map two rows to one player, and report unmatched rows instead of guessing. Tests live in Task 7.
- **Impossible requests** (horizon past what the source covers, locking a player not owned, locking and banning the same player, horizon outside 1–6): raise `InfeasibleError` with a readable message, never a solver crash or empty result. Tests live in Tasks 10 and 11.

---

## File Structure

```
backend/
  pyproject.toml
  fpl_solver/
    __init__.py
    __main__.py          # python -m fpl_solver → cli.main()
    rules.py             # FPL rule constants
    domain.py            # Player, Gameweek, OwnedPlayer, SquadState, Prediction
    fpl_api.py           # FplClient + bootstrap parsers + errors
    squad.py             # selling prices, chips, load_squad
    cli.py               # argparse CLI
    sources/
      __init__.py
      base.py            # PredictionSource protocol, SourceError
      fpl_official.py
      matching.py        # third-party name → FPL id
      fpl_copilot.py
      onside.py
      consensus.py
      registry.py        # fetch_predictions(source_id, …)
    optimiser/
      __init__.py
      types.py           # Settings, Plan, PlanSet, InfeasibleError
      model.py           # solve(): one ILP solve
      plans.py           # plan_options(): roll + top-N
  tests/
    factories.py         # synthetic players / bootstrap / entry JSON
    fixtures/            # captured third-party samples (Tasks 8–9)
    test_*.py
```

---

### Task 1: Repo reset and backend scaffold

**Files:**
- Delete: `notebooks/`, `scripts/`, `data/`, `requirements.txt`
- Modify: `README.md`, `CLAUDE.md`, `.gitignore`
- Create: `backend/pyproject.toml`, `backend/fpl_solver/__init__.py`, `backend/fpl_solver/rules.py`, `backend/tests/test_rules.py`, `.github/workflows/ci.yml`

**Interfaces:**
- Produces: `fpl_solver.rules` constants `SQUAD_QUOTA: dict[str,int]`, `XI_MIN: dict[str,int]`, `XI_MAX: dict[str,int]`, `CLUB_LIMIT = 3`, `MAX_FREE_TRANSFERS = 5`, `HIT_COST = 4`, `CAPTAIN_MULTIPLIER = 2`, `TRIPLE_CAPTAIN_MULTIPLIER = 3`, `SECOND_HALF_START = 20`, `LAST_GAMEWEEK = 38`, `CHIPS: frozenset[str]`.

- [ ] **Step 1: Tag the legacy code and branch**

```bash
git tag legacy-2024-25 && git push origin legacy-2024-25 && git checkout -b phase-1/squad-import
```

- [ ] **Step 2: Remove legacy files**: `git rm -r notebooks scripts data requirements.txt`

- [ ] **Step 3: Create `backend/pyproject.toml`**: project `fpl-solver`, `requires-python = ">=3.11"`, dependencies `httpx>=0.27`, `pulp>=2.8`; optional `dev` extra `pytest>=8`, `ruff>=0.6`; `[tool.pytest.ini_options] testpaths = ["tests"]`; `[tool.ruff] line-length = 100`.

- [ ] **Step 4: Write the failing test** `backend/tests/test_rules.py`

```python
from fpl_solver import rules

def test_squad_quota_sums_to_fifteen():
    assert sum(rules.SQUAD_QUOTA.values()) == 15

def test_xi_bounds_allow_eleven():
    assert sum(rules.XI_MIN.values()) <= 11 <= sum(rules.XI_MAX.values())
    assert rules.XI_MIN["GK"] == rules.XI_MAX["GK"] == 1
```

- [ ] **Step 5: Set up env and run to see it fail**

```bash
cd backend && python3 -m venv .venv && .venv/bin/pip install -e '.[dev]' && .venv/bin/pytest
```
Expected: FAIL (`ImportError: cannot import name 'rules'`).

- [ ] **Step 6: Implement `fpl_solver/rules.py`** with the constants under Interfaces, values from Global Constraints.

- [ ] **Step 7: Run tests and lint**: `.venv/bin/pytest && .venv/bin/ruff check .`. Expected: 2 passed, no lint errors.

- [ ] **Step 8: CI**: `.github/workflows/ci.yml`, triggered on `pull_request` and on `push` to `main`. One job on `ubuntu-latest` with `defaults.run.working-directory: backend`. Steps: `actions/checkout@v4`; `actions/setup-python@v5` with `python-version: "3.11"` and pip caching on `backend/pyproject.toml`; `pip install -e '.[dev]'`; `ruff check .`; `pytest`.

- [ ] **Step 9: Docs**
  - `.gitignore`: add `backend/.venv/` and `graphify-out/` (the knowledge graph is a local artifact rebuilt with `graphify update .`).
  - `README.md`: replace with a short description, a link to `docs/prd.md`, and the backend setup and test commands from Step 5.
  - `CLAUDE.md`: replace everything above `## How we build`, keeping that section and `## graphify` verbatim. Cover:
    - what the product is, pointing to `docs/prd.md` and `docs/later.md`;
    - the backend commands: setup, `pytest`, a single test (`.venv/bin/pytest tests/test_x.py::test_y -v`), `ruff check .`;
    - the package layout (sources normalise to `Prediction`; optimiser = `model.solve` + `plans.plan_options`);
    - the prices-in-tenths convention;
    - that `legacy-2024-25` holds the old notebooks.

- [ ] **Step 10: Commit**

```bash
git add -A && git commit -m "chore: reset repo for rebuild and scaffold backend package"
```

---

### Task 2: Domain types and test factories

**Files:**
- Create: `backend/fpl_solver/domain.py`, `backend/tests/factories.py`, `backend/tests/test_domain.py`

**Interfaces:**
- Produces (all `@dataclass(frozen=True)`):
  - `Player(id: int, web_name: str, full_name: str, team_id: int, team_short: str, position: Position, price: int, status: str, chance_next: float)`. `chance_next` is 0–1 and never None.
  - `Gameweek(id: int, deadline: datetime, finished: bool, is_current: bool, is_next: bool)`
  - `OwnedPlayer(player_id: int, purchase_price: int, selling_price: int)`
  - `SquadState(team_id: int, next_gw: int, players: tuple[OwnedPlayer, ...], bank: int, free_transfers: int, chips_available: frozenset[str])`. It also has `.ids -> frozenset[int]`.
  - `Prediction(player_id: int, gameweek: int, xp: float, play_prob: float | None)`. `xp` is already probability-weighted.
  - Type aliases: `Position = Literal["GK","DEF","MID","FWD"]`, `Chip = Literal["wildcard","freehit","bboost","3xc"]`.
- `tests/factories.py` produces:
  - `make_player(id, position, team_id, price=50, **kw) -> Player`
  - `make_pool(per_team=(2,5,5,3), teams=20, price=50) -> dict[int, Player]`: ids are sequential and teams cycle 1..20.
  - `make_squad(players, ids, bank=0, free_transfers=1, next_gw=10, chips=rules.CHIPS) -> SquadState`: purchase and selling prices equal current price.
  - `flat_predictions(players, gws, xp=2.0, overrides: dict[tuple[int,int], float] = {}) -> list[Prediction]`
  - `make_bootstrap(players, gw_next=10) -> dict`: has keys `elements`, `teams`, `events` shaped like FPL bootstrap-static, with `ep_next` = `"2.0"` and `chance_of_playing_next_round` = `None`.

- [ ] **Step 1: Write the failing tests**

```python
from tests.factories import make_pool, make_squad

def test_pool_has_enough_players_per_position():
    pool = make_pool()
    assert sum(p.position == "GK" for p in pool.values()) == 40

def test_squad_ids():
    pool = make_pool()
    squad = make_squad(pool, [1, 2, 3])
    assert squad.ids == frozenset({1, 2, 3})
```

- [ ] **Step 2: Run to verify failure**: `.venv/bin/pytest tests/test_domain.py -v`. Expected: FAIL (ImportError).
- [ ] **Step 3: Implement `domain.py` and `tests/factories.py`** per Interfaces. Add an empty `tests/__init__.py` so `tests.factories` imports.
- [ ] **Step 4: Run**: `.venv/bin/pytest -v`. Expected: all pass.
- [ ] **Step 5: Commit**: `git add backend && git commit -m "feat: domain types and test factories"`

---

### Task 3: FPL API client and bootstrap parsers

**Files:**
- Create: `backend/fpl_solver/fpl_api.py`, `backend/tests/test_fpl_api.py`

**Interfaces:**
- Consumes: `Player`, `Gameweek` (Task 2); `make_bootstrap` (Task 2 factories).
- Produces:
  - `class FplClient(http: httpx.Client | None = None, base_url: str = BASE_URL)` with methods `bootstrap() -> dict`, `entry(team_id: int) -> dict`, `entry_history(team_id) -> dict`, `entry_transfers(team_id) -> list[dict]`, `entry_picks(team_id, gw: int) -> dict`, `element_summary(player_id: int) -> dict`. It caches `bootstrap()` for the client's lifetime.
  - Exceptions `TeamNotFound(Exception)` (HTTP 404 on any `entry/` path) and `FplUnavailable(Exception)` (5xx, timeouts, connection errors).
  - `parse_players(bootstrap: dict) -> dict[int, Player]`: `price = now_cost`, `full_name = f"{first_name} {second_name}"`, and `chance_next` = `chance_of_playing_next_round / 100` if not None, else `1.0` when `status == "a"`, else `0.0`.
  - `parse_gameweeks(bootstrap: dict) -> list[Gameweek]`
  - `next_gameweek(gameweeks: list[Gameweek]) -> Gameweek`: raises `ValueError("season finished")` when none is next.

- [ ] **Step 1: Write the failing tests**: build the client over `httpx.MockTransport`.

```python
def test_parse_players_maps_position_price_and_chance():
    boot = make_bootstrap(make_pool())
    boot["elements"][0].update(chance_of_playing_next_round=50, status="d")
    players = parse_players(boot)
    p = players[boot["elements"][0]["id"]]
    assert p.position == "GK" and p.price == 50 and p.chance_next == 0.5

def test_unavailable_without_news_has_zero_chance(): ...   # status "u", chance None → 0.0
def test_next_gameweek_picks_is_next(): ...                 # events with is_next on GW10 → id 10
def test_entry_404_raises_team_not_found(): ...             # MockTransport returns 404 → TeamNotFound
def test_server_error_raises_unavailable(): ...             # 503 → FplUnavailable
def test_bootstrap_cached(): ...                            # two calls, transport hit once
```

- [ ] **Step 2: Run to verify failure**: `.venv/bin/pytest tests/test_fpl_api.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `fpl_api.py`** per Interfaces. Use httpx with a 10s timeout and `User-Agent: fpl-solver/0.1`.
- [ ] **Step 4: Run**: Expected: PASS.
- [ ] **Step 5: Commit**: `git commit -am "feat: FPL API client and bootstrap parsers"` (use `git add` for new files).

---

### Task 4: Squad import (selling prices, bank, Free Hit revert, pending transfers)

**Files:**
- Create: `backend/fpl_solver/squad.py`, `backend/tests/test_squad.py`; extend `tests/factories.py` with `make_entry_responses(...)` that returns a `MockTransport` handler serving `entry/`, `history/`, `transfers/`, `picks/` and `element-summary/` JSON.

**Interfaces:**
- Consumes: `FplClient` (Task 3), `Player`, `OwnedPlayer`, `SquadState` (Task 2).
- Produces:
  - `selling_price(purchase: int, now: int) -> int`
  - `load_squad(client: FplClient, team_id: int, players: dict[int, Player], next_gw: int, free_transfers: int) -> SquadState`. `free_transfers` is the user's answer (0–5) and passes through unchanged; the public API doesn't expose it. It uses `chips_available` from Task 5; until Task 5 lands, stub it to return `rules.CHIPS`.

Rules `load_squad` implements, in order:
1. **Last gameweek:** `latest = next_gw - 1`. If `history["chips"]` has `freehit` at `latest`, the squad source is gameweek `latest - 1`; otherwise it's `latest`.
2. **Squad and bank:** the squad is `entry_picks(team_id, source_gw)["picks"][*]["element"]`. The bank is `history["current"]` row `event == source_gw`, field `bank`.
3. **Purchase price:** take the most recent transfer with `element_in == pid` and `event <= next_gw`, ignoring transfers in Free Hit gameweeks, and use its `element_in_cost`. If there is none, use `element_summary(pid)["history"]` `value` at `round == entry["started_event"]`, falling back to the earliest row, then the current price.
4. **Pending transfers:** transfers with `event == next_gw` are applied: swap `element_out` for `element_in` and `bank += selling_price(out) - element_in_cost`. Free transfers are not adjusted: the user enters the number FPL shows, which already accounts for pending transfers.

- [ ] **Step 1: Write the failing tests**

```python
def test_selling_price_rise_rounds_down():
    assert selling_price(purchase=50, now=53) == 51

def test_selling_price_after_fall_is_current():
    assert selling_price(purchase=50, now=48) == 48

def test_load_squad_uses_latest_picks_and_bank(): ...       # 15 ids from picks GW9, bank from history GW9
def test_purchase_price_from_transfer_history(): ...        # bought at 60, now 64 → selling 62
def test_free_hit_last_gw_restores_previous_squad_and_bank(): ...  # chips [{"name":"freehit","event":9}] → picks/bank of GW8
def test_pending_transfers_applied(): ...                   # transfer event 10: out A (sell 50) in B (cost 55), bank 10 → bank 5, B in squad, free_transfers unchanged
```

- [ ] **Step 2: Run to verify failure**: `.venv/bin/pytest tests/test_squad.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `selling_price` and `load_squad`.** `selling_price` returns `purchase + (now - purchase) // 2` if `now > purchase` else `now`.
- [ ] **Step 4: Run**: Expected: PASS.
- [ ] **Step 5: Commit**: `git commit -m "feat: derive squad, selling prices and bank from public FPL history"`

---

### Task 5: Chip availability

**Files:**
- Modify: `backend/fpl_solver/squad.py` (replace the Task 4 stub)
- Test: `backend/tests/test_squad.py`

**Interfaces:**
- Produces: `chips_available(chips_used: list[dict], gw: int) -> frozenset[str]`

Each chip can be used once per half-season (GW1–19, GW20–38). `chips_available` returns `CHIPS` minus the chips in `history["chips"]` whose `event` falls in the same half as `gw`.

- [ ] **Step 1: Write the failing tests**

```python
def test_used_chip_unavailable_in_same_half():
    used = [{"name": "wildcard", "event": 5}]
    assert "wildcard" not in chips_available(used, gw=12)
    assert "freehit" in chips_available(used, gw=12)

def test_chips_reset_in_second_half():
    used = [{"name": "wildcard", "event": 5}]
    assert "wildcard" in chips_available(used, gw=21)

def test_gw19_is_first_half_gw20_is_second(): ...  # chip used GW19 → unavailable at GW19, available at GW20
```

- [ ] **Step 2: Run to verify failure.** Expected: FAIL.
- [ ] **Step 3: Implement; wire into `load_squad`** (`chips_available(history["chips"], next_gw)`).
- [ ] **Step 4: Run** `.venv/bin/pytest -v`. Expected: all pass.
- [ ] **Step 5: Commit**: `git commit -m "feat: chip availability per half-season"`

---

### PR checkpoint 1: squad import

- **Branch:** `phase-1/squad-import` (Tasks 1–5).
- **Outcome:** a real team ID loads its squad, selling prices, bank and available chips from the live FPL API.
- **Verify** (put this in the PR description with your own team ID):

```bash
cd backend && .venv/bin/python -c "
from fpl_solver.fpl_api import FplClient, parse_players, parse_gameweeks, next_gameweek
from fpl_solver.squad import load_squad
c = FplClient(); b = c.bootstrap(); pl = parse_players(b); gw = next_gameweek(parse_gameweeks(b)).id
s = load_squad(c, TEAM_ID, pl, gw, free_transfers=1)
print(gw, s.bank, sorted(s.chips_available)); [print(pl[o.player_id].web_name, o.selling_price) for o in s.players]"
```

Expected: 15 players matching the FPL app's "Pick team" page, with bank and chips matching too.
- Open the PR, review it, merge it (per `CLAUDE.md`), then cut `phase-1/prediction-sources` from `main`.

---

### Task 6: Prediction source protocol, FPL official source, consensus

**Files:**
- Create: `backend/fpl_solver/sources/{__init__,base,fpl_official,consensus}.py`, `backend/tests/test_sources.py`

**Interfaces:**
- Consumes: `Prediction`, `make_bootstrap`.
- Produces:
  - `base.py`: `class PredictionSource(Protocol)` with attributes `id: str`, `name: str`, `url: str` and method `fetch(self, gameweeks: range) -> list[Prediction]`; `class SourceError(Exception)`; `coverage(preds: list[Prediction]) -> set[int]`.
  - `fpl_official.py`: `class FplOfficial(bootstrap: dict, next_gw: int)` with `id="fpl_official"`, `name="FPL official"`, `url="https://fantasy.premierleague.com"`. `fetch` returns `xp=float(ep_next)` and `play_prob=None` for `next_gw` only, and `[]` if `next_gw` isn't in `gameweeks`.
  - `consensus.py`: `consensus(by_source: Mapping[str, list[Prediction]]) -> list[Prediction]`. For each `(player_id, gameweek)` it takes the mean `xp` over the sources that have that pair, and the mean of non-None `play_prob` (None if all are None).

- [ ] **Step 1: Write the failing tests**

```python
def test_official_only_covers_next_gw():
    preds = FplOfficial(make_bootstrap(make_pool()), next_gw=10).fetch(range(10, 15))
    assert coverage(preds) == {10} and preds[0].xp == 2.0

def test_consensus_averages_only_covering_sources():
    a = [Prediction(1, 10, 4.0, None), Prediction(1, 11, 6.0, 0.9)]
    b = [Prediction(1, 10, 2.0, 0.5)]
    out = {(p.player_id, p.gameweek): p for p in consensus({"a": a, "b": b})}
    assert out[(1, 10)].xp == 3.0 and out[(1, 10)].play_prob == 0.5
    assert out[(1, 11)].xp == 6.0
```

- [ ] **Step 2: Run to verify failure.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit**: `git commit -m "feat: prediction source protocol, FPL official source and consensus"`

---

### Task 7: Third-party player matching

**Files:**
- Create: `backend/fpl_solver/sources/matching.py`, `backend/tests/test_matching.py`

**Interfaces:**
- Consumes: `Player`.
- Produces:
  - `@dataclass(frozen=True) class ExternalRow(name: str, team: str, position: Position | None = None)`
  - `normalise(s: str) -> str`: NFKD normalisation, strips accents, lowercases, and collapses non-alphanumerics to single spaces.
  - `match_players(rows: list[ExternalRow], players: dict[int, Player], team_aliases: dict[str, int]) -> tuple[dict[int, int], list[ExternalRow]]`: returns row index → player id, plus the unmatched rows.
  - `team_aliases(bootstrap: dict) -> dict[str, int]`: maps normalised `name` and `short_name` → team id.

The matcher works in tiers. The candidates are players in the row's team, and its position when given:
1. Exact normalised match against `web_name` or `full_name`.
2. A unique candidate whose normalised `full_name` contains the row name, or vice versa.
3. A unique `difflib.get_close_matches(..., cutoff=0.85)` hit.

A player already claimed by an earlier row isn't eligible again. Any row that fails every tier goes to unmatched.

- [ ] **Step 1: Write the failing tests**

```python
def test_accents_match():          # row "Gyokeres" ARS FWD ↔ Player web_name "Gyökeres"
def test_same_name_split_by_team(): # "Gabriel" ARS DEF vs "Gabriel" (another club) → ARS one
def test_ambiguous_within_team_unmatched():  # two "Gabriel" candidates in same team/position, no full-name hit → unmatched
def test_player_never_claimed_twice():       # two rows resolving to one player → second unmatched
def test_unknown_team_unmatched():
```

- [ ] **Step 2: Run to verify failure.** Expected: FAIL.
- [ ] **Step 3: Implement** with the stdlib only (`unicodedata`, `difflib`, `re`).
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit**: `git commit -m "feat: match third-party player names to FPL ids"`

---

### Task 8: FPL Copilot source (spike + adapter)

**Files:**
- Create: `backend/fpl_solver/sources/fpl_copilot.py`, `backend/tests/fixtures/fpl_copilot_sample.csv`, `backend/tests/test_fpl_copilot.py`

**Interfaces:**
- Consumes: `ExternalRow`, `match_players`, `team_aliases` (Task 7); `Prediction`, `SourceError` (Task 6).
- Produces:
  - `parse_copilot_csv(text: str, players: dict[int, Player], aliases: dict[str, int]) -> tuple[list[Prediction], list[ExternalRow]]`
  - `class FplCopilot(http: httpx.Client, players, aliases)` with `id="fpl_copilot"`, `name="FPL Copilot"`, `url="https://fplcopilot.com/expected-points"`. `fetch(gameweeks)` downloads the CSV, parses it, filters to `gameweeks`, and raises `SourceError` on HTTP failure or when over 5% of rows are unmatched.

- [ ] **Step 1: Spike.** Find the CSV export on https://fplcopilot.com/expected-points (no sign-up expected). Check robots.txt and the terms.
  - **Stop condition:** if download needs a login or automation is disallowed, stop and report back.
  - Otherwise save the first 30 data rows plus the header to `tests/fixtures/fpl_copilot_sample.csv`.
  - Record the download URL and column → field mapping (player name, team, position, per-GW xP columns, minutes or probability if present) in the module docstring.
- [ ] **Step 2: Write the failing test.**
  - Assert that one player from the fixture parses to the exact xP values in the CSV for two gameweeks.
  - Assert that no fixture rows are unmatched against a pool built from those rows' names and teams.
- [ ] **Step 3: Run to verify failure.** Expected: FAIL.
- [ ] **Step 4: Implement** using `csv.DictReader` and the Task 7 matcher. `play_prob` comes from the CSV's minutes or probability column if one exists, else None.
- [ ] **Step 5: Run.** Expected: PASS.
- [ ] **Step 6: Commit**: `git commit -m "feat: FPL Copilot prediction source"`

---

### Task 9: Onside Arena source (spike + adapter)

**Files:**
- Create: `backend/fpl_solver/sources/onside.py`, `backend/tests/fixtures/onside_sample.json`, `backend/tests/test_onside.py`

**Interfaces:**
- Produces: `parse_onside(payload: dict | list, players, aliases) -> tuple[list[Prediction], list[ExternalRow]]` and `class Onside(http, players, aliases)` with `id="onside"`, `name="Onside Arena"`, `url="https://onsidearena.com/fpl-ai"`. It has the same `fetch` contract and `SourceError` rules as Task 8. If the payload carries FPL element ids, it maps them directly and skips the matcher.

- [ ] **Step 1: Spike.**
  - Find the per-player projections endpoint under `https://onsidearena.com/api/v1/` (check the network calls on /fpl-ai or their MCP server's tool list).
  - Record how many gameweeks ahead it covers. The PRD's `onside` horizon row is "TBD in its adapter spike", so update `docs/prd.md` with the value found.
  - Save a trimmed sample (about 30 players) to `tests/fixtures/onside_sample.json`.
  - Record the endpoint and field mapping in the module docstring.
  - **Stop condition:** same as Task 8.
- [ ] **Step 2: Write the failing test** asserting one fixture player's exact xP for two gameweeks, and its `play_prob` if the payload has one.
- [ ] **Step 3: Run to verify failure.** Expected: FAIL.
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run.** Expected: PASS.
- [ ] **Step 6: Commit**: `git commit -m "feat: Onside Arena prediction source"`

---

### PR checkpoint 2: prediction sources

- **Branch:** `phase-1/prediction-sources` (Tasks 6–9).
- **Outcome:** each launch source and consensus return predictions mapped to FPL ids for the upcoming gameweeks.
- **Verify:** a one-liner per source printing `len(preds)`, `coverage(preds)`, the count of unmatched rows, and the top 5 players by next-gameweek xP. Expected: hundreds of players per source, coverage matching each source's horizon, unmatched rows at or below 5%, and recognisable names at the top.
- Open the PR, review it, merge it, then cut `phase-1/optimiser` from `main`.

---

### Task 10: Optimiser core (squad, budget, transfers, hits, lineup, captain, decay)

**Files:**
- Create: `backend/fpl_solver/optimiser/{__init__,types,model}.py`, `backend/tests/test_model.py`

**Interfaces:**
- Consumes: `SquadState`, `Player`, `Prediction`, `rules`.
- Produces in `types.py`:
  - `@dataclass(frozen=True) class Settings(horizon=5, decay=0.9, chip: Chip | None = None, allow_hits=False, max_hits=1, min_gain=1.0, min_play_prob=0.75, locked: frozenset[int] = frozenset(), banned: frozenset[int] = frozenset(), plans=5)`
  - `@dataclass(frozen=True) class Plan(transfers_out: tuple[int, ...], transfers_in: tuple[int, ...], hits: int, bank_after: int, xp_by_gw: dict[int, float], net_xp: float, starting_xi: tuple[int, ...], bench: tuple[int, ...], captain: int, vice: int, gain: float = 0.0)`
    - `xp_by_gw` holds undecayed points from the lineup plus captain bonus, chip effects included, before hits.
    - `net_xp = Σ decay^(g−g0)·xp_by_gw[g] − HIT_COST·hits`.
    - `bench` is the GK first, then outfielders in auto-sub order.
  - `class InfeasibleError(ValueError)`
- Produces in `model.py`: `solve(squad: SquadState, players: dict[int, Player], predictions: list[Prediction], settings: Settings, *, exclude: Sequence[frozenset[int]] = (), force_roll: bool = False) -> Plan`

Formulation (PuLP, `PULP_CBC_CMD(msg=False, timeLimit=20)`). `G` = the gameweeks `next_gw .. min(next_gw + horizon − 1, 38)`, with `g0 = next_gw`. `xp[p,g]` = the prediction or 0 when missing.

- **Variables:**
  - `in[p]` only for unowned players, and only if not banned and `chance_next ≥ min_play_prob`; otherwise fixed at 0.
  - `out[p]` only for owned players; fixed at 0 if locked.
  - `x[p] = owned[p] − out[p] + in[p]`.
  - `s[p,g]` and `c[p,g]` are binaries; `h` is an integer from 0 to `max_hits` (0 if hits are off).
- **Squad:** quota per position; `Σ x[p]` over each club ≤ 3.
- **Budget:** `Σ price[p]·in[p] − Σ sell[p]·out[p] ≤ bank`.
- **Transfers:** `Σ in = Σ out`; `Σ in ≤ free_transfers + h`. With `force_roll`, `Σ in = 0`.
- **Lineup, for each g:** `s ≤ x`; `Σ s = 11`; XI_MIN/XI_MAX per position; `Σ c = 1`; `c ≤ s`.
- **Objective:** maximise `Σ_g w_g · Σ_p xp[p,g]·(s[p,g] + (CAPTAIN_MULTIPLIER−1)·c[p,g]) − HIT_COST·h`, where `w_g = decay^(g−g0)`.
- **Exclude cuts:** for each `S` in `exclude`, `Σ_{p∈S}(1 − in[p]) + Σ_{p∉S} in[p] ≥ 1`. For Wildcard and Free Hit, cut on `x` instead (Task 11).
- **Post-solve:**
  - Vice-captain is the highest-`xp[p,g0]` starter other than the captain, ties broken by lower id.
  - Bench is the non-XI GK, then non-XI outfielders by `xp[p,g0]` descending, ties broken by lower id.
- **Validation** (raise `InfeasibleError` with a message naming the problem):
  - horizon outside 1–6, or decay outside (0, 1];
  - a locked id not in the squad;
  - an id both locked and banned;
  - any gameweek in `G` with no predictions at all ("source covers GW10 only");
  - a solver status other than Optimal.

- [ ] **Step 1: Write the failing tests** (factories: 15-player squad of 50-price players, flat xp 2.0, bank 0, FT 1, next_gw 10)

```python
def test_no_upgrade_matches_roll(): ...              # all xp equal → solve(...).net_xp == approx(solve(..., force_roll=True).net_xp)
def test_single_upgrade_taken():                     # market MID 999 at price 50 with xp 5.0 every GW
    plan = solve(squad, pool, preds, Settings())
    assert plan.transfers_in == (999,) and plan.hits == 0
def test_unaffordable_upgrade_skipped(): ...         # same player at price 80, bank 0 → not bought
def test_club_limit_respected(): ...                 # 3 owned from club 1; best upgrade is club-1 → not bought
def test_hits_only_when_allowed(): ...               # two +3/GW upgrades, FT 1: hits off → 1 in; hits on → 2 in, hits 1
def test_decay_changes_choice(): ...                 # A: +6 at GW10 only; B: +8 at GW14 only. decay 0.5 → A, decay 1.0 → B
def test_formation_captain_and_bench(): ...          # XI has 1 GK, ≥3 DEF, ≥2 MID, ≥1 FWD; captain = max xp starter; bench[0] is GK; bench outfield sorted desc
def test_horizon_beyond_coverage_raises(): ...       # predictions only GW10, horizon 5 → InfeasibleError("…GW10…")
def test_locked_not_owned_raises(): ...
def test_locked_and_banned_raises(): ...
def test_horizon_out_of_range_raises(): ...          # horizon 7
```

- [ ] **Step 2: Run to verify failure**: `.venv/bin/pytest tests/test_model.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement `types.py` and `model.py`** per the formulation.
- [ ] **Step 4: Run.** Expected: PASS. Each solve should finish in under 2s on the 600-player factory pool; check with `pytest --durations=5`.
- [ ] **Step 5: Commit**: `git commit -m "feat: ILP optimiser core"`

---

### Task 11: Chips, locks, bans and the availability cut-off

**Files:**
- Modify: `backend/fpl_solver/optimiser/model.py`
- Test: `backend/tests/test_model.py`

**Interfaces:**
- Consumes/extends: `solve` and `Settings` from Task 10; `squad.chips_available`.

What each setting changes in `solve`:
- **`chip="wildcard"`:** removes the transfer-count limit; `h = 0`; exclude cuts apply to `x`.
- **`chip="freehit"`:** the same as wildcard, plus `G = {g0}` whatever the horizon.
- **`chip="bboost"`:** the `g0` objective term becomes `Σ xp[p,g0]·x[p] + (CAPTAIN_MULTIPLIER−1)·Σ xp[p,g0]·c[p,g0] + 0.001·Σ xp[p,g0]·s[p,g0]`. The epsilon keeps the displayed XI sensible. `xp_by_gw[g0]` reports the full 15 plus the captain bonus.
- **`chip="3xc"`:** the captain coefficient at `g0` uses `TRIPLE_CAPTAIN_MULTIPLIER−1`.
- **Unavailable chip:** a chip not in `squad.chips_available` raises `InfeasibleError("Wildcard already used this half-season")`, using the chip's display name.
- **Locks, bans and the cut-off** are already enforced through the variable fixing in Task 10; this task adds their tests.

- [ ] **Step 1: Write the failing tests**

```python
def test_wildcard_ignores_free_transfers_and_hits(): ...  # FT 1, five +3 upgrades → 5 in, hits 0
def test_free_hit_uses_next_gw_only(): ...                # upgrade only good at GW11+ → not bought; xp_by_gw has one key
def test_bench_boost_counts_all_fifteen(): ...            # xp_by_gw[10] == 15*2.0 + captain bonus 2.0
def test_triple_captain_multiplier(): ...                 # flat 2.0 → xp_by_gw[10] == 11*2.0 + 2*2.0
def test_used_chip_raises(): ...                          # chips_available lacks "wildcard"
def test_locked_player_never_sold(): ...                  # upgrade exists only for locked slot → no transfer
def test_banned_player_never_bought(): ...
def test_low_chance_player_never_bought(): ...            # chance_next 0.5, min_play_prob 0.75
```

- [ ] **Step 2: Run to verify failure.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -v`. Expected: all pass.
- [ ] **Step 5: Commit**: `git commit -m "feat: chips, locks, bans and availability cut-off in optimiser"`

---

### Task 12: Plan options (roll baseline, top-N, minimum gain)

**Files:**
- Create: `backend/fpl_solver/optimiser/plans.py`, `backend/tests/test_plans.py`

**Interfaces:**
- Consumes: `solve`, `Settings`, `Plan`, `InfeasibleError`.
- Produces:
  - `@dataclass(frozen=True) class PlanSet(roll: Plan, plans: tuple[Plan, ...], recommend_roll: bool)`
  - `plan_options(squad, players, predictions, settings) -> PlanSet`

`plan_options` works like this:
1. **Roll baseline:** `roll = solve(..., force_roll=True)` with the same settings. Wildcard and Free Hit are the exception: they roll with `chip=None`, i.e. "save the chip".
2. **Alternatives:** keep `exclude` as a list of sets. For transfer modes it starts as `[frozenset()]`, so every alternative makes at least one transfer. For Wildcard and Free Hit it starts as `[squad.ids]`. Then repeat up to `settings.plans` times: `p = solve(..., exclude=exclude)`, append that plan's transfer-in set (or its squad set for Wildcard and Free Hit) to `exclude`, and stop at the first `InfeasibleError`.
3. **Gain:** every plan gets `gain = plan.net_xp − roll.net_xp`; the roll plan gets `gain = 0`.
4. **Recommendation:** `recommend_roll = not plans or plans[0].gain < settings.min_gain`.

- [ ] **Step 1: Write the failing tests**

```python
def test_recommends_roll_when_gain_below_threshold(): ...   # best upgrade +0.1/GW → recommend_roll True
def test_recommends_plan_when_gain_clears_threshold(): ...  # +3/GW upgrade → False, plans[0].gain > 1.0
def test_plans_are_distinct_and_sorted(): ...               # three different upgrades → 3+ plans, unique transfers_in, net_xp non-increasing
def test_wildcard_roll_is_no_chip(): ...                    # roll.transfers_in == () and roll computed without wildcard
```

- [ ] **Step 2: Run to verify failure.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit**: `git commit -m "feat: roll baseline, top-N plans and minimum-gain recommendation"`

---

### Task 13: Source registry and CLI

**Files:**
- Create: `backend/fpl_solver/sources/registry.py`, `backend/fpl_solver/cli.py`, `backend/fpl_solver/__main__.py`, `backend/tests/test_cli.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `registry.SOURCE_IDS = ("consensus", "fpl_copilot", "onside", "fpl_official")`
  - `registry.fetch_predictions(source_id: str, gameweeks: range, *, client: FplClient, http: httpx.Client) -> list[Prediction]`. For `consensus` it fetches the three others, skips any that raise `SourceError` (logging a warning on stderr), and raises `SourceError("no prediction sources available")` if all fail.
  - `cli.main(argv: list[str] | None = None, *, client: FplClient | None = None, http: httpx.Client | None = None) -> int`

CLI: `python -m fpl_solver plan --team-id N --free-transfers N`. Options:

| Option | Default / form |
|---|---|
| `--source` | `consensus` |
| `--horizon` | 5 |
| `--decay` | 0.9 |
| `--chip {wildcard,freehit,bboost,3xc}` | none |
| `--allow-hits` | off |
| `--max-hits` | 1 |
| `--min-gain` | 1.0 |
| `--lock ID` | repeatable |
| `--ban ID` | repeatable |
| `--bank £m` (float) | overrides the derived bank |
| `--free-transfers N` | **required**, `choices=range(0, 6)`; the public API doesn't expose it |

Output, one block each for the roll and every plan. Prices are printed as `£{tenths/10:.1f}m` and players by `web_name (TEAM)`:

```
GW10 · consensus · horizon 5 · decay 0.9
Bank £1.3m · 2 free transfers
ROLL                     net 251.4
PLAN 1  +6.2  OUT Salah (LIV) £12.9m → IN Palmer (CHE) £10.8m   0 hits  bank £3.4m  C Haaland  V Palmer
...
Recommendation: PLAN 1
```

Exit codes: 0 on success; 2 on `TeamNotFound` ("No team N exists this season"); 3 on `FplUnavailable` or `SourceError`; 4 on `InfeasibleError`, printing its message.

- [ ] **Step 1: Write the failing tests.** Inject a `FplClient` over a `MockTransport` serving the factory bootstrap and entry, and use `--source fpl_official --horizon 1` so no third-party HTTP is needed.

```python
def test_cli_prints_roll_and_recommendation(capsys): ...   # exit 0, output contains "ROLL" and "Recommendation:"
def test_cli_unknown_team_exit_2(capsys): ...
def test_cli_infeasible_exit_4(capsys): ...                # --source fpl_official --horizon 5 → "covers GW10 only"
def test_cli_bank_override(capsys): ...                    # --bank 9.9 → "Bank £9.9m"
def test_cli_free_transfers_required_and_bounded(capsys): ...  # missing → argparse exit 2; --free-transfers 6 → exit 2
```

- [ ] **Step 2: Run to verify failure.** Expected: FAIL.
- [ ] **Step 3: Implement the registry and CLI** (argparse).
- [ ] **Step 4: Run the full suite and lint**: `.venv/bin/pytest -v && .venv/bin/ruff check .`. Expected: all pass, clean lint.
- [ ] **Step 5: Live smoke test** (manual, hits the real FPL API once): `.venv/bin/python -m fpl_solver plan --team-id <owner's id> --source fpl_official --horizon 1`. Expected: a sensible squad, bank and plans for the upcoming gameweek. Note anything off in the PR description.
- [ ] **Step 6: Commit**: `git commit -m "feat: source registry and plan CLI"`

---

### PR checkpoint 3: optimiser and CLI

- **Branch:** `phase-1/optimiser` (Tasks 10–13).
- **Outcome:** `python -m fpl_solver plan --team-id N --free-transfers N` prints the roll baseline, up to 5 plans and a recommendation for a real team.
- **Verify:** the Task 13 live smoke test, plus one run with each chip. Expected: legal squads, club limit respected, and Free Hit plans valued over one gameweek only.
- Open the PR, review it and merge it. Phase 1 is done; the phase 2 plan gets written next.
