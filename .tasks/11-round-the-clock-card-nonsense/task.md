---
status: IN_PROGRESS
priority: high
depends_on: [04-graph-backfill-from-history]
finishes_after: []
assignee: null
claimed_by: noblecloud
claimed_at: "2026-12-03T20:45:04Z"
claimed_session: null
created: "2026-12-02T17:25:00Z"
updated: "2026-12-03T20:45:04Z"
---

# Fix the 'round the clock' card sometimes making no sense

## Description

**Branch:** `fix/round-the-clock-missing-history`. Bug fix.

### Goal
The 'round the clock' card sometimes shows nonsense. Neal's guess: it is missing data because history is cleared with every restart (task 04). Confirm, and make the card behave sensibly with partial or missing data.

### Context
- Reference screenshot of the broken card on the display, next to this file: `round-the-clock-1202.png` (taken 12:21 ET, last restart 09:58). The fill covers only part of the dial and the forecast temperature line starts around 9 to 10 am. Likely cause: OpenMeteo history is stored only as raw responses, with no per-key rows (see task 04).
- Find the card (grep the showcase dashboards and presets for 'round the clock' / 24h ring; `polar-card.yaml`, `docs/design-references/showcase/home.levity`). Check what it plots against what data exists for the last 24 h.
- After task 04 lands, re-check. Independently, the card must degrade gracefully: draw only the hours that have data, mark missing hours as empty (not zero, not interpolated across big gaps), never invent shape.
- Do not start before 04 is done, or cover both clearly in the PR.

### Constraints and conventions
- Repo `noblecloud/LevityDash`. Read `AGENTS.md` and `docs/tasks/README.md` first. Sync with `dev`, branch off `dev`.
- Gate: `poetry run pytest` green, tests added. Before/after full-colour PNGs (display screenshot port `?scale=2`, or the devtools render harness). 
- Sizes relative, never pixels. New looks opt-in themes, fixes are not. Never commit coordinates. Apple containers only, never Docker.
- Push your branch and stop; do not merge to `dev` (AGENTS.md).
- Mini-graph design rules from Neal: dense, plain, neon/bright colours harmonized with the sky, no hairline fonts, only real keys, no over-designed options.

## Acceptance criteria

- [ ] Cause confirmed (history wipe vs card logic) with evidence.
- [ ] With partial history, missing hours show as gaps, not as wrong values.
- [ ] After restart with stored history (task 04) the card is complete.
- [ ] Before/after PNG against the reference screenshot; tests for the gap handling.

## Notes

- 2026-12-02, Neal: from his mini-graph feedback on the bands cards. Not to be started until Neal says go (budget). Pressure mini graph is fine: leave it alone.
