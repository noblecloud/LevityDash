# Gallery

Dashboards to copy, take apart and change. The first six need no account and no sensors: the weather comes from Open-Meteo for the location in your settings. The pictures use a week of recorded weather.

To use one, save its file in the `saves/dashboards` folder of your settings folder and open it with **File > Open**, or run `poetry run LevityDash --dashboard path/to/file.levity`. If you want to make one from nothing, start with [Build your first dashboard](/about/dashboards.md).

## Big Sky

![A large 51 degrees over a purple evening sky, with a yellow temperature line across the lower half](_images/examples/big-sky-sunset.webp)

The temperature, the day and the next day and a half in one line. The background is the sky outside: blue at noon, purple at sunset, stars at night, grey under cloud.

[Look at the file](https://github.com/noblecloud/LevityDash/blob/main/docs/examples/big-sky.levity) · [Raw, to save](https://raw.githubusercontent.com/noblecloud/LevityDash/main/docs/examples/big-sky.levity)

<div class="shots">

![At noon the sky is blue](_images/examples/big-sky-noon.webp)
![At night the stars are out](_images/examples/big-sky-night.webp)
![Under cloud the sky is grey](_images/examples/big-sky-rain.webp)
![After snow, a clear cold night](_images/examples/big-sky-snow.webp)

</div>

## Rain or Shine

![1.62 inches of rain since midnight, in letters made of water, next to the clock and the temperature](_images/examples/rain-or-shine-rain.webp)

The left half changes with the weather. It shows the snow on the ground, the rain since midnight, a strong wind, the daylight left or how cold the night gets. A [switch](/config/dashboard/switch.md) picks the first one that is true.

[Look at the file](https://github.com/noblecloud/LevityDash/blob/main/docs/examples/rain-or-shine.levity) · [Raw, to save](https://raw.githubusercontent.com/noblecloud/LevityDash/main/docs/examples/rain-or-shine.levity)

<div class="shots">

![Hours of light left on a clear day](_images/examples/rain-or-shine-sun.webp)
![A strong wind, with a compass](_images/examples/rain-or-shine-wind.webp)
![Snow on the ground, in letters made of snow](_images/examples/rain-or-shine-snow.webp)
![The coldest hour of the night](_images/examples/rain-or-shine-night.webp)

</div>

## Seven Days

![The week ahead on a cream background: seven columns with day, sky, high, a coloured bar, low and rain](_images/examples/seven-days.webp)

The week as a poster, in the light `paper` theme. All seven bars share one scale, so you see the cold arrive on Friday before you read a number.

[Look at the file](https://github.com/noblecloud/LevityDash/blob/main/docs/examples/seven-days.levity) · [Raw, to save](https://raw.githubusercontent.com/noblecloud/LevityDash/main/docs/examples/seven-days.levity)

## Hallway

<div class="shots shots-3">

![Take an umbrella, in blue](_images/examples/hallway-rain.webp)
![Sunglasses, in amber](_images/examples/hallway-sun.webp)
![Snow today, in blue-violet](_images/examples/hallway-snow.webp)

</div>

A monitor on its side by the front door. It answers one question: what do I need before I go out? The card in the middle finds the answer in the forecast.

[Look at the file](https://github.com/noblecloud/LevityDash/blob/main/docs/examples/hallway.levity) · [Raw, to save](https://raw.githubusercontent.com/noblecloud/LevityDash/main/docs/examples/hallway.levity)

## Little Screen

![1:00 in huge white numbers above 58 degrees, a sun and the next twelve hours](_images/examples/little-screen.webp)

For a 7 inch Raspberry Pi touchscreen (800 x 480) on a shelf. Four things, large enough to read from across the kitchen.

[Look at the file](https://github.com/noblecloud/LevityDash/blob/main/docs/examples/little-screen.levity) · [Raw, to save](https://raw.githubusercontent.com/noblecloud/LevityDash/main/docs/examples/little-screen.levity)

## Workbench

![A dark board of rounded panels: processor, memory, disk, core temperature, network and busiest programs, with the weather on the right](_images/examples/workbench.webp)

A second monitor for a desk: the computer on the left, the world outside on the right. It also needs the Host plugin, which reads the computer LevityDash runs on. Turn it on with `enabled = true` in `plugins/Host.toml`.

[Look at the file](https://github.com/noblecloud/LevityDash/blob/main/docs/examples/workbench.levity) · [Raw, to save](https://raw.githubusercontent.com/noblecloud/LevityDash/main/docs/examples/workbench.levity)

## With sensors, or with a plan

These need more than a weather forecast. The first three use a Bluetooth thermometer for some of their numbers, and show [text made of water, moss, snow and neon](/config/dashboard/text-effects.md). The last four run on made-up data. They show what a dashboard can look like when it is not about weather.

<div class="shots">

[![Elements: water, wind and moss letters on a grey sky](_images/examples/elements.webp)](https://github.com/noblecloud/LevityDash/blob/main/docs/design-references/dashboards/elements.levity ':ignore')
[![Greenhouse: a terrarium at night, humidity written in moss](_images/examples/greenhouse.webp)](https://github.com/noblecloud/LevityDash/blob/main/docs/design-references/dashboards/greenhouse.levity ':ignore')
[![Neon Night: an amber neon clock under a dark sky](_images/examples/neon-night.webp)](https://github.com/noblecloud/LevityDash/blob/main/docs/design-references/dashboards/neon-night.levity ':ignore')
[![Grid: solar, battery and car in a home](_images/examples/showcase-grid.webp)](https://github.com/noblecloud/LevityDash/blob/main/docs/design-references/showcase/grid.levity ':ignore')
[![Grow: a greenhouse as a printed almanac](_images/examples/showcase-grow.webp)](https://github.com/noblecloud/LevityDash/blob/main/docs/design-references/showcase/grow.levity ':ignore')
[![Rack: a home server in dot-matrix green](_images/examples/showcase-rack.webp)](https://github.com/noblecloud/LevityDash/blob/main/docs/design-references/showcase/rack.levity ':ignore')
[![Tide: sea level, wind and swell](_images/examples/showcase-tide.webp)](https://github.com/noblecloud/LevityDash/blob/main/docs/design-references/showcase/tide.levity ':ignore')

</div>
