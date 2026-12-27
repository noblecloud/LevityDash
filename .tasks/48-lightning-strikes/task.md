---
status: TODO
priority: normal
depends_on: [28, 41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:50:00Z"
updated: "2026-12-27T15:50:00Z"
---

# Lightning strikes with positions

Written 12-27 by the project thread "Find new plugin sources for LevityDash", for Neal's multi-source map: pins from several data sources on one map (his words: a lightning tracker, ship activity, maybe "UFO sightings"). The map item itself is designed in the thread "Build a map item with pins"; this task covers only the SOURCE. Never put the owner's location in the repo, in logs or in test data: use the configured location at run time only, and made-up coordinates in tests.

## How a point source should publish
Shared by tasks 47 to 50. One key holds one value, so a source publishes numbered slots (`aircraft.N.*` is the existing pattern: `.lat`, `.lon`, `.bearing`, `.distance`, label fields) plus a count, clearing slots that are no longer filled. A real list type is a separate piece of work (`docs/tasks/data-model-multi-domain.md`, `data-model-spec.md`); agree the final point contract with the map thread before building, and keep the plugin's point output in one small function so it can switch to a list later. Each point needs at least: `lat`, `lon`, a stable `id`, `time` (when it happened or was last seen), a short `label`, and a `kind`/`class` the map can style. Cap the number of points (config, default a few hundred) and the area (a radius or box around the configured location, or the visible map box).

## Sources
| Source | Terms | Precision | Freshness | Notes |
|---|---|---|---|---|
| **NOAA GOES GLM** (Geostationary Lightning Mapper, Americas) | US government data, open on NOAA CLASS/NCEI and public cloud buckets (AWS, Google); no key. Licence field says none given; US government works are generally public domain (confirm) | Flash centroids, about 8 to 14 km pixel resolution; total lightning (cloud-to-cloud and cloud-to-ground, not distinguished) | Files cover roughly 20 s; latency tens of seconds to a few minutes (verify) | Data is netCDF (needs `netCDF4`/`h5netcdf`), so check wheels for lev's Intel Mac; ingest only the files covering the map box |
| **Blitzortung.org** (community network) | Strict: external use allowed only for non-commercial, freely accessible projects that fetch from their own server and credit the source; data is CC BY-SA 4.0; RAW data only for network participants or by explicit permission; "private and entertainment use only", never for warning or risk analysis. Forum shows hobbyists asking permission | Exact strike location (time-of-arrival), typically within a few km | Seconds | No official public API found. Ask permission, or run a Blitzortung receiver (a participant gets data access); do not scrape the website |
| **Local detector** (AS3935 sensor on an ESP32/Pi, or a Davis/Ecowitt WH57 type unit) | Own data | Distance bands only (about 1 to 40 km), no direction | Real time | Not a point; publish as a ring ("storm 8 km away"); arrives through MQTT (task 29) or Home Assistant (30) |
| Commercial (Xweather lightning API, Vaisala, Earth Networks) | Paid | Exact | Seconds | Skip unless Neal pays |
| LightningMaps.org | Graphics, no raw data; MyBlitzortung is no longer actively developed | n/a | n/a | Not a data source |

Recommendation: GOES GLM first (open, covers the Americas, no permission needed), local-detector ring via MQTT as a cheap add-on, Blitzortung only after Neal decides to join the network or gets permission. Everything here is "entertainment, not warning": say it in the docs, and never publish a "safe to go outside" key.

## Per point
`lat`, `lon`, `time`, `energy` (GLM flash energy) or `amplitude` (kA, Blitzortung), `kind` (cloud-to-ground vs intra-cloud where known), and age. A strike is only interesting for minutes: the map should fade pins by age (the plugin publishes `age`), and the plugin keeps a rolling window (config, default 30 to 60 minutes).

## What
- Plugin `Lightning` with backends `glm` and `ring` (MQTT or HA sensor). Config: radius around the configured location, window length, max points, thinning (cluster many flashes in one cell into one pin with a count so a big storm does not flood the map).
- Keys: `lightning.count.window`, `lightning.nearest.distance/bearing/age`, `lightning.rate` (strikes per minute within the radius), `lightning.approaching` (nearest distance falling over the last N minutes), `lightning.N.lat/lon/age/energy`.
- Polling GLM: list the newest object keys in the public bucket (a LIST request on a date/hour prefix), fetch the few new files, and skip files already seen. Be gentle: cache, back off, respect bucket request costs (egress is free for the public NOAA buckets; verify).

## Done when
Sample GLM files (a tiny recorded netCDF with made-up coordinates) in tests, clustering and rolling-window tests, docs with the "not for safety" statement and the ring backend, and a storm scenario with made-up strikes.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`. Source facts are from a 12-27 web check; verify terms and endpoints against the official pages before coding.
