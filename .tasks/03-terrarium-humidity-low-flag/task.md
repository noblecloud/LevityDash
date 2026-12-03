---
status: IN_PROGRESS
priority: normal
depends_on: [02-mini-graph-humidity-overlay]
finishes_after: []
assignee: null
claimed_by: noblecloud
claimed_at: "2026-12-03T20:45:04Z"
claimed_session: null
created: "2026-12-02T15:12:00Z"
updated: "2026-12-03T20:45:04Z"
---

# Terrarium humidity gets its own colour, flagging 'too low, water it'

## Description

**Status:** open, filed 2026-12-02 (Neal). **Branch:** `feat/terrarium-low-humidity-flag`. Do after (or together with) 02, same files.

### Goal
Indoor humidity and terrarium humidity must not look the same. A terrarium has a target band; below its low edge the value (and ring) should turn a clearly distinct warning colour meaning 'too dry, water it'.

### Context
- `resources/presets/climate-card.yaml` has `humid_color`, `humid_min`/`humid_max` (ring span as 0 to 1) and a doc line that a terrarium is about 70 to 90 °F for temperature. Add the humidity analogue as params, for example `humid_low` (default off for rooms) and `humid_low_color`.
- The colour should come from a gradient or threshold stop on the value (see `docs/tasks/gradient-unit-stops.md` and the existing gradient/unit-stop support), not from custom code.
- Palette: neon, bright, harmonized with the sky background (OKLCH). Not magenta unless sparing. Distinguish by hue and also by a second cue (for example a small droplet glyph or ring pulse) so colour is not the only signal. Keep it plain, not over-designed.
- The terrarium board instance should set the threshold (suggest about 60 percent as a starting default, make it a param; Neal can tune on the display).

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

- [ ] Rooms with no threshold look exactly as before.
- [ ] Terrarium below threshold: ring and number in the flag colour plus the second cue; at or above: normal humidity colour. Test both states via a render or value-source test.
- [ ] Before/after PNGs at two humidity values.

## Notes

- 2026-12-02, Neal: filed from the 12-02 backlog; not to be started until Neal says go (budget).
