# 39-generic-rest-json

## Inputs
- Brief: `.tasks/39-generic-rest-json/task.md`

## Done
- `builtin/JSON.py`, paths in `web/pick.py`, docs `docs/config/plugins/JSON.md`.
- Named `JSON`. Paths are our own small syntax instead of JMESPath: fields, places, first item where a field equals, how many. No new dependency. If someone needs more (sums, sorting), JMESPath can come in behind the same `path`.
- It needed one thing the base class did not have, several timers in one plugin, so `SourcePlugin.every` was added and `PollingPlugin` now stands on it.
- Text pages with a pattern are in. CSS selectors are not: they need an HTML parser.
- No scenario of its own: the keys are whatever a person writes.
