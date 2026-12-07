# Live reload

Edit a file, save, and the running display changes. No restart.

```toml
[Display]
live-reload = true   # off by default; read at start
```

## What is watched

| File | What happens on save |
|---|---|
| the open dashboard (`.levity`) | checked, then applied in place |
| `vars.yaml`, `themes/`, `presets/` in the config folder | the dashboard is built again |
| `config.toml` | read again; a section the items read when they are built rebuilds the dashboard |

`Backend`, `History`, `Logging`, `QtOptions`, `Debug`, `Plugins` and the unit sections are read once at start. A change there is named in the log (`needs a restart`) and nothing else happens. A bad `config.toml` (a TOML typo, a half-written save) is refused whole and the running settings stay.

## A bad edit never reaches the board

1. **Check first.** The new text is read once it stops changing (an editor that truncates then writes is waited out), then parsed the way a load parses it: YAML, presets, variables. If that fails the board is not touched and the log names the error once.
2. **Roll back.** If it parses but the build fails (the load raises, or an item becomes a red error tile that was not there before), the last good text is built again. The bad text is not retried until it changes.
3. **Start-up too.** The text of every dashboard that built cleanly is kept as a *checkpoint* in the app's cache folder (`<cache>/compiled/<name>-<hash>.json`). If the file will not parse when the app starts, the checkpoint is shown instead and the log says so.

## Why items keep their place: names

An edited item is matched to the live one before anything is rebuilt. Geometry and position were the only clues before, so two similar items (two temperature readings) could swap places or be rebuilt. Now an item with a `name:` is matched by it first, whatever its place, size or order. Unnamed items fall back to the old rules. Give an item a `name:` and it keeps its state (animations, scroll position, graph data) across any edit.

## The compiled form

The `.levity` stays plain YAML, hand-editable and portable. Beside it, in the cache folder, the checkpoint file holds a table of the items (`lib/livereload.py`, `index`): one row per item with a stable id (its `name:`, otherwise `type:label` plus `#2` for repeats), its path in the tree, type, label, geometry and a digest of its own text. It is machine-local and disposable (delete the folder and the only loss is the fallback). The table gives the reload its summary line (`Live reload: default.levity, 2 changed, 1 added: header, clock:%H:%M`) and is where a richer map (labels, which key fed which item) can grow without touching the file.

## Not covered yet

- Python code and the bundled themes/presets under `src/` still need the supervisor's restart (`LevityDash-run` does that on a file change).
- Turning `live-reload` on or off needs a restart.
- Two windows with the same dashboard each reload on their own.
