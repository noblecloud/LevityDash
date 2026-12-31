# Weather maps

`type: map` draws a map of the weather around you: rain radar that loops over the last two hours, or a smooth picture of temperature, wind or cloud across the region. Nothing needs a key.

```yaml
- type: map
  layer: radar            # radar | temperature | wind | clouds | none
  zoom: 7                 # 1 world .. 16 street
  scheme: darksky         # darksky | apple | neon | classic
  # lat: 40.7             # the centre; left out it is [Location] from your config
  # lon: -74.0
```

A map with no `lat` and `lon` is centred on `[Location]`, and a dot marks that place.

| Setting | Default | What it does |
|---|---|---|
| `layer` | `radar` | `radar`, `temperature`, `wind`, `clouds`, or `none` for just the base map. |
| `lat`, `lon` | `[Location]` | The centre. |
| `zoom` | `7` | 1 shows the world, 16 a street. Fractions are fine. Radar data stops at 7 and is stretched past that. |
| `zoom-close` | unset | Radar only. The zoom to use while rain is within `close-km` of the centre (8.5 reads a storm over your town). Back to `zoom` once it is 1.4 times that far. Unset keeps `zoom` fixed. |
| `close-km` | `120` | With `zoom-close`: how near, in km, rain has to be to zoom in. |
| `basemap` | `auto` | `auto` follows the theme's background (dark or light), or choose `dark`, `light`; `none` draws the layer on the dashboard itself. |
| `scheme` | `darksky` | The colours of the rain and temperature: `darksky`, `apple`, `neon` or `classic` (below). |
| `borders` | `1` | How strongly coasts, borders and rivers stand out: `0` as the base map draws them, up to `3`. |
| `picker` | | Buttons, top right, that switch the layer with a click: `true` for all four, or a list such as `[radar, temperature]`. The pick is kept like any other setting. |
| `labels` | `true` | Place names over the data. They keep clear of the stamp, legend and credit. |
| `opacity` | `0.92` radar, `0.74` fields | How solid the data layer is, `0` to `1`. |
| `animate` | `true` | Radar loops through the last two hours. `false` shows the newest picture. Click the map to pause. |
| `speed` | `600` | Milliseconds a radar frame shows. The newest frame stays three times as long. |
| `smooth` | `off` | Radar only. `flow` puts pictures between the 10 minute frames that carry the rain along the way it moved, so the loop glides instead of jumping. `fade` blends the frames without moving anything, for a slow machine. The pictures are made once for each pair of frames, one pair at a time on a worker thread, and kept, so playing the loop only draws them: a new frame every 10 minutes costs one new pair (about a third of a second on a laptop). Rain that starts or stops between two frames fades in or out. |
| `smooth-steps` | `7` | Radar only. How many pictures `smooth` puts between two frames, 1 to 30. Each shows `speed / (steps + 1)` milliseconds, so the loop takes as long as before. |
| `refresh` | `300` | Seconds between asking RainViewer for new radar pictures. |
| `marker` | `true` | The dot at your `[Location]`. |
| `place` | `true` | The map's centre as coordinates under the stamp (`12.34°N 45.67°W`). It reads `Location not set`, in the warning colour, when the config has no `[Location]` and the map fell back to the world view. A wrong place shows at a glance. |
| `radius` | | Round the corners, in pixels or as a share of the shorter side (`4%`), so the map sits inside a rounded card. |
| `hide-when-clear` | `false` | Radar only. Keep the map's card out of its band (or switch, or stack) until rain shows in the view, so the card is there only when it has something to show. Until the radar first answers, and while it cannot be reached, the view counts as clear. With no such container around it, the map itself hides. |
| `legend` | `true` | The colour scale, bottom left. |
| `stamp` | `true` | The layer's name and time, top left. |
| `range` | | `[low, high]`: the ends of the wind (m/s) or temperature (°C) scale. |
| `tiles` | | A base map of your own: an XYZ URL with `{z}`, `{x}` and `{y}` in it. |

Without `lat` and `lon` the map is centred on `[Location]` in `config.toml`, the same place the weather plugins use. When the config has none and the guess from your IP address fails, the map shows the whole world and logs a warning.

A whole-screen map board ships as the template `WeatherMap.levity` (radar in the Dark Sky colours, with the picker), for a second window or display.

## Where it comes from

