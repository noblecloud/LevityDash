---
status: TODO
priority: normal
depends_on: [41, 28, 39]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:00:00Z"
updated: "2026-12-27T15:00:00Z"
---

# Plugin authoring guide, template and registry design

Rewritten 12-27 by the thread "Rethink how LevityDash handles plugins". **A recommendation until Neal says go.** The manifest moved to task 28 and the base class to task 41, so this task documents them. Do it after 39, when the API has had one real use.

Neal's brief: LevityDash is not a weather dashboard. Plugins are data sources for now. A plugin may ship unthemed base cards or a whole dash, but the built-in examples should cover most cases. Anyone can write one by adding it to the folder.

## What
1. `docs/plugins/authoring.md`: a complete small plugin on the task 41 base class, the manifest fields, units and key names, "no value", numbered slots for lists, secrets, testing with a scenario, bundling a preset, and that an enabled plugin runs with the user's rights.
2. A copyable `templates/plugin/` folder (manifest, code, test, README) and a devtools command that checks a plugin folder and lists its keys and current values.
3. **Registry design only, no building.** Starting point: a git repository of entries, each pointing at a plugin's repository, a tagged version and a checksum, with the listing generated from its `plugin.toml`. Installing means copying the folder into the plugins directory, still off until enabled. Cover updates, removal, missing Python packages, and who reviews entries. Mention pip packages with entry points as a possible second route.
4. Licensing: say what GPLv3 (plus the commercial licence) means for a third party's plugin, from `LICENSING.md`. Mark anything uncertain for Neal rather than stating it as settled.
5. Write down the boundary: a **plugin** publishes data; an add-on that adds features would be an **extension** (Neal's tentative name). Do not build extensions.

## Done when
Someone can go from the template to a working key on a board using only the guide, and Neal has reviewed the registry design.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.
