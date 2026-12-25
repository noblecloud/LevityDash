# Build your first dashboard

A dashboard is one text file that ends in `.levity`. You write what you want to see. LevityDash draws it. This page builds one in five steps. You need no account and no sensor: the weather comes from [Open-Meteo](https://open-meteo.com/) for the location in your settings.

## Before you start

1. [Install LevityDash](/installing.md).
2. Make a file named `first.levity`. A good place is the `saves/dashboards` folder of your settings folder:
   - macOS: `~/Library/Application Support/LevityDash/saves/dashboards/`
   - Linux: `~/.config/LevityDash/saves/dashboards/`
3. Open it: `poetry run LevityDash --dashboard path/to/first.levity`, or **File > Open** in the app. To show it every time, choose **File > Set Default**. See [Opening a dashboard](/config/dashboard/opening.md).

So that you see each change when you save, turn on [live reload](/development/live-reload.md) in `config.toml`, then start LevityDash again:

```toml
[Display]
live-reload = true
```

Each step below is the whole file. Replace what you have and save. The finished files are in [`docs/examples/first/`](https://github.com/noblecloud/LevityDash/tree/docs/docs/examples/first).

## 1. A clock and a temperature

The file is a list of items. Here there is one `stack`, which places its items for you, one above the other. Inside it are a `clock` and a `realtime.text`. The `key` says which reading to show. `%-I:%M` is hours and minutes.

```yaml
# Step 1: a clock above a temperature. A stack places its items for you.
- type: stack
  direction: vertical
  padding: 6%
  items:
  - type: clock
    items:
    - format: '%-I:%M'
      format-hint: '00:00'
  - type: realtime.text
    key: environment.temperature.temperature
    title: false
```

![A large white clock reading 1:00 above a large temperature of 58 degrees on black](../_images/docs/first-step-1.webp)


## 2. Put things where you want them

A `group` does not place its items. Each one gets a `geometry`: where its left and top edges are, and how wide and tall it is, as percentages of the group. So the board keeps its shape on any screen. A `text` item is a label of your own.

```yaml
# Step 2: place every item by hand with geometry.
- type: group
  items:
  - type: clock
    geometry: {x: 4%, y: 14%, width: 56%, height: 72%}
    items:
    - format: '%-I:%M'
      format-hint: '00:00'
  - type: text
    text: Outside
    geometry: {x: 64%, y: 25%, width: 32%, height: 13%}
  - type: realtime.text
    key: environment.temperature.temperature
    title: false
    geometry: {x: 64%, y: 40%, width: 32%, height: 34%}
```

![The clock on the left, the word Outside above 58 degrees on the right](../_images/docs/first-step-2.webp)


## 3. Add a graph

A `graph` draws a reading over time. `timeframe` is how much time it shows: one day, starting three hours ago. A `figure` is a set of lines that share a scale. Under it, each key is one line. The graph goes across the bottom, so the other items move up.

```yaml
# Step 3: a graph of the next day across the width.
- type: group
  items:
  - type: clock
    geometry: {x: 4%, y: 3%, width: 56%, height: 52%}
    items:
    - format: '%-I:%M'
      format-hint: '00:00'
  - type: text
    text: Outside
    geometry: {x: 64%, y: 9%, width: 32%, height: 10%}
  - type: realtime.text
    key: environment.temperature.temperature
    title: false
    geometry: {x: 64%, y: 20%, width: 32%, height: 31%}
  - type: graph
    geometry: {x: 0%, y: 58%, width: 100%, height: 42%}
    timeframe: {hours: 24, lookback: {hours: 3}}
    annotations:
      dayLabels: {enabled: false}
    figures:
    - figure: temperature
      margins: {top: 10%, bottom: 24%}
      environment.temperature.temperature:
        plot: {type: plot, gradient: TemperatureGradient, weight: 1.5}
```

![Clock and temperature above a wide graph of the temperature for the next day](../_images/docs/first-step-3.webp)


## 4. Colour it in

A [theme](/config/dashboard/themes.md) is a set of named colours and fonts. A dashboard uses the names, such as `$accent` and `$muted`, so a new theme recolours all of it. To add one, the file becomes a mapping: `theme`, `background`, and the items under `items`. `background: sky` follows the sun, from deep blue at night to orange at dusk.

```yaml
# Step 4: a theme for the colours and fonts, and a sky behind everything.
theme:
  extends: dusk
  fonts:
    display: Nunito
background: sky
items:
- type: group
  items:
  - type: clock
    geometry: {x: 4%, y: 3%, width: 56%, height: 52%}
    items:
    - format: '%-I:%M'
      format-hint: '00:00'
      color: $text
  - type: text
    text: Outside
    font: $display
    color: $muted
    geometry: {x: 64%, y: 9%, width: 32%, height: 10%}
  - type: realtime.text
    key: environment.temperature.temperature
    title: false
    geometry: {x: 64%, y: 20%, width: 32%, height: 31%}
    display:
      valueLabel: {color: $accent}
  - type: graph
    geometry: {x: 0%, y: 58%, width: 100%, height: 42%}
    timeframe: {hours: 24, lookback: {hours: 3}}
    annotations:
      dayLabels: {enabled: false}
    figures:
    - figure: temperature
      margins: {top: 10%, bottom: 24%}
      environment.temperature.temperature:
        plot: {type: plot, gradient: TemperatureGradient, weight: 1.5, fill: {opacity: 0.3}}
```

![The same board at sunset on a purple sky, with an orange temperature](../_images/docs/first-step-4.webp)


## 5. Make it think

A `key` can be an [expression](/config/dashboard/expressions.md): `max($temp, today)` is the warmest it gets today, and `at($temp, 24h)` is the temperature this time tomorrow. `$temp` is a [variable](/config/dashboard/variables.md), written once under `vars`. `when:` shows an item only while something is true, and the row closes up when it is not.

```yaml
# Step 5: the finished board. Expressions work out today's high and low,
# and `when:` shows tomorrow only when it will be clearly warmer.
theme:
  extends: dusk
  fonts:
    display: Nunito
vars:
  temp: environment.temperature.temperature
background: sky
items:
- type: group
  items:
  - type: clock
    geometry: {x: 3%, y: 3%, width: 52%, height: 42%}
    items:
    - format: '%-I:%M'
      format-hint: '00:00'
      color: $text
      weight: ExtraBold
  - type: realtime.text
    key: $temp
    title: false
    geometry: {x: 58%, y: 3%, width: 39%, height: 42%}
    display:
      weight: ExtraBold
      valueLabel: {color: $accent}

  # One row of readings. A stack shares the room between the ones that show.
  - type: stack
    direction: horizontal
    geometry: {x: 2%, y: 49%, width: 96%, height: 19%}
    shared:
      title: {height: 38%, color: $muted, matchingGroup: {group: global.title, matchAll: true}}
      display:
        precision: 0
        weight: Bold
        valueLabel: {matchingGroup: {group: global.value, matchAll: true}}
    items:
    - {type: realtime.text, key: 'max($temp, today)', title: {text: High}}
    - {type: realtime.text, key: 'min($temp, today)', title: {text: Low}}
    - {type: realtime.text, key: environment.wind.speed.speed, title: {text: Wind}, display: {unitPosition: baseline}}
    - type: realtime.text
      key: at($temp, 24h)
      when: at($temp, 24h) > $temp + 5°F
      title: {text: Warmer tomorrow}
      display:
        valueLabel: {color: $accent}

  - type: graph
    geometry: {x: 0%, y: 70%, width: 100%, height: 30%}
    timeframe: {hours: 24, lookback: {hours: 3}}
    annotations:
      dayLabels: {enabled: false}
    figures:
    - figure: temperature
      margins: {top: 8%, bottom: 28%}
      $temp:
        plot: {type: plot, gradient: TemperatureGradient, weight: 1.6, fill: {opacity: 0.3}}
```

![A finished board at sunset: big clock, orange temperature, a row of High, Low, Wind and Warmer tomorrow, and a filled temperature graph](../_images/docs/first-step-5.webp)


## Where to go next

- [Dashboard reference](/config/dashboard/reference.md): every item and every setting.
- [Presets](/config/dashboard/presets.md): ready-made items such as a gauge, a week table or a metric tile.
- [Themes](/config/dashboard/themes.md), [switch](/config/dashboard/switch.md) and [layout](/config/dashboard/layout.md).
