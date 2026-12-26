# 27 — clock row hand-off

## Inputs
- Brief: `.tasks/27-clock-row-and-handoff/task.md` (written 12-24 by the project thread for Blask)
- Repo test board: `src/LevityDash/devtools/design-seed/saves/dashboards/default.levity` (item `name: clock`, the horizontal stack)
- Live board on lev: `~/Library/Application Support/LevityDash/saves/dashboards/home.levity` (read via ssh `levitydash`; back up before editing)
- Code: `Stacks.py` (`Stack.setGeometries` = original, `Stack.setCssGeometries` + `lib/layout/flex.py` = CSS flex; `usesCssLayout`)
- Docs mentioned: `docs/config/dashboard/studio.md`, `docs/config/dashboard/moon.md`

## Done
- Pulled `dev` to `8b05382b` (task file landed)
- Claimed task 27 as `blackfish`
- Answered the brief's open question: **the am/pm is limited by the column width**, not by the baseline alignment or the `pm` hint. At 14.2% the column is 41.6 px and the `pm` ink is 39.3 px wide, so a bigger height share cannot grow it. Widen the column and the ink follows its height share.
- Found a second trap: in the **original** layout a relative `spacing` (`spacing: 7%`) is computed from the stack height for the cell sizes but added as a share of the stack width for the positions, so the column sits 7% too far right and overflows the row by 14.7 px (col ends at 319.4, row ends 304.7). `flex:` does not show it (gap 5.86 px). Worked around in the board with `spacing: 2mm` (= 5.86 px in this layout); did not change `Stack`.
- Found a third trap: with the moon's `align-to: {to: time, y: ink-top}` the moon drops to the time's ink top at 10:00/12:58 (the time is shorter at 5-character times) and overlaps the am/pm once its share is above ~52%. Dropped the moon's `align-to` (the brief allows this); the am/pm keeps `align-to: {to: time, y: baseline}`.
- Changed the repo board's clock row on branch `feat/clock-row-25` to the original layout:
  - no `flex:` on the row, the time, the column, the moon or the am/pm
  - row `spacing: 2mm` (was `7%`)
  - column `size: 25%` (was `basis: 14.2%`)
  - moon `size: 58%` (was `basis: 52%`), no `align-to`
  - am/pm `size: 42%` (was `basis: 37%`)
- Measured the repo board at 1440x900 (ink px, column `usesCssLayout` False):
  - now / after: 2:47 digits 201.7x75.9 -> 199.8x75.9; moon 41.6 -> 48.6 dia (R 20.8 -> 24.3); pm 39.3x20.2 -> 49.6x25.5; column 41.6 -> 73.2 wide
  - 10:00 digits 242.9x69.8 -> 209.3x60.1 (the 25% column takes the room; expected)
  - moon/am-pm gap: 2:47 7.8 px, 1:00 7.8, 10:00 0.5, 12:58 0.5 — no overlap at 13 tested times incl. 09:59 10:00 10:01 10:59 11:11 12:00 12:58 12:59 23:59
  - the brief's 60/40 with `align-to` dropped still overlaps by 0.2 px at 10:00/12:58 (moon bottom 98.5, am/pm top 98.3) -> 58/42 is the nearest that passes (0.5 px)
- Renders: `~/.hermes/cache/scratch/clock-base-{1447,1000}.png` (before) and `clock-varC2c-{1447,1000}.png` (after).

## State
- On `dev`: b095ee52 (board), d7ff3fbf (claim + findings). Handed to noblecloud (PAUSED): the sizes and the lev copy wait on Neal.
- Coverage: `tests/test_config_toml.py`, `tests/ui/test_css_layout.py`, `tests/ui/test_stack_child_geometry.py`, `tests/ui/test_ranked_source_switch.py` = 36 passed, 1 failed (`test_first_start_moves_a_real_ini_config_over`, KeyError 'low' in the old-ini conversion — unrelated, pre-existing). Full suite is not green on dev by itself (3742 tests, ~26 failures before 75% incl. showcase timestamp tz drift and test_text_effect_lab; `test_report_sections` takes 3m45 alone). `tests/test_glass_playground.py` fails to collect: Pillow is not in the venv and not in pyproject dev deps.

## Next (for Neal)
1. Pick moon / am-pm `size:` shares; 58% / 42% is the nearest pair that passes (60/40 overlaps by 0.2 px at 10:00/12:58).
2. Lev: its board is older (column `basis: auto` 54.5 wide, moon 50.3, am/pm 41x21.1, one `format-hint: '10:00'`). Applying the same row there keeps the moon at 50.3 (58% of its taller 86.7 row) and grows the am/pm to 49.5x26, but the digits shrink 64.6 -> 58.1 at 14:47 (and 65.6 -> 59.1 at 10:00) because without the `['0:00','10:00']` hint list a 4-char time is fitted as if it were 5 chars. Ask Neal whether to port the hint list with it (he may also want the icon/realistic moon); lev has `[Display] live-reload = true`, so writing `home.levity` applies it live.
