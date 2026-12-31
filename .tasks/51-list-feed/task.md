---
status: DONE
priority: high
depends_on: [41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:00:00Z"
updated: "2026-12-31T08:00:57Z"
---

# List or feed

Written 12-27 by the project thread "Write tasks for new display types", at Neal's ask ("i like 'em, write all these up as tasks"). Read `.tasks/DISPLAY-TYPES.md` first: it has the full list, the order, and the rules shared by all of them. Examples are made up; nothing about the owner's place, health or home goes in the repo, in tests or in scenarios. Code facts below come from a read of `dev` at 37e4dbc1; verify names and line numbers before building.

## What it shows
A short list of things with a title, an optional second line, a time and a small mark: unread mail, headlines, calendar events, print jobs, the build queue, the next buses. Rows are dense and aligned; the newest or most urgent first.

## Is it new?
Half. Nothing draws "the first N things from a source" today. The `table` preset expands `{row}` into keys for rows you name by hand, and `list-panel` / `reading-list` are stacks of readings you list one by one. Neither can follow a source that has seven items now and two later. Plugins cannot send a list either (`.tasks/PLUGIN-CONVENTIONS.md`: numbered slots plus a count; a real list type is `docs/tasks/data-model-multi-domain.md`).

Do it in two steps:
1. **Now, preset first:** `preset: feed` that expands rows `1..rows` from a slot prefix, the way `table` expands `{row}`. Rows past the count are hidden, not blank.
2. **Later, when a list value exists:** the same board file keeps working, but the rows come from the list. Keep all slot reading in one small function so only that function changes.

## Board file
```yaml
- preset: feed
  geometry: {x: 4%, y: 8%, width: 44%, height: 60%}
  props:
    prefix: queue            # reads queue.1.title, queue.1.detail, queue.1.time, queue.1.kind ... plus queue.count
    rows: 6                  # most rows drawn at once
    title: Build queue
    time: ago                # ago | clock | until | none
    mark: kind               # a dot or glyph picked from `kind` (unread, failed, urgent)
    more: true               # "+4 more" row when count > rows
    cycle: 8s                # optional: when count > rows, step through pages (reuses the band)
```
Slots are `<prefix>.N.title`, `.detail`, `.time` (a timestamp), `.kind`, `.url` (unused on screen, kept for later). Only `title` is required.

## Data it needs
- A plugin that publishes the slots and `<prefix>.count`, clearing slots it no longer fills (a cleared slot is `None`, never an empty string).
- Task 41's base class, so a slot publish is one `publish({...})`. Sources that fit: 31 calendar, 32 news, 40 mail, 36 printer, and the `Host` process list that already uses `system.process.top.N.*`.
- Ask the plugin thread whether the future list value can be addressed as `queue[2].title` so the board file does not change.

## What it reuses
`table` for aligned columns and `{row}`-style expansion, `band` for paging, `when:` for hiding, `change-animation` for a row that changes text, the unit-aware time formatting the clock already has, theme `$muted` and `$faint` for the second line and the time.

## Two sizes
- **Across the room:** at most 3 to 4 rows, title only, big, one accent mark; time hidden. Use the global title size group so it reads like the other cards.
- **Up close:** 6 to 10 rows with the detail line and the time column, right-aligned and decimal-free. Titles elide with an ellipsis, never shrink below the readable size, and never wrap past two lines.
Sizes are relative, never pixels (design rule 11-27).

## Empty and stale
- **Count 0:** one muted line from the board (`empty: Nothing new`), or the whole card hides with `hide-when-empty: true` (same idea as the map's `hide-when-clear`).
- **Never loaded:** the loading placeholder glyph, not the "empty" line. An empty list and a list that has not arrived are different.
- **Stale** (no publish for `stale-after`, default 3x the plugin interval): rows stay but dim, and a small "12 min ago" shows where the title bar's right end is. Do not clear the list on a failed poll.

## Done when
- The preset renders a scenario with 0, 3 and 12 slots, long titles and non-Latin text.
- Slots that disappear between two publishes vanish from the board.
- A board file written against the preset still renders after step 2 with no edits.
- Docs page `docs/config/dashboard/feed.md`, a design-guide row, and a scenario in `docs/design-references/scenarios/`.

## How to check
`docs/design-references/starter/render.sh` with a scenario of 0, 3 and 12 items at both text sizes; then a stale scenario (timestamps old) and a never-loaded one (keys absent). Look at the stills; no screenshots from lev are needed.
