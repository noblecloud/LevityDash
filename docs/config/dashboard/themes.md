# Themes

A theme is a set of named colors, fonts, and gradients. A dashboard uses the names instead of the values. When you change the theme, the whole dashboard changes with it.

![The same small dashboard in nine themes: default, dusk, paper, neon, neon-day, mono, ember, eink and contrast](../../_images/docs/themes.webp)

A name that starts with `$` is called a token. `$accent` is a token for a color. `$mono` is a token for a font. `$temperature` is a token for a gradient.

## Choose a theme

Set `theme:` at the top of the dashboard file. Put the items under `items:`.

<!-- panels:start -->

<!-- div:left-panel -->

A dashboard that is a plain list has no place for `theme:`. To use a theme, make the file a mapping with two keys: `theme` and `items`.

A dashboard with no `theme:` uses the `default` theme. The `default` theme is white on black. It is how LevityDash always looked.

<!-- div:right-panel -->

```yaml
theme: dusk
items:
  - type: group
    name: board
    items:
      - type: text
        text: Weather at the window
        font: $display
        color: $muted
        geometry: {x: 3%, y: 3%, width: 60%, height: 14%}
      - type: realtime.gauge
        key: environment.temperature.temperature
        title: false
        geometry: {x: 3%, y: 20%, width: 30%, height: 78%}
        display:
          arc: {start-angle: -135, end-angle: 135, weight: 6%, gradient: $temperature}
          range: {min: 0, max: 100}
          needle: {type: circle, length: 8%, width: 5%, color: $accent}
          value-label: {position: center, size: 14%}
      - type: realtime.gauge
        key: environment.humidity.humidity
        title: false
        geometry: {x: 36%, y: 20%, width: 30%, height: 78%}
        display:
          arc: {start-angle: -135, end-angle: 135, weight: 6%, gradient: $load}
          range: {min: 0, max: 100}
          needle: {type: circle, length: 8%, width: 5%, color: $accent}
          value-label: {position: center, size: 14%}
      - type: realtime.text
        key: environment.pressure.pressure
        title: false
        alignment: Center
        geometry: {x: 70%, y: 40%, width: 27%, height: 30%}
        display:
          font: $mono
          valueLabel: {color: $info}
```

<!-- panels:end -->

LevityDash includes three themes:

| Name | Look |
|------|------|
| `default` | White on black. The original look. |
| `dusk` | Light text on a cool, dark blue. One warm accent. |
| `paper` | Dark ink on warm paper. A light theme. |

To change the theme, edit the file and press `Ctrl+R`. A theme change needs a reload.

If the name is wrong, LevityDash logs an error that lists the themes it found. It then uses the `default` theme.

## Use a token

Write the token where you would write a value. A token starts with `$`.

```yaml
color: $accent
font: $mono
gradient: $temperature
```

- A value you write on an item always wins. `color: '#ff0000'` stays red in every theme.
- A token has one name space. `$mono` is a font and `$accent` is a color. The place that reads the token decides which kind it needs.
- If a token does not exist, the item shows an error. The error lists the tokens that do exist. See [When an item fails to load](/common-issues.md).

> [!NOTE]
> A variable and a token both start with `$`. LevityDash looks for a [variable](/config/dashboard/variables.md) first. If no variable has that name, the token is used.

### Standard tokens

Every theme defines these tokens.

| Group | Tokens |
|-------|--------|
| Colors | `background` `surface` `sunk` `text` `muted` `faint` `rule` `accent` `accent-text` `on-accent` `good` `warn` `bad` `info` `series-1` to `series-6` |
| Fonts | `display` `mono` `body` |
| Gradients | `load` `temperature` `good-to-bad` |
| Sizes | `unit` `type_caption` `type_label` `type_value` `type_head` `type_hero` `space_1` to `space_6` |

