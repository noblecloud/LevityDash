## Unreleased

- Morning dew and morning frost on the Quick board's glass are now decided by the weather rather than by the air reading alone:
  `glass: {dew: auto}` draws dew beads, and `glass: {ice: auto}` keeps its name but uses the new model in
  `lib/ui/dewfrost.py` (surface temperature against the dew and frost points, cloud layers, wind, rain and snow, a slow
  accumulator with hysteresis, and the last 24 h replayed from history at start). Boards that do not set `dew` or `ice`
  are unchanged; boards with `ice: auto` get the better model with no edit. See
  [Weather on the glass](/config/dashboard/glass-weather.md) and `LEVITY_DEW_LOG=1`.

## v0.2.0 - UI/UX Update

[v0.2.0.md](/development/changelogs/v0.2.0.md ':include')