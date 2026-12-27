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

# MQTT subscriber plugin

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data would be "extensions" (name tentative; out of scope here).

## Why
MQTT is the lingua franca of DIY sensors (ESPHome, Tasmota, Shelly, Zigbee2MQTT, Frigate, 3D printers, solar inverters). One subscriber unlocks all of them, including the plant/terrarium sensors Neal builds.

## What
- Async client (asyncio-mqtt/aiomqtt or paho behind a thread; pick whichever is already installable on lev, an Intel Mac on Python 3.13/3.14: check wheels).
- Config: broker host/port/TLS/user/password, a list of `topic -> key` mappings with optional JSON path (share the path code with task 39), unit, title, scale.
- Last-will/retained messages handled: a retained value is published immediately and marked with its age. Reconnect with backoff.
- Optional Home Assistant MQTT discovery (`homeassistant/#`) to auto-create keys; keep behind a flag.
- Optional publish side later (not in this task).

## Done when
Works against a local mosquitto in a test (skip if no broker), reconnect tested, docs show a Tasmota and a Zigbee2MQTT example.

## Follow these conventions (all plugin tasks)
- Pattern to copy: `src/LevityDash/lib/plugins/builtin/Host.py` (small, off by default, config in `<config dir>/plugins/<Name>.toml`, `[plugin] enabled = true`), `Aircraft.py` (REST polling) and `web/rest.py` (REST base; raw responses go to history via `history.recordRaw`). Check `Fixture.py` for `buildSchema` and scenarios so renders stay repeatable.
- Off by default. A plugin must skip itself with one log line when its optional dependency is missing.
- Percentages are fractions (0.458 = 45.8 %). Declare units in the schema; keys under a clear namespace.
- Secrets (tokens, passwords) come from config or env, never from the repo, and never appear in logs.
- Document it in `docs/config/plugins/<Name>.md` and add a Fixture/Mock scenario with made-up values so a board using it renders in tests.
- Tests under `tests/plugins/`, no network (mock the HTTP/socket layer). Commit straight to dev once green; no PR.
- Facts below come from a quick web check on 12-27; verify endpoints against the official docs before coding.

