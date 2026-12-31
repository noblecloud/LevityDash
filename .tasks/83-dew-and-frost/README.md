# 83: morning dew and morning frost, drawn only when the weather would make them

Neal 12-31: "write up a task for morning dew and morning frost. It should pay attention to the conditions that produce them, not just blindly make it happen."

So this is a small physical model first and a look second. The board shows dew or frost on the glass when, and only when, a real surface outside would be wet or white, and it keeps showing it until the sun and wind would have taken it away. Today's `glass: {ice: auto}` only reads air temperature and humidity (`lib/ui/frostglass.py`, `lib/ui/weatherfeed.py`); this replaces that reasoning and adds `dew`. Read both files, plus `glass-frost-precip` notes in project memory, before starting.

Opt-in, off by default, Quick board only (like the rest of the glass weather). Existing looks stay: frost is the current `ice` shader (`devtools/glass_quick/shaders/ice.frag`, `make_frost.py`), dew reuses the glass-drop shader's beads. Neal's rule on frost still holds: no snow drawn unless it is snowing.

## What actually makes them (the model)

Both come from a surface cooling below the air's dew point (or frost point), not from the air itself. The air thermometer reads warmer than the grass or a window pane on a clear night.

**Dew** forms when the surface temperature is at or below the dew point (and above freezing).
- Surface runs colder than air by radiative cooling: biggest under a clear sky and in calm air (a few degrees C), nearly nothing under overcast (low and mid cloud matter most, high thin cirrus little) or in wind (> ~3-4 m/s mixes it away).
- Needs moisture: the spread between air temperature and dew point must be small (about 3 C or less once cooling is counted; the wetter, the heavier).
- Heavy cloud, wind, rain falling, or a big spread = none. Rain already has its own glass drops.
- Peaks just before sunrise, since the surface has cooled all night. Starts when the sun is a few degrees under the horizon through evening.

**Frost** forms when the surface is at or below 0 C **and** at or below the frost point (the dew point over ice, a little warmer than the dew point below freezing).
- Air can still read +2 to +4 C when the ground is frosting (clear, calm). That is the case the old model misses.
- Dry air gives "black frost": surface under 0 C but the frost point is lower still, so nothing visible forms. Do not draw frost then.
- Two kinds: hoar frost (grows from vapour, crystalline, fine and feathery, when it is humid and calm) and frozen dew (dew that formed first and then froze, beads turned to ice, looks bumpier). If the surface passed through the dew stage before dropping under 0 C, draw frozen dew beads with frost creeping between them; if it went straight under 0 C, draw feathery growth in from the edges.
- Heavier the longer it has been below the frost point and the more humid; slow to build over hours.

**Fog** (spread about 0, wind light) is a separate case: it keeps feeding dew, and it can freeze onto things as rime. Do not draw fog; just count it as "air saturated" for the amount.

**Going away**
- Dew evaporates after sunrise: faster with more sun (shortwave radiation, or sun altitude with cloud as a stand-in), more wind, and drier air; stays much longer on a grey still morning. Beads shrink and thin out, a few run, then it is gone, usually within an hour or three.
- Frost melts when the surface goes above 0 C. First it turns to wet, clear beads (draw the frozen-dew-to-dew transition), then evaporates. Frost in shade lasts long past sunrise; with no sun and air still under 0 C it never leaves, which is correct.
- It must not pop in and out when a number wobbles: use hysteresis and a slow rise/fall (see state below).

## Inputs, per field, and what to do without them

All through `lib/ui/weatherfeed.py` (add keys to `KEYS`, same `number()` conversion and the Humidity-is-0.88 trap). Prefer Neal's own station when it publishes outdoors, otherwise the forecast plugin's current values. Verify each key exists on the plugins before relying on it; add the mapping to `OpenMeteo.py` (and PirateWeather / OpenWeatherMap where they offer it) if not.

| Need | Key / source | If missing |
|---|---|---|
| Air temperature | `environment.temperature.temperature` | no dew/frost at all |
| Dew point | a dew point key, else Magnus formula from temperature + humidity | no dew/frost at all |
| Cloud cover (low, mid, total) | `environment.clouds.cover.{low,mid,cover}` | assume half clear, and cap the amount at half |
| Wind speed | `environment.wind.speed.speed` | assume calm-ish, cap at half |
| Surface or ground temperature | Open-Meteo `soil_temperature_0cm` (exists as a source column) | estimate it: air temp minus a cooling term from cloud, wind and the night (below) |
| Shortwave radiation / sun altitude | Open-Meteo `shortwave_radiation`, else sun altitude from `lib/light.py` | use sun altitude |
| Rain / snow now | the existing precipitation reading | raining = no dew; snowing = no frost |

