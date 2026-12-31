# Value Sources

Some properties take a value source. A value source is the thing that gives the property its value. It can be one of three kinds:

| Kind | Example |
|------|---------|
| A key | `environment.temperature.temperature` |
| A number | `90` |
| An expression | `max(environment.temperature.temperature, today)` |

An expression is a small calculation. It can use keys, numbers, units, and the history of a key. The result updates when its keys update. An item that uses an expression looks the same as one that uses a key.

![Three expressions and what each works out to: the high of today, the change in three hours, the temperature this time tomorrow](../../_images/docs/expressions.webp)

## Where you can use an expression

| Property | Used for |
|--------|----------|
| `key:` on a `realtime` item | The value that the item shows. |
| `when:` on any item | Show the item only while the expression is true. See [Switch](/config/dashboard/switch.md). |
| `value:` of a gauge `markers:` entry | The place of the marker on the dial. |
| `from:` and `to:` of a gauge `fill:` | The two ends of the filled part of the dial. |
| `key:` of a `polar` clock, `direction:` and `speed:` of a `polar` rose or trail | The series that the plot draws. The expression is worked out at every sample time of its keys, so the plot gets a whole series, not one value. A time where a key has no value yet is left out. |

## Examples

<!-- panels:start -->

<!-- div:left-panel -->

The high and the low of today, on a dial.

Each marker takes an expression. The fill takes two. The item has no other change.

<!-- div:right-panel -->

```yaml
- type: realtime.gauge
  key: environment.temperature.temperature
  title: false
  display:
    arc: {weight: 5%}
    range: {min: 60, max: 110}
    fill:
      from: min(environment.temperature.temperature, today)
      to: max(environment.temperature.temperature, today)
      weight: 5%
      color: '#ff8a3d'
    markers:
      - value: min(environment.temperature.temperature, today)
        type: marker
        length: 12%
        color: '#4aa3ff'
      - value: max(environment.temperature.temperature, today)
        type: marker
        length: 12%
        color: '#ff5a4a'
    value-label: {position: below}
```

<!-- panels:end -->

<!-- panels:start -->

<!-- div:left-panel -->

An item that shows a calculation. `key:` takes an expression, so an item can show how much the pressure changed in the last three hours.

<!-- div:right-panel -->

```yaml
- type: realtime.text
  key: environment.pressure.pressure - at(environment.pressure.pressure, -3h)
  title: Pressure, 3 hours
  alignment: Center
```

<!-- panels:end -->

<!-- panels:start -->

<!-- div:left-panel -->

A value that picks between two keys. This shows the gust when the gust is more than 1.5 times the wind. Otherwise, it shows the wind.

<!-- div:right-panel -->

```yaml
- type: realtime.text
  key: >-
    environment.wind.speed.gust
    if environment.wind.speed.gust > environment.wind.speed.speed * 1.5
    else environment.wind.speed.speed
  title: Wind
  alignment: Center
```

<!-- panels:end -->

## Syntax

### <div class=mono>Operators</div>

| Kind | Operators |
|------|-----------|
| Arithmetic | `+` `-` `*` `/` and brackets `( )` |
| Comparison | `<` `<=` `>` `>=` `==` `!=` |
| Logic | `and` `or` `not` |
| Choice | `a if condition else b` |

### <div class=mono>Functions</div>

