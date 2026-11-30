# WeatherFlow / OpenWeatherMap check on LevityDashDisplay, 2026-11-27

- `plugins/OpenWeatherMap.ini`: `[plugin] enabled = True`.
- `plugins/WeatherFlow.ini`: `[plugin] enabled = False`. The only WeatherFlow log lines on the display are the 11/22 startup prompt: "Non-interactive session; using default 'False' for prompt 'Enable WeatherFlow? ...'".
- The plugin is also disabled on the main Mac. Its logs hold only "Loaded plugin WeatherFlow" lines, with no observations and no errors.
- Raw UDP capture on port 50222 (the Tempest hub broadcast port), 75 s on the display and 70 s on the main Mac at 14:3x local: 0 packets on both. A live hub sends `rapid_wind` every 3 s and `obs_st` every 60 s, so no hub is broadcasting on this LAN right now. Today the internet is out and the LAN runs off a phone hotspot.
- The capture cannot tell "dead sensors keep sending fresh-timestamped empty values" apart from "they go silent". Nothing arrived at all. Answering it needs WeatherFlow enabled with a token, or a capture while the hub is up.
- Unrelated: the display's plugins folder holds two junk files named `<property object at 0x...>.ini`, which looks like a config path built from a property object rather than its value.
