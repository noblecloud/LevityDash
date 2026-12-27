---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# RSS/Atom feed plugin (headlines, releases, status pages)

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data would be "extensions" (name tentative; out of scope here).

## Why
Headlines tickers, GitHub release feeds, service status pages (most publish Atom), blog and subreddit feeds, NOAA/USGS alerts all arrive as RSS/Atom.

## What
- Config: list of feeds (`url`, `name`, `max_items`, `interval`), ETag/If-Modified-Since to be polite.
- Parse with `feedparser` (or stdlib XML if the dependency is a problem on lev).
- Publish `feed.<name>.latest.title/link/published/summary` and N-slot lists (`feed.<name>.N.title`), plus a count of items newer than a "seen" mark so a card can show "3 new".
- Sanitize text (strip HTML, cap length); never render feed HTML.

## Done when
Fixture-feed tests (RSS 2.0, Atom, bad XML), docs, and an example board strip bound to the slots.

## Follow these conventions (all plugin tasks)
- Pattern to copy: `src/LevityDash/lib/plugins/builtin/Host.py` (small, off by default, config in `<config dir>/plugins/<Name>.toml`, `[plugin] enabled = true`), `Aircraft.py` (REST polling) and `web/rest.py` (REST base; raw responses go to history via `history.recordRaw`). Check `Fixture.py` for `buildSchema` and scenarios so renders stay repeatable.
- Off by default. A plugin must skip itself with one log line when its optional dependency is missing.
- Percentages are fractions (0.458 = 45.8 %). Declare units in the schema; keys under a clear namespace.
- Secrets (tokens, passwords) come from config or env, never from the repo, and never appear in logs.
- Document it in `docs/config/plugins/<Name>.md` and add a Fixture/Mock scenario with made-up values so a board using it renders in tests.
- Tests under `tests/plugins/`, no network (mock the HTTP/socket layer). Commit straight to dev once green; no PR.
- Facts below come from a quick web check on 12-27; verify endpoints against the official docs before coding.

