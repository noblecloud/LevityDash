# Weather on the glass

A glass card on the Quick board can carry the weather it is out in: rain running down it, morning dew, and morning frost. All
three are **opt-in** and off by default; a board that sets none of them draws exactly as before.

```yaml
border:
  enabled: true
  radius: 14%
  weight: 0
  glass: {style: liquid, rain: auto, dew: auto, ice: auto}
```

| Option | Value | What it draws |
|---|---|---|
| `rain` | `auto`, or `0`..`1` | Drops that land, merge and run: the live rain rate. |
| `dew` | `auto`, or `0`..`1` | A dense mist of microscopic beads over the whole pane, with growing medium beads and a few coalesced drops on top; heavier when wetter. |
| `ice` | `auto`, or `0`..`1` | A matte crystalline frosting that grows in from the edges and corners until the pane is frosted over, with feathery plumes at the front and thicker white rime at the border. |

`auto` follows the weather through `lib/ui/weatherfeed.py`; a number fixes the amount (1 fills the pane). `rain` and `ice`
need the Qt Quick glass (the Quick board); `dew` uses the same glass. `frost` on its own is a glass *style* (`style: frost`),
not weather. A `board` without these options never reads the weather and costs nothing.

## What makes dew and frost

Both are made by a **surface** cooling below the dew point of the air above it, not by the air temperature itself: on a
clear night grass and a window pane run a few degrees colder than the 2 m air reading. The model lives in
`lib/ui/dewfrost.py` (Qt-free, no drawing) and is fed by `lib/ui/weatherfeed.py`.

**Dew** (surface at or below the dew point, and above 0 °C):

- the surface cools by outgoing radiation under a clear sky in calm air, about 4 °C at most (`CMAX`); low and mid cloud
  hold most of the long wave back, high cirrus lets most of it through (`CLOUD_LOW/MID/HIGH`);
- wind mixes the cold surface layer away, gone by about 4 m/s (`WIND_MIX`);
- the air must be moist: the spread between air temperature and dew point must be small (`MAX_SPREAD = 5 °C`);
- peaks just before sunrise; starts once the sun is a few degrees below the horizon;
- **rain** takes over (rain on the glass has its own drops); no new dew while rain is falling;
- **fog** (spread ≤ 0.3 °C, light wind) counts as saturated air and feeds dew as hard as it can.

**Frost** (surface at or below 0 °C **and** at or below the frost point, the dew point over ice, slightly warmer than the
dew point below freezing):

- air can still read +2 to +4 °C when the ground is frosting, which is the case air temperature alone misses;
- **black frost**: the surface is below 0 °C but above the frost point, so the air is too dry for anything white to form.
  Nothing is drawn;
- **hoar** frost grows straight from vapour (feathery plumes from the card's edges and corners that fill in as a full matte
  crystalline cover); **frozen dew** is beads that formed first as dew and froze later, drawn as opaque white frosted beads
  with frost creeping between them;
- grows slowly over hours, heavier the longer it has been below the frost point and the more humid the air;
- snow falling means no new frost; fog feeds it too.

**Going away.** Dew evaporates once the surface is above the dew point: faster with sun (shortwave radiation, or sun
altitude with cloud cover as a stand-in), wind and dry air; much slower on a grey still morning. Frost melts once the
surface is above 0 °C: the sunny edge goes first, the ice turns to wet clear beads (no liquid evaporates while there is
still ice) and then dries. In shade and with the air still under 0 °C frost correctly stays.

### The cases, as the tests pin them

| Weather | Surface / verdict | What is drawn |
|---|---|---|
| Clear, calm, night, air 8 °C, dew point 7 °C | surface 4 °C, at the dew point | dew, heavy |
| The same under low cloud 100%, or wind 6 m/s | surface stays at 8 °C | none (or a trace under thin cloud) |
| Clear, calm, air 3 °C, dew point 1 °C | surface −1 °C, at the frost point | hoar frost, from the edges |
| Clear, calm, air 3 °C, dew point −9 °C | surface −1 °C, above the frost point | nothing (black frost) |
| Clear, calm, air −5 °C, dew point −6 °C | surface −9 °C | heavy hoar |
| Air −5 °C, dew point −20 °C | surface −9 °C, above the frost point | nothing |
| Air 12 °C, dew point 4 °C | air too dry for the surface to reach it | none |
| Frost at 06:00, sun up, clear, air +2 °C | surface 2 °C | frost thins from the sunny edge, turns to beads, gone |
| The same but overcast and −2 °C all morning | surface −2 °C | frost stays all morning |
| Dew at 06:00, sunrise, light wind | surface rises above the dew point | beads shrink, gone in about 1–3 h |
| Rain falling | — | no dew; rain on the glass takes over |
| No cloud and wind readings | half clear, calm-ish, amount capped at 0.5 | at most half |
| No temperature or no dew point/humidity | — | nothing |

