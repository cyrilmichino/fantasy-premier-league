# FPL Solver: product spec (v1)

Agreed 2026-12-24. This is the source of truth for what v1 is. Deferred ideas live in [`later.md`](later.md); implementation plans live in [`plans/`](plans/).

## Product

A tool that tells an FPL manager which transfers to make this gameweek, and when to just roll. Personal tool first (the owner uses it every week), then opened to other managers; later an agent/MCP layer over the same API.

It has two layers:
1. **Predicted points.** v1 uses third-party predictions, each a selectable source. Every source is snapshotted per gameweek, with actual points stored afterwards, so source accuracy can be compared later. An in-house ML model comes after v1.
2. **Optimiser.** Maximises expected points over a user-chosen horizon within FPL's rules.

## v1 scope

### Squad import
- User enters an FPL team ID. No user accounts in v1; state is kept in the browser's local storage.
- Squad, bank, selling prices and chips used are derived from the public FPL API (`entry/{id}/`, `entry/{id}/history/`, `entry/{id}/transfers/`, `entry/{id}/event/{gw}/picks/`, `element-summary/{id}/`).
- **Free transfers are asked, not derived.** The user picks 0–5, as shown on FPL's transfers page. The public API doesn't expose free transfers; only the logged-in `my-team/{id}/` endpoint does (it returns 403 without a login, checked 2026-12-24).
- The derived bank is shown and the user can override it.
- Edge cases the derivation must handle: a Free Hit in the latest gameweek (the real squad and bank are the pre-Free Hit ones); transfers already made for the upcoming gameweek (apply them to squad and bank).

### Optimiser
- **Decision:** transfers for the upcoming gameweek only. The new squad is valued over the horizon, assuming no further transfers, with the best XI and captain picked for each horizon gameweek.
- **Horizon:** 1–6 gameweeks, default 5. **Decay:** default 0.9 per gameweek beyond the first (1.0 = none).
- **Hits:** allowed only when the user turns them on; cap default 1; −4 points each.
- **Minimum gain:** default 1.0 decayed xP over rolling. If no plan beats rolling by at least that, "Roll the transfer" is the recommendation.
- **Chip** (one per gameweek, a single picker): None / Wildcard / Free Hit / Bench Boost / Triple Captain.
  - Wildcard: unlimited free transfers, no hits, full horizon.
  - Free Hit: horizon forced to 1, unlimited free transfers, no hits; the squad reverts afterwards.
  - Bench Boost: all 15 players score in the upcoming gameweek; transfers and hits as normal.
  - Triple Captain: the captain scores ×3 in the upcoming gameweek; transfers and hits as normal.
  - Chips already used this half-season (GW1–19, GW20–38; one of each chip per half) are unavailable.
- **Availability:** optimise on probability-weighted expected points. Players whose next-gameweek playing probability is below the cut-off (default 75%) can't be bought.
- **Locks and bans:** locked players are never sold; banned players are never bought.
- **Output:** up to 5 distinct plans plus the roll baseline. Each plan has: transfers out (at selling price) and in, hits, bank after, net decayed xP, gain over rolling, xP per horizon gameweek, the upcoming gameweek's XI, captain, vice-captain, and bench in auto-sub order.
- **Numbers only.** No simulations, ranges, confidence badges or win probabilities in v1.

