---
status: TODO
priority: high
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# Generic JSON/REST plugin: any endpoint becomes keys

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data would be "extensions" (name tentative; out of scope here).

## Why
One config-driven plugin that turns any JSON endpoint into keys covers hundreds of services nobody will write a plugin for (a NAS, a router, a status page, a weather station with an odd API, a private service). It also proves the plugin API is general.

## What
- New builtin `REST_JSON` (name tbd) with N user-defined sources in its toml: `url`, `interval`, optional headers/bearer/basic auth/query params, and a list of `key = {path = "data.items[0].temp", unit = "c", title = "..."}` mappings.
- Path syntax: dotted/indexed path or JMESPath (check the dependency cost; JMESPath is the safer choice for arrays and filters). Optional `scale`/`offset` or a small expression (reuse `lib/plugins/expressions.py`).
- Handles 401/429/timeouts the way `web/rest.py` does; freshness watchdog gets `refreshPeriod = interval`.
- Dynamic schema built from the mappings at load (see how `Host`/`Fixture` call `buildSchema`).
- Bonus: a `text`/HTML scrape mode with a regex or CSS selector, behind a flag.

## Done when
Two example configs in the docs (one public API, one with a bearer token), unit tests with a mocked server, and a board item bound to a mapped key renders.

## Follow these conventions (all plugin tasks)
- Pattern to copy: `src/LevityDash/lib/plugins/builtin/Host.py` (small, off by default, config in `<config dir>/plugins/<Name>.toml`, `[plugin] enabled = true`), `Aircraft.py` (REST polling) and `web/rest.py` (REST base; raw responses go to history via `history.recordRaw`). Check `Fixture.py` for `buildSchema` and scenarios so renders stay repeatable.
- Off by default. A plugin must skip itself with one log line when its optional dependency is missing.
- Percentages are fractions (0.458 = 45.8 %). Declare units in the schema; keys under a clear namespace.
- Secrets (tokens, passwords) come from config or env, never from the repo, and never appear in logs.
- Document it in `docs/config/plugins/<Name>.md` and add a Fixture/Mock scenario with made-up values so a board using it renders in tests.
- Tests under `tests/plugins/`, no network (mock the HTTP/socket layer). Commit straight to dev once green; no PR.
- Facts below come from a quick web check on 12-27; verify endpoints against the official docs before coding.

