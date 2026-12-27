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

# MQTT subscriber plugin

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data are extensions (names in `PLUGIN-CONVENTIONS.md`; out of scope here).

## Why
MQTT is the lingua franca of DIY sensors (ESPHome, Tasmota, Shelly, Zigbee2MQTT, Frigate, 3D printers, solar inverters). One subscriber unlocks all of them, including the plant/terrarium sensors Neal builds.

## What
- Async client (asyncio-mqtt/aiomqtt or paho behind a thread; pick whichever is already installable on lev, an Intel Mac on Python 3.13/3.14: check wheels).
- Config: broker host/port/TLS/user/password, a list of `topic -> key` mappings with optional JSON path (share the path code with task 39), unit, title, scale.
- Last-will/retained messages handled: a retained value is published immediately and marked with its age. Reconnect with backoff.
- Optional Home Assistant MQTT discovery (`homeassistant/#`) to auto-create keys; keep behind a flag.
- An unparseable or "unavailable" payload publishes `None`, and so does a last-will message for the keys of that device.
- Discovery adds keys while running: use the base class's `declare()` (task 41), not edits to a live schema, which are silently ignored.
- Optional publish side later (not in this task).

## Done when
Works against a local mosquitto in a test (skip if no broker), reconnect tested, docs show a Tasmota and a Zigbee2MQTT example.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.

