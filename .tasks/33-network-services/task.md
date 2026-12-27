---
status: TODO
priority: normal
depends_on: [28]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# Network and self-hosted services: Pi-hole, AdGuard Home, Uptime Kuma, ping/HTTP checks

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data would be "extensions" (name tentative; out of scope here).

## Why
The "homelab" panel is a dashboard staple: is the internet up, is DNS blocking, which services are down.

## Source facts
- Pi-hole v6: session auth. `POST /api/auth` with an app password returns a session id (`sid`) and validity; send it on later calls, e.g. `GET /api/stats/summary` (queries, blocked, percent blocked, gravity domains, active clients). The API lives at `pi.hole/api`, not the old `/admin/api`. Pi-hole limits concurrent API sessions, so log out or reuse one session. Pi-hole v5 and earlier use the old token API; support only v6 unless Neal runs v5.
- AdGuard Home: REST under `/control/` (stats, status) with HTTP basic auth (verify).
- Uptime Kuma: public status-page JSON and a Prometheus `/metrics` endpoint (verify which fits).

## What
- One plugin `Network` (or one per service, if cleaner) publishing `net.internet.up`, `net.latency.ms` (ICMP via system ping or TCP connect), `net.dns.queries`, `net.dns.blocked.percent`, `net.service.<name>.up/latency` from user-listed HTTP/TCP checks.
- Task 28's generic plugin can already cover simple JSON stats, so this plugin should add only what needs session handling or checks.

## Done when
Mocked tests for the Pi-hole session flow (login, reuse, expiry, logout), check timeouts, docs.

## Follow these conventions (all plugin tasks)
- Pattern to copy: `src/LevityDash/lib/plugins/builtin/Host.py` (small, off by default, config in `<config dir>/plugins/<Name>.toml`, `[plugin] enabled = true`), `Aircraft.py` (REST polling) and `web/rest.py` (REST base; raw responses go to history via `history.recordRaw`). Check `Fixture.py` for `buildSchema` and scenarios so renders stay repeatable.
- Off by default. A plugin must skip itself with one log line when its optional dependency is missing.
- Percentages are fractions (0.458 = 45.8 %). Declare units in the schema; keys under a clear namespace.
- Secrets (tokens, passwords) come from config or env, never from the repo, and never appear in logs.
- Document it in `docs/config/plugins/<Name>.md` and add a Fixture/Mock scenario with made-up values so a board using it renders in tests.
- Tests under `tests/plugins/`, no network (mock the HTTP/socket layer). Commit straight to dev once green; no PR.
- Facts below come from a quick web check on 12-27; verify endpoints against the official docs before coding.

