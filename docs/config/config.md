# Application Configuration :id=app

The location of the config folder is platform specific so the easiest way access it is by clicking the option in the File menu.

<small>

?> **_NOTE:_**
The application and plugin settings are TOML files: `config.toml` and the files in `plugins/`. Dashboards stay YAML.

If you have an older `config.ini` (or `plugins/*.ini`), LevityDash converts it the first time it starts: each `.ini` becomes a `.toml` beside it and the original is kept as `.ini.bak`. Nothing needs editing by hand. If a file cannot be converted (a read-only folder, a file it cannot read) it logs the reason and keeps reading the `.ini` until it can. When both a `.toml` and an `.ini` exist, the `.toml` is used.

Text values are quoted (`dashboard = "default.levity"`), numbers and `true`/`false` are not. A key with a dot in it is quoted too (`"default.weight" = "Medium"`). A line starting with `#` is a comment, in place of the `;` an INI used.

</small>

## Platform Specific Config Locations

<!-- tabs:start -->

#### **Linux**

```bash
~/.local/share/LevityDash
```

#### **macOS**

```bash
~/Library/Application Support/LevityDash
```

#### **Windows**

```bash
%APPDATA%\LevityDash\LevityDash
```

<!-- tabs:end -->

## Geographic Location

This section is pretty self-explanatory. If blank, Levity will guess the location based on the devices IP address.

```toml
[Location]
timezone = "America/New_York"
latitude = 37.8
longitude = -76.1
```

## Display

```toml
[Display]
dashboard = "default.levity"
workspace = ""
frontend = "Qt"
fullscreen = false
width = "90%"
height = "600px"
```

### <div class=mono>dashboard</div>

The file name or path of the default dashboard.

### <div class=mono>workspace</div>

Optional. A workspace name (in `<config>/workspaces/`) or path to open when no `--dashboard`, `--window` or
`--workspace` flag says otherwise. `dashboard` above is untouched by it: with no workspace set, a launch is
still the one window `dashboard` names. See [Opening a dashboard](config/dashboard/opening.md).

### <div class=mono>frontend</div> 

The frontend that Levity will use. Currently, only PySide2 is supported.

### <div class=mono>fullscreen</div> 

When ```True```, Levity will run in fullscreen mode.

### <div class=mono>width/height</div> 

The starting width and height of the window in pixels `px`, percentage `%`, centimeters `cm`, millimeters `mm`, inches `in` or pretty much any length unit supported by UnitCorn. For values without a unit, integers are assumed to be
pixels and floats, percentages.
If provided a real-world measurement like centimeters, the value will be estimated based on the displays reported DPI.

> [!TIP]
> Using real-world measurements is handy when you are customizing/testing a dashboard that will be used on a different, smaller display

## Frontend Specific Config

### Qt

```toml
[QtOptions]
openGL = true
antialiasing = true
antialiasingSamples = 8
maxTextureSize = "10mb"
pixmapCacheSize = "200mb"
```

#### <div class=mono>openGL</div> 

When ```True```, Levity will use OpenGL for rendering allowing for hardware acceleration and a much faster rendering performance.

#### <div class=mono>antialiasing</div> 

When ```True```, Levity will use antialiasing for rendering.

#### <div class=mono>antialiasingSamples</div> 

The number of samples to use for antialiasing. This is only applicable when openGL is enabled. Optionally, `antialiasing` and `antialiasingSamples` can be combined to a single option, where `0` is considered disabled and any non-zero
value is the number of samples to use.

#### <div class=mono>maxTextureSize</div> 

The maximum size of textures in `[giga|mega|kilo]bytes`. This is currently only used by the Graph display module. Each graph item is rendered and stored as a bitmap in memory. Depending on the length of the timeseries plotted, size of the
dashboard, and pixel density of the display, these can get rather large which cause stuttering while scrolling. If the bitmap is larger than `maxTextureSize`, it will be scaled down to fit within the maximum size and then scaled back up to
the original size.

> [!TIP]
> Since this is a tradeoff between performance and visual fidelity. For dashboards that will not be interacted with, as long as the device can support it, the large the value the better.

#### <div class=mono>pixmapCacheSize</div> 

The maximum size of the pixmap cache in `[giga|mega|kilo]bytes`. A few of the Qt modules, except items that render their own textures like Graph Plots, use caching to speed up performance and reduce redundant rendering. All of these bitmaps
are stored in a QPixmapCache, this option limits the size of that cache.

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

#### <div class=mono>level</div>

The logging level to use. This can be one of the following: `VERBOSE`, `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` with the default being `WARNING`: warnings and errors only. The log file, the console and the status bar all follow it unless you set `file-level`, `console-level` or `status-bar-level` (same values) for one of them. Raise it to `INFO` or `DEBUG` when you are chasing a problem; writing every verbose line costs real CPU on a small display.

#### <div class=mono>rich</div>