Estimated surface temperature when none is published: `surface = air - cooling`, `cooling = Cmax * clear^a * calm^b * night`, with `Cmax` about 4 C, `clear` = 1 - effective cloud cover (low and mid weighted over high), `calm` falling from 1 at 0 m/s to 0 at about 4 m/s, `night` = 0 above the horizon, rising to 1 once the sun is a few degrees below it. Keep every coefficient a named constant with a comment on where it came from. If a measured/modelled surface temperature is available, use it instead and skip the estimate.

The indoor Govee keys must never feed this (they are the bedroom and the terrarium).

## State over time (the thing that makes it believable)

Dew and frost are cumulative: they build over hours and linger after the cause ends. A pure function of "now" cannot do that, so keep a small accumulator `wetness` (0..1) and `frozen` (0 or 1, plus how long it has been frozen), updated every minute or so from the model above:

- grows while conditions hold (rate depends on how far under the dew/frost point the surface is, and humidity),
- shrinks by the evaporation/melt rate otherwise.

On start, rebuild it by replaying the last 18 to 24 h from the history store (the TSDB already keeps everything pulled), so a restart at 7 AM does not wipe a frosty morning. Without history, begin empty and say so in the log. Never write coordinates to the repo or to logs.

## Look

- `glass: {dew: auto | 0..1}` per card, next to `rain` and `ice`. Fine static beads that appear from nothing, grow slowly, a few merge, only the heaviest ones run. Not rain: small, round, many, no streaks.
- `ice: auto` keeps its name but uses the new model; keep the `AUTO_ICE_MOST` cap (real cards have small captions).
- Evaporation/melt reads as beads shrinking and frost thinning from the sunny edge, not a fade of the whole picture.
- Bright mornings: light from the sun (the board's sun-reactive rule, `lib/light.py`) so beads catch it.
- Cost: frost is free per frame on lev and should stay so. Dew beads should be a baked/static texture whose strength changes slowly, never a per-frame search (that is what cost frames in the first snow). Update the amount at most once a minute.

## Debugging and a playground

- `LEVITY_DEW_LOG=1` (same idea as `LEVITY_PRECIPITATION_LOG=1`): each update prints the raw inputs, the estimated surface temperature, the dew/frost points, the verdict (`dew`, `hoar`, `frozen dew`, `black frost`, `none`) and why, plus the accumulator.
- Add dew and frost to the glass playground with scenario buttons (below) and a time-of-night slider so the build-up and burn-off can be watched in a minute. "Copy settings" text Neal pastes becomes the defaults.

## Scenarios to test (the model must say these, not just be plausible)

| Case | Expect |
|---|---|
| Clear, calm, night, air 8 C, dew point 7 C | dew, heavy |
| Same but overcast (low cloud 100%) | none or very light |
| Same, clear, but wind 6 m/s | none |
| Clear, calm, air 3 C, dew point 1 C | frost (air is above freezing, surface is not) |
| Clear, calm, air 3 C, dew point -9 C | none (black frost) |
| Clear, calm, air -5 C, dew point -6 C | heavy hoar frost |
| Air -5 C, dew point -20 C | trace at most |
| Air 12 C, dew point 4 C | none (spread too big) |
| Frost at 6 AM, sun comes up, clear, air +2 C | frost thins from edges, goes wet, gone |
| Same but overcast and air -2 C all morning | frost stays |
| Dew at 6 AM, sunrise, light wind | beads shrink and are gone within about 1 to 3 hours; stays longer if grey and still |
| Rain falling | no dew; rain-on-glass takes over |
| Missing cloud and wind readings | at most half strength, log says why |
| Missing temperature or dew point | nothing drawn |

Also a backtest script (`devtools/`): pull the last year of hourly data for the configured location from Open-Meteo's archive, run the model, and report how many mornings it calls dew and frost and when, so the numbers can be sanity-checked against the climate (frost mornings should cluster in the cold months; dew on clear calm humid nights, mostly spring and autumn). Location comes from config only.

## Rules

- Python tabs, relative sizes, deterministic per seed, no GUI-thread blocking, wgpu/Quick pieces optional with a quiet fallback.
- Opt-in: nothing changes on a board that does not set `dew` or `ice`... except that `ice: auto` boards get the better model; say so in the changelog and keep the old function importable until Neal has seen it.
- Feature branch `feat/dew-and-frost`, merged straight into dev once tests are green; no PR (Neal's rule).
- Tests in `tests/ui/` for the model (the table above, Magnus point, hysteresis, replay from history, missing inputs). The model is Qt-free, like `frostglass.py`.
- Docs: where the glass weather options are documented, add what makes dew and frost, the inputs, and the debug flags.
- Any run on lev that takes the screen must restore the live board from its own script, and confirm it is on screen with a capture started inside a Terminal window (see `lev-board-crashes` notes).
- Send Neal clips, not only stills, of: dew building overnight, a frosty morning burning off, and the black-frost case showing nothing.

## Report

Model constants and where each came from, test results, the backtest numbers, lev timing (idle CPU with dew/frost on vs off), clip paths, and anything the live plugins did not provide so a key had to be added.
