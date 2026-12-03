---
status: IN_PROGRESS
priority: normal
depends_on: []
finishes_after: []
assignee: null
claimed_by: noblecloud
claimed_at: "2026-12-03T20:44:57Z"
claimed_session: null
created: "2026-12-02T15:12:00Z"
updated: "2026-12-03T20:44:57Z"
---

# Indoor (Bedroom) and Terrarium mini graphs overlay humidity or dew point

## Description

**Status:** open, filed 2026-12-02 (Neal). **Branch:** `feat/mini-graph-second-series`.

### Goal
The small temperature graphs for Bedroom and Terrarium should also show humidity (or dew point) on the same graph, as a second series, so one glance shows both.

### Context
- Cards: `resources/presets/room-card.yaml` (graph is any item; a second hero goes in `extra`) and `resources/presets/climate-card.yaml` (humidity ring, dew point, gap-to-dew-point, params like `humid_color`). Keys look like `indoor.humidity.humidity#$id`.
- Graph engine: `lib/ui/frontends/PySide/Modules/Displays/Graph.py` (sibling series, `sideSeries`; computed keys hold one value and no history, so plot real keys only). See `docs/tasks/` entries on graphs.
- Neal wants only real keys (Bedroom and Terrarium Govee), dense numbers, neon colours harmonized with the sky, no over-designed options.
- Humidity and temperature have different scales: the second series needs its own normalized y range (percent for humidity; dew point can share the temperature axis since it is in degrees, which is likely the cleaner choice). Pick one as default, make the other a param, and say why.

### Do
1. Add an overlay series to the mini graph in the preset(s), a param to choose `humidity` or `dew_point` (or off).
2. Thin line, lower opacity than the temperature line, distinct colour from the temperature gradient, no extra labels beyond a tiny end value.
3. Make sure it works with the room-card and climate-card on the Bedroom and Terrarium boards.

### Constraints and conventions

- Repo `noblecloud/LevityDash`. Read `AGENTS.md` and `docs/tasks/README.md` first. Sync with `dev` before branching: `git fetch origin && git checkout dev && git merge origin/dev`. Branch off `dev` using the suggested branch name.
- Gate: `poetry run pytest` must be green (add or extend tests for what you change). For visual work, render with the devtools harness or the debug screenshot port and attach before/after full-colour PNGs (no 256-colour quantization).
- Sizes are **relative** (percent, em, fractions of the item), never pixel values.
- New looks are **opt-in themes** and never replace the default. Bug fixes and plain corrections are not new looks and may change the default.
- **Never commit coordinates** (lat/lon) or other personal data. Config lives on the display host, not in the repo.
- Containerizing anything: Apple containers (`apple/container`), **never Docker**.
- When done: push your branch and stop. Do not merge to `dev` yourself (AGENTS.md). Neal/Claude merges once tests are green.
- Stay in scope. Flag anything else you notice instead of fixing it.

## Acceptance criteria

- [ ] Preset renders with both series; test that the preset loads and that the key resolves.
- [ ] Before/after PNG of both cards.
- [ ] Works when the second key has no data (graph just shows temperature, no error).

## Notes

- 2026-12-02, Neal: filed from the 12-02 backlog; not to be started until Neal says go (budget).
