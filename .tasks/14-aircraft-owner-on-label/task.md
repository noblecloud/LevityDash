---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-02T20:05:00Z"
updated: "2026-12-02T20:05:00Z"
---

# Aircraft tracker: show the registered owner small on each plane

## Description

**Branch:** `feat/aircraft-owner`. Neal: lots of "Rick Aviation" planes fly around and he wants to glance at the tracker and ignore them. Show the registered owner (or operator), small, with each aircraft.

### Goal
Each aircraft's label (and its detail popover) shows the registered owner in small text, so planes from owners he does not care about can be recognised and ignored at a glance. Nice-to-have, after the base works: an ignore/dim list by owner (plain-text, case-insensitive substring match) so listed owners' planes are drawn faded and without labels.

### Context
- Plugin: `src/LevityDash/lib/plugins/builtin/Aircraft.py`. `parseAircraft` builds rows from adsb.lol/readsb-style JSON (`hex`, `flight`, `r` registration, `t` type, `category`, `dbFlags`). Published fields per slot are listed near line 119 and `slotValues`; adding a field means adding it to that list, the schema keys (`aircraft.N.registration` etc., around line 145), and the slot copy loop.
- Radar painting: `Modules/Displays/polar/radar.py` (`Blip`, `label()` at line 143, the detail panel built from `(label, value)` rows) and `polar/popover.py`, `polar/item.py` which hands blips over.
- Where owner data can come from. The live feed usually has **no owner**; adsb.lol/readsb output has `ownOp` only when the aircraft database is loaded (check a real response first; `r`, `t`, `ownOp`, `year` appear in the tar1090 `db` format, not always in the live JSON). Options, in order of preference:
  1. If the feed already carries `ownOp`, use it. Zero cost.
  2. Otherwise a local lookup keyed by ICAO hex, built from a public aircraft database: the tar1090-db / adsbexchange basic aircraft DB (check its licence before bundling), or the **FAA registry** for N-numbers (public domain, `ReleasableAircraft` download, maps N-number/Mode S hex to registrant name). Download once, build a compact on-disk index (SQLite or sorted file) in the user data dir, refresh rarely (for example monthly), never at launch on the UI thread.
  3. Else an online per-hex lookup (hexdb.io or similar) with a persistent cache and a polite rate limit. Do not call it per refresh; look up each hex once and cache forever (owners change rarely).
  Pick one, justify it in the PR, and record the source and its licence in `resources/data/NOTICE.md`. Offline must work: no owner just means no owner text.
- Normalise names for display: title-case, strip suffixes like "LLC", "INC", "TRUSTEE"; truncate with an ellipsis to a relative width; keep the full name in the detail popover.
- Style: small DETAIL-size text (the radar already uses ROOM and DETAIL text sizes; use DETAIL), muted colour, below or beside the callsign; sizes relative to the plot radius, never pixels. Must not make labels collide; reuse the existing label placement that keeps blips from being buried.
- Privacy: owner names of private individuals come from public registries but are still personal data; keep them only in the local cache, never commit cache files, test fixtures use clearly fake names ("Example Aviation LLC"), and do not log them above DEBUG.

### Constraints and conventions
- Repo `noblecloud/LevityDash`. Read `AGENTS.md` and `docs/tasks/README.md` first. Sync with `dev`, branch off `dev`.
- Gate: `poetry run pytest` green, tests added (owner field parsing from a fixture row, name normalisation, cache hit/miss, offline path, ignore-list matching if built). Before/after full-colour PNGs with fake owners.
- Sizes relative, never pixels. New looks opt-in; owner text may default on for the aircraft card but keep an `owner: off` option. Never commit coordinates. Apple containers only, never Docker.
- Push your branch and stop; do not merge to `dev` (AGENTS.md).

## Acceptance criteria

- [ ] A new `owner` field flows from the plugin through slots to the radar label and the detail popover.
- [ ] Owner comes from a documented source with licence recorded in `NOTICE.md`; lookups are cached on disk outside the repo and never block the UI.
- [ ] Works offline (no owner, no error) and when the source has no entry for a hex.
- [ ] Owner text is small, relative-sized, muted, and does not collide with callsign/type labels.
- [ ] Optional: an `ignore_owners` list dims matching planes and drops their labels; documented.
- [ ] No real owner names, cache data or coordinates in the repo or tests.

## Notes

- 2026-12-02, Neal: wants to see the registered owner small on the aircraft tracker so the many "Rick Aviation" planes can be recognised and ignored. Not to be started until Neal says go (budget).