## Inputs

Every reading goes through `weatherfeed.KEYS`; the station's own measurement is preferred where it publishes outdoors and
the forecast's current value is the fallback. No indoor reading (the Govee bedroom/terrarium keys) ever feeds it.

| Need | Key | If missing |
|---|---|---|
| Air temperature | `environment.temperature.temperature` | nothing drawn |
| Dew point | `environment.temperature.dewpoint`, else Magnus from air and humidity | nothing drawn if neither is there |
| Cloud layers | `environment.clouds.cover.{low,mid,high,cover}` | assume half clear, cap the amount at half |
| Wind | `environment.wind.speed.speed` | assume calm-ish (0.5 m/s), cap at half |
| Surface / ground temperature | `environment.soil.temperature.temperature` (Open-Meteo `soil_temperature_0cm`) | estimate: air − 4 °C × clear^1.5 × calm × night |
| Sun / shortwave | `environment.light.irradiance` (Open-Meteo `shortwave_radiation`; WeatherFlow's solar radiation) | sun altitude from `lib/light.py` and cloud cover |
| Rain / snow now | `environment.precipitation.precipitation` and the snowfall key | treated as dry |

Open-Meteo publishes the cloud layers, soil temperature at 0 cm and shortwave radiation; PirateWeather and OpenWeatherMap
publish total cloud cover only, so with those alone the sky is half clear (and capped at half) unless the station fills
the layers or wind. A measured surface temperature replaces the estimate whenever one is published.

## Over a night: accumulation

Dew and frost build over hours and linger after the cause ends, so the model keeps a small accumulator
(`dewfrost.State`: `water` 0..1 all of it, `ice` 0..1 the frozen part, `frozenFromDew` and a stage):

- **grows** while conditions hold, at a rate set by how far below the dew point/frost point the surface is and how humid
  the air is (`DEW_GROW_PER_H = 0.35`, `HOAR_GROW_PER_H = 0.22` at full strength);
- **shrinks** by evaporation (`EVAP_BASE_PER_H = 0.20`, multiplied by sun, wind and dryness) or melt
  (`MELT_PER_H = 0.35`, multiplied by sun and wind);
- **hysteresis**: a margin must be at least `START_MARGIN = 0.2 °C` under the point to start, and may wobble up to
  `STOP_MARGIN = −0.3 °C` over before it stops. Inside that band the pane holds what it has, so a reading jittering by a
  tenth does not pop beads in and out. A slow accumulator alone is not enough;
- **update rate**: `weatherfeed.dewNow()` advances at most once a minute (`DEW_EVERY = 60`); the glass reads the cached
  answer between updates;
- **replay**: on the first ask after start, the last 24 h (`REPLAY_HOURS`) are replayed from the history store in
  10-minute steps (`REPLAY_STEP`) with the sun's altitude computed from the configured location, so restarting at 7 AM
  keeps a frosty morning. Each stored reading may stand for up to 3 h (`HISTORY_MAX_AGE`). Without history the pane
  starts empty and the log says so (`dew/frost: no history to replay; starting with nothing on the glass`).

On the pane, `dew: auto` lets the pane fill with beads up to `AUTO_DEW_MOST = 1.0` and `ice: auto` up to
`AUTO_ICE_MOST = 1.0`: both caps were raised from 0.45 / 0.25 so a heavy morning reaches the full look. The caps are not a
readability guard: full frost drops small white captions to about 2:1 contrast, so keeping text readable under heavy frost
needs thinning behind the text or dark ink, not a lower cap. A fixed YAML number may go up to 1 as well. Frozen dew shows as
frozen beads on the dew film, with no frost shader between them (`FROZEN_DEW_FROST = 0`); hoar shows the meltwater as wet
beads while the frost thins. Beads and frost light from the board's own light (`lib/light.py`): the sunny side dries first,
and beads catch a glint.

**The look.** Dew has a milky **film** in the card's kept picture (`shaders/film.frag`): the ground blurred in a 20 px disc
(24 taps), lifted toward the sky's white with a very fine static grain and low-frequency unevenness, full by dew 0.5. On top
the baked bead field (`shaders/dew_beads.frag`) packs beads in fixed logical px — micro 2.4 px, fine 4.6 px, medium 9 px and
large 24 px cells — checking the 3 x 3 neighbouring cells so beads can sit anywhere in a cell; micro/fine beads and the film
cover first (0 to 0.45), then medium and large drops coarsen (0.25 to 1). The field is still a baked texture (`live: false`),
rebuilt at the full device pixel ratio when the amount, sun, light, scale or seed changes (`scheduleUpdate`).
`shaders/dew_drops.frag` gives every bead a specular glint and a lens over the unblurred ground, so the larger beads read
dark and wet through the film. Frost (`shaders/ice.frag`) is a full matte crystalline cover from the tiled, repeating grain
sheet `textures/ice_grain.png` (fine granular crystal, mottling and sparkling facets) growing from the whole border, with the
feathery plume maps (`ice_edge.png`, `ice_corner.png`) riding its front and thicker granular rime along the rim. At a
strong hoar the whole pane is frosted over.

## Playground

`src/LevityDash/devtools/dew_playground.py` is a Qt window showing the real thing: the board's own
`devtools/glass_quick/GlassEffect.qml` (its `GlassPane.qml`, `frost.qml`'s look, `shaders/dew_beads.frag.qsb`,
`dew_drops.frag.qsb` and `ice.frag.qsb`), driven by `lib/ui/dewfrost.py` — no port of the model or the shaders. The card is a
`dew: auto, ice: auto` card at a real card's size and radius over a night / day / overcast sky. The weather is what the
sliders and the scenario script say; the model advances a minute at a time as `weatherfeed.dewNow()` does, with the same
constants, hysteresis and caps.

```sh
poetry run python src/LevityDash/devtools/dew_playground.py
poetry run python src/LevityDash/devtools/dew_playground.py --scenario frost-sunrise --time 32 --shot frost.png
poetry run python src/LevityDash/devtools/dew_playground.py --selftest
poetry run python src/LevityDash/devtools/dew_playground.py --list
```

(Or `env -u PYTHONPATH .venv/bin/python src/LevityDash/devtools/dew_playground.py`; it needs only PySide6 and numpy, not the
app or its config.)

- **Scenarios**: dew morning (the heavy, fully misted pane), overcast, wind 6 m/s, air +3 °C hoar, black frost, heavy hoar
  (the pane frosted over), dry spread, frost at 06:00 burning off, grey still morning lingering, dew at 06:00 drying, rain
  (no dew), missing cloud/wind (capped at half), and frost staying under an overcast −2 °C morning. A scenario is a short
  script of slider values by clock hour: moving the clock across 06:00 swaps the sliders to the morning stage, which is
  what keeps a clear cold night before a grey morning.
- **Time of night**: 18:00 → noon next day, a minute a step. `Play the night` crosses the whole window in 45 s, advancing the
  weather and the model together minute by minute (not a scrub of precomputed frames).
- **Weather**: air temperature, dew point, low/mid/high cloud, wind, an optional measured surface (checkbox; otherwise the
  model estimates it from air, cloud, wind and night), sun (× the clear-sky shortwave for the clock's sun altitude) and rain
  (mm/h; the rain layer follows it as `rain: auto` does). Missing cloud and wind is a checkbox of its own.
- **Model readout**: verdict, why, surface (estimated or measured), dew point, frost point, cap, the accumulator (`water`,
  `ice`, `liquid`, `stage`, `frozenFromDew`, `deposit`) and the amounts sent to the glass (`dew`, `freeze`, `ice`, `rain`) —
  the fields of the `LEVITY_DEW_LOG` line.
- **Copy settings** writes the current script as a `DEFAULTS = {...}` block to the clipboard (and the Settings box); paste it
  over `DEFAULTS` at the top of `dew_playground.py` to make it the defaults, or paste it into the box and press `Apply text`.
  `Reset` returns to the file's `DEFAULTS`.

`--shot` saves the whole window for a given `--scenario` / `--time` (1500x920 by default, `--size WxH`); `--list` prints the
scenario table with the model's verdicts; `--selftest` drives every control and checks the QML has no warnings. `--whole` (or
the `Whole window` checkbox in the controls) makes the glass pane the whole preview — `cardW = width`, `cardH = height`, square
corners, no margin — so dew or frost covers the entire image instead of one card:

```sh
poetry run python src/LevityDash/devtools/dew_playground.py --whole --scenario clear-calm --shot dew-whole.png
poetry run python src/LevityDash/devtools/dew_playground.py --whole --scenario heavy-hoar --shot frost-whole.png
```
`devtools/glass_quick_dew.py` still renders clips and stills of the same shaders and model for a report.

## Debugging

- `LEVITY_DEW_LOG=1` (the same idea as `LEVITY_PRECIPITATION_LOG=1`): on each update at least once a minute, logs at
  warning level (so a warnings-only log still shows it) the raw inputs, the estimated or measured surface temperature, the
  dew point, the frost point, the verdict (`dew`, `hoar`, `frozen dew`, `black frost`, `none`), the deposit strength, the
  cap, the accumulator (`water`, `ice`, stage) and the plain-English reason:

  ```
  dew auto: air=8 humidity=93.4 dewPoint=7 cloudLow=0 cloudMid=0 cloudHigh=0 cloudCover=0 wind=0 surface=None shortwave=0 sunAltitude=-33 rain=None snowfall=None -> surface=4 (estimated) dewPoint=7 frostPoint=6.16 verdict=dew mode=dew deposit=1 cap=1 water=0.42 ice=0.00 stage=dew why="surface 4.0 C is at or below the dew point 7.0 C"
  ```

  The replay line reports how many rows were replayed and what they left on the glass:
  `dew replay: 144 rows over 24 h -> water=0.71 ice=0.22 frozenFromDew=False stage=frost`.

- **Real shaders, stills and clips**: `src/LevityDash/devtools/glass_quick_dew.py` runs the Qt Quick board's own `frost.qml`
  and shaders on the same model for stills and clips (the playground above is the interactive version):

  ```sh
  python src/LevityDash/devtools/glass_quick_dew.py --scenario dew --out dew.png --time 5
  python src/LevityDash/devtools/glass_quick_dew.py --scenario frost --frames frames/ --fps 12
  python src/LevityDash/devtools/glass_quick_dew.py --scenario black --out black.png --time 2
  ```

  The scenarios are `dew` (dew building from 18:00 to 06:00), `frost` (hoar built over the night before, burning off
  from 06:00), and `black` (air 3 °C, dew point −9 °C: nothing forms).
- **Backtest**: `src/LevityDash/devtools/dewfrost_backtest.py` downloads the last year of hourly weather for the
  configured location from Open-Meteo's archive (network needed; the coordinates come from `config.toml` only and are
  never printed) and runs the model over each local morning (04:00–09:00):

  ```sh
  python src/LevityDash/devtools/dewfrost_backtest.py --days 365 --cache cache.json --json out.json
  ```

  It prints how many mornings come out dew, hoar/frozen dew, and black frost, by month and by local hour.

