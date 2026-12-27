# Plugins

## Built-In Plugins  <!-- {docsify-ignore} -->

### Open-Meteo  <!-- {docsify-ignore} -->

https://open-meteo.com/

Free API with no API key required. Provides global weather data sourced from National Weather Services.

### PirateWeather  <!-- {docsify-ignore} -->

https://pirateweather.net/

A drop-in replacement for the retired Dark Sky API. Requires a free API key. Provides realtime, hourly, and daily forecast data.

### WeatherFlow Tempest  <!-- {docsify-ignore} -->

https://tempestwx.com/

An API provided by WeatherFlow in conjunction with their Tempest WeatherStation.
Provides realtime data from your weather station from either a UDP or web socket.
Additionally, WeatherFlow provides historical data and both hourly and daily 10 forecasting.

### Govee BLE  <!-- {docsify-ignore} -->

Reads Govee BLE thermometer/hygrometer advertisements. Tested with the [GVH5102](https://www.amazon.com/Govee-Hygrometer-Thermometer-Temperature-Notification/dp/B087313N8F?th=1); device selection supports `closest`, `first`, or explicit MAC/UUID/name, and the payload parsing is configurable, so extending to other Govee BLE devices is usually just config.

### OpenWeatherMap  <!-- {docsify-ignore} -->

https://openweathermap.org/

Uses the free Current Weather Data endpoint (`data/2.5/weather`) — current conditions only, no hourly/daily forecast. OpenWeatherMap's One Call API (which does include forecasts) requires a separate paid subscription and isn't supported. Requires a free API key.

### Astronomy  <!-- {docsify-ignore} -->

The sun and the moon, worked out from the clock and your location. No network.

### Aircraft  <!-- {docsify-ignore} -->

Planes near you, from adsb.fi, adsb.lol, airplanes.live or a receiver of your own.

### Host  <!-- {docsify-ignore} -->

The computer LevityDash runs on: processor, memory, disk, network, temperature and the busiest programs.

### JSON  <!-- {docsify-ignore} -->

Any web address that answers in JSON. You say in its settings which part is which key, with no code: [how](config/plugins.md).

## Add your own  <!-- {docsify-ignore} -->

An **add-on** is anything you install. A **plugin** talks to something and brings data in. A **pack** is themes, dashboards, presets and icons with no code. An **extension** gives LevityDash a new ability (items, effects, displays); extensions can be described but not loaded yet.

Every add-on is a folder with a `plugin.toml` in it. Put it in `plugins/` in your config folder and turn it on under **Plugins, My add-ons**. A pack is on at once, since it has no code.

> [!WARNING]
> A plugin is code that runs with your rights. There is no sandbox. Turn on only what you have read or trust.

[Write a plugin](plugins/authoring.md) goes from an empty folder to a key on a board.
