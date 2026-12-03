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

# Temperatures should get thinner and less rounded as they cool

## Description

**Status:** open, filed 2026-12-02 (Neal). **Branch:** `fix/cold-temp-font-axes`.

### Goal
Temperature readouts use Allo Variable. Hot is meant to read heavy and round, cold sharp and lean. In practice cold temps do not thin out. Find out why and fix it so weight and roundness fall steadily as the temperature drops.

### Context
- `font-axes` (`lib/ui/font_axes.py`, module docstring documents the syntax) maps a label's own value onto font axes: `range`, `wght`, `ROND`, plus `corner` (outline rounding in em, applied by `Text._applyCorner`). Applied in `Text.font()` via `QFont.setVariableAxis` (Qt 6.7+).
- Example use: `resources/example-config/templates/dashboards/OpenMeteo.levity` (`font: Allo`, `range: [20°F, 95°F]`, `wght: [500, 800]`). The live display board is a showcase `home.levity`; its copy is on the display host, so test with the repo templates.
- Suspects to check first: the `range` low end is too high so most cold values clamp (`clamp: true` default) at one setting; `wght` low end (500) is not visibly thin; `corner` or `ROND` has no effect on digits; the value reaching the label is a different unit than the range (unit conversion of range ends); a `fallback` kicking in; label cascading via `shared:` overriding axes; the font file lacking the axis range assumed.
- Neal's rule: no hairline fonts for key numbers, so the thin end must stay legible across a room.

### Do
1. Reproduce: render temps at e.g. -10, 10, 32, 50, 70, 90 °F in one row and show the current result.
2. Root-cause why cold does not thin (state it in the PR).
3. Fix, then pick sensible default end points so the full comfort span visibly changes. Optionally tie the range to the `[Comfort]` low/high values.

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

- [ ] A test on `FontAxes.resolve` showing monotonic wght/ROND/corner over the range, and no clamp collapse at cold values.
- [ ] Before/after PNG of the temperature row.
- [ ] The thin end is still legible (not hairline).

## Notes

- 2026-12-02, Neal: filed from the 12-02 backlog; not to be started until Neal says go (budget).
