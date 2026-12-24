# Gallery

Dashboards to copy, take apart and change. None of them needs an account: the weather comes from Open-Meteo for the location in your settings. The pictures use a week of recorded weather.

To use one, save its file in the `saves/dashboards` folder of your settings folder and open it with **File > Open**, or run `poetry run LevityDash --dashboard path/to/file.levity`. If you want to make one from nothing, start with [Build your first dashboard](/about/dashboards.md).

## Home

![The home board at sunset: clock, temperature and daylight on top, two days of weather with two rooms beside it, and a row of cards](_images/examples/home-sunset.webp)

The board LevityDash is built on, and the one that runs all day. The top row reads from across the room: time, temperature, daylight left. The middle shows two days of weather, with two rooms next to it. The cards at the bottom slide past one at a time, and a card with nothing to say (radar on a dry day) stays away. The background is the sky outside.

It uses two Govee Bluetooth thermometers for the rooms and the Aircraft plugin for the planes. Without them, take the version for a fresh install, which needs only the forecast.

[Look at the file](https://github.com/noblecloud/LevityDash/blob/docs/src/LevityDash/devtools/design-seed/saves/dashboards/default.levity) · [Raw, to save](https://raw.githubusercontent.com/noblecloud/LevityDash/docs/src/LevityDash/devtools/design-seed/saves/dashboards/default.levity) · [The version without sensors](https://github.com/noblecloud/LevityDash/blob/docs/src/LevityDash/resources/example-config/templates/dashboards/OpenMeteo.levity)

<div class="shots shots-3">

![At noon the sky is blue](_images/examples/home-noon.webp)
![At night the stars are out](_images/examples/home-night.webp)
![In the rain the sky is grey](_images/examples/home-rain.webp)

</div>

## Workbench

![A dark board of rounded panels: processor, memory, disk, core temperature, network and busiest programs, with the weather on the right](_images/examples/workbench.webp)

A second monitor for a desk: the computer on the left, the world outside on the right. It also needs the Host plugin, which reads the computer LevityDash runs on. Turn it on with `enabled = true` in `plugins/Host.toml`.

[Look at the file](https://github.com/noblecloud/LevityDash/blob/docs/docs/examples/workbench.levity) · [Raw, to save](https://raw.githubusercontent.com/noblecloud/LevityDash/docs/docs/examples/workbench.levity)

## Seven Days

![The week ahead on a cream background: today on the left, then one row a day with sky, rain, low, a coloured bar and high](_images/examples/seven-days.webp)

The week as a poster, in the light `paper` theme. Each day is one row, and all seven bars share one scale, so you see the cold arrive on Friday before you read a number.

[Look at the file](https://github.com/noblecloud/LevityDash/blob/docs/docs/examples/seven-days.levity) · [Raw, to save](https://raw.githubusercontent.com/noblecloud/LevityDash/docs/docs/examples/seven-days.levity)

## Hallway

<div class="shots shots-3">

![Take an umbrella, in blue](_images/examples/hallway-rain.webp)
![Sunglasses, in amber](_images/examples/hallway-sun.webp)
![Snow today, in blue-violet](_images/examples/hallway-snow.webp)

</div>

A monitor on its side by the front door. It answers one question: what do I need before I go out? The card in the middle finds the answer in the forecast.

[Look at the file](https://github.com/noblecloud/LevityDash/blob/docs/docs/examples/hallway.levity) · [Raw, to save](https://raw.githubusercontent.com/noblecloud/LevityDash/docs/docs/examples/hallway.levity)

## Little Screen

![2:00 and 59 degrees in large numbers above five small cards and the next twelve hours](_images/examples/little-screen.webp)

For a 7 inch Raspberry Pi touchscreen (800 x 480) on a shelf. The time and temperature read from across the kitchen; the cards are for when you stand in front of it.

[Look at the file](https://github.com/noblecloud/LevityDash/blob/docs/docs/examples/little-screen.levity) · [Raw, to save](https://raw.githubusercontent.com/noblecloud/LevityDash/docs/docs/examples/little-screen.levity)

## Rain or Shine

<div class="shots">

![1.50 inches of rain today, in letters made of water, over the hourly rain](_images/examples/rain-or-shine-rain.webp)
![0.4 inches of snow, in letters made of snow](_images/examples/rain-or-shine-snow.webp)
![Gusts of 29 miles an hour, in letters made of wind](_images/examples/rain-or-shine-wind.webp)
![3.5 hours of light left on a clear day](_images/examples/rain-or-shine-sun.webp)

</div>

One card that shows whatever matters now: snow, rain, a strong wind, the daylight left or the cold tonight. A [switch](/config/dashboard/switch.md) picks the first one that is true. Use it on a small screen of its own, or copy the switch into a corner of a bigger board.

[Look at the file](https://github.com/noblecloud/LevityDash/blob/docs/docs/examples/rain-or-shine.levity) · [Raw, to save](https://raw.githubusercontent.com/noblecloud/LevityDash/docs/docs/examples/rain-or-shine.levity)

## With sensors, or with a plan

These need more than a weather forecast. The first two use a Bluetooth thermometer for some of their numbers, and show [text made of moss and neon](/config/dashboard/text-effects.md). The last four run on made-up data. They show what a dashboard can look like when it is not about weather.

<div class="shots">

[![Greenhouse: a terrarium at night, humidity written in moss](_images/examples/greenhouse.webp)](https://github.com/noblecloud/LevityDash/blob/docs/docs/design-references/dashboards/greenhouse.levity ':ignore')
[![Neon Night: an amber neon clock under a dark sky](_images/examples/neon-night.webp)](https://github.com/noblecloud/LevityDash/blob/docs/docs/design-references/dashboards/neon-night.levity ':ignore')
[![Grid: solar, battery and car in a home](_images/examples/showcase-grid.webp)](https://github.com/noblecloud/LevityDash/blob/docs/docs/design-references/showcase/grid.levity ':ignore')
[![Grow: a greenhouse as a printed almanac](_images/examples/showcase-grow.webp)](https://github.com/noblecloud/LevityDash/blob/docs/docs/design-references/showcase/grow.levity ':ignore')
[![Rack: a home server in dot-matrix green](_images/examples/showcase-rack.webp)](https://github.com/noblecloud/LevityDash/blob/docs/docs/design-references/showcase/rack.levity ':ignore')
[![Tide: sea level, wind and swell](_images/examples/showcase-tide.webp)](https://github.com/noblecloud/LevityDash/blob/docs/docs/design-references/showcase/tide.levity ':ignore')

</div>