`rich = 0` turns off rich: plain one-line records on the console and in the file, with no colour, markup parsing or rich tracebacks. It is cheaper and easier to grep. The environment variable `LEVITY_LOG_RICH=0` does the same and wins over the config. `plain = 1` (`LEVITY_LOG_PLAIN=1`) is the same switch the other way round.

The **Logs** menu changes the level while the app runs. **Log Level** sets the file and console levels together, and **Status Bar Level** sets the status bar. A change lasts until restart. It is not written to the config.

<!-- panels:start -->

<!-- div:left-panel -->

#### <div class=mono>verbosity</div> 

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


#### <div class=mono>encoding</div> 

The encoding to use for the log file. The default is `utf-8`.

#### <div class=mono>logFileFormat</div> 

The format of the log file name It is a typical `strftime` format string. The default is `%Y-%m-%d_%H-%M-%S`.
> [!TIP]
> https://strftime.org/ is a wonderful cheatsheet for formatting dates and times. Placing a `-` between the `%` and the specifying digit like so `%-I` will remove leading zeros. The only consideration that needs to be made is when running
> on Windows, the correct character is `#` instead of `-`. A lot of the time, Levity will handle this for you, but it is not implemented everywhere.

#### <div class=mono>logFileWidth</div> 

The width in characters of the log file. For log levels higher than VERBOSE, the default of 120 is plenty. Depending on the verbosity level, it might need to be expanded for readability.

#### <div class=mono>maxLogFolderSize</div> 

The maximum size of the log folder in `[giga|mega|kilo]bytes`. When the log folder reaches this size, the oldest log files will be deleted until the folder size is less than the specified size. The default is `200mb`.

#### <div class=mono>maxLogAge</div> 

The maximum age of the error log file in days. When the log file reaches this age, it will be rolled over to a new file. The default is `7 days`.
accepts: `[int|float][days|weeks|months|years]` or any variation/abbreviation. Additionally, a string representation of a dict can also be provided here. This allows for more fine-tuned age cutoffs since you can combine measurements with
both positive and negative values.

#### Example

```python
"{'seconds': -30, 'minutes': 15, 'hours': -12, 'days': 10}"
```

#### <div class=mono>rolloverSize</div> 

The logger uses a rolling file logger, when the log file reaches this size, it will be rolled over to a new file. Like the other memory size parameters, values are given as `[giga|mega|kilo]bytes`. The default is `10mb`.

#### <div class=mono>rolloverCount</div> 

This is the number of files to keep with the rolling file logger. The default is `5`.

#### <div class=mono>prettyErrors</div> 

When `True`, Levity will use a pretty error handler that will output the traceback and local variables to a syntax highlighted HTML file. It isn't the most practical feature, so it's set to `False` by default. However, it comes in handy
when helping debug issues with someone not accustomed to reading error messages and tracebacks.

#### <div class=mono>maxPrettyErrorsFolderSize</div> 

The maximum size of the folder where pretty error files are stored. This is only used when `prettyErrors` is `True`. The default is `50mb`.

## Comfort Range

Your comfort range is the band of temperatures that feels neutral to you. The temperature scale (`$temperature`, or the older `TemperatureGradient`) is plain white across it, blue below it and orange to purple above it. Every gradient that uses the scale follows the one setting: the forecast line, the outdoor temperature's `fill-gradient`, a gauge arc, a colour bound to a reading.

```toml
[Comfort]
low = "55°F"
high = "72°F"
```

### <div class=mono>low/high</div>

The coldest and warmest temperatures you still call comfortable. Write the unit (`55°F`, `13C`, `286K`); a number with no unit uses the temperature unit of `[Units]`. Set one and the other keeps its built-in value. Leave `[Comfort]` out for the built-in band of 12 to 22 °C (about 54 to 72 °F).

The band stretches to your range, and the cold and hot ends of the scale slide with it, so a wider band is not a paler scale. `low` must be below `high`; if it is not, or a value is not a temperature, the log says so and the built-in band is used. Restart (or `Ctrl+R`) after a change.

A colour that you write as stops yourself (`gradient: {50°F: ..., 80°F: ...}`) is not part of the scale and does not move. See [Themes](config/dashboard/themes.md#comfort-range).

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
## Sky

How bright the sky is drawn: the stars, planets and moon, with their glows.

```toml
[Sky]
luminosity = 2.0
```

### <div class=mono>luminosity</div>

A multiplier on the light of the stars and planets before the sky is tone-mapped once, at the end. `1` is the earlier, dimmer look; the default is `2`. Raise it for a more brilliant sky (`4`, `8`, up to `20`) or lower it down to `0.1`. A dashboard can override it with `star-luminosity:` next to its other `star-*` options. Restart (or `Ctrl+R`) after a change.

Higher is brighter, not bigger: a star's core stays a pixel or two across and Venus stays a dot, because the multiplier is on the light and the tone curve's shoulder absorbs the extra brightness. The glow round a bright body widens a little, and more of the faint dust clears the threshold, so the sky fills in rather than washing out. The moon's face is drawn at a fixed brightness and does not change with the setting.
