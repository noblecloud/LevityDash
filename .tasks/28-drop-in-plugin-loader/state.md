# 28-drop-in-plugin-loader

## Inputs
- Brief: `.tasks/28-drop-in-plugin-loader/task.md`

## Done
- `lib/addons.py` (manifest, on/off, contents) and the loader in `lib/plugins/__init__.py`. Plugins menu: My add-ons, with a switch.
- Decided: built-ins are still imported and built when they are off, because boards, the menu and the Studio read titles and units from their schemas. `enabled` decides only whether they start. An add-on from the folder is never imported while off.
- Decided: a remote frontend uses the presets, themes and icons of an add-on and never runs its code. The backend needs a restart after an add-on is turned on.
- Extensions are read and listed, not loaded.