- `background` is behind the whole dashboard. `surface` is the face of a card.
- `text` is for values. `muted` is for titles and captions. `faint` is for units and tick marks.
- `rule` is for dividers, gauge tracks, and axes.
- `accent` is the one color that draws the eye. `accent-text` is the accent used as ink on `background`: the same color in a dark theme, a darker one in a light theme, where the bright fill is too pale to read. `on-accent` is ink on a solid accent fill.
- `sunk` is a recess: the well a gauge sits in, or the plate behind a group of cards.
- `good`, `warn`, and `bad` are for data that has a state.
- `series-1` to `series-6` are for graph lines, in the order a dashboard uses them.
- `display` is for titles and labels. `mono` is for numbers that line up. `body` is for everything else.
- `load` is for a value from 0 to 100. `temperature` has stops pinned to °F. The stops follow the reading when the data is in °C.
- `good-to-bad` is the [ambient](ambient.md) mood scale: 0 is `$bad`, 0.5 `$warn`, 1 `$good`.
- `temperature` is also your [comfort range](#comfort-range): set `[Comfort]` in `config.toml` and its neutral band moves.

- The sizes are a type scale and a spacing scale. See [Sizes](#sizes).

A theme can add more tokens. For example, a theme can define `solar` and `grid` for a dashboard that shows energy.

## Sizes

A theme can give a dashboard one set of type and spacing steps, so every panel uses the same few numbers. Write a size as a [variable](/config/dashboard/variables.md): `$space_3`, `$type_head`. A theme's sizes are the first variables of a dashboard. A `vars.yaml` or the file's own `vars:` can replace one.

```yaml
items:
  - type: stack
    spacing: $space_3          # 4mm
    padding: $space_5          # 8mm
    items:
      - type: text
        text: Wind
        size: $type_head       # 160%
```

| Token | Default | Use |
|-------|---------|-----|
| `unit` | `2mm` | The base step. |
| `type_caption` | `80%` | Axis ticks, units, column heads. |
| `type_label` | `100%` | The words that name a value. |
| `type_value` | `125%` | Every other number. |
| `type_head` | `160%` | The words that name a panel. |
| `type_hero` | `400%` | The one number a panel is about. |
| `space_1` to `space_6` | `1mm` `2mm` `4mm` `6mm` `8mm` `12mm` | Inside a cell, between cells, between panels, the outer margin. |

The type steps are percentages of the label size, about 1.25 apart. They set the ratio between roles where a size is written as a percentage. A text item that fits its box is sized by its [size group](/config/dashboard/size-groups.md), not by these.

Size names use underscores, not hyphens, because a variable name ends at a hyphen. Change the sizes in a theme with a `sizes:` group, the same as colors:

```yaml
theme:
  extends: default
  sizes:
    space_3: 5mm
    type_head: 180%
```

## Change a few tokens for one dashboard

Write the theme inline. Use `extends:` to pick the theme to start from. List only the tokens you want to change.

```yaml
theme:
  extends: dusk
  colors:
    accent: '#ffd400'
    solar: '#ffd400'
items:
  - type: text
    text: Solar
    color: $solar
    geometry: {x: 5%, y: 5%, width: 50%, height: 40%}
```

## A ground that follows a value

`background:` can follow a key or an expression, so the ground moves with it. The two ends of the gradient are scales; each is read at the current value, and the colour between two stops is mixed in Oklab. The mix is real Oklab, not an sRGB blend: gradients keep the stops you write and add only the extra stops Qt needs where the curve bends, so authored stops stay exact and a gradient usually reaches Qt with a handful of stops rather than hundreds (`docs/reviews/native-oklab-gradients.md`).

```yaml
background: {by: astronomy.sun.elevation, top: $sky-top, bottom: $sky-horizon, haze: environment.clouds.cover.cover}
```

Any dashboard can take the whole thing, sun and cloud, with one line, `background: sky`. Change a setting with `background: {sky: true, angle: 170}`, or leave cloud out with `haze: false`; any key below overrides its default. `stars: true` puts the real night sky over it, drawn as a clean wallpaper-style sky by default: crisp dots, no Milky Way, each star fading in on its own as it darkens. For the old photographic look set `star-style: realistic` (halos, spikes, colour fringe) and `milky-way: true`; the Milky Way is off unless you ask for it. The stars are the HYG database (`resources/data/stars.npy`, every star to magnitude 8, about 41,000), projected for your `[Location]` latitude and longitude and the time now: the whole sky seen from below, north up and east to the left, so the constellations are the right shape and turn through the night. Each star's brightness comes from its magnitude and its tint from its B-V colour, drawn at your screen's own pixel density: the bright ones as a tight core with a faint skirt (brightness follows the star's flux through a tone curve, so most are pinpricks and a few stand out), with a halo and faint diffraction spikes on the brightest and a touch of lateral chromatic aberration (red parts from blue, more towards the corners, like a lens; `star-aberration: 0` removes it, `2` doubles it), and the faint ones as the fine dust a long exposure picks up. Stars low in the sky are dimmed by the air they shine through (by airmass), so the faint ones thin out towards the horizon. Venus, Mars, Jupiter, Saturn and Mercury are drawn when they are up. Behind them is the Milky Way, sampled from a photograph of the whole galaxy (NASA's Deep Star Maps, built from ESA's Gaia star counts) at the place each pixel looks at, so the dust lanes, the Great Rift, the Sagittarius star clouds and the Magellanic Clouds are where they really are, plus a trace of airglow on the horizon; it shows in a dark sky, fades under cloud, moon and twilight, and `milky-way: true` (the NASA photograph, softened and drawn at half strength) or `milky-way: illustrated` turn it on, `milky-way: false` (the default) leaves it off, `milky-way: illustrated` swaps the photograph for a drawn one (soft blue layers with a warm bulge and the Great Rift, made by noise in galactic coordinates, so the same band in the same place, no photo and much dimmer), and `star-style: crisp` (the default; `realistic` is the other) draws the stars as plain crisp dots (no halos, spikes or colour fringe, the fine dust thinning towards the horizon) for a clean illustrated look; with `milky-way: false` and a smooth blue gradient it is a dynamic-wallpaper sky. `milky-way-gain: 0.5` scales how bright either one is (`1` is the default; the photograph is bright, try `0.4`). Stars show as the sun passes -3 degrees and all are out by -12; faint ones come first to go in twilight, under cloud (`haze`) and in moonlight (the moon's phase and height). Low stars are dimmed. `stars: 4.0` is the default (`true` is the same; `4.5` is a dark suburb, `5.5`–`6` a dark country sky); stars up to 2.5 magnitudes fainter are drawn as dust, down to 8. `star-time` (an ISO instant) pins the sky for a render, and `star-place: [lat, lon]` pins the place. The sky is rebuilt on a worker thread every five minutes (the old one stays up until the new one is ready) (it turns a quarter of a degree a minute) and when the light changes by a tenth of a magnitude (each star fades in on its own over its last magnitude before the limit, so as it darkens the brightest come out first and the faint ones one by one, not the whole sky at once); a repaint in between is one blit, so it costs almost nothing on a slow display. Stars are not drawn behind a `moon` item (its whole disc, so a see-through dark side shows sky, not stars), nor behind any item that says `occludes-stars: true` (its whole box; `occludes-stars: false` on a moon lets them show). **The view**: by default the sky is a real view facing south across 120 degrees (stereographic, east on the left, tilted up so the horizon runs along the bottom), not the whole dome. `star-view: all-sky` restores the dome overhead, `star-view: north|east|west` or a bearing in degrees turns it, `star-fov: 100` sets how many degrees it spans. The moon is drawn as an illustration on a lit sphere: its real phase, position and bright side facing the sun, the maria as soft grey shapes from NASA's LRO colour map, turned so lunar north points where it does in your sky and with the day's libration, crater relief from LRO's laser altimeter showing only near the terminator, where the light grazes. It is as bright and low in contrast as the eye sees it, hides the stars behind it, lets the sky through its dark side with a faint earthshine on a thin crescent, and warms near the horizon. It glows by the same rule as the planets and bright stars. `star-moon: false` leaves it out. Cloud cover thins the stars gently (up to 45% less light and 1.2 magnitudes fainter at 100%), because a forecast model's cloud cover is a poor judge of the sky outside. Sky data and credits: `resources/data/NOTICE.md`. Building the sky takes about a second of numpy on a 2x screen, on a worker thread. The ground repaints when the sun moves half a degree, about every two minutes, so it costs almost nothing on a slow display.

`by` is the key. `top` and `bottom` are scale tokens, or stops written in place. `angle` is optional (CSS degrees, default 180). `haze` is a second key, cloud cover as a percentage (a plain number is read as a share from 0 to 1). Cloud takes colour out of the sky: `haze-strength` (default `0.8`) is the share of chroma removed at 100 %, at the same lightness. A value past the first or last stop takes that stop's colour. Until the key has a value, the ground is the theme's `background`.

**No two sunsets alike**: `background: sky` also reads `sunset:` (`high`, `mid`, `low` cloud cover, `humidity`, and the air: `aqi`, `pm25` or `aerosol` optical depth; each a key or expression, any may be left out; `sunset: false` turns it off) and sets how vivid and how red the dawn and dusk are: broken high and middle cloud lights up pink and orange, a clear sky is plain gold, thick low cloud or wet air mutes it, and moderate smoke or dust turns it redder while heavy pollution turns it a dim brown. It only touches the sky within about an hour of the sun on the horizon. `middle: $sky-mid` is a third colour between the top and the horizon (the violet band over the glow). The moon and bright planets stay visible after sunrise and before sunset (Venus well into the morning), though the stars go. `astronomy.sun.elevation` is the sun's height above the horizon in degrees, from the Astronomy plugin. The `default` theme defines `sky-top` and `sky-horizon` for it: navy at night, purple then orange near the horizon, blue by day. They stay dark enough for light text. A theme can recolour them under `scales`.

## Palette check

When a theme loads, the log warns about two things in its palette:

- `text`, `muted` or `faint` under 4.5:1 contrast on `background` (WCAG AA for text; a colour with alpha is measured laid over the background).
- two of `series-1` to `series-6` within 20 degrees of hue in Oklch (both coloured, chroma above 0.04), which makes two lines or quantities look alike.

Each warning names the theme and the tokens, once per run. The check changes nothing; the shipped themes pass it. The code is `lib/ui/colors/contrast.py`.

## Make a theme file

A theme is a YAML file. Put it in a folder named `themes` in your [config folder](/config.md). Make the folder if it is not there. A theme in your folder wins over a built-in theme of the same name. The file name is the theme name: `themes/harbor.yaml` is `theme: harbor`.

```yaml
name: harbor
mode: dark
extends: default

colors:
  background: '#0b1620'
  text: '#e6f0f5'
  muted: {color: $text, alpha: 0.65}
  accent: '#4fd1c5'

fonts:
  display: Roboto
  mono: Roboto Mono

scales:
  load: {0: $good, 60: $warn, 85: $bad}
  temperature: {0°F: '#6cb6ff', 70°F: $text, 100°F: $bad}
```

<div class="indent">

#### <div class=mono>name: str</div>

The name of the theme. This is optional. The file name is used if you leave it out.

#### <div class=mono>mode: dark | light</div>

Says if the theme is dark or light. Other parts of LevityDash read it. For example, the beam on an item uses it to pick its colors. The default is the mode of the theme that you extend.

#### <div class=mono>extends: str</div>

The theme to start from. A token that you leave out comes from this theme. The default is `default`.

#### <div class=mono>colors:, fonts:, scales:</div>

The three groups of tokens.

- `colors` takes any color: a name, a hex value, or a modifier (below).
- `fonts` takes a font family name.
- `scales` takes a gradient. It has the same forms as `gradient:` on an item. A stop can have a unit, such as `70°F`.

</div>

> [!WARNING]
> Quote hex colors. In YAML, `#` starts a comment, so an unquoted `#0b1620` is empty.

> [!WARNING]
> LevityDash can use a font only if the font is installed or bundled. Nunito, Roboto, and Roboto Mono are bundled.

### Color modifiers

A token can be built from another token. Write a mapping with `color:` and one or more modifiers.

```yaml
muted: {color: $text, alpha: 0.65}
```

| Modifier | Effect |
|----------|--------|
| `alpha: 0.4` | Sets the opacity. `1` is solid. |
| `lighten: 0.1` | Makes the color lighter. A negative number makes it darker. |
| `darken: 0.1` | The same as `lighten`, with the sign reversed. |
| `chroma: 0.8` | Multiplies the color strength. A number below `1` makes the color more grey. |
| `hue-shift: 30` | Turns the hue by this many degrees. |
| `mix: {with: $background, by: 0.3}` | Moves the color toward another color. `by: 1` gives the other color. |

Lightness, chroma, and hue use the Oklch color space. Mixing uses Oklab. You can use a modifier in a theme file and on an item in a dashboard.

### Variants of a theme

Several theme files can be looks of one theme. Give each one a `variant:`, and the Theme menu lists them together in a submenu, light ones first:

```yaml
name: slab-harbor
variant: {of: slab, title: Harbor}
extends: slab
```

`of` is the theme they belong to and `title` is the name in the menu. In a dashboard file the variant is still picked by its file name, `theme: slab-harbor`. Shipped with variants: `slab`, `ink`, `neon`, `household` and `ceramic` (Day and Night).

A light variant can name its dark half under `night: {theme: slab-harbor}`. A dashboard with `night: true` then changes between the two, whichever variant is picked.

## Shipped themes

`default` (white on black, how it always looked), `dusk`, `paper` (light), `neon` (bright cyan on indigo-tinted darks, spring motion, rolling numbers; each `series-N` keeps the hue it has in `default`, so wind stays lime), `neon-day` (the light version of `neon`), `mono` (greys and one cool accent), `contrast` (the highest contrast we can give), `eink` (dark ink on warm paper, no animation), `ember` (reds and ambers only, for [night mode](#night-mode)), `glass` (dusk with frosted glass cards), and `household` with `household-night` (plain white tiles on grey by day, near black on black after dark, set in Inter, bright colours; the look of the `Household.levity` template), and `ceramic` with `ceramic-night` (glazed tiles with wells pressed into them, near white by day, dark blue-grey after dark, one orange; set in Allo; the look of the `Ceramic.levity` template). Add your own in `<config>/themes/`.

## Card styles

A theme can hold border styles under `cards:`. A dashboard writes `border: $card` and the theme decides what a card looks like; swap the theme and every card that uses it changes. A dashboard that does not write `$card` is not touched.

```yaml
# in a theme
cards:
  card: {enabled: true, radius: 14%, weight: 0, glass: frost}
  card_glass: {enabled: true, radius: 14%, weight: 0, glass: liquid}
```

```yaml
# in a dashboard
- type: group
  border: $card
```

A card style takes every key a `border:` takes. Names use underscores, like sizes. `default` defines `card` (a flat filled card), `card_glass` and `card_raised` (a soft lift). A card style may set `corners` (`squircle` or `round`) and `raised` as any border does.

### Glazed tiles and wells

The `ceramic` themes define two card styles: `card` (a tile standing off the board, `raised: ceramic`) and `card_well` (a well pressed into it, `sunken`). Both work with any radius, including circles and pills, and with either `corners`.

```yaml
- type: group
  border: {enabled: true, radius: 14%, weight: 0, fill: $surface, raised: {style: ceramic, shade: $shade, shine: $shine, lip: $lip, glaze: $gloss}}
- type: group
  border: {enabled: true, radius: 50%, weight: 0, fill: $well, sunken: {shade: $shade, shine: $shine}}
```

On screen the pictures of these surfaces are made on a worker: a card appears without them for a moment at first show,
and keeps the old ones while a new lamp angle is being drawn.

The colours carry their own strength in their alpha, so a theme's day and night differ by its `shade`, `shine`, `lip` and `gloss` tokens. The shadows fall as the sun has them; at night a low lamp stands at the top left. `lift` (ceramic, default 1) and `depth` (sunken, default 1) scale how far a surface stands off or goes in. In an [angled view](layout.md#angled-view) a tile has thickness: `thickness` (ceramic, default 48, in 900ths of the dashboard's height, times `lift`) is how deep its glazed side is, lit by the same lamp, with the shadow starting from the back; a well's wall is as deep as its `depth`. `edge` (ceramic and sunken) is the shape of that side: `flared`, the default, has a hard top edge and a side that sweeps out into the board (a well the same, upside down); `curved` rolls the face over and swells the tile out of the board, as if both were one sheet of porcelain; `crisp` is a flat plate with a straight cut side. `coat` (ceramic with a `flared` edge, default 1, 0 for none) is the see-through glaze over the tile: milky at the rim, the edge of the white body showing through it, cool where the light goes in and warm where it comes out.

## Density

A theme's `densities:` names sets of size tokens that replace `sizes:` while that density is chosen. `default` has `room` (read across a room: bigger numbers, looser spacing) and `near` (up close: denser). Nothing changes until one is chosen.

```yaml
density: near          # root of the dashboard
```

or `density = "room"` under `[Display]` in `config.toml`, or **Dashboard > Density** for this run. The choice, strongest first: the menu (or code calling `density.select(name)`), the dashboard, the config. A change builds the dashboard again, as a theme change does.

Density reaches what is written with the size tokens (`$space_3`, `$type_head`). Text that fits its box is sized by its [size group](/config/dashboard/size-groups.md) as before.

The choice lives in `lib/ui/density.py`, which has no Qt in it, so anything can change it: `density.select('near')` when someone walks up and `density.select(None)` when they leave. `density.follow(lambda: sensor.near, hold=20)` does the holding for a plugin. Nothing in the app calls them yet.

## Night mode

`night:` at the root of a dashboard switches to a night theme and dims the dashboard after dark.

```yaml
night: true                      # ember theme, 25% dim, by the sun
night:
  theme: ember
  dim: 0.35                      # 0 to 0.9
  sun: [0, -8]                   # sun height where the dimming starts and where it is complete
```

By the clock instead of the sun:

```yaml
night: {from: '22:00', to: '06:30', fade: 30}
```

The dim follows how dark it is, so the screen darkens through twilight. The theme switches once, when it is more than half night, and the dashboard is built again. A theme can carry defaults for its own night in a `night:` section (`theme`, `dim`, `sun`), which the dashboard's `night:` overrides. The sun's height is `astronomy.sun.elevation`, from the Astronomy plugin. A theme forced with `--theme` or the menu for this run is left alone.

## Motion

A theme's `motion:` sets how things move.

```yaml
motion:
  curve: spring        # smooth (default) or spring
  change: roll         # change-animation for any text that does not set its own
  duration: 1          # a factor on every change animation's time; 0 turns them off
```

A text that writes `change-animation:` itself, even `none`, keeps its own. `default` has no `change`, so nothing animates unless a dashboard or theme asks.

With `curve: spring`, a gauge hand with an `animate` time and a [band](/config/dashboard/band.md) with a `transition` time also settle with a small overshoot. With `smooth` they ease in and out as before.

### Tinted neutrals

Pure greys look dead beside a coloured sky. `neon` takes every neutral from one hue (272, indigo) at low Oklch chroma, so the ground, cards, rules and text lean the same way. A theme of your own can do the same: pick one hue, keep chroma between 0.01 and 0.05, and step the lightness.

## A picture as the ground

`background:` takes an image. It is resized to the dashboard, then blurred, tinted and dimmed.

```yaml
background:
  image: hills.jpg          # absolute, ~, or in the dashboard's folder or the config's images/ folder
  fit: cover                # cover, contain or stretch
  blur: 0.02                # share of the shorter side
  dim: 0.3                  # black over it, 0 to 1
  tint: $accent
  tint-amount: 0.2
  fallback: $background     # while the file is missing, and behind `contain`
```

Glass cards blur the ground behind them, so a wallpaper behind `glass` cards is the usual pair.

## Colour a reading by its value

A `color:` may name a scale and a value, and then it follows the value, for any key, not only temperature. See [bindings](/config/dashboard/bindings.md).

Themes have a scale for common quantities, so a dashboard writes the name and a theme recolours it: `$humidity`, `$wind`, `$pressure`, `$uv`, `$cloud`, `$precip`, `$aqi`, as well as `$temperature`, `$load` and `$good-to-bad`.

```yaml
color: {scale: $humidity, of: environment.humidity.humidity}
color: {scale: {0: $good, 30: $warn, 35: $bad}, of: environment.wind.gust, step: true}   # hard thresholds
```

`step: true` gives the colour of the last stop at or below the value, with no blending between stops.

## What a theme does not change yet

- The dark glow on a gauge needle.
- The Moon.
- A color that is written as a value in the code.

## Look at a dashboard in each theme

The render tool can force a theme over the one in the file. Use it to compare themes.

```bash
poetry run python src/LevityDash/devtools/render_dashboard.py out.png \
    --levity my-dashboard.levity --scenario stormy-day --theme paper
```

## Comfort Range

The `temperature` scale is neutral, plain white in the default theme, across a band of comfortable temperatures. That band is yours to set. In `config.toml`:

```toml
[Comfort]
low = "55°F"
high = "72°F"
```

Everything that reads the scale follows it: `gradient: $temperature`, `gradient: TemperatureGradient`, `color: {scale: $temperature, of: ...}` and `fill-gradient: {scale: $temperature, ...}`. A dashboard needs no change. The scale stretches to the range you give, and the cold and hot stops keep their distance from its edges: every stop below the band moves with `low`, every stop above it with `high`. A theme that writes its own `temperature` scale is shifted the same way, taking 12 to 22 °C as its neutral band; a gradient written in place, not through the scale, does not move.

Without a `[Comfort]` section the band is 12 to 22 °C (54 to 72 °F). See [Application Configuration](config/config.md#comfort-range) for the options.
