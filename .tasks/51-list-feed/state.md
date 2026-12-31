# 51-list-feed

## Inputs
- Brief: `.tasks/51-list-feed/task.md`
- Overview and shared rules: `.tasks/DISPLAY-TYPES.md`

## Done
- `src/LevityDash/lib/feed.py`: built preset `feed` (`rows` 1..rows from a slot prefix via `slot()` / `count()`, `more` row, `cycle` band, `size: close|room`, empty/never-loaded/no-more states, `time: ago|until|clock|none`, kind dot, `hide-when-empty`).
- `presets.py` registers the built preset.
- `Realtime.py`: datetime readings accept `format: ago` / `until`; `expressions.py`: a unitless count takes a bare number (`queue.count - 6`).
- Docs: `docs/config/dashboard/feed.md`, design-guide row, presets and sidebar entries; board `docs/design-references/feed.levity` + png; scenarios `build-queue.yaml` and `build-queue-old.yaml`.
- Tests: `tests/test_feed.py`, `tests/ui/test_feed_time_format.py`, expression case in `tests/plugins/test_expressions.py`.
- Not in step 1: per-kind glyphs (kind only shows a dot), `stale-after` title-bar age (rows dim on the app's own staleness rule; no publish time on a slot), paging past the first `rows` slots (the band pages those rows and the more row until a list value exists), and `hide-when-empty` leaves the content empty but a border on the use stays.