## Rebuilding the look

The frost pictures are grown offline, once, by `make_frost.py` (needs numpy, scipy and Pillow):

```sh
python src/LevityDash/devtools/glass_quick/make_frost.py
```

It writes `textures/ice_edge.png`, `textures/ice_corner.png` and the tiled `textures/ice_grain.png`. The shaders are
compiled to `.qsb` with Qt's shader baker (run from the `shaders` directory so `rain.glsl` is found):

```sh
cd src/LevityDash/devtools/glass_quick/shaders
pyside6-qsb --glsl "100 es,120,150" --hlsl 50 --msl 12 -o ice.frag.qsb ice.frag
pyside6-qsb --glsl "100 es,120,150" --hlsl 50 --msl 12 -o film.frag.qsb film.frag
pyside6-qsb --glsl "100 es,120,150" --hlsl 50 --msl 12 -o dew_beads.frag.qsb dew_beads.frag
pyside6-qsb --glsl "100 es,120,150" --hlsl 50 --msl 12 -o dew_drops.frag.qsb dew_drops.frag
```

## Notes

- `lib/ui/frostglass.py` (`fromWeather`) is still importable for `ice: auto`'s old reasoning until the new model has been
  seen; `weatherfeed.iceAmount()` now asks `dewfrost` instead. Boards with `ice: auto` get the new model and the new full
  frosting with no change to their file (the look is stronger than the old capped 0.25); boards without `ice` or `dew` are
  unchanged.
- Constants: Magnus coefficients (Alduchov & Eskridge 1996, WMO); night-time surface cooling 3–5 K below the 2 m air
  (surface minimum thermometers; Garratt & Segal 1988) taken as 4 K; cloud long-wave opacities (low 1.0, mid 0.8, high
  0.25); wind mixing out the inversion at about 4 m/s. Every constant is a named, commented constant at the top of
  `lib/ui/dewfrost.py`; the visible caps and update intervals are at the top of the weather section of
  `lib/ui/weatherfeed.py`.
