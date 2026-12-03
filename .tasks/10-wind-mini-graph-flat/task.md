---
status: IN_PROGRESS
priority: normal
depends_on: []
finishes_after: []
assignee: null
claimed_by: noblecloud
claimed_at: "2026-12-03T20:44:58Z"
claimed_session: null
created: "2026-12-02T17:25:00Z"
updated: "2026-12-03T20:44:58Z"
---

# Find out why the wind mini graph is a flat line and fix it

## Description

**Branch:** `fix/wind-mini-graph-flat`. Bug fix, may change the default.

### Goal
The wind mini graph is basically a straight line even though wind speed varies a lot. Find the cause and make the graph show the real variation.

### Context
The bands cards live in the showcase dashboards (`docs/design-references/showcase/atmos.levity`, `home.levity`; the live display board is a copy owned by the design thread, so change presets and engine, then note exact board edits). Mini graphs use `resources/presets/sparkline.yaml` and the graph engine in `lib/ui/frontends/PySide/Modules/Displays/Graph.py`.
- Suspects: the y range is fixed or too wide (a 0 to max-gust span flattens normal wind); the series is averaged/downsampled too coarsely for the window; the value reaches the graph in a different unit than the range; it plots a smoothed or hourly key instead of the live one; the series has too few points because history is not backfilled (see task 04-graph-backfill-from-history); `np.ptp(y) or 1` style normalisation in `Graph.py` fighting a fixed range.
- Neal's station (WeatherFlow) is currently down; it reported wind every 3 seconds, so the graph must also cope well with dense sampling (decimate/min-max envelope, not average-flatten) once that source returns. Open-Meteo wind is the current source.
- Fit the y range to the visible data with sensible padding and a minimum span, so calm days are not noise-magnified.

### Constraints and conventions
- Repo `noblecloud/LevityDash`. Read `AGENTS.md` and `docs/tasks/README.md` first. Sync with `dev`, branch off `dev`.
- Gate: `poetry run pytest` green, tests added. Before/after full-colour PNGs (display screenshot port `?scale=2`, or the devtools render harness). 
- Sizes relative, never pixels. New looks opt-in themes, fixes are not. Never commit coordinates. Apple containers only, never Docker.
- Push your branch and stop; do not merge to `dev` (AGENTS.md).
- Mini-graph design rules from Neal: dense, plain, neon/bright colours harmonized with the sky, no hairline fonts, only real keys, no over-designed options.

## Acceptance criteria

- [ ] Root cause stated in the PR.
- [ ] Wind graph visibly follows real speed variation on live data and on a recorded fixture.
- [ ] Dense (3 s) sampling renders as a min/max envelope or similar, not a flat average; test with synthetic dense data.
- [ ] Before/after PNG.

## Notes

- 2026-12-02, Neal: from his mini-graph feedback on the bands cards. Not to be started until Neal says go (budget). Pressure mini graph is fine: leave it alone.
