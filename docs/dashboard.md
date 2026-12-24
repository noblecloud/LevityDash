# Dashboard

All dashboard configurations in the YAML format. You can get a general understanding of how these work by looking at
the [default dashboard](https://github.com/noblecloud/LevityDash/blob/docs/src/LevityDash/resources/example-config/templates/dashboards/OpenMeteo.levity).

The current anatomy of a dashboard file is strictly a list of items like so:

```yaml
- type: graph
  ...
- type: clock
  ...
- group:
  items:
    - type: text
        ...
    - type: realtime.text
        ...
```

## Shared Properties

There are a few properties that are shared across all items

### <div class=mono>type:</div>

The type of item. This is used to determine which item is used to display the data. Subtypes are specified with a dot. For example: `realtime.text`.

```yaml
- type: realtime.text
  ...
```

The current properties are:

- realtime[.text|.gauge]
- text / label
- group
- titled-group
- stack
- value-stack
- graph
- mini-graph
- clock
- moon

Additionally, a `spacer` can be used inside a stack's `items` list, and prefixing any type with `disabled-` (or `hidden-`) skips that item at load time without deleting it from the file.

### <div class=mono>key:</div>

```yaml
key: environment.temperature.temperature
```

The key is the key used to access the data. This is the key used to access the data in the source. All sources use the same key, so it will be the same regardless of the source. Keys use a hierarchical format. For example, the key
for the temperature in the 'environment.temperature.temperature'. Note the double 'temperature' in the key since category 'temperature' contains many measurements.

### <div class=mono>geometry:</div>

All items have a geometry property, this defines the location and size. There are four sub-properties: x, y, width and height. They can be proved with percentages or absolute pixel values. All relative values are to the immediate parent.

```yaml
geometry:
  height: 40%
  width: 50%
  x: 0%
  y: 20%
```

### <div class=mono>margins:</div>

The margins are used to define the space between the item and the edge of the screen. Like Geometry, it can be provided with percentages or absolute pixel values. For simplification, margins can be
provided with a single comma separated value in the order lef, top, right, bottom. However, sub-properties can also be provided individually.

```yaml
margins: 0%, 0%, 0%, 0%
```

or...

```yaml
margins:
  top: 0%
  right: 10px
  bottom: 0%
  left: 10px
```

### Other less used properties...

Every item has the following properties:

- resizable: boolean
- movable: boolean
- frozen: boolean
- locked: boolean

> [!NOTE]
> The difference between `frozen` and `locked` is that `frozen` only freezes the contents of the item, while `locked` locks the item and prevents it from being moved or resized.

<br/>

# Items

## Text

```yaml
- type: text
    ...
    text: Atmosphere
    alignment: center
    filters:
      - 2Title
    modifiers:
    	atTime: today 
```

This item is for displaying static text. It has all the shared properties along with `text` and `alignment`. The alignment property is fairly flexable since fuzzy matching is used.

Alignment has horizontal and vertical sub-properties, but a single string of can be provided to set both.
For example: `topLeft` or `bottom_center` will both work. However, on save, it will be changed to a proper value.

#### Text Filters

Text items, and all items that contain text for that matter, also have a `filter` property.  
The current available filters are:

- <span class=mono>Ordinal:</span> Converts any number to its ordinal suffix, '1' -> 'st'
- <span class=mono>AddOrdinal:</span> Adds the ordinal suffix to every number, '3' -> '3rd'
- <span class=mono>Lower:</span> Converts the text to all lower case
- <span class=mono>Upper:</span> Converts the text to all UPPER CASE
- <span class=mono>Title:</span> Converts the text to Title Case
- <span class=mono>Capitalize:</span> Capitalizes the first letter

> [!NOTE]
> The current implementation of feature is very rough and could use some improvement. Pull requests are greatly encouraged.

## Realtime

Realtime currently only supports displaying text but other display types will be added in the future. For now, the type must be set to `realtime` or `realtime.text`.

The Realtime item essentially a grouping that contains a title and a display sub-item.

```yaml
- type: realtime.text
    key: environment.temperature.temperature
    title: false
    display:
      ...
    geometry:
      ...
```

### <div class=mono>title:</div>

The title is just a text item and has the same properties along with `visible` and `ratio`. Ratio is simply the size ratio between the display sub-item and the title. To hide the title, you can either give the title a `ratio` of `0`,
or set `visible` to `false` or set the entire title property to `false` like in the example above.

Title also has an optional position property, it can either be `Above`/`Top` or `Below`/`Bottom`. If not provided, it will default to `Above`.

```yaml
- type: realtime.text
    ...
    title:
      text: Outdoor
      visible: true
      position: Below
    ...
```

### <div class=mono>display:</div>

The display section is used to determine how the data is displayed. The display section is optional, if it is not present, it will use the default.

------------------------------------------

#### <div class=mono>.text</div>

Like its parent item, the `text` display type is a grouping containing a **value** and a **unit** text sub-item. Both sections are optional if you just want to leave it to the defaults.

Since they are both text items, the display properties are similar to the parent item where there is a ratio, position, and visibility properties.
To avoid confusion, the position property is `unitPosition` and the ratio is `valueUnitRatio`.

In addition to `Above` and `Below`, the position property can also be `Inline`, `NewLine`, `Auto`, `Hidden`, `FloatUnder` or `FloatAbove`. The `auto` option will place the unit inline if there is enough space, otherwise it will place it below, this is also the
default. The `float-under` option renders the unit as a small label floating beneath the value.

```yaml
- type: realtime.text
    ...
    display:
      unitPosition: below
      valueUnitRatio: 0.9
      value:
        alignment: center
        margins: 0%, 0%, 0%, 0%
      unit:
        alignment: top
        margins:
          top: 0%
          right: 10px
          bottom: 0%
          left: 0%
```

#### <div class=mono>.gauge</div>

A radial gauge display for the value. Set `displayType: gauge` (or use `type: realtime.gauge`) to use it.

#### <div class=mono>.mini-graph</div>

Available as its own top-level item — use `type: mini-graph`.

## Graph

```yaml
- type: graph
  timeframe:
    days: 2
    hours: 12
    lookback:
      hours: 6
  geometry:
    height: 480px
    width: 620px
    x: 500px
    y: 0px
  figures:
  - ...
  - ...
```

Like the previous Realtime, the Graph item also a collection of sub-items. It only has two of the shared properties, `geometry` and `type` along with two additional options, `figures` and `timeframe`.

### Background Annotations

This section is how you adjust the background annotations, such as the hourly lines and timestamp markers.

```yaml
annotations:
  dayLabels:
    position: Bottom
    alignment: TopCenter
    opacity: 20%
    height: 20px
  hourLabels:
    position: Top
    alignment: BottomCenter
    opacity: 100%
    height: 2cm
    offset: 2%
  lines:
    weight: 0.3
```

### Figures

Going with the theme, a figure is a collection of graph items that share a unit of measure and range, although it is not strictly required. For readability, each figure has a `figure` option to provide a hint of the contents of the figure.
It is completely optional, but will be added upon save.

The `margin` property defines spread of the figure across the graph

```yaml
- figure: temperature
    ...
    margins:
      top: 25%
      bottom: 100px
```

Normally the min/max of a figure is provided by the range of the actual data displayed, however, sometimes having a data defined min/max can cause some plots to be unreadable. You can define the upper and lower limits of a figure with
the `min:` and `max:` properties.

```yaml
- figure: precipitationRate
    ...
    min: 0
    min: 3
    ...
```

The values provided to min/max are currently assumed to be of the same unit displayed. In this case the values are assumed to be 'in/hr' (inches per hour).
> [!WARNING]
> Min/Max does not currently limit the actual rendering of the plot so any values outside that range will be drawn outside the figure.

### Graph Items

Graph items are what contain all the data, labels, and the visual plot that is rendered on the graph, they are defined by keys within a figure

```yaml
- figure: temperature
  ...
  environment.temperature.temperature:
    labels:
      enabled: true
      opacity: 100%
      height: 1.5cm
      offset: 5px
    ------ or -------
    labels: false   
    plot:
      ...
```

#### <div class='mono-header'>labeled:</div>

Determines if the plot is labeled. Currently this only labels the peaks and troughs but most of the logic is there for labeling for a specific internals.

#### <div class='mono-header'>plot:</div>

Each Graph Item has its own graphical representation many properties.

##### <div class='mono-header'>color:</div>

<description>

The color of the plot. Currently only supports rgb-hex values. Since <span class=mono-bold>#</span> is used in YAML to denote a comment, the standard <span class=mono-bold>#C0FFEE</span> notation does not work and the <span class=mono-bold>
#</span> must be omitted.

``` yaml
color: ff2f20
```

</description>

##### <div class='mono-header'>gradient:</div>

<description>
Currently only supports hard coded, named gradients.

The available options are:

<span class=mono-bold>TemperatureGradient, RainbowTemperature, PrecipitationProbabilityGradient, PrecipitationRateGradient, RipeMalinkaGradient, PurpleSunset, PlumPlate, HappyFisher, FabledSunsetGradientLux, FabledSunsetGradientWattsPerSquareMeter, RainbowDefault, RainbowPercentage</span>

``` yaml
gradient: TemperatureGradient
```

</description>

##### <div class='mono-header'>dashPattern:</div>

<description>
An alternating segment length, space length array that defines the dash pattern of the plot.  The actual length of each segment is relative to the width of the line.  Also, the array must be an even length, if not, the last item is ignored.  

In the example below, the dash pattern is a solid line for 2 (two) line widths and then empty space for 4 (four) line widths.

``` yaml
dashPattern: 2, 4
```

</description>

##### <div class='mono-header'>scale:</div>

<description>
The size or weight of the plot

``` yaml
weight: 0.3
```

</description>

##### <div class='mono-header'>type:</div>

<description>
The type of plot. Currently only supports line-plots

```yaml
type: plot
```

</description>

## Clock

The clock item is a special grouping that can contain any other type of item along with its own `ClockComponent` item. Items defined without a type are assumed to be of this type.

```yaml
  ...
  items:
  - format: '%A, %B %-d'
    ...
  - format : '%-I:%M'
    ...
  - type: moon
    ...
```

### ClockComponent

ClockComponent is a modified Text item that updated automatically based on the items within the format string. The format string is the standard strftime format with the one cavite that '-' is used to denote hiding the leading zero,
i.e. `%-d`. Because of this, the format string can contain whatever text you want and only the %_ flags will be replaced.

> [!TIP]
> The characters used for strftime can be fairly difficult to remember so it is recommended to use this reference [strfti.me](https://www.strfti.me)

```yaml
  - format: '%A, %B %-d'
    geometry:
      ...
    filters:
    - 0Add Ordinal
    alignment: CenterRight
```

### Moon Phase

Essentially, the Moon Phase you can only adjust the `glowStrength` and the update interval.

```yaml
- type: moon
  ...
  geometry:
    ...
  glowStrength: 2
  interval:
    minutes: 20
```