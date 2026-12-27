---
status: TODO
priority: normal
depends_on: [28, 39, 41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# Network and self-hosted services: Pi-hole, AdGuard Home, Uptime Kuma, ping/HTTP checks

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data are extensions (names in `PLUGIN-CONVENTIONS.md`; out of scope here).

## Why
The "homelab" panel is a dashboard staple: is the internet up, is DNS blocking, which services are down.

## Source facts
- Pi-hole v6: session auth. `POST /api/auth` with an app password returns a session id (`sid`) and validity; send it on later calls, e.g. `GET /api/stats/summary` (queries, blocked, percent blocked, gravity domains, active clients). The API lives at `pi.hole/api`, not the old `/admin/api`. Pi-hole limits concurrent API sessions, so log out or reuse one session. Pi-hole v5 and earlier use the old token API; support only v6 unless Neal runs v5.
- AdGuard Home: REST under `/control/` (stats, status) with HTTP basic auth (verify).
- Uptime Kuma: public status-page JSON and a Prometheus `/metrics` endpoint (verify which fits).

## What
- One plugin `Network` (or one per service, if cleaner) publishing `net.internet.up`, `net.latency.ms` (ICMP via system ping or TCP connect), `net.dns.queries`, `net.dns.blocked.percent`, `net.service.<name>.up/latency` from user-listed HTTP/TCP checks.
- Task 39's generic plugin can already cover simple JSON stats, so this plugin should add only what needs session handling or checks.

## Done when
Mocked tests for the Pi-hole session flow (login, reuse, expiry, logout), check timeouts, docs.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.

