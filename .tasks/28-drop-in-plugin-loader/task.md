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

# Make drop-in plugins real: load plugins from the config folder

**Do this first.** Neal's design: anyone can write a plugin by putting it in the plugins folder. Confirmed in the code on dev (12-27, 09f903c1) that this does not work today, and the docs say it does. The design-guide thread found the same.

## What the code does now
- `PluginsLoader.allPlugins()` (`src/LevityDash/lib/plugins/__init__.py`, ~line 170) lists only `LevityDashboard.paths.builtin_plugins` (`lib/plugins/builtin`) with `pkgutil.iter_modules`.
- `_loadPluginModule` (~line 177) hard-codes `import_module(f'LevityDash.lib.plugins.builtin.{name}')`, so even a name from another folder could not load.
- Presets (`lib/presets.py`: `add_search_path`, `search_paths`) and themes (`lib/ui/colors/theme.py`: `add_search_path`) already have a provider-callback hook for user folders. Nothing in the plugin loader uses either.

## What to build
1. Scan a user plugin folder (`<config dir>/plugins/` already holds per-plugin `Name.toml`; decide between that folder or a sibling such as `plugins/user/`, and keep a plugin's config file name unambiguous) in addition to builtin. Single-file `.py` and package folders both work. Builtin wins on a name clash, with a log line.
2. Load a user module by file path (`importlib.util.spec_from_file_location`), not by package path, with a unique module name so two plugins never collide; add the plugin's own folder to its import path only while it loads, or give packages relative imports.
3. A plugin may bring `presets/`, `themes/` and `dashboards/` folders. Register them through the existing `add_search_path` hooks when the plugin loads (and unregister or skip when disabled), so the "plugin ships its own unthemed cards or a whole dash" idea works. Check the dashboard template search path too; it may need the same hook.
4. Failure isolation: a plugin that fails to import must log one clear error and not stop the rest. Disabled stays the default for unknown third-party plugins until the user sets `[plugin] enabled = true` (a drop-in is code that runs with the user's rights, so say so in the docs; no sandbox is promised).
5. Fix the docs that claim this works (search `docs/` for the plugins directory claim; the design-guide thread already adjusted one page in 63392314) and a regression test that drops a toy plugin into a temp config dir and sees it load, publish a key, and register a bundled preset.

## Done when
A one-file plugin dropped into the config plugins folder shows up in the plugin list, can be enabled, and a preset shipped next to it is found. Builtin behaviour is unchanged. Tasks 38 and 39 onward assume this.

## Follow these conventions (all plugin tasks)
- Pattern to copy: `src/LevityDash/lib/plugins/builtin/Host.py` (small, off by default, config in `<config dir>/plugins/<Name>.toml`, `[plugin] enabled = true`), `Aircraft.py` (REST polling) and `web/rest.py` (REST base; raw responses go to history via `history.recordRaw`). Check `Fixture.py` for `buildSchema` and scenarios so renders stay repeatable.
- Off by default. A plugin must skip itself with one log line when its optional dependency is missing.
- Percentages are fractions (0.458 = 45.8 %). Declare units in the schema; keys under a clear namespace.
- Secrets (tokens, passwords) come from config or env, never from the repo, and never appear in logs.
- Document it in `docs/config/plugins/<Name>.md` and add a Fixture/Mock scenario with made-up values so a board using it renders in tests.
- Tests under `tests/plugins/`, no network (mock the HTTP/socket layer). Commit straight to dev once green; no PR.
- Facts below come from a quick web check on 12-27; verify endpoints against the official docs before coding.

