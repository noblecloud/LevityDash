---
status: TODO
priority: low
depends_on: [28, 41]
finishes_after: []
assignee: noblecloud
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-27T15:50:00Z"
updated: "2026-12-27T15:50:00Z"
---

# UFO sightings layer (fun layer, local file or dataset import)

Written 12-27 by the project thread "Find new plugin sources for LevityDash", for Neal's multi-source map: pins from several data sources on one map (his words: a lightning tracker, ship activity, maybe "UFO sightings"). The map item itself is designed in the thread "Build a map item with pins"; this task covers only the SOURCE. Never put the owner's location in the repo, in logs or in test data: use the configured location at run time only, and made-up coordinates in tests.

## How a point source should publish
Shared by tasks 47 to 50. One key holds one value, so a source publishes numbered slots (`aircraft.N.*` is the existing pattern: `.lat`, `.lon`, `.bearing`, `.distance`, label fields) plus a count, clearing slots that are no longer filled. A real list type is a separate piece of work (`docs/tasks/data-model-multi-domain.md`, `data-model-spec.md`); agree the final point contract with the map thread before building, and keep the plugin's point output in one small function so it can switch to a list later. Each point needs at least: `lat`, `lon`, a stable `id`, `time` (when it happened or was last seen), a short `label`, and a `kind`/`class` the map can style. Cap the number of points (config, default a few hundred) and the area (a radius or box around the configured location, or the visible map box).

Neal's ask: a map layer of "UFO sightings". This is a novelty layer, so keep it small and legally clean.

## Sources
- **NUFORC** (National UFO Reporting Center) is the main database, but no official download page or public API was found, and its pages carry a copyright claim ("All rights reserved"); scraped copies exist (a geocoded CSV on GitHub from 2014 with about 80,000 reports, a 2022 Zenodo record, a 2024 Hugging Face scrape of about 148,000 reports) and have their own licences that must be checked per dataset. MUFON: nothing found about data access. Treat all of this as unverified, and check NUFORC's current terms before relying on any copy.
- **Precision and freshness:** reports are geocoded to the town or city centroid (pins at the exact same spot for a given town), not to the sighting, and the public database lags by weeks to months. It is a historical and "recent reports" layer, never live.
- **Per point:** `date/time`, `city/state/country`, `shape` (light, triangle, circle...), `duration`, short `summary`, link to the report.

## What
- Plugin `Sightings` that does NOT ship or fetch the data itself: the user points it at a local CSV/JSON file (config `path`, column mapping), so LevityDash redistributes nothing and the legal question stays with the user's data. Document one tested column mapping for a public geocoded dataset and note its licence.
- Optional later: a fetch step against whatever NUFORC allows, only after the terms are read.
- Keys: `sightings.count.radius`, `sightings.N.lat/lon/time/shape/summary`, `sightings.recent.count` (last 30 days), `sightings.nearest.distance`.
- Pins at town centroids stack on each other; cluster by location and publish a count per pin.
- Do not frame the output as factual; label the layer "reported sightings".
- Fun extra for the dashboard: "UFO reports in your county this month" key, computed locally from the file.

## Done when
A small made-up CSV in tests, column-mapping and clustering tests, docs saying where to get data and the licence caveat.

## Conventions
Follow `.tasks/PLUGIN-CONVENTIONS.md`. Source facts are from a 12-27 web check; verify terms and endpoints against the official pages before coding.
