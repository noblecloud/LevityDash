---
status: IN_PROGRESS
priority: normal
depends_on: []
finishes_after: []
assignee: null
claimed_by: noblecloud
claimed_at: "2026-12-03T20:44:58Z"
claimed_session: null
created: "2026-12-02T17:14:00Z"
updated: "2026-12-03T20:44:58Z"
---

# Add a global facing-direction for direction-dependent items

## Description

**Status:** open, filed 2026-12-02 (Neal). **Branch:** `feat/facing-direction`.

### Goal
Add one overall `facing-direction` setting (the compass direction the display looks toward) for everything whose picture depends on direction. The aircraft tracker must respect it. Every direction-dependent item resolves its value with this priority, most specific wins:

**widget/card config > plugin settings > global**

(i.e. global is the default, a plugin may override it, and an individual widget or card may override that again.)

### Context
- Direction-dependent items today: the sky view (a south-facing, 120 degree view on the display, see `lib/skymap.py` for the projection and `lib/ui/colors/starsky.py`), the moon orientation (`lib/moonorientation.py`, `Modules/Displays/Moon.py`), and the aircraft radar/polar display (`Modules/Displays/polar/` incl. `radar.py`, `item.py`, `popover.py`, `glyphs.py`; data from `lib/plugins/builtin/Aircraft.py`, adsb.lol). Grep for `south`, `azimuth`, `facing`, `heading`, `rotation`, `north` to find any others and list them in the PR.
- Config is TOML (`config.toml`, example at `resources/example-config/config.toml`). Plugin settings live in the plugin's own config section; widget/card options are `.levity` / preset params (`resources/presets/`).
- Value: accept a bearing in degrees (0 = north, clockwise) or a compass word (`N`, `NE`, `S`, `SSW`...), normalized to degrees. Default must reproduce today's behaviour exactly for each item (sky currently south), so nothing changes unless someone sets it.
- Build one small resolver (for example `resolveFacing(widget, plugin)` in a Qt-free module) that every direction-dependent item calls, rather than each item reading config on its own. Document the precedence in `docs/` next to the config docs.
- Never put real coordinates or the display's actual facing in the repo; examples use placeholders.
- Aircraft: with a facing set, the radar should orient so that facing is "up" (or whatever its current convention is; keep a clear, documented rule) and any compass ticks/labels follow. The plugin setting overrides the global; a card param overrides both.

### Constraints and conventions
- Repo `noblecloud/LevityDash`. Read `AGENTS.md` and `docs/tasks/README.md` first. Sync with `dev` before branching; branch off `dev`.
- Gate: `poetry run pytest` green; add tests (resolver precedence for all three levels, compass-word parsing, defaults unchanged, aircraft orientation). Attach before/after full-colour PNGs for visual changes.
- Sizes relative, never pixels. New looks opt-in; this is a setting, default behaviour unchanged.
- Never commit coordinates. Containerize only with Apple containers, never Docker.
- Push your branch and stop; do not merge to `dev` yourself (AGENTS.md).

## Acceptance criteria

- [ ] One shared resolver implements global < plugin < widget precedence, used by every direction-dependent item found.
- [ ] Global key in `config.toml`, a plugin-level override for Aircraft (and any other direction plugin), and a per-widget/card param, all documented.
- [ ] Unset everywhere means today's behaviour (sky south, aircraft as now); tests prove it.
- [ ] Aircraft radar respects the resolved facing; changing it at each level changes the result in the right order.
- [ ] Accepts degrees and compass words; invalid values give a clear error, not a silent fallback.
- [ ] List of all items found and which now follow the setting is in the PR body.

## Notes

- 2026-12-02, Neal: priority order is global < plugin < widget config, for all direction-dependent items. Not to be started until Neal says go (budget).
