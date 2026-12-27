---
status: TODO
priority: high
depends_on: [39]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# Home Assistant plugin (WebSocket, long-lived token)

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data would be "extensions" (name tentative; out of scope here).

## Why
Neal wants Home Assistant support eventually (project memory 11-28, skipped then). It exposes every smart device a house has as entities with a uniform shape, so one plugin brings lights, climate, energy, presence and plants into LevityDash.

## Source facts
- Auth: long-lived access token created in the HA profile page (it cannot be obtained over the API). REST: `Authorization: Bearer <token>`, `/api/states`. WebSocket: `/api/websocket`, server sends `auth_required`, client replies with the token, gets `auth_ok`; commands carry an integer `id`. The official JS client has `subscribeEntities`; the WebSocket command it uses is `subscribe_entities` (verify against the developer docs on home-assistant.io, the search only found mirrors).
- Prefer the WebSocket: live pushes, no polling, auto-reconnect.

## What
- Config: base URL, token (env var or toml), and an allow-list of entity ids or domains/patterns to map to keys, e.g. `sensor.living_room_temperature -> home.living_room.temperature`. Default: nothing published until the user picks entities.
- Entity state -> value with unit from the entity's `unit_of_measurement` attribute; binary_sensor/switch/light -> bool; `unavailable`/`unknown` -> no value (freshness shows it as stale).
- A "list entities" helper (CLI or devtools script) printing ids so the user can build the allow-list.
- Optional later: call services (turn a light on) from a card; out of scope here.

## Done when
Mock WebSocket server test, reconnect test, docs with a minimal config and an energy-sensor example. Cross-check with task 29 (MQTT) so the two share the key-naming scheme.

## Follow these conventions (all plugin tasks)
- Pattern to copy: `src/LevityDash/lib/plugins/builtin/Host.py` (small, off by default, config in `<config dir>/plugins/<Name>.toml`, `[plugin] enabled = true`), `Aircraft.py` (REST polling) and `web/rest.py` (REST base; raw responses go to history via `history.recordRaw`). Check `Fixture.py` for `buildSchema` and scenarios so renders stay repeatable.
- Off by default. A plugin must skip itself with one log line when its optional dependency is missing.
- Percentages are fractions (0.458 = 45.8 %). Declare units in the schema; keys under a clear namespace.
- Secrets (tokens, passwords) come from config or env, never from the repo, and never appear in logs.
- Document it in `docs/config/plugins/<Name>.md` and add a Fixture/Mock scenario with made-up values so a board using it renders in tests.
- Tests under `tests/plugins/`, no network (mock the HTTP/socket layer). Commit straight to dev once green; no PR.
- Facts below come from a quick web check on 12-27; verify endpoints against the official docs before coding.

