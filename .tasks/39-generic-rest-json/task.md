---
status: TODO
priority: high
depends_on: [28, 41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# Generic JSON/REST plugin: any endpoint becomes keys

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data are extensions (names in `PLUGIN-CONVENTIONS.md`; out of scope here). Neal approved the names and said go on 12-27, after 41 and 28.

## Why
One config-driven plugin that turns any JSON endpoint into keys covers hundreds of services nobody will write a plugin for (a NAS, a router, a status page, a weather station with an odd API, a private service). It is also the first real test of tasks 41 and 28: build it next after them, and if it needs a workaround, fix the base class instead.

## What
- New builtin `REST_JSON` (name tbd) with N user-defined sources in its toml: `url`, `interval`, optional headers/bearer/basic auth/query params, and a list of `key = {path = "data.items[0].temp", unit = "c", title = "..."}` mappings.
- Path syntax: dotted/indexed path or JMESPath (check the dependency cost; JMESPath is the safer choice for arrays and filters). Optional `scale`/`offset` or a small expression (reuse `lib/plugins/expressions.py`).
- Extend the polling base class from task 41, not `web/rest.py` `REST` (it needs a location and only does GET). Support `method` and `body`, since some APIs are POST. Retry, backoff and the watchdog period come from the base class.
- Declare the keys from the mappings with `declare()` (task 41).
- A missing path or a value that does not fit the unit publishes `None` with one log line, not an error per poll.
- Bonus: a `text`/HTML scrape mode with a regex or CSS selector, behind a flag.

## Done when
Two example configs in the docs (one public API, one with a bearer token), unit tests with a mocked server, and a board item bound to a mapped key renders.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.

