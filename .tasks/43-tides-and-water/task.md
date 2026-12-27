---
status: TODO
priority: normal
depends_on: [28, 41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:20:00Z"
updated: "2026-12-27T15:20:00Z"
---

# Tides and water plugin: NOAA tides, buoys, river gauges (and friends)

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal asked for "tides and other water activity things". Tides, water level and surf suit the sky and water looks already in the app. Location comes from config only; never put coordinates or a place name in the repo.

## Sources (US, free, no key; facts from a 12-27 web check, verify against official docs)
1. **NOAA CO-OPS Data API** (`api.tidesandcurrents.noaa.gov/api/prod/datagetter`, docs at tidesandcurrents.noaa.gov/api/). Needs a `station` id (7 characters for water level), `product` (`predictions` for tide tables, `water_level` for observed), `datum` (MLLW, MSL, STND ...), `units`, `time_zone`, `format=json`, and either `begin_date`/`end_date`/`range` or `date=today|latest|recent` (the shortcut works only for preliminary water level, met data and predictions). Request length limits: observed 6-minute water level is capped at about 1 month per request, hourly at 1 year; confirm the limit for predictions and the `interval=hilo` option for high/low tide times. Also serves air temperature, water temperature, wind, pressure at coastal stations (product `air_temperature`, `water_temperature`, etc.). Station finder: nearest station to the configured location.
2. **NDBC buoys** (ndbc.noaa.gov). Plain-text files at `realtime2/<station>.txt` (standard met incl. wave height, period, water temperature; about 45 days) and `.spec` (wave spectra summary). Column layout and the "latest observations" file must be checked against the current NDBC web data guide; older docs found were 2009 to 2017 archives. Parse text carefully; missing values are `MM`.
3. **USGS Water Services, instantaneous values** (river and stream gauges). Parameter codes: `00060` discharge (cfs), `00065` gauge height (ft), `00010` water temperature, plus others. Data is provisional. Treat sentinel/missing values as `None`, never 0.
4. **Not researched yet, check before scoping:** NWS river forecasts (NWPS), NWS surf zone / rip current forecasts, beach water quality and swim advisories, NOAA Great Lakes, HAB/algae bloom, and non-US tide sources (UK Admiralty needs a key, Norway's Kartverket is open). Marine forecasts from Open-Meteo's marine API (wave height, swell, period) are already in a family LevityDash uses; check if that is the lowest-effort source for waves.

## What
- One plugin `Tides` (name tbd; check the naming in task 28/41) with sub-sources enabled in its toml: `tides` (CO-OPS station), `buoy` (NDBC station), `river` (USGS site ids). Config takes station ids or `nearest` (resolve once from the configured location and cache; never log coordinates).
- Keys: `tide.next.high.time/height`, `tide.next.low.time/height`, `tide.state` (rising/falling/slack), `tide.height` (now, interpolated between predictions), `tide.level.observed`, `tide.surge` (observed minus predicted, useful in storms), `water.temperature`, `wave.height/period/direction`, `river.<id>.stage/discharge/temperature`. A tide curve time series (predictions for -12h to +36h) so a graph item can draw it with a "now" marker; numbered slots for upcoming high/low events as the conventions say.
- Refresh: predictions daily (cache, they are deterministic and offline-safe), observed water level every 6 min, buoy every 30 min (NDBC updates about hourly), USGS every 15 min. Honour freshness: a buoy that stops reporting shows stale, not old numbers.
- Offline fallback: predictions cached for days ahead so the tide card keeps working if the network drops.

## Done when
Recorded sample responses for each source in tests (no network), tide interpolation test against known hi/lo, docs with how to find a station id, and a scenario with made-up values. A suggested card (tide curve with now marker plus next hi/lo) can ship with the plugin as an optional unthemed preset once task 28 lands.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.
