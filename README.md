# Fantasy Premier League Solver

A tool that tells an FPL manager which transfers to make this gameweek, and when to just roll. Spec: [`docs/prd.md`](docs/prd.md).

## Setup

```
cd backend
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
```

## Find your team ID

Your team ID is the number FPL uses for your team in web addresses.

1. Go to [fantasy.premierleague.com](https://fantasy.premierleague.com) and sign in. A phone browser works too.
2. Open the **Points** tab.
3. Read the address bar. It looks like `https://fantasy.premierleague.com/entry/1234567/event/17`.
4. The number after `/entry/` (here `1234567`) is your team ID. It stays the same for the whole season.

The FPL mobile app doesn't show the address bar. Open the website in your phone's browser and follow the steps above.

## Weekly use

1. In the FPL app, check how many free transfers you have. It's the one thing the tool can't read for you.
2. Before the deadline, run:

```
cd backend
.venv/bin/python -m fpl_solver plan --team-id <YOUR_TEAM_ID> --free-transfers <N>
```

Your squad, bank and selling prices are pulled from FPL automatically, including transfers you've already made this gameweek. By default the tool averages every prediction source ("consensus") over the next 5 gameweeks, weighting each later gameweek 0.9× the one before it.

### Reading the output

```
ROLL     net 248.1                     make no transfer: expected points over the horizon
PLAN 1  +9.6  OUT Tavernier (BOU) £6.8m → IN Barnes (NEW) £6.6m   0 hits  bank £1.8m  C Barnes  V Haaland
...
Recommendation: PLAN 1                 ROLL when no plan gains at least the minimum (1.0)
```

- **+9.6** is the expected points gained over rolling, across the horizon.
- **C** and **V** are the suggested captain and vice-captain for this gameweek.
- **You make the transfer yourself** in the FPL app. The tool only advises.

### Options

| Option | What it does |
|---|---|
| `--horizon 1`–`6` | gameweeks ahead to value (default 5) |
| `--decay 0.9` | weight of each later gameweek (1.0 = no decay) |
| `--source consensus` | `consensus` (default), `recent_form`, `pundit`, `fpl_form` or `fpl_official` |
| `--allow-hits --max-hits 2` | allow −4 transfers when they pay back (default: no hits) |
| `--chip wildcard` | also `freehit`, `bboost` or `3xc`; refused if already used this half-season |
| `--lock ID` / `--ban ID` | never sell or never buy a player (FPL element id; repeatable) |
| `--min-gain 1.0` | smallest gain worth recommending a transfer for |
| `--bank 2.3` | override the bank in £m if it looks wrong |

Tip: compare `--source consensus` with `pundit` and `fpl_form`. If they agree on the transfer, that's a strong signal.

### Prediction sources

| Source | Covers | From |
|---|---|---|
| `recent_form` | every player, any gameweek | last-5-gameweek average from the FPL API |
| `pundit` | ~350 regular starters, 6 gameweeks | Fantasy Football Pundit |
| `fpl_form` | every player, rest of season | FPL Form |
| `fpl_official` | next gameweek only | FPL's own estimate |
| `consensus` | average of all of the above plus FPL Copilot (top 25) | |

Third-party predictions are scraped from public pages for personal use. See `docs/prd.md` before sharing any output.

### Known limits

- Injured players are only marked down for the next gameweek, so check long-term injuries in your squad yourself.
- A run takes about 10–20 seconds, because every source is fetched live.
- Exit codes:
  - 2: unknown team, finished season or bad option;
  - 3: FPL or the prediction sources are unavailable;
  - 4: the request can't be solved (for example, a horizon the sources don't cover). The message says why.

## Development

```
cd backend
.venv/bin/pytest               # full suite
.venv/bin/ruff check .
```

How the project is built and reviewed: see `CLAUDE.md` and `docs/`.
