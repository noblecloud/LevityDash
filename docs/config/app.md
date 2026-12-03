# Application Configuration

## Location  <!-- {docsify-ignore} -->

This section is pretty self-explanatory. If blank, Levity will guess the location based on the devices IP address.

```toml
[Location]
timezone = "America/New_York"
latitude = 37.8
longitude = -76.1
```

## Backend

```toml
[Backend]
mode = "live"
```

Controls whether the frontend runs its own plugins or attaches to a standalone backend process.

### <div class=mono>mode</div>

- `live` (default) — plugins, data pipeline, and the Qt window all run in one process.
- `remote` — the Qt window acts as a frontend only, connecting to a standalone backend (`LevityDash-backend`) over WebSocket. Graphs are realtime-only in remote mode (timeseries is a planned milestone).

### <div class=mono>watchdog</div>

What the standalone backend, and the app when it runs plugins itself (`live` mode), does about a plugin that is running but has stopped publishing (a socket that stays bound with nothing on it, a stuck poll). It compares the quiet time with how often the plugin normally publishes.

- `log` (default) — one log line when a plugin is overdue, one when it is far overdue, one when it publishes again.
- `restart` — also stops a far-overdue plugin and starts it again, at most three times, waiting longer between tries (a minute, then two, then four). Publishing again gives the tries back.
- `off` — never looks.

The standalone backend ignores this setting — it always ingests plugins live.

## Display

```toml
[Display]
dashboard = "default.levity"
frontend = "Qt"
fullscreen = false
locked = false
width = "90%"
height = "600px"
```

### <div class=mono>dashboard</div>

The file name or path of the default dashboard.

### <div class=mono>frontend</div> 

The frontend that Levity will use. Currently, only Qt (PySide6) is supported — supporting more frontends is a core goal of the [roadmap](/roadmap.md).

### <div class=mono>fullscreen</div> 

When ```True```, Levity will run in fullscreen mode.

### <div class=mono>locked</div>

When ```True```, the dashboard is display-only: no resize or margin handles are built, panels cannot be dragged, selected, dropped on or focused, and the edit context menu is off, while displays that read the mouse for themselves (a graph's tooltip) keep working. A locked dashboard has about a quarter of the scene items of an unlocked one, so hover and repaint work is much cheaper — worth it on an always-on room display.

`--locked` / `--unlocked` on the command line and `LEVITY_LOCKED=1` in the environment override the config, in that order. `Ctrl+Alt+L` (Dashboard ▸ Locked) toggles it while running; the dashboard rebuilds, because the mode is applied as items are built.

### <div class=mono>facing-direction</div>

The compass direction the screen looks toward, for every picture whose content depends on it: the sky (stars, the
Milky Way and the Moon), the Moon's tilt, and the aircraft radar. Degrees clockwise from north (`"0"` is north,
`"180"` south) or a compass point: `N`, `NNE`, `NE` … `SSW`, or written out (`north`, `south-west`). Unset, every
item keeps its own default: the sky faces south across 120 degrees and the radar is north up.

A radar draws the resolved bearing at the top of the disc — `facing-direction = "S"` puts south up — and its compass
letters, spokes and trails turn with it while staying upright. The sky turns that way and the Moon's north is
rotated to agree with it. A setting that is not a bearing or a compass point is reported in the log by name, never
quietly ignored.

Precedence, most specific first: the item's own `facing:` (a dashboard's `background: {facing: …}` for the sky) >
the plugin's setting (`[Aircraft] facing`, or `[Sky] facing` for the sky) > this key. The resolver lives in
`lib/facing.py`.

```toml
[Display]
facing-direction = "SSW"
```

### <div class=mono>display</div>

Which screen the window opens on, for multi-monitor setups. Accepts:

- `smallest` / `largest` — pick by resolution (default: `smallest`)
- `lowest` — the screen whose geometry extends furthest down
- `primary` / `main` / `default` — the OS primary screen
- `current` / `active` — the screen the cursor is on
- a screen index (`0`, `1`, …) or a (fuzzy-matched) screen name

### <div class=mono>width/height</div> 

The starting width and height of the window in pixels `px`, percentage `%`, centimeters `cm`, millimeters `mm`, inches `in` or pretty much any length unit supported by UnitCorn. For values without a unit, integers are assumed to be
pixels and floats, percentages.
If provided a real-world measurement like centimeters, the value will be estimated based on the displays reported DPI.

> [!TIP]
> Using real-world measurements is handy when you are customizing/testing a dashboard that will be used on a different, smaller display


## QtOptions

```toml
[QtOptions]
openGL = true
antialiasing = true
antialiasingSamples = 8
maxTextureSize = "10mb"
pixmapCacheSize = "200mb"
```

When ```True```, Levity will use OpenGL to render the UI. This is the default.

### <div class=mono>openGL</div> 

When ```True```, Levity will use OpenGL for rendering allowing for hardware acceleration and a much faster rendering performance.

### <div class=mono>antialiasing</div> 

When ```True```, Levity will use antialiasing for rendering.

### <div class=mono>antialiasingSamples</div> 

The number of samples to use for antialiasing. This is only applicable when openGL is enabled. Optionally, `antialiasing` and `antialiasingSamples` can be combined to a single option, where `0` is considered disabled and any non-zero
value is the number of samples to use.

### <div class=mono>maxTextureSize</div> 

The maximum size of textures in `[giga|mega|kilo]bytes`. This is currently only used by the Graph display module. Each graph item is rendered and stored as a bitmap in memory. Depending on the length of the timeseries plotted, size of the
dashboard, and pixel density of the display, these can get rather large which cause stuttering while scrolling. If the bitmap is larger than `maxTextureSize`, it will be scaled down to fit within the maximum size and then scaled back up to
the original size.

