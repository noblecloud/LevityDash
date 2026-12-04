---
status: OPEN
priority: low
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-04T16:45:00Z"
updated: "2026-12-04T16:45:00Z"
---

# Text effect lab: a small applet with a live control for every `text-effect` setting

## Description

**Status:** planned 2026-12-04 (Neal asked for it, then said to plan it into `.tasks/` and not build it yet). **Branch:** `feat/text-effect-lab`, merged into `dev` directly, no PR (standing rule).

Neal's words: "a little example applet with all those controls". The text effects (`text-effect:` on a label; docs `docs/config/dashboard/text-effects.md`, code `lib/ui/text_effect.py`, `lib/light.py`, `frontends/PySide/texteffect.py`, goo transition in `frontends/PySide/valuechange.py` `_Goo`) have many numbers that are hard to feel from YAML. The lab is a dev tool to play with them and copy the result out.

## Shape

A dev-only script, `src/LevityDash/devtools/text_effect_lab.py` (not a `pyproject` entry point; same reasoning as the Studio: an entry point imports `LevityDash` first and builds the config at import). Follow `devtools/studio.py --gauge` (`_studio_stage.py`, `_studio_env.py`, `_studio_schema.py`) for a window that draws a real item on a stage of its own, with no dashboard, plugin or user config. If a real `Text` cannot live on such a stage, fall back to `devtools/_boot.py` (an empty dashboard on the Fixture scenario, as `text_alignment.py` does) with a control window beside the dashboard window. `--seed <dir>` rules from CLAUDE.md apply if the dashboard route is used.

Left: the preview, a real label on a gradient ground (default the dusky ground of `docs/design-references/milk-clock.levity`; a toggle for the live sky and a light/dark ground). Right: controls. Every control edits the label's `text-effect` live through the label's own property (`label.textEffect = ...`), so what you see is what a dashboard gets.

## Controls

- **Text**: a line edit (default `4:30`), a "now" toggle to show the clock, font (Allo Variable default), `wght` and `ROND` sliders (`font-axes`), `corner`, `tracking`, colour.
- **Effects list**: add, remove and reorder entries (the list stacks; `goo` absorbs a `bevel` and a `shadow` that follow it). Per entry, a style picker (`shadow`, `emboss`, `deboss`, `bevel`, `extrude`, `goo`) and only the controls that style reads, hidden otherwise, as the Studio's polar panel does.
- **Per entry**: `depth`, `softness` (shadow), `strength`, `color`, `light` (`sun`, `top`, `top-left`, `top-right`, or a custom azimuth and altitude pair of sliders), and for `goo`: `wobble`, `wobble-size`, `wobble-speed`. Every slider's range comes from `text_effect.py` (share of height, never pixels); show the number.
- **Light**: a "time of day" slider that pins `lib/light.override(Light(...))` from a fake sun (so a shadow can be swept through a day without waiting), plus facing-direction, and a moon/no-light toggle. Reset to the real sky with a button.
- **Change animation**: a style picker (all of `value_change.STYLES`), duration, and a "change value" button (or auto every few seconds) that sets a new text so the animation can be watched, goo first.
- **Presets**: a menu with the shipped looks (the styles of `text-effects.levity` and the `milk-clock` preset) to start from.

## Output

- *Copy code* puts the `text-effect:` (and `font-axes`, `change-animation`) YAML on the clipboard with only what differs from the defaults (`TextEffect.encode()` already does this per effect). *Save as...* writes a one-label `.levity`.
- A *Save PNG* of the preview at 2x, full colour (never quantize; Neal saw banding from 256-colour PNGs).

## Notes and traps

- A `QGraphicsItem` must not be deleted or rebuilt inside its own event (Studio rule in CLAUDE.md): defer a rebuild to a 0 ms timer and keep Python references.
- Rebuilding a `goo` costs more with `wobble-speed` above 0 (ten frames). Debounce slider drags (rebuild on a 60 ms timer, or on release for goo with wobble) so the lab itself is smooth; do not change the effect code for it.
- `texteffect.py` builds when the label's path changes; a style or number change calls `Text.setTextEffect`. If a control does not take effect live, fix that in the label property, not in the lab.
- Docs: add a short section to `docs/config/dashboard/text-effects.md` ("Trying it") and a line in CLAUDE.md next to the other dev tools.

## Verify

- `QT_QPA_PLATFORM=offscreen`: build the window, drive a control in code, pump events, `grab()` the preview and assert the picture changed (as for the Studio's panels). One test file under `tests/devtools/` or `tests/ui/`.
- Look at one render yourself before pushing; Neal does not want screenshot sheets while conserving tokens.

## Acceptance criteria

- [ ] `python src/LevityDash/devtools/text_effect_lab.py` opens a window with a live preview and every control above.
- [ ] Changing any control updates the preview; the effects list stacks, reorders and shows only the controls a style reads.
- [ ] The goo transition can be played from the lab with a "change value" button.
- [ ] Copy code gives YAML that a dashboard loads back to the same look.
- [ ] A test drives the lab offscreen; docs and CLAUDE.md mention it.
