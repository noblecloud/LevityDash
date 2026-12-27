# Conventions for every plugin task (28 to 41)

Status 12-27: the design in 28, 38 and 41 is a recommendation from the thread "Rethink how LevityDash handles plugins". Check that Neal has said go before building.

- Extend the base class from task 41. Do **not** copy `Host.py`, `Aircraft.py`, `Astronomy.py` or `Mock.py`: they predate it and import `buildSchema` from the dev-only `Fixture` plugin. Do not extend `web/rest.py` `REST` for non-weather sources: it refuses to fetch without a `[Location]` and only does GET.
- Ship a `plugin.toml` manifest (task 28). Off by default. A missing optional package turns the plugin off with one log line naming the package.
- Publish plain `{key: value}`. Declare unit and title for each key. Keys sit under one clear namespace.
- One key holds one value. For lists (events, headlines, processes) use numbered slots, as `aircraft.N.*` and `system.process.top.N.*` do, plus a count, and clear the slots that are no longer filled. A real list type is a separate piece of work: `docs/tasks/data-model-multi-domain.md`.
- When a source has no reading ("unavailable", expired, disconnected), publish `None`. Never publish 0 or a status word on a numeric key.
- Percentages are fractions (0.458 = 45.8 %).
- Secrets come from config or env, never from the repo, and never appear in logs (including inside a logged URL).
- Document it in `docs/config/plugins/<Name>.md` and add a scenario with made-up values so a board using it renders in tests.
- Tests under `tests/plugins/`, no network (mock the HTTP/socket layer). Commit straight to dev once green; no PR.
- Service facts in the task files come from a quick web check on 12-27; verify endpoints against the official docs before coding.
