---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-02T17:27:00Z"
updated: "2026-12-02T17:27:00Z"
---

# Aircraft tracker: add a simple land/border outline and roads background

## Description

**Branch:** `feat/aircraft-basemap`. Neal: the aircraft tracker needs a simple borders / land outline and roads in the background.

### Goal
Draw a quiet basemap behind the aircraft radar: coastline and land/water outline, state/country borders, and major roads, centred on the radar's centre and scaled to its range, so a plane's position means something. Subtle enough that planes and their tails stay the focus.

### Context
- The radar is `plot: radar` in `src/LevityDash/lib/ui/frontends/PySide/Modules/Displays/polar/` (`radar.py` paints blips at bearing and distance, north up, linear distance scale; `draw.py`, `geometry.py`, `item.py`). Data: `lib/plugins/builtin/Aircraft.py` (adsb.lol). The radar centre and range come from runtime config; the map must follow them (and later the facing-direction setting, task 07).
- Existing map code to reuse for projection, tile loading and caching: `Modules/Displays/weathermap/` (`geo.py`, `loader.py`, `data.py`, `item.py`). Check what it already caches and how.
- Data sources and licences (put the chosen one and its attribution in `resources/data/NOTICE.md`):
  - Natural Earth (public domain): coastline, land, admin-0/1 borders. Fine to bundle, but coarse (1:10m) beyond a few tens of km.
  - OpenStreetMap (ODbL, attribution required): roads and finer coastline. Do not hammer public tile servers; fetch vector data through Overpass or a vector-tile provider with a proper client name, cache to disk, and respect usage policies. Prefer fetching once per radar centre/range and caching, since a home display's centre never moves.
  - Prefer **vector** geometry rasterized by us over raster tiles: it recolours to the theme, stays crisp at any size, and uses far less memory.
- Offline behaviour: the display must work with no network. Use the cache if present; if empty and offline, draw the radar without a basemap (no error tile, no blocking at launch). Fetch off the UI thread. Refresh rarely (for example weekly), not per launch.
- Look: thin, low-contrast strokes in the theme's muted colour (about 15 to 30 percent opacity), water slightly darker or just the coast line, roads by class (motorway, trunk heavier; minor roads omitted at long range), no labels (or a handful of place names only if opt-in). Stroke widths relative to the plot radius, never pixels. Level of detail follows the range: fewer roads when zoomed out. Planes, tails and range rings stay on top and keep their contrast.
- Privacy: **never commit coordinates**, cached tiles/vector data for the display's location, or anything that reveals where the display is. The cache lives in the user data dir (not the repo); tests use clearly synthetic geometry. Add the cache path to `.gitignore` if it could land inside the tree.
- Opt-in: ship as a radar option (`basemap: off | outline | roads`) with a sensible default. Neal asked for it, so `outline` may be the default on the aircraft card, but keep `off` available.

### Constraints and conventions
- Repo `noblecloud/LevityDash`. Read `AGENTS.md` and `docs/tasks/README.md` first. Sync with `dev`, branch off `dev`.
- Gate: `poetry run pytest` green, tests added (projection from lat/lon to radar plot coordinates, range-based level of detail, cache hit/miss, offline path draws without a basemap). Before/after full-colour PNGs using synthetic geometry or a clearly fake location.
- Sizes relative, never pixels. Never commit coordinates. Apple containers only, never Docker (if you containerize a fetch/cache helper).
- Push your branch and stop; do not merge to `dev` (AGENTS.md).

## Acceptance criteria

- [ ] Radar draws coastline/land outline, borders, and roads (class-weighted) behind blips, scaled to the configured range.
- [ ] Planes, tails, rings and labels stay clearly readable on top.
- [ ] Vector data is cached on disk outside the repo; works fully offline once cached and degrades silently (no basemap, no error) when not.
- [ ] Fetching never blocks the UI or launch; refresh is infrequent and polite (client name, rate limits).
- [ ] Licences and attribution recorded in `resources/data/NOTICE.md` (Natural Earth public domain, OSM ODbL attribution shown where required).
- [ ] `basemap` option documented; no coordinates or location-derived data in the repo.
- [ ] Before/after PNGs; tests as listed.

## Notes

- 2026-12-02, Neal: aircraft tracker needs a simple borders/land outline and roads in the background. Not to be started until Neal says go (budget).
