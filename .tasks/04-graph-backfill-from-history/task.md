---
status: IN_PROGRESS
priority: high
depends_on: []
finishes_after: []
assignee: null
claimed_by: noblecloud
claimed_at: "2026-12-03T20:44:57Z"
claimed_session: null
created: "2026-12-02T15:12:00Z"
updated: "2026-12-03T20:44:57Z"
---

# Graphs should backfill from stored history on startup

## Description

**Status:** open, filed 2026-12-02 (Neal). **Branch:** `fix/graph-backfill-history`. This is a bug fix, not a theme.

### Goal
Everything pulled is stored in the TSDB (QuestDB on the display host, configured under `[History]` in `config.toml`; InfluxDB primary, SQLite fallback). Yet graphs lose their past data every launch and start empty. On startup each graph should fill its visible time window from history.

### Context
- Backends: `lib/history/` (`base.py` has `HistoryBackend.read/extent/latest`; `questdb.py`, `influxdb.py`, `sqlitestore.py`, `queued.py`; `__init__.py` `openBackend`).
- Plugin side: `lib/plugins/history.py` has `restoreLog(plugin)` (called in `lib/plugins/__init__.py` around line 142, before any plugin runs, so live readings land after the saved history) and `readSeries(plugin, key, since, until)`. `lib/plugins/computed.py` already uses `readSeries` to seed computed keys. Find why graph series do not get the same treatment: maybe `restoreLog` only restores a log, not the per-key timeseries graphs plot; maybe the graph's timeframe is read before restore completes; maybe the key naming or stream differs between write and read; maybe only observation keys are restored, not forecast or Govee device keys.
- **Likely root cause (from the display, 2026-12-02 12:21 ET, after a 09:58 restart):** OpenMeteo history is stored only as raw responses (`raw:forecast`), with no per-key rows, so there is nothing per key to reload. The round-the-clock card then fills only part of its dial and the forecast temperature line starts around 9 to 10 am. Fix by either replaying the stored raw responses through the plugin's normalizer on startup, or storing per-key samples (and migrating/handling the existing raw-only data). Prefer whichever gives complete history for every plugin; say which and why. Reference screenshot: `../11-round-the-clock-card-nonsense/round-the-clock-1202.png`.
- Related note: `docs/tasks/timeseries-viewport-and-control-plane.md` mentions no re-fetch when panning past the fetched window (a separate follow-up; do not take it on, but design the backfill so it can be reused for it).
- The display host runs QuestDB 10.0.1. Do not require network services in tests; use the SQLite store or a fake `HistoryBackend`.

### Do
1. Reproduce with the SQLite backend: write samples, restart the app or test harness, confirm the graph series is empty.
2. Root-cause it and fix so graph series (indoor, terrarium, outdoor observations at least) are seeded from history for their visible window, deduplicated against the first live reading, ordered, and tolerant of a slow or down backend (graph still shows live data, no hang at launch; do the read off the UI thread).
3. Log (at INFO, not WARNING) how many points were restored per key.

### Constraints and conventions

- Repo `noblecloud/LevityDash`. Read `AGENTS.md` and `docs/tasks/README.md` first. Sync with `dev` before branching: `git fetch origin && git checkout dev && git merge origin/dev`. Branch off `dev` using the suggested branch name.
- Gate: `poetry run pytest` must be green (add or extend tests for what you change). For visual work, render with the devtools harness or the debug screenshot port and attach before/after full-colour PNGs (no 256-colour quantization).
- Sizes are **relative** (percent, em, fractions of the item), never pixel values.
- New looks are **opt-in themes** and never replace the default. Bug fixes and plain corrections are not new looks and may change the default.
- **Never commit coordinates** (lat/lon) or other personal data. Config lives on the display host, not in the repo.
- Containerizing anything: Apple containers (`apple/container`), **never Docker**.
- When done: push your branch and stop. Do not merge to `dev` yourself (AGENTS.md). Neal/Claude merges once tests are green.
- Stay in scope. Flag anything else you notice instead of fixing it.

## Acceptance criteria

- [ ] A test: write N samples through a backend, build a fresh plugin and graph, assert the series holds them and live data appends without duplicates.
- [ ] A test that a failing backend does not block startup.
- [ ] Verified on a real run if possible (screenshot after a restart shows past data).

## Notes

- 2026-12-02, Neal: filed from the 12-02 backlog; not to be started until Neal says go (budget).