| Function | Result |
|----------|--------|
| `min(key, window)` | The lowest value of the key in the window. |
| `max(key, window)` | The highest value of the key in the window. |
| `avg(key, window)` | The average value of the key in the window. |
| `sum(key, window)` | A rate key added up over the window, as an amount: `sum(environment.precipitation.precipitation, 24h)` is the rain of the last day. Each reading counts for the time to the next one (at most 2 hours). |
| `event(key, gap)` | The amount of the latest event of a rate key, such as a rain event: it starts with the first measurable reading (over 0.01 mm/hr) after a dry stretch, and ends once the key has stayed dry for `gap`. It looks back 3 days and is 0 when it did not rain in them. `event(environment.precipitation.precipitation, 6h)` is the rain since the current or most recent storm began; 6 hours is the usual gauge rule. |
| `event_age(key, gap)` | How long ago that event began, as a time (`9.2 hr`, or minutes under an hour). Missing when it did not rain in the last 3 days. |
| `event_length(key, gap)` | How long that event lasted, from its first reading to its last wet one (or to now while it is still raining). Missing when it did not rain. |
| `until(time)` | How long until a timestamp key, an ISO time in quotes, or `next(Fri 18:00)`; negative once passed. Compared with a duration span: `until(parcel.eta) < 10m`. Counts in real seconds across a DST change. |
| `since(time)` | How long since that time; positive once passed. |
| `next(Fri 18:00)` | The next occurrence of a weekday and clock time in local wall-clock time; `next(18:00)` is daily. Skipped spring times move forward by the gap, repeated autumn times are their first occurrence. |
| `reading_age(key)` | How long ago the key was published, as a time (`20min`, or hours from an hour up). Missing before the first reading. |
| `at(key, offset)` | The value of the key at a time, counted from now. `-3h` is three hours ago. `3h` is three hours ahead. |
| `at(expression, offset)` | A calculation as it was, or will be, at that time: every key in it is read at the offset. `at(indoor.temperature.temperature - environment.temperature.temperature, -3h)` is the gap between inside and outside three hours ago. |
| `min(a, b, ...)` | The lowest of two or more values. |
| `max(a, b, ...)` | The highest of two or more values. |
| `avg(a, b, ...)` | The average of two or more values, such as the current values of several keys. `mean` is another name for `avg`. |
| `count(key, where=place)` | How many fresh readings the place has for the key. |
| `abs(x)` | The size of a number, without its sign. |
| `to(x, unit)` | `x` in that unit. `to(irradiance * 24m² * 3h, kWh)`. The unit is a word (`kWh`) or a string for a sign a word cannot hold (`to(a * b, 'ft²')`). It must measure what `x` does: a power does not become an energy. |
| `percentile(key, scope)` | Where the key's current value falls, 0 to 100, among the key's own history in that scope. See [History](#history). |
| `typical(key, scope)` | The median of that history, in the key's unit. |
| `p10(key, scope)`, `p90(key, scope)` | The 10th and 90th percentile of that history, in the key's unit. |
| `spread(key, scope)` | The gap from the 10th to the 90th percentile (`p90` minus `p10`), in the key's unit. |
| `anomaly(key, scope)` | The current value minus `typical`, in the key's unit (for a temperature, a change). |
| `basis(key, scope)` | How many samples the scope held, even below `min_samples`; `0` when there are none. |

Two names stand for the display property an expression belongs to rather than a key. `value` is that property's value, and `age` is how long it has been that value, a duration: `value == 1 and age > 10m`. They are used by status-light rules ([status lights](status-lights.md)); a computed key cannot contain them.

### <div class=mono>History</div>

The history functions compare a key with its own past, read from the [saved time-series store](../plugins.md#daily-totals-and-percentiles). They take a key and a scope:

| Scope | What it compares with |
|---|---|
| `season` | The same date, 15 days either side, in every stored year |
| `hour` | The same hour of day, over the last 30 days |
| `weekday-hour` | The same weekday and hour, over the last 52 weeks |

A scope is a bare word (`percentile(a.b, season)`) or a quoted string (`percentile(a.b, 'weekday-hour')`).

```yaml
- type: text
  text: Very warm
  when: 'percentile(environment.temperature.temperature, season) > 90'
- type: realtime.text
  key: anomaly(environment.temperature.temperature, season)
  title: Warmer than usual by
- type: realtime.bar
  key: environment.temperature.temperature
  display:
    range: {min: 40, max: 100}
    fill: {from: p10(environment.temperature.temperature, season), to: p90(environment.temperature.temperature, season), color: $info}
    pointer: {type: dot, color: $accent}
```

- Below `min_samples` the comparison functions return no value, never 0. The default is 14 samples; a call can change it, as in `percentile(a.b, season, min_samples=20)`. `basis()` always returns the count the scope held, so a board can show "learning" or "based on 41 days".
- Every expression that uses a history function also publishes the fewest samples its scopes held as the key of the expression with `.count` added, like a place aggregate.
- The results are unit-aware: a key stored in Celsius and a board in Fahrenheit agree, and `typical`, `p10`, `p90`, `spread` and `anomaly` come back in the key's unit (a change for a temperature).
- History reads the stored values of the key: a value missing from the store for the scope makes the result missing.

### <div class=mono>Places</div>

A place is a dotted name, such as `home.upstairs.bedroom`. A device says where it is with `where` in its own settings ([Govee](/config/plugins/Govee.md)). A device with no `where` uses its alias as its place.

`min`, `max`, `avg`, `mean` and `count` can take one key and a place. They then read every device at that place, and at every place inside it. `home.upstairs` includes `home.upstairs.bedroom` but not `home.upstairs2`.

```yaml
avg(indoor.temperature.temperature, where=home.upstairs)
avg(indoor.temperature.temperature@home.upstairs)   # the same
max(indoor.temperature.temperature, where=home.upstairs)
count(indoor.temperature.temperature, where=home.upstairs)
avg(indoor.temperature.temperature@home.upstairs.bedroom, indoor.temperature.temperature@home.basement)
```

- `where=` and `@place` mean the same. Use one place for each key. A key cannot have both `#device` and `@place`.
- A reading older than one hour is left out. `stale=2h` in the call changes the limit for that call: `avg(key, where=home.upstairs, stale=2h)`.
- If no device has a fresh reading, the result has no value, and `count` is 0.
- Every expression also publishes the number of readings it used, as the key of the expression with `.count` added. `count(...)` is the way to show it in a dashboard.

### <div class=mono>Combining sources</div>

A key with a source in front reads that source, not the one the dashboard prefers. This makes a high or a low that no one source reports: the highest of what two forecasts predict, or how far apart they are.

```yaml
vars:
  high: max(OpenMeteo:environment.temperature.high, PirateWeather:environment.temperature.high)
  disagree: PirateWeather:environment.temperature.high - OpenMeteo:environment.temperature.high
```

A source that does not have the key gives no value, so the result has no value. A key a source does report, such as a forecast's `.high`, stays an ordinary key.

### <div class=mono>Windows and offsets</div>

A window is the span of time that a function reads.

- `today` is from midnight to the next midnight, in your time zone. It includes the data that has been recorded and the forecast.
- `sofar` is `today` cut off at now: from midnight to this moment, so the forecast hours still to come are left out. Use it for a total so far, such as `sum(environment.precipitation.precipitation, sofar)`.
- `yesterday` is the day before `today`, from midnight to midnight.
- A duration, such as `24h`, is the last 24 hours. It ends now.

A duration is a number and one of these units: `ms`, `s`, `m` (minutes), `h`, `d`, `w`. Examples: `90s`, `3h`, `7d`.

A window or an offset can be the second argument of `min`, `max`, `avg`, or `at`. A duration can also multiply or divide a measurement (see [Rates and amounts](#rates-and-amounts)). It cannot be used in other places.

> [!NOTE]
> A window needs data over time. A source that gives only the current value has no history to read. `min(key, today)` then has no value.

### <div class=mono>Keys</div>

Write a key as you write it in `key:`. A key has at least two parts that are joined with a dot. A key can have a source before it (`OpenMeteo:environment.temperature.temperature`) and an identity after it (`indoor.temperature.temperature#bedroom`).

## Rates and amounts

`*` and `/` between two measurements follow their units.

| Expression | Result |
|------------|--------|
| `environment.precipitation.rate * 3h` | The rain that falls in 3 hours, as a length (`mm`). |
| `3h * environment.precipitation.rate` | The same. |
| `environment.precipitation.hourly / 3h` | A rate, in `mm/hr`. The rate is in the largest unit that holds the duration whole: `3h` gives per hour, `2d` gives per day, `90s` gives per second. |
| `environment.wind.speed.gust / environment.wind.speed.speed` | A plain number. Two measurements of the same kind divide to a ratio, whatever their units. |
| `a.b.length * a.b.width` | An area, in `m²`. |

Units that have no name of their own are shown in SI units (`m²`, `kg·m⁻³`). A result can go on to further `*` and `/`. A power of a unit goes up to three (`m³`).

A temperature reading does not multiply or divide. `20°C * 2` is not `40°C`, so the expression has an error.

Two temperature readings subtract to a **change**: `outdoor.temperature - indoor.temperature` is a number of degrees, not a temperature. A change converts by a factor (10 °C is 18 °F). A reading plus or minus a change is a reading, so `temperature - 5°F` takes 5 degrees off, in any unit. Two readings do not add (`20°C + 10°C` is not a temperature), but `avg(a, b)` of readings works.

Power times time is energy (`power.watts * 3h` in `kWh`), energy over time is power, and a length times a length is an area. Irradiance is power per area: `irradiance * 24m²` is a power, and `* 3h` more makes an energy. An answer comes in SI units (`J`, `W`); `to(…, kWh)` gives it in the unit you want.

## Periods

A connection can name a window with `period:` instead of an expression. `using:` says what to take from it: `max`, `min` or `avg` (`high`, `low` and `mean` are other names). The default is `max`.

```yaml
- type: realtime.text
  key: environment.temperature.temperature
  period: today
  using: max
```

A period is `today`, `yesterday` or a duration such as `3h`. When a loaded plugin reports that window itself, the item reads the plugin's key (today's `max` is `environment.temperature.high`). Otherwise the item reads the matching expression, `max(environment.temperature.temperature, today)`. The file keeps the key and the period as you wrote them.

`period` works with `where:`. It does not work on a key that is already an expression.

## Units in an expression

A number can have a unit. This is a unit literal. Next to `+`, `-` or a comparison it takes the unit of the other side. Next to `*` or `/` it stands for itself: `1.5kW * 3h` is 4.5 kWh, `24m²` is an area, and `600 W/m²` is an irradiance. A power or a slash may follow the unit (`m²`, `m^2`, `W/m²`, `kWh/day`); a single letter alone (`5 m`) is not a unit.

```yaml
- type: text
  text: Hot
  when: environment.temperature.temperature > 90°F
  geometry: {x: 5%, y: 5%, width: 40%, height: 40%}
- type: text
  text: Windy
  when: environment.wind.speed.speed >= 20 mph
  geometry: {x: 50%, y: 5%, width: 40%, height: 40%}
- type: text
  text: Wet
  when: environment.precipitation.precipitation > 0.1 in/hr
  geometry: {x: 5%, y: 50%, width: 40%, height: 40%}
```

A unit literal takes its meaning from the value next to it. LevityDash converts the number to the unit of the data. `90°F` works when the data is in °C. The comparison is correct in both cases.

<div class="indent">

#### <div class=mono>What you can write</div>

- A degree sign and a unit: `90°F`, `32°C`.
- A word or an abbreviation: `30 mph`, `1013 hPa`, `5 mm`.
- A rate: `0.1 in/hr`, `3 mm/hr`.
- A percentage: `55%`.

A space between the number and the unit is optional.

#### <div class=mono>What you cannot write</div>

- A unit of one letter. `5 m` is not read as metres. Use `5 mm`, `5 cm`, or another unit with at least two letters.
- A span of time. `3h` is a duration. A duration is for a window or an offset, or it multiplies or divides a measurement.

#### <div class=mono>Units must match</div>

A unit must measure the same thing as the data. `90°F` and a wind speed do not match. The expression then has an error.

A rate keeps its time. Write `0.1 in/hr`, not `0.1 in`. A plain `in` is a length, so it converts as a distance (to miles, for example), not as a rate.

#### <div class=mono>A bare number next to a measurement</div>

A bare number next to a measurement with `+`, `-`, or a comparison is an error. LevityDash does not know the unit of the number. Is the `5` in `temperature - 5` Celsius or Fahrenheit? Write the unit: `temperature - 5°F`.

A comparison with `0` is the one exception for a measure that starts at zero. `rain > 0` is allowed. A temperature is not an exception, because 0°C is not 0°F.

You can always multiply or divide a measurement by a bare number: `wind * 1.5`. A reading that has no unit at all, such as
an air quality index, can be compared with a bare number: `environment.airQuality.index <= 50`.

</div>

## When there is no data

- An expression that reads a key with no value has no value. It does not become `0`.
- An item with no value shows `•••`.
- In `when:`, no value counts as false.
- A choice (`a if c else b`) reads only the branch it takes. The other branch can be missing.
- A division by zero has no value.

## When an expression is wrong

LevityDash reads the expression when the dashboard loads. A mistake in the syntax, an unknown function, or an unknown name is an error. The error says what is wrong. The item does not get a value. For `when:`, the item counts as false.

An error that depends on the values, such as a bare number next to a measurement, shows when the expression runs.

> [!NOTE]
> An expression is not Python. LevityDash reads it with its own limited reader. It cannot run code, call other functions, or read files.