- **Radar**: [RainViewer](https://www.rainviewer.com/), composite radar for most of the world, a new picture every ten minutes. The service paints its own colours, so each colour is read back as an echo strength and drawn again in a palette that belongs to the dashboard (below). It is free for personal use and stops at zoom 7.
- **Temperature, wind, clouds**: [Open-Meteo](https://open-meteo.com/). One request for a coarse grid of points over the map (up to 70) every half hour, smoothed with a spline into a picture and clipped to the range of the points, so it shows the pattern across a region, not any one town. Wind also draws an arrow at each point. Open-Meteo's free tier is for non-commercial use and counts every point as a call and is shared by IP address; when it refuses, the same grid is fetched from [MET Norway](https://api.met.no/) (no key, one request per point), and the credit in the corner names whichever answered.
- **Base map**: Esri's grey canvas tiles, read as sea and land and redrawn in your theme's `background`, `text` and `faint`, so it sits in the dashboard instead of on it. Credit for each service is printed small in the corner.

Tiles are kept on disk under the app's cache directory (`maps/`) and sit out a restart.

If a service cannot be reached the map keeps what it has and asks again a minute later. It never blocks the dashboard.

## The colours

The palettes are written in Oklch and mixed in Oklab, so a ramp goes straight from one colour to the next: vivid in the middle, no detour through every hue and no grey sag as in an sRGB mix (`lib/.../weathermap/palette.py`).

`scheme:` picks the rain and temperature colours. In every scheme light rain is almost see-through and heavy rain nearly solid.

| Scheme | Rain | Temperature |
|---|---|---|
| `darksky` (default) | Blue that deepens with weight; only storm cores turn yellow, orange and red. | Purple frost, blue cold, green and yellow mild, red heat. |
| `apple` | Green drizzle, then yellow, orange and red, with a purple core. | As `darksky`. |
| `neon` | LevityDash's own: pale cyan through blue and violet to magenta, a warm core. | Quieter: teal and lime in the middle. |
| `classic` | The TV radar bands: flat greens, yellow, orange, reds and magenta with hard edges. | As `darksky`. |

- **Temperature** has a quiet middle in every scheme: the mild band is your `[Comfort]` range, and the colder and hotter stops slide with it (the same rule as the temperature gradients). Set `[Comfort] low` and `high` and the map follows.
- **Wind** is clear in calm air, then teal, green, amber and red.
- **Clouds** are a cool white that thickens.

## Trying it

```bash
poetry run python src/LevityDash/devtools/render_widget.py \
  --levity docs/design-references/maps/map-radar.levity --scenario hot-clear-day \
  --name map --out map.png --size 1000x640 --settle 20
```

The render has to wait for the tiles, so give it a long `--settle`. Other examples are in `docs/design-references/maps/`.

## Leaving the cloud sky out

A map that covers the whole window hides the ground, so the cloud sky (`[Sky] clouds`) would be drawn for nothing. Write `sky: false` at the root of the dashboard (the shipped `WeatherMap.levity` does) and no sky is asked for while it is open; the ground is the plain background. Without the line the sky is drawn as before.

## Overlays: pins, ships and reports on the map

`overlays:` puts points over the map, several at once, each with its own source, look and ageing. A map without it is unchanged.

```yaml
- type: map
  layer: none                  # or radar underneath
  overlays:
    - source: replay:lightning   # where the points come from
      shape: dot                 # dot | spark | ring | blob | arrow | ship
      color: strike              # a ramp over the point's life (strike | ember | cool | storm), a theme colour or '#rrggbb'
      flash: 3s                  # a new point pops and glows this long
      fade: 10m                  # then dims, and is dropped after this long
    - source: replay:ships
      shape: ship
      ttl: 10m                   # a tracked point not heard from for this long is dropped
      track: 15m                 # a fading path behind it
      label: true
    - source: replay:sightings
      shape: blob
      color: '#b69cff'
      fade: 14d
      floor: 0.25                # old reports never dim below this share
```

| Setting | Default | |
|---|---|---|
| `source` | none | `replay:lightning`, `replay:ships` or `replay:sightings` (made-up points to design with); a plugin's points key such as `aircraft.points` or `lightning.strikes` (or `Source:key`); or `rings:environment.lightning` (see below). A key nobody publishes draws nothing. |
| `shape` | `dot` | `dot`, `spark` (small bright core in a soft glow, glows add up), `ring` (grows as it ages; with a radius, a circle of that true size), `blob` (soft glow), `arrow` or `ship` (turned to the heading). |
| `kind` | `dot` | What the pin is for: `dot`, `value` (a reading in a bubble beside the dot; a point with no value is a hollow dot, never a zero) or `alert` (a ringed dot). Shared with `image` `pins:` — the same renderer draws both. |
| `color` | `accent` | A ramp name, a theme colour or `#rrggbb`. A ramp runs over the point's whole life, newest first. A pin's point may carry its own `color`, `value`, `text` and `kind` fields. |
| `size` | `1` | A multiplier on the usual size, about 1.2% of the map's shorter side. |
| `flash` | `0` | How long a new point pops. |
| `fade` | `20m` | A point dims, then goes, this long after its time. |
| `floor` | `0` | The share of strength a point keeps until it goes. |
| `ttl` | none | For points with an id: how long without an update before they go. |
| `track` | `0` | Seconds of path kept behind a tracked point. |
| `label` | `false` | Write the point's label beside it. |
| `max` | `500` | The most points kept; the oldest go first. |

A point has a place and a time, and may have an id, a heading, a speed, a radius (how roughly it is placed, drawn as a soft ring) and a label. A point with an id replaces its earlier position, so a ship moves; one without is an event and stays where it fell until it fades. Pins are painted by a child item of their own, so a new strike repaints only the small rectangle around it and the base map and radar are not redrawn. With no points nothing ticks. Example: `docs/design-references/maps/map-pins.levity`; `devtools/map_pins_clip.py` renders it as a still and a clip.

### Real sources

Plugins publish points; the map only reads them. Nothing here is on until you turn the plugin on.

- **Aircraft**: `source: aircraft.points`, `shape: arrow`, `ttl: 5m`, `track: 10m`, `label: true`. Needs the Aircraft plugin. Example `map-aircraft.levity`.
- **Lightning flashes**: `source: lightning.strikes`. Needs the Lightning plugin (`docs/config/plugins/Lightning.md`), which reads NOAA's GOES satellites. Example `map-lightning.levity`.
- **Strikes with a distance only**: a station such as the Tempest says "12 km" but not which way. `source: rings:environment.lightning` draws one ring of that radius round `[Location]` per strike, with `shape: ring`; `rings:KEY_DISTANCE|KEY_TIME` names other keys. Example `map-rings.levity`. With no `[Location]` it draws nothing.

With no data a layer shows nothing.

`spark` glows only while a point is young, so brightness means new, not many; on a light map the glow lies over the map instead of adding, and the core gets a thin dark edge. The pins are painted as small squares (about 300 px), so on the Quick board a new strike redraws only the squares it touches.
