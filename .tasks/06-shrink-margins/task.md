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

# Shrink the margins

## Description

**Status:** open, filed 2026-12-02 (Neal). **Branch:** `feat/tighter-margins`.

### Goal
The home board wastes space on margins: window edge, between cards and inside cards. Tighten them so the content is larger, without crowding.

### Context
- Margins are set per item (`margins:` in presets such as `resources/presets/clock.yaml`, `alert-strip.yaml`, `graph-forecast.yaml`; the bento/CSS-layout work in `docs/tasks/css-layout-port.md` covers gaps and grid areas; margin handles in `Modules/Handles/MarginHandles.py`).
- Start by finding the three layers: window/board outer margin, gap between cards, card inner padding. Report current values per layer, then shrink each. Suggested start: roughly half of current, check nothing clips (rounded corners, glow/beam effects, odometer digits, graph labels).
- All values relative (percent or fractions), never pixels. Expose the outer/gap/inner values as theme or board params (a single `density` knob is already on Neal's approved shortlist; keep it easy to hook a later presence-based auto-switch, but do not build that).
- The live display board is a showcase `home.levity` owned by the design thread; do not edit showcase dashboards. Change presets, defaults and repo templates only, and write a short note of the exact values to change on the display board.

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

- [ ] Before/after PNGs of OpenMeteo and the Station boards at 1680x1000 and 2880x1800 showing nothing clipped.
- [ ] Tests/golden renders still green; update goldens only for intended margin changes.

## Notes

- 2026-12-02, Neal: filed from the 12-02 backlog; not to be started until Neal says go (budget).
