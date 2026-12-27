---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# Plugin authoring guide, template and registry design

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal's brief: LevityDash is not a weather dashboard. Start with the standard dashboard offerings. Plugins are DATA SOURCES for now; a plugin may optionally ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write a plugin by dropping it in the plugins folder; a registry comes later. Things that add features rather than data would be "extensions" (name tentative; out of scope here).

## Why
Neal: anyone can write a plugin by dropping it in the plugins folder, and there will probably be a registry. Right now the pattern is learned by reading `Host.py` and `Aircraft.py`.

## What (design and docs, small code)
1. Build on task 28 (drop-in loader, which must land first). Audit how plugins are discovered (`PluginsLoader` in `lib/plugins/__init__.py`, `PluginMeta` in `plugin.py`): which folders are scanned, how `__disabled__`, `enabled`, `requirements` and config files work, and whether a user folder (outside the repo) is already scanned.
2. Write `docs/plugins/authoring.md` with a minimal 40-line plugin, the schema/units rules, freshness/watchdog, history recording, testing with Mock/Fixture, and secrets handling.
3. Ship a `templates/plugin/` skeleton (copyable folder) and a devtools script that lists a plugin's keys.
4. Propose a plugin manifest (name, version, author, licence, requirements, keys, optional bundled cards/dashboards, minimum LevityDash version) and registry sketch: a git-backed index first, signing and review later. Note licence implications: LevityDash is GPLv3 (+commercial), so state what a third-party plugin's licence must be (see `LICENSING.md`).
5. Decide the word for non-data add-ons ("extensions") and what the boundary is, and write it down. Do not build extensions here.

## Done when
A short ADR in `docs/` plus the guide and template, reviewed by Neal before any registry work starts.

## Follow these conventions (all plugin tasks)
- Pattern to copy: `src/LevityDash/lib/plugins/builtin/Host.py` (small, off by default, config in `<config dir>/plugins/<Name>.toml`, `[plugin] enabled = true`), `Aircraft.py` (REST polling) and `web/rest.py` (REST base; raw responses go to history via `history.recordRaw`). Check `Fixture.py` for `buildSchema` and scenarios so renders stay repeatable.
- Off by default. A plugin must skip itself with one log line when its optional dependency is missing.
- Percentages are fractions (0.458 = 45.8 %). Declare units in the schema; keys under a clear namespace.
- Secrets (tokens, passwords) come from config or env, never from the repo, and never appear in logs.
- Document it in `docs/config/plugins/<Name>.md` and add a Fixture/Mock scenario with made-up values so a board using it renders in tests.
- Tests under `tests/plugins/`, no network (mock the HTTP/socket layer). Commit straight to dev once green; no PR.
- Facts below come from a quick web check on 12-27; verify endpoints against the official docs before coding.

