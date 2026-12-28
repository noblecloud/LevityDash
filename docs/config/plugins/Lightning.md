# Lightning

Lightning flashes near you from NOAA's GOES satellites (GLM, the Americas), as points for a `type: map` and a few keys. **Off by default.**

**For looking at, not for safety.** Flashes can be missed or placed a few km off, files can be late or missing, and a quiet map does not mean it is safe outside.

## Turn it on

It needs `h5py` (`pip install h5py`); without it the plugin says so once and publishes nothing.

```toml
# <config dir>/plugins/Lightning.toml
[plugin]
enabled = true

[Lightning]
radius = 300          # km around the place, from [Location] unless latitude and longitude are set here
window = 30           # minutes a flash is kept
satellite = "goes19"  # goes19 (East) or goes18 (West)
max_points = 1500
backfill = 10         # minutes of files read when it starts
```

## Keys

| Key | |
|---|---|
| `lightning.strikes` | the flashes as points, for `overlays: [{source: lightning.strikes}]` |
| `lightning.count` | flashes inside the radius in the window |
| `lightning.nearest.distance` | km; none while nothing is in the window |
| `lightning.rate` | flashes a minute over the last five |

## The data

NOAA's public `noaa-goes19` / `noaa-goes18` buckets on AWS, read without a login: a NetCDF file per 20 s, about 300 KB. A file is listed about 10 to 30 s after the 20 s it covers (measured 12-27); NOAA says "20 second product latency". Coverage reaches about 52°N. GOES-19 GLM was Beta maturity in January 2025. Downloading and parsing run on a worker thread, never the GUI thread.

Data: NOAA GOES-R GLM. NOAA does not endorse LevityDash.

Not used: Blitzortung, whose raw data is for participants only and not for non-commercial redistribution here.

Map example: `docs/design-references/maps/map-lightning.levity`. A Tempest's distance-only strikes draw as rings: see `map.md`.
