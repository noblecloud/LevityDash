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

# Layered cascade mini graphs for cloud cover and soil temperature

## Description

**Branch:** `feat/layered-mini-graph`.

### Goal
The bands-card mini graphs are almost always flat lines. Give multi-level series a layered look: several lines overlap in a cascade instead of one flat trace.

Cloud cover (high, mid, low): the high-altitude layer is drawn behind mid, which is behind low. Each layer is offset a little higher than the one below it (a cascade), so even when all three are 0 they read as **three separate layers, not one collapsed line**. A layer at 0 is drawn faded, behind the lower layer's fill. The same idea applies to soil temperature (its depth levels).

### Context
The bands cards live in the showcase dashboards (`docs/design-references/showcase/atmos.levity`, `home.levity`; the live display board is a copy owned by the design thread, so change presets and engine, then note exact board edits). Mini graphs use `resources/presets/sparkline.yaml` and the graph engine in `lib/ui/frontends/PySide/Modules/Displays/Graph.py`.
- Needs a stacked/offset multi-series mode on the mini graph: per-layer y offset (relative, a fraction of the plot height), z-order high behind low, per-layer opacity that drops toward 0 when the value is 0, fill under each layer.
- Use real keys only (OpenMeteo cloud cover high/mid/low and soil temp levels; check `lib/plugins/builtin/OpenMeteo.py` for key names). Make the layer list a preset param so other multi-level series can reuse it.
- Leave the pressure graph alone.

### Constraints and conventions
- Repo `noblecloud/LevityDash`. Read `AGENTS.md` and `docs/tasks/README.md` first. Sync with `dev`, branch off `dev`.
- Gate: `poetry run pytest` green, tests added. Before/after full-colour PNGs (display screenshot port `?scale=2`, or the devtools render harness). 
- Sizes relative, never pixels. New looks opt-in themes, fixes are not. Never commit coordinates. Apple containers only, never Docker.
- Push your branch and stop; do not merge to `dev` (AGENTS.md).
- Mini-graph design rules from Neal: dense, plain, neon/bright colours harmonized with the sky, no hairline fonts, only real keys, no over-designed options.

## Acceptance criteria

- [ ] A multi-series cascade mode exists as a preset param, with relative offsets.
- [ ] Cloud cover with all three at 0 shows three visible stacked layers, zero layers faded behind the lower fill.
- [ ] Soil temperature uses the same mode.
- [ ] Pressure graph unchanged (pixel-identical render).
- [ ] Before/after PNGs; tests for the layer offset/opacity maths.

## Notes

- 2026-12-02, Neal: from his mini-graph feedback on the bands cards. Not to be started until Neal says go (budget). Pressure mini graph is fine: leave it alone.
