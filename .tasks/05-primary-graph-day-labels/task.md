---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-02T15:12:00Z"
updated: "2026-12-02T15:12:00Z"
---

# Refresh the day labels on the primary forecast graph

## Description

**Status:** open, filed 2026-12-02 (Neal: they look lame). **Branch:** `feat/forecast-day-labels`. If the result changes the look noticeably, ship it as the default only if it is a clear fix; otherwise make it an opt-in style.

### Goal
Make the weekday labels along the primary forecast graph look good and readable across the room.

### Context
- `Graph.py`: `DayLabels` (about line 3952; defaults: top position, `format: '%a'`, opacity 0.20, 1.75 cm height, `scaleToFit`) built on `HourLabels` and `TimestampLabel`; `DayAnnotations` follows. The preset is `resources/presets/graph-forecast.yaml`.
- Today they are faint (opacity 0.20), flat, a fixed centimetre height (violates the relative-size rule), and plain `%a`.
- Ideas, pick what looks plain and good (Neal dislikes over-designed): bigger relative size; the current day marked (for example 'Today' or the date number); day-boundary hairline or tint band behind each day instead of only a floating word; weekday plus day-of-month; position them centred in their day span, clamped so a partly visible first/last day stays readable; colour harmonized with the sky and the comfort-range gradient; mono caption style consistent with the clock readouts (WK/DAY row).
- No hairline fonts for key text. Two readability sizes: across-room and standing.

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

- [ ] Labels sized relative to the graph (percent/em), no cm or px defaults.
- [ ] Today distinguishable; partial days handled; works for 5 to 10 day windows.
- [ ] Before/after PNG at two display sizes (for example 1680x1000 and 2880x1800).
- [ ] Tests for label positions/text for a known timeframe.

## Notes

- 2026-12-02, Neal: filed from the 12-02 backlog; not to be started until Neal says go (budget).
