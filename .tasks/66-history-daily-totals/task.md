---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T16:30:00Z"
updated: "2026-12-27T16:30:00Z"
---

# Daily totals from the history store

Written 12-27 by the thread "Write tasks for new display types". Supports task 62 (heatmap) and task 56 (is this normal?). Lives in `lib/history/`, not in the plugins.

## What to build
One query that returns a bucketed series: `aggregate(key, bucket, fn, start, end, tz)` with `bucket` in `1h`, `1d`, `1w`, and `fn` in `sum`, `avg`, `min`, `max`, `count`, `last`. For task 56 also `quantiles(key, scope, probs)`: values at given percentiles among samples in a scope (same time of year, same hour of day, same weekday and hour).
- It must give the **same answer from InfluxDB, QuestDB and SQLite** (the three stores): one test suite run against each, with a shared fixture.
- Day boundaries follow the configured time zone, including the two daylight-saving days.
- Missing buckets are absent, not 0. A rate key's `sum` follows the `sum` rule in `docs/config/dashboard/expressions.md`.
- Fast enough to call on a refresh of a 365-day heatmap without blocking the board (worker thread, cached per key and day, only the current day is recomputed).
- Unit-aware: values come back in the key's unit.

## Done when
Fixture tests pass on all three stores; DST days correct; a 365-day query returns in well under a second on the SQLite fallback; docs note in the history page.
