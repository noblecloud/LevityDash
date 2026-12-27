# Conventions for every plugin task (28 to 41)

Neal approved the names and said go on 12-27 for 41, 28, 39 and 38, in that order. The sources (29 to 37, 40) wait until those four are done and Neal has been asked.

## Names (settled with Neal 12-27)
- **Plugin**: talks to something and brings data in (a weather station, email, Home Assistant). If sources ever get controls, they live here too.
- **Extension**: gives LevityDash a new ability. Three sorts: **items** (new things to put on a board: a card, a chart, a gauge), **effects** (new looks) and **displays** (new places to show a board: e-paper price tags, other small screens).
- **Pack**: themes, dashboards, presets and icons. No code in it.
- **Add-on**: the word for all three, so the menu, the manifest and a registry have one name.

An add-on is named for its main job and can carry the others: Home Assistant is a plugin that brings some cards. All of them install and load the same way. "Integration" is not used. Inside the code and the design guide, a **display** is also an item that draws data; write "display extension" when the physical kind is meant. Physical displays will need their own tiny layouts, few colours and rare updates. The manifest leaves room for them; building them is a later task.

## Rules
- Extend the base class from task 41. Do **not** copy `Host.py`, `Aircraft.py`, `Astronomy.py` or `Mock.py`: they predate it and import `buildSchema` from the dev-only `Fixture` plugin. Do not extend `web/rest.py` `REST` for non-weather sources: it refuses to fetch without a `[Location]` and only does GET.
- Ship a `plugin.toml` manifest (task 28). Off by default. A missing optional package turns the plugin off with one log line naming the package.
- Publish plain `{key: value}`. Declare unit and title for each key. Keys sit under one clear namespace.
- One key holds one value. For lists (events, headlines, processes) use numbered slots, as `aircraft.N.*` and `system.process.top.N.*` do, plus a count, and clear the slots that are no longer filled. A real list type is a separate piece of work: `docs/tasks/data-model-multi-domain.md`.
- When a source has no reading ("unavailable", expired, disconnected), publish `None`. Never publish 0 or a status word on a numeric key.
- A percentage is published as the whole number a person reads: 45.8 for 45.8 % (`Key('%', ...)`). A source that has a fraction says so with `Key('%', ..., fraction=True)`. (An earlier version of this line said fractions; that is only how unitcorn holds the number inside, and it made 0.458 show as 0 %.)
- Secrets come from config or env, never from the repo, and never appear in logs (including inside a logged URL).
- Document it in `docs/config/plugins/<Name>.md` and add a scenario with made-up values so a board using it renders in tests.
- Tests under `tests/plugins/`, no network (mock the HTTP/socket layer). Commit straight to dev once green; no PR.
- Service facts in the task files come from a quick web check on 12-27; verify endpoints against the official docs before coding.
