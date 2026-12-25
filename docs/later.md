# Later

Ideas agreed as out of v1, kept here so we can compare notes when we get to them. The v1 spec is [`prd.md`](prd.md).

## Whole-horizon transfer planning

v1 decides this week's transfers and values the resulting squad over the horizon assuming no further moves. The fuller approach plans every gameweek in the horizon jointly.

- **Variables per gameweek `g` in the horizon:** squad `x[p,g]`, transfers in `in[p,g]` and out `out[p,g]`, lineup `s[p,g]`, captain `c[p,g]`, free transfers available `ft[g]`, hits `h[g]`.
- **Squad continuity:** `x[p,g] = x[p,g-1] + in[p,g] - out[p,g]`.
- **Free-transfer flow:** `ft[g+1] = min(ft[g] - used[g] + 1, 5)` with `used[g] ≤ ft[g] + h[g]`. Linearise the `min` with a binary per gameweek. This is what makes "save a transfer now, make two next week" fall out of the model.
- **Budget per gameweek:** bank carries forward; selling prices of players bought inside the horizon are their purchase price (no rise assumed).
- **Objective:** `Σ_g decay^(g-g0) · (lineup xP + captain xP) − 4 · Σ_g h[g]`, optionally plus a small value for free transfers left at the end of the horizon so the model doesn't burn them for nothing.
- **Chip timing advice:** add binaries `chip[k,g]` (at most one chip per gameweek, each chip at most once per half-season) and let the solver choose when to play them.
- **Output:** the full move-by-gameweek plan, with this week's moves shown first.
- **Reference:** Sertalp Bilal's open-source FPL-Optimization-Tools takes this approach.
- **Cost:** model size grows roughly linearly with the horizon; solve times move from about 1s to tens of seconds for a 6-gameweek plan with chips, so it would need an async job rather than a request-response call.

In single-week v1, rolling forfeits nothing in the model even though it banks a free transfer. Whole-horizon planning is the principled fix for that.

## Uncertainty

Simulations behind likely ranges, "% beats rolling", confidence badges and Compare's win probability, as drawn in the design. The cheapest honest version:
- Fit how far actual points land from FPL's official `xP`, by position and xP bucket, using vaastav's historical gameweek data (it stores `xP` next to actual points).
- Sample minutes from each player's playing probability, then points from the fitted residuals.
- Run a few thousand simulations per plan and compare plans pairwise on the same draws.

## Engine
- A solve that hits its time limit without finding a feasible plan still reads to the user as "no more plans" - indistinguishable from the search space genuinely being exhausted.
- The ILP is rebuilt from scratch for every alternative plan, rather than warm-started from the previous solve.
- Equal-value alternatives can show up as distinct plans, since nothing dedupes plans that land on the same net xP via a different set of transfers.
- FPL Form relies on an unofficial CSV export endpoint (`export-fpl-form-data.php`), not a documented API - it could change or disappear without notice.
- Pundit's double-gameweek rows (two records for the same player and gameweek) were not yet seen live; they're handled by summing `xp` and taking the max `play_prob`, unverified against a real double gameweek.

## Prediction sources
- **Onside Arena:** per-player projections (next gameweek plus six, with start probability) exist, but only under `/api/`, which its robots.txt disallows for all crawlers. Its `llms.txt` advertises a CORS-open `/api/v1/*` API, and its `onside-football-mcp` server has a `get_player_projection` tool. Unblock by asking Onside for permission, or by building an adapter on their MCP server.
- **FPL Copilot:** only the top 25 players are visible without a login, and its terms of service haven't been reviewed yet.

## Product
- User accounts, then notifications: deadline reminder, price changes, injury news, plan changes.
- Subscription, language.
- User-uploaded CSVs for sources that can't be redistributed (e.g. FPL Review), mapped to the same internal prediction format and visible only to the uploader.
- Comparisons page: source accuracy per gameweek from the captured snapshots.
- The in-house ML prediction model (shown as "Fantasy Solver · ours"), trained on FPL performance data.
- MCP server over the API so agents can call the tool.
- FPL Challenge.
