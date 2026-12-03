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

# Replace the light-level mini graph with sun and moon altitude

## Description

**Branch:** `feat/sun-moon-altitude-graph`.

### Goal
The light-level mini graph on the bands card is pointless. Replace it with sun altitude and moon altitude over the day (above the horizon visible, below the horizon dimmed or hidden), so it shows when the sun and moon are up.

### Context
The bands cards live in the showcase dashboards (`docs/design-references/showcase/atmos.levity`, `home.levity`; the live display board is a copy owned by the design thread, so change presets and engine, then note exact board edits). Mini graphs use `resources/presets/sparkline.yaml` and the graph engine in `lib/ui/frontends/PySide/Modules/Displays/Graph.py`.
- Altitude can be computed Qt-free from time and location (see `lib/skymap.py`, `lib/moonorientation.py`, `lib/plugins/builtin/Astronomy.py`). Prefer a computed series sampled across the graph window (past and future), not a stored key, so it works with no history. Coordinates come from runtime config only, never the repo.
- Sun uses the warm colour, moon the cool one; a faint horizon line at 0 degrees; a now marker. Fits the comfort of the other mini graphs (same height and style).

### Constraints and conventions
- Repo `noblecloud/LevityDash`. Read `AGENTS.md` and `docs/tasks/README.md` first. Sync with `dev`, branch off `dev`.
- Gate: `poetry run pytest` green, tests added. Before/after full-colour PNGs (display screenshot port `?scale=2`, or the devtools render harness). 
- Sizes relative, never pixels. New looks opt-in themes, fixes are not. Never commit coordinates. Apple containers only, never Docker.
- Push your branch and stop; do not merge to `dev` (AGENTS.md).
- Mini-graph design rules from Neal: dense, plain, neon/bright colours harmonized with the sky, no hairline fonts, only real keys, no over-designed options.

## Acceptance criteria

- [ ] Light-level graph replaced; sun and moon altitude lines render across the window with a horizon line and now marker.
- [ ] Works with no stored history; no coordinates in the repo or tests (use a fixed fake location constant in tests only if it is clearly synthetic).
- [ ] Before/after PNG; tests for the altitude series sampling.

## Notes

- 2026-12-02, Neal: from his mini-graph feedback on the bands cards. Not to be started until Neal says go (budget). Pressure mini graph is fine: leave it alone.
