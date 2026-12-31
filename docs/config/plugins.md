# Plugin Configuration

## The Basics <!-- {docsify-ignore} -->
Plugin config files are TOML (older `.ini` files are converted on first start; see [Application Configuration](/config/config.md)). The main config file, `plugins.toml` is located in the `plugins` directory of your config folder.

Every plugin has an optional `defaultFor` parameter that is used to give the plugin priority when choosing where to pull data for display. It is currently a space separated list of strings and the stings can be any part of a key.

```toml
# Any key with temperature or wind
defaultFor = "temperature wind"

# All indoor keys
defaultFor = "indoor"

# Only indoor temperatures
defaultFor = "indoor.temperature"
```

### Which source wins

When several plugins publish the same key, a display shows the first of these that applies:

1. A plugin whose `defaultFor` names part of the key (the highest `priority` among them).
2. The plugin with the highest `priority`, counting only sources that are still reporting.
3. A source that has gone quiet (see `maxAge`), only if nothing else has the key.

`priority` is a number; higher wins, and the number of `defaultFor` entries only breaks ties. Built-in values: WeatherFlow 20 (your own station), PirateWeather and OpenMeteo 10, anything else 0, OpenWeatherMap -10 (last resort; its free tier was the least accurate). Set your own in the plugin's section:

```toml
[plugin]
priority = 15
```

`maxAge` is how many minutes a live reading may go without an update before the plugin stops being preferred for that key; `0` turns it off. WeatherFlow defaults to 30, so when a station's sensor dies (only the base still reports pressure, say) the other keys come from PirateWeather or OpenMeteo while the pressure stays the station's. A reading from a source with no `maxAge` is never treated as old.

```toml
[plugin]
maxAge = 15
```

A single item can still pin a source with `Source:key`, for example `OpenMeteo:environment.temperature.temperature`.

## Individual Plugin Config <!-- {docsify-ignore} -->
Each plugin can have its own config file of the same name or a `config.toml` file within a folder of the same name

```treeview
{config_dir}/
`-- config.toml
`-- plugins/
	|-- plugins.toml
	|-- WeatherFlow.toml
	|-- OpenMeteo.toml
	`-- Govee/
			`-- config.toml
```

---

## Astronomy

The sun, from the clock and the `[Location]` section of your [config](/config/app.md). It needs no network and no key. It publishes keys for a sun-arc dial and the moon:

- `astronomy.sun.hour`: the local hour of day as a decimal, so 15.5 is 15:30.
- `astronomy.sun.remaining`: minutes of daylight left today. It is `0` at night.
- `astronomy.sun.progress`: the share of today's daylight that has passed, 0 to 100.
- `astronomy.moon.phase`: the name of the moon's phase, such as `Waxing gibbous`.
- `astronomy.moon.lit`: how much of the moon is lit, in percent.

The plugin is on by default. To turn it off, set `enabled = false` in `CONFIG_DIR/plugins/Astronomy.toml`. A scenario that defines one of these keys wins over the plugin.

## Lost connections

REST plugins retry a failed request. The UDP listener and the WeatherFlow websocket also reconnect after a drop. They wait a little longer after each failed try, from 2 seconds up to 5 minutes, and then reconnect on their own. You do not need to restart the app.

## Saved history

LevityDash keeps what it pulls, so a restart does not empty the graphs and a display that boots before its wifi still shows the last forecast. The default is **InfluxDB 3 Core**, a time-series database that the supervisor (`LevityDash-run`) starts next to the app as a plain process (no container) and keeps running. QuestDB is the drop-in alternative, and a SQLite file is the fallback when no server can be reached, so the display never waits on a database.

What is kept, all in one table keyed by plugin, stream and key:

- **The log** of every plugin that has one (WeatherFlow and Govee), about once a minute. The last two days (`restore`) are read back when the plugins start, so graphs are not empty while the plugins warm up.
- **Snapshots** of every other plugin's current values (aircraft, host vitals and so on), every few minutes.
- **The past hours of every forecast** (hourly, daily and minutely endpoints), per key, as each fetch arrives. A plugin with neither a log nor a snapshot (OpenMeteo) would otherwise keep nothing per key, and its graphs would start empty after a restart. An hour still ahead is not kept: history is what happened, not what was predicted.
- **Responses**: the body of each REST response (forecasts, ...) as fetched, once every 15 minutes per endpoint. If a forecast cannot be fetched after a start, the stored one is used until a fetch succeeds.
- Only the log goes back into a plugin. The current value of a key is not restored, so a value that is hours old never looks fresh. A restored value keeps the time it was recorded, and shows in your current unit settings.
- A graph or a polar plot fills its window from the stored snapshots and past forecast rows when it connects, on a worker thread, so the past is there on the first paint and a slow database never holds up the launch. The log is not read twice: it is restored into the plugin itself, and the restore tells the graph the key has arrived.

```toml
[History]
backend = "influxdb"    # influxdb, questdb or sqlite
retention = 30          # days to keep rows
restore = 2             # days read back at start-up
raw = true              # keep fetched responses
```

