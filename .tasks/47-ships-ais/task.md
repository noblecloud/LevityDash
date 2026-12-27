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

# Ship activity plugin: AIS over the internet and from a cheap local receiver

Written 12-27 by the project thread "Find new plugin sources for LevityDash", for Neal's multi-source map: pins from several data sources on one map (his words: a lightning tracker, ship activity, maybe "UFO sightings"). The map item itself is designed in the thread "Build a map item with pins"; this task covers only the SOURCE. Never put the owner's location in the repo, in logs or in test data: use the configured location at run time only, and made-up coordinates in tests.

## How a point source should publish
Shared by tasks 47 to 50. One key holds one value, so a source publishes numbered slots (`aircraft.N.*` is the existing pattern: `.lat`, `.lon`, `.bearing`, `.distance`, label fields) plus a count, clearing slots that are no longer filled. A real list type is a separate piece of work (`docs/tasks/data-model-multi-domain.md`, `data-model-spec.md`); agree the final point contract with the map thread before building, and keep the plugin's point output in one small function so it can switch to a list later. Each point needs at least: `lat`, `lon`, a stable `id`, `time` (when it happened or was last seen), a short `label`, and a `kind`/`class` the map can style. Cap the number of points (config, default a few hundred) and the area (a radius or box around the configured location, or the visible map box).

## Sources
| Source | Terms | Precision | Freshness | Needs |
|---|---|---|---|---|
| **aisstream.io** (websocket) | Free, in beta, no uptime guarantee, API key via sign-in; throttled per key and user; commercial and redistribution terms not found, read them | Exact GPS positions as broadcast | Seconds | A key; subscribe with a bounding box (and optional MMSI list and message types) as a JSON message after connecting; connect from your own backend, not a browser |
| **AISHub** | Data-sharing exchange: you normally must contribute your own receiver's feed to get the aggregated feed (verify) | Exact | Seconds to a minute | A receiver and an account |
| **Local receiver** (RTL-SDR dongle plus antenna, AIS-catcher software, VHF 161.975/162.025 MHz) | Your own data | Exact, but only line-of-sight (roughly 20 to 40 nautical miles from a good antenna); no satellite coverage | Real time | About 30 to 60 dollars of hardware; AIS-catcher outputs NMEA over UDP/TCP and has a web/JSON interface (verify the current output formats) |
| Commercial (MarineTraffic, VesselFinder, Spire) | Paid APIs; free web maps forbid scraping | Exact | Real time | Money |

Recommendation: ship `aisstream` first (no hardware), then a `nmea` backend that listens for a local receiver's UDP/TCP NMEA feed (also works with AISHub-style sharing and with any other box on the network), since the local route is what Neal asked about ("cheap local receiver").

## Per point (AIS position reports, message types 1/2/3/18/19)
`mmsi` (id), `lat`, `lon`, `speed` (knots), `course`, `heading`, `navStatus` (underway, anchored, moored, aground...), `time`; from static reports (type 5/24): `name`, `callsign`, `shipType` (cargo, tanker, passenger, fishing, tug, pleasure craft, military), `length/beam`, `destination`, `eta`. Static data arrives separately and rarely, so keep a small cache keyed by MMSI with expiry, and label unknown ships by MMSI. Ship-type class drives the pin style (tankers vs yachts).

## What
- Plugin `Ships` with backends `aisstream` and `nmea`; config: bounding box or radius around the configured location, ship-type filter, max ships, drop vessels not heard from in N minutes (class B transceivers report every 30 s, class A every 2 to 10 s underway and every 3 minutes at anchor).
- Decode NMEA with a small existing parser (`pyais` is the usual choice; check its licence and wheels) rather than hand-rolling the bit fields.
- Keys: `ships.count`, `ships.N.mmsi/name/lat/lon/speed/course/type/status/destination/lastSeen`, `ships.nearest.name/distance/bearing`. Derived events as plain keys: `ships.arriving.N` (heading to a configured port), "vessel within X nm".
- AIS is self-reported and can be wrong, spoofed or switched off; say so in the docs and never present it as safety information.
- Privacy and terms: do not log raw feeds; do not re-publish aisstream data.

## Done when
Recorded NMEA and aisstream messages in tests (no network), a type 5 + type 1 join test, stale-vessel expiry test, docs for the receiver setup and an example scenario with made-up ships.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`. Source facts are from a 12-27 web check; verify terms and endpoints against the official pages before coding.
