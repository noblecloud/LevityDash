---
status: DONE
priority: high
depends_on: [41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:39:39Z"
---

# Add-on loader: a manifest read first, and drop-in plugins that work

Rewritten 12-27 by the thread "Rethink how LevityDash handles plugins". **Neal approved the names and said go on 12-27.** Neal's design: anyone can write a plugin by putting it in the plugins folder, and a registry will probably come.

## What the code does now (checked on dev fe461575)
- `PluginsLoader.allPlugins()` (`lib/plugins/__init__.py`) lists only `builtin/`, and `_loadPluginModule` hard-codes `import_module('LevityDash.lib.plugins.builtin.<name>')`. A `Toy.py` in the config plugins folder is not loaded.
- Every plugin is imported **and constructed**, and its config file written, before `enabled` is looked at. `enabled` only decides whether it is started. So "off by default" does not stop a plugin's code from running.
- `Plugin.enabled` is **True** when the config does not say. A plugin with no `__defaultConfig__` raises `No config for <name>`.
- Config files are named after the class, so two plugins with the same class name share one file.
- In remote mode the frontend also loads and constructs all plugins (`__main__.py`), though it never starts them.
- `PluginsConfig.userPlugins` (`lib/config.py`) is an unused earlier attempt at user plugins. It turns `Toy.py` into `To` (`strip('.py')`). Replace it.
- Presets and themes have `add_search_path` hooks that nothing calls for plugins.

## What to build
1. **Manifest.** The manifest describes any add-on (names in `PLUGIN-CONVENTIONS.md`), though only plugins and packs do something for now. Each is a folder `<config dir>/plugins/<id>/` with a `plugin.toml` read **before any import**:
	```toml
	id = "power-meter"          # unique, stable; names the config and the source
	kind = "plugin"             # its main job: plugin (default), extension or pack
	name = "Power meter"
	version = "1.0.0"
	api = 1                     # plugin API version, checked before import
	entry = "power_meter.py"
	description = "House power from a local meter"
	author = "..."
	license = "..."
	needs = ["network"]         # Plugin.Requirement values
	packages = ["aiohttp>=3.8"] # checked, never installed automatically
	keys = ["power.*"]          # namespaces it publishes
	presets = "presets"         # optional folders
	themes = "themes"
	dashboards = "dashboards"
	icons = "icons"

	[extends]                   # room for extensions: read and shown, not loaded yet
	items = []                  # new things to put on a board
	effects = []                # new looks
	displays = []               # new places to show a board (e-paper, small screens)
	```
	A pack has no `entry` and no code. An add-on can do more than its main job: a plugin may carry presets, themes and dashboards, and later items. An `extension` or a filled `[extends]` gives one clear "not supported yet" line and does not stop the rest of the add-on. The manifest file is `plugin.toml` for every kind, so there is one thing to look for.
	Settings stay separate from the manifest (`<id>/config.toml`, a layout `getConfig` already reads), so an update never overwrites them. Give built-ins manifests too, keeping their current names and config files, so there is one path through the loader and saved dashboards (`source:`) do not change.
2. **Order:** find manifests, check `api`, `needs` and `packages`, read `enabled`, and only then import and construct. A disabled plugin still appears in the plugin menu, from its manifest. A user plugin is off until `enabled = true` is set; a missing value means off.
3. **Loose `.py` files:** accept `<config dir>/plugins/<name>.py` as a personal shortcut, with the file name as its id. It is listed but not imported until enabled. Anything shared needs a folder.
4. **Import** by file path under a unique module name. Packages use relative imports; do not touch `sys.path`.
5. **Bundled presets, themes and dashboards** register from the manifest through the search-path hooks, only for enabled plugins. In remote mode the frontend does this **without importing the plugin**. Dashboards may need a similar hook. Preset names from plugins are prefixed with the id so they cannot shadow each other.
6. **Failures** in one plugin (bad manifest, missing package, import error) give one clear log line and a visible status, and never stop the others. A built-in wins an id clash.
7. **Trust:** no sandbox and no separate process per plugin. An enabled plugin runs with the user's rights; the docs must say so.
8. Correct `docs/plugins.md` and the plugin section of `docs/design-guide.md` once it is true.

## Done when
Tests with a temporary config folder show: a disabled drop-in's code never runs (a toy that writes a file on import); an enabled one publishes a key and its bundled preset is found; remote mode finds the preset without importing the plugin; a broken plugin does not stop the others; and existing configs and boards behave as before.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.