> [!TIP]
> Since this is a tradeoff between performance and visual fidelity. For dashboards that will not be interacted with, as long as the device can support it, the large the value the better.

### <div class=mono>pixmapCacheSize</div> 

The maximum size of the pixmap cache in `[giga|mega|kilo]bytes`. A few of the Qt modules, except items that render their own textures like Graph Plots, use caching to speed up performance and reduce redundant rendering. All of these bitmaps
are stored in a QPixmapCache, this option limits the size of that cache.

### <div class=mono>status-bar</div>

When `True`, shows a status bar along the bottom of the window with plugin/log activity. Default is `False`.

### <div class=mono>keepAwake</div>

When `True`, asks the operating system not to dim, sleep or lock the display while Levity runs, for an always-on kiosk. Default is `False`. It uses `caffeinate` on macOS, `systemd-inhibit` on Linux (needs a desktop session) and `SetThreadExecutionState` on Windows. If the system cannot, the log says so and the dashboard runs as before. This is separate from App Nap, which Levity always opts out of on macOS.

### <div class=mono>handleTouchSize</div>

The size of the invisible grab area around resize/drag handles, making them easier to hit on touch screens. Accepts a length unit like the other size options.


## Menu Bar

```toml
[MenuBar]
fullscreen = "hidden"
normal = "show"
delay = 1.0
```

Controls menu bar visibility per window state: `fullscreen` and `normal` each accept `show` or `hidden`. When hidden, moving the mouse to the top edge of the window reveals the menu bar after `delay` seconds (default `0.3`).


## Fonts

```toml
[Fonts]
default = "Nunito"
"default.weight" = "Medium"
compact = "Nunito"
"compact.weight" = "Medium"
```

This is where you can define the default font and it's properties. The default font will be used wherever the font is not explicitly defined.
The compact font is used when the text will be rendered in space with a height less than 120px. Eventually, this threshold will be adjustable by the user.


## Logging

```toml
[Logging]
level = "WARNING"
verbosity = 0
rich = 1
encoding = "utf-8"
logFileFormat = "%Y-%m-%d_%H-%M-%S"
logFileWidth = 120

rolloverSize = "10mb"
rolloverCount = 5
```

### <div class=mono>level</div> :id=log-level

The logging level to use. This can be one of the following: `VERBOSE`, `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` with the default being `WARNING`: warnings and errors only. The log file, the console and the status bar all follow it unless you set `file-level`, `console-level` or `status-bar-level` (same values) for one of them. Raise it to `INFO` or `DEBUG` when you are chasing a problem; writing every verbose line costs real CPU on a small display.

#### <div class=mono>rich</div>

`rich = 0` turns off rich: plain one-line records on the console and in the file, with no colour, markup parsing or rich tracebacks. It is cheaper and easier to grep. The environment variable `LEVITY_LOG_RICH=0` does the same and wins over the config. `plain = 1` (`LEVITY_LOG_PLAIN=1`) is the same switch the other way round.

The **Logs** menu changes the level while the app runs. **Log Level** sets the file and console levels together, and **Status Bar Level** sets the status bar. A change lasts until restart. It is not written to the config.

<!-- panels:start -->

<!-- div:left-panel -->

### <div class=mono>verbosity</div> :id=log-verbosity

The verbosity threshold for the `VERBOSE` level. This is a number between 0 and 5. The higher the number, the more verbose the log file. The default is `0`.


<!-- div:right-panel -->

``` Verbosity Levels
0. slightly verbose
1. sorta verbose
2. verbose
3. very verbose
4. extremely verbose
5. extremely extremely verbose
```

<!-- panels:end -->


### <div class=mono>encoding</div> 

The encoding to use for the log file. The default is `utf-8`.

### <div class=mono>logFileFormat</div> 

The format of the log file name It is a typical `strftime` format string. The default is `%Y-%m-%d_%H-%M-%S`.
> [!TIP]
> https://strftime.org/ is a wonderful cheatsheet for formatting dates and times. Placing a `-` between the `%` and the specifying digit like so `%-I` will remove leading zeros. The only consideration that needs to be made is when running
> on Windows, the correct character is `#` instead of `-`. A lot of the time, Levity will handle this for you, but it is not implemented everywhere.

### <div class=mono>logFileWidth</div> 

The width in characters of the log file. For log levels higher than VERBOSE, the default of 120 is plenty. Depending on the verbosity level, it might need to be expanded for readability.

### <div class=mono>rolloverSize</div> 

The logger uses a rolling file logger, when the log file reaches this size, it will be rolled over to a new file. Like the other memory size parameters, values are given as `[giga|mega|kilo]bytes`. The default is `10mb`.

### <div class=mono>rolloverCount</div> 

This is the number of files to keep with the rolling file logger. The default is `5`.


## UnitCorn <!-- {docsify-ignore} -->

The sections below are for UnitCorn (formerly WeatherUnits), the library that converts and localizes measurements for display. More information on how it's configured can be found in
the [UnitCorn repo](https://github.com/noblecloud/unitcorn).

```toml
[Units]
wind = "mi/hr"
temperature = "f"
precipitationRate = "inch/*"
precipitationHourly = "inch/hr"
precipitation = "inch"
pressure = "inHg"
density = "lbs/ft"
pollutionDensity = "ug/m"
length = "mi"

[UnitDefaults]
precision = 1
max = 3

[UnitProperties]
temperature = { precision = 0, max = 3, unitSpacer = false, shorten = false, kSeparator = true, decorator = "º", showUnit = false }
```

LevityDash reads `[Units]` when it starts. A length such as a rain caption is then shown in the same unit on every start, and the first paint already uses it.