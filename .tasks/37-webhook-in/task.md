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

# Webhook receiver: let anything push values into LevityDash

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data are extensions (names in `PLUGIN-CONVENTIONS.md`; out of scope here).

## Why
Shortcuts, Home Assistant automations, cron jobs, GitHub Actions, IFTTT/n8n and shell scripts can push a number without the plugin needing to poll. Pairs with the REST plugin (pull) and MQTT (broker).

## What
- A small HTTP endpoint (reuse the existing debug/screenshot server infrastructure if sensible, but on its own port, off by default, bound to localhost unless configured) accepting `POST /push/<key>` with JSON `{"value": 12.3, "unit": "c", "ttl": 600}` or form data.
- Token auth (bearer, one or many tokens, each limited to a key prefix). Reject unknown prefixes; size limits; rate limit.
- A value past its `ttl` is published as `None`, so a dead sender shows no value. This needs the "no value" fix in task 41.
- A pushed key is new until its first push: declare it with `declare()` (task 41). A later push with a different unit for the same key is rejected.
- Open the port in the start hook, never in `__init__` or at import: in remote mode the frontend loads plugins too, so both processes would try to bind it.
- Include a curl example and a Shortcuts example in the docs.

## Done when
Tests for auth, prefix scoping, TTL expiry, bad payloads; docs. Security review before enabling on a network: this is an input surface.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.

