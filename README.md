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

### Save it (optional)

To skip typing `--team-id` every week, save your ID in `backend/.env`:

```
cd backend
cp .env.example .env    # then set FPL_TEAM_ID=<your id>
```

The CLI reads `FPL_TEAM_ID` from `.env` (or from the environment) whenever you leave out `--team-id`, and `--team-id` on the command line still wins. `.env` is git-ignored, so your ID stays on your machine.

## Weekly use

1. In the FPL app or on the website, open **Transfers** and note the free transfers you have **left right now**. If you've already made transfers this gameweek, use the number FPL shows after them, because the tool already counts those transfers. This is the one thing the tool can't read for you.
2. Before the deadline, run:

   ```
   cd backend
   .venv/bin/python -m fpl_solver plan --free-transfers <N>    # add --team-id <ID> if it isn't saved in .env
   ```

Your squad, bank and selling prices are pulled from FPL automatically, including transfers you've already made this gameweek. By default the tool averages every prediction source ("consensus") over the next 5 gameweeks, weighting each later gameweek 0.9× the one before it.

### Reading the output

```
GW17 · consensus · horizon 5 · decay 0.9
Bank £1.6m · 1 free transfers
ROLL     net 248.1
PLAN 1  +9.6  OUT Tavernier (BOU) £6.8m → IN Barnes (NEW) £6.6m   0 hits  bank £1.8m  C Barnes  V Haaland
...
Recommendation: PLAN 1
```

- **net** is the score the tool maximises: expected points over the horizon, with each later gameweek weighted by the decay, minus 4 per hit. With decay 0.9 over 5 gameweeks the weights add up to about 4.1, so this won't match a source's raw 5-gameweek total.
- **+9.6** is that score's gain over rolling (making no transfer). The recommendation is **ROLL** when no plan gains at least `--min-gain` (default 1.0).
- **C** and **V** are the suggested captain and vice-captain for this gameweek.
- **You make the transfer yourself** in the FPL app. The tool only advises.

### Options

| Option | What it does |
|---|---|
| `--horizon 1`–`6` | gameweeks ahead to value (default 5) |
| `--decay 0.9` | weight of each later gameweek (1.0 = no decay) |
| `--source consensus` | `consensus` (default), `recent_form`, `pundit`, `fpl_form` or `fpl_official` (next gameweek only, so use it with `--horizon 1`) |
| `--allow-hits` | allow −4 transfers when they pay back (default: no hits) |
| `--max-hits N` | most hits allowed with `--allow-hits` (default 1) |
| `--chip wildcard` | also `freehit` (always values the next gameweek only), `bboost` or `3xc`. Wildcard and Free Hit never take hits. A chip already used this half-season is refused |
| `--lock ID` / `--ban ID` | never sell or never buy a player, by FPL player id (repeatable; see below) |
| `--min-gain 1.0` | smallest gain worth recommending a transfer for |
| `--bank 2.3` | override the bank in £m if it looks wrong |

To find a player's id:

```
.venv/bin/python -c "from fpl_solver.fpl_api import FplClient, parse_players; [print(p.id, p.web_name, p.team_short) for p in parse_players(FplClient().bootstrap()).values() if 'haaland' in p.full_name.lower()]"
```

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

- **Injuries:**
  - The tool never buys a player under 75% chance of playing.
  - It doesn't force out an injured player you already own. Recent form marks him down for the next gameweek only (players FPL lists as gone score 0 throughout), and Pundit and FPL Form apply their own availability views.
  - Check long-term injuries in your squad yourself.
- A run takes about 10–20 seconds, because every source is fetched live.
- Exit codes:
  - 2: unknown team, a team with no finished gameweek yet (try again after the first deadline), finished season, or bad option;
  - 3: FPL or the prediction sources are unavailable;
  - 4: the request can't be solved (for example, a horizon the sources don't cover). The message says why.

## Development

```
cd backend
.venv/bin/pytest               # full suite
.venv/bin/ruff check .
```

How the project is built and reviewed: see `CLAUDE.md` and `docs/`.
