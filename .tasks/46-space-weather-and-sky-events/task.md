---
status: TODO
priority: normal
depends_on: [28, 41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:35:00Z"
updated: "2026-12-27T15:35:00Z"
---

# Space weather and sky events: aurora/Kp, solar activity, ISS passes, planets, meteors, eclipses

Written 12-27 by the project thread "Find new plugin sources for LevityDash". Neal asked "any space weather or celestial info?". Today the builtin `Astronomy` plugin publishes only the sun (hour, elevation, daylight remaining/progress) and the moon (phase name, lit share), offline via `ephem`. This task adds the rest, split so most of it needs no network or key.

## A. Offline celestial events (no key, no network; do this part first)
Compute from the configured location with `ephem` (already a dependency) or `skyfield` (heavier, adds eclipse and satellite code; check wheels for lev's Intel Mac and the licence):
- Moon rise/set, next full/new moon with date, moon age and distance (supermoon flag), next quarter.
- Planets visible tonight (Mercury to Saturn): rise/set, altitude now, "visible now" (above the horizon, sun below about -6 degrees), brightest-planet-now. The sky renderer already draws planets and Venus; reuse its ephemeris code if that is the same source (check `starsky` rather than computing twice).
- Equinox/solstice and season countdown, golden/blue hour start and end.
- Meteor showers: a small static table (Quadrantids, Lyrids, Perseids, Geminids, etc: peak date, zenith hourly rate, active window) giving `sky.meteor.next.name/peak/rate` and `sky.meteor.active`. Moon phase at peak decides whether it is worth watching (publish `moonlit`).
- Eclipses (solar and lunar) for the next few years from the almanac in skyfield or a static table checked against NASA's eclipse catalogue; `sky.eclipse.next.kind/date/visible-here`.
- Keys under `sky.*` and extend `astronomy.*`; the plugin stays on by default like `Astronomy`, no network.

## B. Space weather (NOAA SWPC, free, no key)
Public JSON at `services.swpc.noaa.gov/json/`. Files seen in a 12-27 check: `planetary_k_index_1m.json` (Kp, updated each minute, 0 to 9, 5 or more is a geomagnetic storm), `ovation_aurora_latest.json` (OVATION aurora grid, about 900 KB, probability by lat/lon; v2 JSON gridded), `solar_probabilities.json`, `icao-space-weather-advisories.json`. NOAA's "scales" (G geomagnetic, S radiation, R radio blackout, 1 to 5) were not found in the listing; check the directory for the current file name and schema before coding. Verify everything against the live directory, not the third-party wrappers.
- Keys: `space.kp`, `space.kp.forecast` (next 3-day max), `space.scale.g/s/r`, `space.aurora.probability` (OVATION value at the configured location, found by indexing the grid once, never logging the location), `space.aurora.visible` (derived: probability over a threshold and the sun below -12 degrees and cloud cover low, which joins weather data), `space.solarwind.speed/bz`, `space.flare.latest.class`, `space.alert.latest.text` (short, from the alerts feed).
- Poll every 5 to 15 minutes (OVATION is large, so fetch rarely and cache). Publish `None` when the feed is stale.
- Ties to the existing night sky: a real aurora haze under the graph at night was put on hold by Neal (12-06 thread "Add aurora haze under the graph at night"); `space.aurora.probability` is the natural driver for it.

## C. Satellites and the ISS
- ISS now: public position endpoints exist (wheretheiss.at's `/v1/satellites/25544` and open-notify's `iss-now.json`; the 12-27 check only found low-quality third-party pages, so read each service's own docs and terms).
- Better and offline: fetch orbital elements (TLE or GP data) from Celestrak once a day and compute passes locally with `sgp4`/`skyfield`: `iss.next.pass.start/maxElevation/duration/visible`, `iss.overhead.now`. Same method gives Starlink trains, Tiangong and bright satellites. Visible-pass logic needs the sun below the horizon while the satellite is still sunlit; skyfield can do this. The aircraft plugin and radar card already draw things overhead; an "ISS overhead" marker is a natural later addition.
- N2YO offers pass predictions behind an API key (not verified); skip it if local computation works.
- Neal also wants contrails from real flights eventually (project memory); the aircraft data and this are related but separate.

## D. NASA feeds (optional, key needed)
`api.nasa.gov` keys are free (name and email); `DEMO_KEY` is limited to 30 requests per IP per hour and 50 per day, a registered key to 1,000 per hour. Useful: DONKI (solar flares, CMEs, geomagnetic storm notifications), NeoWs (near-earth asteroid close approaches this week), APOD (picture of the day; an image feed for a card or the wallpaper, check licensing per image). EONET (natural events) and EPIC (Earth from DSCOVR) reportedly need no key. Lowest priority; do after A to C.

## What
Split into small steps so each lands alone: (1) A, (2) B, (3) C, (4) D. Each publishes plain keys with units, `None` when unknown, and a scenario with made-up values (an "aurora night" scenario that lights up the aurora haze is worth having for Neal's sky work).

## Done when
Step 1 works offline in tests against known almanac values (a fixed date and place gives known moon rise/planet altitude), docs list the keys, and the remaining steps each have recorded-response tests with no network.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`.
