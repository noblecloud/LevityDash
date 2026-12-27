---
status: TODO
priority: normal
depends_on: [28, 41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# RSS/Atom feed plugin (headlines, releases, status pages)

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data are extensions (names in `PLUGIN-CONVENTIONS.md`; out of scope here).

## Why
Headlines tickers, GitHub release feeds, service status pages (most publish Atom), blog and subreddit feeds, NOAA/USGS alerts all arrive as RSS/Atom.

## What
- Config: list of feeds (`url`, `name`, `max_items`, `interval`), ETag/If-Modified-Since to be polite.
- Parse with `feedparser` (or stdlib XML if the dependency is a problem on lev).
- Publish `feed.<name>.latest.title/link/published/summary` and N-slot lists (`feed.<name>.N.title`), plus a count of items newer than a "seen" mark so a card can show "3 new".
- Sanitize text (strip HTML, cap length); never render feed HTML.

## Done when
Fixture-feed tests (RSS 2.0, Atom, bad XML), docs, and an example board strip bound to the slots.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.

