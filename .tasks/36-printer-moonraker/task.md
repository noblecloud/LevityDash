---
status: TODO
priority: low
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# 3D printer plugin: Moonraker/Klipper, OctoPrint

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data would be "extensions" (name tentative; out of scope here).

## Why
Print progress and temps are a favourite wall-display item for tinkerers.

## Source facts
- Klipper itself only exposes a Unix socket API server (`objects/list`, `objects/query`, subscriptions); Moonraker is the network layer in front of it and offers HTTP plus a JSON-RPC WebSocket with printer-object query and subscribe (exact method names: read the Moonraker docs on Read the Docs, not fetched here).
- OctoPrint has a REST API with an API key (verify).

## What
- Plugin `Printer` with `moonraker` first. Config: host, optional API key. Subscribe over WebSocket to `print_stats`, `display_status`, `extruder`, `heater_bed`, `toolhead`.
- Keys: `printer.state`, `printer.progress`, `printer.file`, `printer.eta`, `printer.extruder.temp/target`, `printer.bed.temp/target`.
- OctoPrint as a second backend later.

## Done when
Mock WebSocket tests, reconnect handling, docs.

## Follow these conventions (all plugin tasks)
- Pattern to copy: `src/LevityDash/lib/plugins/builtin/Host.py` (small, off by default, config in `<config dir>/plugins/<Name>.toml`, `[plugin] enabled = true`), `Aircraft.py` (REST polling) and `web/rest.py` (REST base; raw responses go to history via `history.recordRaw`). Check `Fixture.py` for `buildSchema` and scenarios so renders stay repeatable.
- Off by default. A plugin must skip itself with one log line when its optional dependency is missing.
- Percentages are fractions (0.458 = 45.8 %). Declare units in the schema; keys under a clear namespace.
- Secrets (tokens, passwords) come from config or env, never from the repo, and never appear in logs.
- Document it in `docs/config/plugins/<Name>.md` and add a Fixture/Mock scenario with made-up values so a board using it renders in tests.
- Tests under `tests/plugins/`, no network (mock the HTTP/socket layer). Commit straight to dev once green; no PR.
- Facts below come from a quick web check on 12-27; verify endpoints against the official docs before coding.

