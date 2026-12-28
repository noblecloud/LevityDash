# Folder watch

A small LevityDash plugin to copy and change. It counts the files in a folder and shows the newest one.

1. Copy this folder into `plugins/` in your LevityDash config folder.
2. Start LevityDash and turn it on under Plugins, My add-ons. That writes `config.toml` here, where you set the folder.
3. Use `folder.files` as a key on a board, or the ready card: `preset: folder-watch/card`.

To make it yours: give the folder, the `id` in `plugin.toml` and the names in the code your own name, then change `keys` and `fetch`. The guide is `docs/plugins/authoring.md` in LevityDash.

Check it before you share it:

```bash
poetry run python src/LevityDash/devtools/check_addon.py /path/to/folder-watch
```
