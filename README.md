<div>
	<p align="center">
   <img src="docs/_images/favicons/android-chrome-192x192.png" alt="Logo">
  </p>
	<h1 align="center" color="505050">
		<strong><b>LevityDash</b></strong>
	</h1>
  <p align="center">
  	A lightweight, desktop native, multi-source dashboard for macOS, Windows and Linux
  </p>

<img alt="The home board at sunset: clock, temperature and daylight on top, two days of weather with two rooms beside it, and a row of cards" src="docs/_images/examples/home-sunset.webp">

<p align="center">
	<img alt="Rain or Shine, showing snow" src="docs/_images/examples/rain-or-shine-snow.webp" width="32%">
	<img alt="Seven Days" src="docs/_images/examples/seven-days.webp" width="32%">
	<img alt="Workbench" src="docs/_images/examples/workbench.webp" width="32%">
</p>
<p align="center">More, with their files, in the <a href="docs/gallery.md">gallery</a>.</p>

</div>

LevityDash aims to be a lightweight, desktop native, multi-source dashboard without a required web frontend that is fun and easy to use. The current frontend is built on PySide6/Qt 6. A key goal of this project is to support multiple frontends and platforms, including embedded — the backend/frontend process split that enables this is actively in progress (see the [roadmap](docs/roadmap.md)).

*Note: This project is in beta – it works and is used daily, but expect rough edges.*

<p align="right">
<img src="https://img.shields.io/badge/license-GPLv3-blueviolet">
<img src="https://img.shields.io/badge/Python-3.13–3.14-blueviolet">
<img src="https://img.shields.io/badge/Qt-6-blueviolet">
<img src="https://img.shields.io/badge/aiohttp-3.14-blueviolet">

</p>

# Getting Started

## Requirements

- Python 3.13 – 3.14 (3.14 recommended — it's noticeably faster)
- [Poetry](https://python-poetry.org) for installing from source

## Install

> **Note:** The package on PyPI is an old 0.1.x release from the PySide2 era. Until 0.2.0 ships, install from source.

```bash
git clone https://github.com/noblecloud/LevityDash.git
cd LevityDash
poetry install --without dev
```

The `dev` dependency group expects a sibling checkout of the UnitCorn repo (`../unitcorn`), for library development; `--without dev` skips it and uses the released unitcorn from PyPI.

## Running

```bash
poetry run LevityDash              # or: poetry run python -m LevityDash
```

To start over with a fresh configuration, use `poetry run LevityDash-reset-config`.

PySide6 ships prebuilt ARM64 wheels (macOS universal2 and, in recent releases, Linux aarch64), so a 64-bit OS such as Raspberry Pi OS 64-bit installs like any other platform. 32-bit ARM is not supported by Qt 6.

See the [documentation site](https://levitydash.app) for configuration, plugin setup, and troubleshooting.

# Current Features

## Backend

- Plugin system for adding new sources
- Scheduling API pulls
- Data/key maps for automatically parsing ingested data
- Unit library for automatic localization/conversion
- Conditional value updates. i.e. if wind speed is zero do not log the wind direction

### Data Sources

- REST API Pull
- Sockets (UDP, websocket, socket.io)
- BLE Advertisements

Adding a source of your own: [Write a plugin](docs/plugins/authoring.md).

### Builtin Plugins

- [Open-Meteo](https://open-meteo.com) [REST]
- [PirateWeather](https://pirateweather.net) [REST]
- [WeatherFlow Tempest](https://tempestwx.com) [REST, UDP, Websocket]
- Govee BLE Thermometers/Hygrometers [[GVH5102](https://www.amazon.com/Govee-Hygrometer-Thermometer-Temperature-Notification/dp/B087313N8F?th=1)]
- Any web address that answers in JSON, set up from its config with no code
- Aircraft near you, the sun and moon, and the computer it runs on
- [OpenWeatherMap](https://openweathermap.org) [REST, current conditions only — the free tier doesn't include forecast data]

## Frontend

- Drag and drop dashboard design (This can be a little funky at times)
- YAML based dashboard specifications with support for both absolute and relative size/positioning
- Module grouping
- Editable Margins for text modules
- Resizable graph figures
- Custom, value mapped, gradients for figure items
- Your own comfort range (`[Comfort]` `low = "55°F"`, `high = "72°F"` in `config.toml`): every temperature gradient is neutral across it
- Text filters (i.e. lower, title, upper, digit to ordinal, etc.)

## Current Modules

- Realtime text with support for showing units and titles and mapping glyphs/emojis to values
- Gauges
- Timeseries Graph and Mini Graph
- Customizable Clock
- Moon Phase
- Groups, titled groups, stacks, and value stacks for organizing modules

## Planned Modules

- Weather Radar
- Multiline Text
- RSS Feeds
- Calendar
- More plot types

See the full [roadmap](docs/roadmap.md) for what's done, in progress, and planned.

# License

LevityDash is dual-licensed: free under the [GPLv3](LICENSE.txt) for everyone, including companies, or under a [commercial license](COMMERCIAL-LICENSE.md) if you want to ship it inside a closed-source product. See [LICENSING.md](LICENSING.md) for which one fits and for third-party notices.
