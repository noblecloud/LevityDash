# 60-ranking

## Inputs
- Brief: `.tasks/60-ranking/task.md`
- Overview and shared rules: `.tasks/DISPLAY-TYPES.md`

## Done
- `src/LevityDash/lib/ui/frontends/PySide/Modules/Containers/SortedStack.py`: new `sorted-stack` container (`sort-key`, `sort-other`, `order`, `limit`, `scale`, `transition`, `stale-after`); rows are made once and moved to new slots, ties stable, missing last, stale dims and freezes order, `sort-other` sums the folded rows.
- `src/LevityDash/lib/ranking.py`: built preset `ranking` (fixed `rows` or numbered `prefix`/`slots` via `feed.slot`, `limit`, `order`, `scale: shared|each|fixed`, `other` / `Others`, `size: close|room`, change tick using `sign()` and `change-animation`, states for empty/short/stale/unknown); registered in `lib/presets.py`, loader case in `PySide/utils.py`.
- `expressions.py`: `sign()` for the up/down change tick.
- Docs: `docs/config/dashboard/ranking.md`, design-guide row, presets and sidebar entries; reference regenerated with `SortedStack`/`SortedItem`; board `docs/design-references/ranking.levity` + `ranking.png`; scenario `docs/design-references/scenarios/ranking.yaml`.
- Tests: `tests/test_ranking_preset.py`, `tests/ui/test_ranking.py`, `sign()` in `tests/test_ranking_preset.py`.
- Not in step 1: the scenario is a still (Fixture data cannot swap the leader over time); the swap/no-duplication/mid-glide behaviour is covered by `test_reorder_glides_existing_rows_without_remaking_them`. Stale needs a live source gone quiet; covered by the UI test.
