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

# Hazard point feeds for the map: earthquakes, wildfires, volcanoes and natural events

Written 12-27 by the project thread "Find new plugin sources for LevityDash", for Neal's multi-source map: pins from several data sources on one map (his words: a lightning tracker, ship activity, maybe "UFO sightings"). The map item itself is designed in the thread "Build a map item with pins"; this task covers only the SOURCE. Never put the owner's location in the repo, in logs or in test data: use the configured location at run time only, and made-up coordinates in tests.

## How a point source should publish
Shared by tasks 47 to 50. One key holds one value, so a source publishes numbered slots (`aircraft.N.*` is the existing pattern: `.lat`, `.lon`, `.bearing`, `.distance`, label fields) plus a count, clearing slots that are no longer filled. A real list type is a separate piece of work (`docs/tasks/data-model-multi-domain.md`, `data-model-spec.md`); agree the final point contract with the map thread before building, and keep the plugin's point output in one small function so it can switch to a list later. Each point needs at least: `lat`, `lon`, a stable `id`, `time` (when it happened or was last seen), a short `label`, and a `kind`/`class` the map can style. Cap the number of points (config, default a few hundred) and the area (a radius or box around the configured location, or the visible map box).

Easy, free point feeds that make a map worth looking at. Build earthquakes first; it is the simplest and proves the point contract.

## Sources
| Feed | Terms | Precision | Freshness | Per point |
|---|---|---|---|---|
| **USGS Earthquakes** GeoJSON summary feeds (`earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson`, also `_day`, `_week`, `_month` and magnitude cuts such as `significant`, `4.5`) | US government, no key; USGS data is generally public domain with a request to credit (confirm) | Exact epicentre, depth | Past-hour feeds update every minute | `mag`, `place` (text), `time`, `depth`, `felt` count, `tsunami` flag, `alert` (PAGER colour), event URL |
| **NASA FIRMS** active fires (VIIRS/MODIS hotspots; a free map key from NASA, not verified here) | NASA open data; rate-limited key | Satellite pixel (about 375 m for VIIRS, 1 km MODIS); a hotspot, not a fire perimeter | Hours (satellite overpass plus processing) | `confidence`, `brightness`, `frp` (fire radiative power), `acq time`, `satellite`, `day/night` |
| **NIFC / state fire perimeters and incidents** (ArcGIS REST services) | US government, no key | Polygons and incident points | Hours | Name, acres, containment percent; polygons need map-thread support |
| **NASA EONET** (natural events: wildfires, storms, volcanoes, icebergs; reportedly no key) | NASA open data | Points or small polygons | Hours to days | Title, category, source link |
| **NWS alerts** (`api.weather.gov/alerts/active`, GeoJSON polygons by zone) | US government, no key; send a User-Agent identifying the app | Polygons, not points | Minutes | Event, severity, headline, expiry; fits a map polygon layer, not pins |
| Volcano and tsunami warnings (USGS/NTWC feeds) | US government | Points | Minutes | Not researched; check |

## What
- Start with plugin `Quakes`: radius and minimum magnitude config, window (hour/day/week), slots `quake.N.lat/lon/mag/place/time/depth`, plus `quake.count`, `quake.max.mag`, `quake.nearest.distance`. Feed is public: send a descriptive User-Agent; poll every 1 to 5 minutes (not faster than the feed updates); use conditional requests.
- Then `Fires` (FIRMS hotspots within the map box, cluster hotspots into one pin per fire, show a count and strongest `frp`), then `Events` (EONET) and NWS alert polygons once the map thread says what shapes it can draw.
- Honour the same box/limit/cluster rules as the other point sources. Alerts are informational, never a safety system.

## Done when
Recorded feed samples in tests, clustering tests for fires, docs listing keys and how to get the FIRMS key, and a scenario with made-up points.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`. Source facts are from a 12-27 web check; verify terms and endpoints against the official pages before coding.