### Prediction sources at launch
| Source id | Name | Horizon | Access |
|---|---|---|---|
| `consensus` | Consensus (default) | Any gameweek at least one **full** source covers | Mean of the full sources covering each player-gameweek, plus FPL Copilot (**partial**) where it also covers that player-gameweek |
| `fpl_official` | FPL official | Next GW only, all players (**full**) | `ep_next` in bootstrap-static |
| `recent_form` | Recent form (baseline) | Any scheduled GW, all players (**full**) | Per-fixture scoring rate over the last 5 finished GWs, from the FPL API |
| `pundit` | Fantasy Football Pundit | ~6 GWs, ~349 regulars (**full**) | Scraped from its points-predictor page; players matched by FPL's own player code |
| `fpl_form` | FPL Form | Rest of the season, all players (**full**) | Scraped via its CSV export endpoint |
| `fpl_copilot` | FPL Copilot | 10 GWs, **top 25 players only** (**partial**), without login | Scraped from the public fplcopilot.com/expected-points page. Consensus input only, not selectable alone |
| `onside` | Onside Arena | **Deferred** | Per-player data sits under `/api/`, which its robots.txt disallows (checked 2026-12-25). See `later.md` |

- A source can't be picked for a horizon longer than it covers.
- Each source is shown with its name and a link back.
- Every source covers either **all** players for a gameweek it reports at all (**full**) or a known subset (**partial**, e.g. FPL Copilot's top 25). `consensus` is available for a gameweek once at least one full source covers it; partial sources only ever add to that coverage, never grant it alone.
- **Scraping rules:** only pages a target's `robots.txt` allows are fetched, with a generic User-Agent, one request per source per run, and no logins. Permission will be sought from Pundit, FPL Form and FPL Copilot before any public launch; FPL Form's terms currently say its export is for personal use only, which this not-yet-public tool satisfies.

### Weekly data cycle
- Every source is snapshotted daily at 06:00 UK time, and again 60 minutes before each gameweek's deadline (the deadline comes from the FPL API) - that pre-deadline snapshot is the one graded for accuracy.
- Actual points are pulled once FPL's `event-status` endpoint reports the gameweek as final, read from `event/{gw}/live`.
- Phase 1 has no storage or scheduler yet: the CLI scrapes every source live on every run. Snapshotting and this cycle arrive in phase 2.
- Comparisons ("Model accuracy · coming soon") ship once enough gameweeks have been captured.

### Frontend
- The design reference is the `FPL Solver v2` page of the Claude Design project at https://claude.ai/code/artifact/ecd9becf-8464-4ad8-b60e-765531c92f7f (`FPL Solver` and `App Shell` are earlier iterations), with these changes:
  - The optimiser settings sheet shows Chip, Horizon, Source and "Allow hits". Hit cap, decay, minimum gain and play-probability cut-off sit under a collapsed "Advanced" section. The source choice is shared with Predictions.
  - Simulation copy and visuals (ranges, "% beats rolling", confidence badges, win-probability bar, "1,284 candidate plans", "10,000 simulations") are replaced by deterministic numbers: net xP and gain over rolling.
  - The source list matches the table above; "Fantasy Solver · ours" stays hidden until the in-house model exists.
  - Kept: theme toggle, legal pages, "Buy me a coffee", PWA manifest with an offline shell.
  - Removed from v1: notifications, Subscription, Log out, Language. Timezone is detected automatically.
- **Stack:** Astro with React components for interactive parts, Tailwind v4, the owner's Michino design system tokens; deployed on Cloudflare. The Predictions page is server-rendered for search.

### Architecture
- **Monorepo:** `backend/` (Python ≥3.11 engine + FastAPI) and `frontend/` (Astro).
- **Backend:** Dockerised on the owner's server, Postgres, with a scheduler running inside the backend for snapshots.
- **Solver:** integer programming with PuLP and its bundled CBC solver.
- **Money:** prices are integers in tenths of £1m, as the FPL API gives them (`now_cost`).

## Phases
1. **Engine:** repo reset; FPL API client; squad derivation; prediction sources and consensus; optimiser; CLI. [Plan](plans/2026-12-24-phase-1-engine.md)
2. **Service:** Postgres schema, snapshot and actuals jobs, FastAPI endpoints, Docker Compose, server deploy.
3. **Frontend:** Astro app implementing the design with the changes above, on Cloudflare.
4. **Launch:** legal pages, PWA, source permissions, public release.

Plans for phases 2–4 are written when the previous phase ships.