Every key is optional.

| Key | Default | |
| --- | --- | --- |
| `enabled` | `true` | `false` keeps nothing |
| `backend` | `influxdb` | `influxdb`, `questdb` or `sqlite` |
| `fallback` | `sqlite` | what to use when the server cannot be reached at start (`none` runs without history) |
| `host`, `port` | `localhost`, 8181 (InfluxDB) or 9000 (QuestDB) | where the server is; the supervisor only starts one that is on this machine |
| `database` | `levitydash` | InfluxDB database name |
| `token` | none | bearer token for a server you run with auth; the supervisor does not start a server for you then |
| `username`, `password` | none | QuestDB basic auth |
| `path` | the cache folder's `history.sqlite3` | the SQLite file |
| `retention` | `30` | days a row is kept (InfluxDB sets it on the database; QuestDB drops whole days; SQLite deletes rows) |
| `restore` | `2` | days read back into the plugins at start |
| `raw`, `raw-every` | `true`, `15` | keep fetched responses, at most one per endpoint per this many minutes |
| `snapshots`, `snapshot-every` | `true`, `5` | snapshots of plugins without a log, minutes apart |

### Daily totals and percentiles

The stored history answers two queries, with the same answer from InfluxDB, QuestDB and SQLite:

- `aggregate(key, bucket, fn, start, end, tz)` returns a bucketed series as `(bucket start, value)`. `bucket` is `1h`, `1d` or `1w` (weeks start on Monday local midnight); `fn` is `sum`, `avg`, `min`, `max`, `count` or `last`. Day and week edges follow the configured time zone (`[Location] timezone`), so the spring and autumn clock-change days have 23 and 25 hours. A bucket with no samples is absent, never 0; a stored 0 is a bucket. `count` counts samples (including a non-numeric one); the numeric functions skip non-numeric samples.
- A rate key's `sum` is an amount, following the `sum()` rule of [expressions](dashboard/expressions.md#rates-and-amounts): each reading counts for the time to the next one, at most two hours. Rain stored in mm/hr sums to mm (or inches when `[Units] precipitation = "inch"`), and power summed over a day becomes energy. Values come back in the key's own preferred unit as measurements; `count` is a whole number. A key may be written with a source (`OpenMeteo:…`) or an `#identity`.
- `quantiles(key, scope, probs)` returns the values at those percentiles and the number of samples the scope held: `season` (the same time of year, 15 days either side, in every stored year), `hour` (the same hour of day over the last 30 days) or `weekday-hour` (the same weekday and hour over the last 52 weeks). `days`, `weeks` and `seasonDays` can narrow the scopes; a caller decides whether the count is enough.
- `rank(key, scope, value)` says where one value falls (0 to 100) among that scope's samples, and how many samples it held. The [expressions](dashboard/expressions.md#history) `percentile(key, scope)` uses it, and `typical`, `p10`, `p90`, `spread`, `anomaly` and `basis` use `quantiles`.
- Completed buckets are cached per key and day, so a refresh of a 365-day series only reads the current day (and any day not seen before). `aggregateInBackground` runs the same query on a worker thread and returns a future, so a slow database never blocks the board.

The query lives in `lib/history/base.py` and the three backends; `lib/plugins/history.py` exposes `aggregate`, `aggregateInBackground`, `quantiles` and `rank` with the plugin's units and cache.

### Running the database

Install it once on the machine that runs the display: `brew install influxdb3-core` (or download it from influxdata.com and set `binary` under `[History]`). `LevityDash-run` then starts it before the backend and the frontend, on `127.0.0.1:8181` without auth (nothing else can reach it, and its usage upload to InfluxData is switched off), keeps it up and stops it last. A file change restarts the app, never the database. The data is in the app's data folder under `history/influxdb`. Without the supervisor, run `influxdb3 serve --node-id levitydash --object-store file --data-dir DIR` yourself, or `LevityDash-run --no-history` to leave it alone.

InfluxDB 3 Core limits how much one query may read (about 72 hours of data; a quiet database reaches further). The default `restore` of two days is inside it. Its free at-home Enterprise licence lifts the limit.

To use QuestDB instead: `backend = "questdb"`, and either start it yourself or give `command` (a command that runs QuestDB in the foreground) so the supervisor keeps it up. The server's tables are made on first use.

The environment overrides the file: `LEVITYDASH_HISTORY=off`, `LEVITYDASH_HISTORY_BACKEND=sqlite|influxdb|questdb`, `LEVITYDASH_HISTORY_DB=/path/file.sqlite3` (SQLite at that path). If the database cannot be reached, the app logs it once, and keeps its history in the SQLite file for that run; restart the app after fixing the server to go back to it.

---


[wf](plugins/WeatherFlow.md ':include')

---

[om](plugins/OpenMeteo.md ':include')

---

[pw](plugins/PirateWeather.md ':include')

---

[gov](plugins/Govee.md ':include')

---

[owm](plugins/OpenWeatherMap.md ':include')

---

[json](plugins/JSON.md ':include')
