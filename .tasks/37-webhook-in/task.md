---
status: TODO
priority: normal
depends_on: [39]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# Webhook receiver: let anything push values into LevityDash

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data would be "extensions" (name tentative; out of scope here).

## Why
Shortcuts, Home Assistant automations, cron jobs, GitHub Actions, IFTTT/n8n and shell scripts can push a number without the plugin needing to poll. Pairs with the REST plugin (pull) and MQTT (broker).

## What
- A small HTTP endpoint (reuse the existing debug/screenshot server infrastructure if sensible, but on its own port, off by default, bound to localhost unless configured) accepting `POST /push/<key>` with JSON `{"value": 12.3, "unit": "c", "ttl": 600}` or form data.
- Token auth (bearer, one or many tokens, each limited to a key prefix). Reject unknown prefixes; size limits; rate limit.
- Values expire after `ttl` so a dead sender shows as stale.
- Include a curl example and a Shortcuts example in the docs.

## Done when
Tests for auth, prefix scoping, TTL expiry, bad payloads; docs. Security review before enabling on a network: this is an input surface.

## Follow these conventions (all plugin tasks)
- Pattern to copy: `src/LevityDash/lib/plugins/builtin/Host.py` (small, off by default, config in `<config dir>/plugins/<Name>.toml`, `[plugin] enabled = true`), `Aircraft.py` (REST polling) and `web/rest.py` (REST base; raw responses go to history via `history.recordRaw`). Check `Fixture.py` for `buildSchema` and scenarios so renders stay repeatable.
- Off by default. A plugin must skip itself with one log line when its optional dependency is missing.
- Percentages are fractions (0.458 = 45.8 %). Declare units in the schema; keys under a clear namespace.
- Secrets (tokens, passwords) come from config or env, never from the repo, and never appear in logs.
- Document it in `docs/config/plugins/<Name>.md` and add a Fixture/Mock scenario with made-up values so a board using it renders in tests.
- Tests under `tests/plugins/`, no network (mock the HTTP/socket layer). Commit straight to dev once green; no PR.
- Facts below come from a quick web check on 12-27; verify endpoints against the official docs before coding.

