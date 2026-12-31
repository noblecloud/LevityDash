# Text effects

`text-effect` gives a label's letters a lit look: a drop shadow thrown by the real sun, emboss, bevel, 3D extrusion, or gooey letters that run together like spilled milk. It is opt-in. Text with no `text-effect` draws as it always did.

```yaml
- type: text
  text: 72°
  text-effect: shadow
```

![The effects side by side](../../design-references/text-effects.png)

Examples: [`text-effects.levity`](https://github.com/noblecloud/LevityDash/blob/docs/docs/design-references/text-effects.levity) (every style), [`milk-clock.levity`](https://github.com/noblecloud/LevityDash/blob/docs/docs/design-references/milk-clock.levity) (all three stacked) and the `milk-clock` [preset](presets.md).

## Styles

| Style | Looks like |
|---|---|
| `shadow` | A soft drop shadow thrown by the sun. |
| `emboss` | The letters stand out of the surface: a bright edge toward the light, a dark one away from it. |
| `deboss` | The same, pressed in. |
| `bevel` | A chamfered edge, lit on the side toward the light and shaded on the other. |
| `extrude` | Solid 3D letters, extruded away from the light with a darker side. |
| `goo` | Neighbouring letters run together into rounded blobs. |
| `readable` | Keeps a label readable over the sky. It moves the label's ink toward white over a darker sky or black over a lighter one, just far enough to read (a faint grey stays faint where it already reads), and adds a soft halo only for the mid greys where that is not enough. It re-reads the sky when the sky changes (and once a minute), in steps of a tenth, so it never flickers. Use it on labels that sit straight on the sky. `depth` is how far the halo reaches (0.06), `strength` scales the ink move and the halo, `color` overrides the halo colour. |

## Properties

Write a style (`shadow`), a style and a depth (`shadow 0.08`), or a mapping:

```yaml
text-effect: {style: extrude, depth: 0.12, light: top-left, color: "#334"}
```

| Key | Meaning |
|---|---|
| `style` | One of the styles above. |
| `depth` | How far the effect reaches, as a share of the text's height. Every style has its own default (shadow 0.07, emboss 0.03, bevel 0.035, extrude 0.14, goo 0.06). |
| `softness` | `shadow` only: how blurred it is, as a share of the text's height (0.05). A shadow is three soft layers, a tight one at the letters, a middle one and a far one; `depth` and `softness` set the far one and the others keep their ratio to it. |
| `spread` | `bevel` only: how large and soft the shading is, a share of the text height (0, a crisp edge). |
| `strength` | 0 to 3: how visible it is (1); past 1 the lit and dark edges overdrive. |
| `color` | The shadow, the dark side of an emboss or bevel, or the extruded side. Black, or a darker tone of the text, when unset. |
| `light` | Where the light comes from: `sun`, `top`, `top-left`, `top-right` or `{azimuth: 120, altitude: 30}` in degrees. A `shadow` follows the sun unless told otherwise; the other styles are lit from the top left unless you write `light: sun`. |

### Goo properties

Grouped as the lab groups them, in the order the picture is built. Every size is a share of the text height. The `orbit` and `icon` keys also belong to the `cloud` look.

| Property | |
|---|---|
| `model` | `field` (default): every part of the letters pulls, the pulls add up (metaballs), so parts join only where they are close and keep their own shape where they are not. `ramp`: the first goo, one ramp out from the nearest letter, blurred and cut; it reads `edge`, `cut` and `range`. |
| `spread` | How far the liquid reaches past the letters (`depth` when unset). In the field model this is exact: a lone stroke grows by this much. |
| `liquidity` | 0 to 1 (0.5): how readily the letters flow together. Sets `merge` (field) or the cut (ramp). |
| `viscosity` | 0 to 1 (0.5): watery to syrup. Sets `round` (field) or the cut width and blur (ramp), and slows and shrinks the wobble. |
| `merge` | Field: the falloff length of each part's pull. Two parts closer than about 1.4 × `merge` run together. Unset: 0.004 + 0.03 × liquidity. |
| `round` | Field: how much corners round off and necks fill in (a blur of the distance field). Unset: 0.004 + 0.03 × viscosity. |
| `erode` | The eroded core (0.03): the letters are pulled in by this much before they pull on each other, then grown back. Corners round by this much, and the core is laid back over the result so nothing thins away. |
| `edge`, `cut`, `range` | Ramp only: how hard the ramp dies off, and where and how wide it and the finish are cut (one knob for both; auto from liquidity and viscosity). |
| `blur` | The finish blur, then a threshold. Field: 0 is off. Ramp: unset follows spread and viscosity. |
| `blur-shape` | The finish blur's kernel: `box`, `tent`, `gaussian` (default) or `exponential` (long tails, bridges wider gaps). |
| `blur-aspect` | 0.25 to 4 (1): the blur's height over its width. Above 1 it pools downward like a drip. |
| `finish-cut` | Field: where the threshold after the finish blur cuts, 0 to 1 (0.5). Lower keeps more of the blurred liquid: fatter and more joined. |
| `finish-range` | Field: how wide that threshold is (0.04). Small is a crisp edge, large keeps the blur soft. |
| `smooth` | A last softening of the edge after the cut (0). |
| `supersample` | 1 to 4 (2): the picture is built this many times finer and scaled down, for a clean edge. 3 and 4 are slower. |
| `shading` | With a `bevel` in the list: `surface` (default), a rounded height field lit with real normals; `strips`, the flat bevel's nested strips. |
| `dome` | Surface: how far in from the edge the surface curves. Unset: 2.5 × the bevel's `depth`. |
| `relief` | Surface, 0.05 to 2 (0.6): how high the dome stands for its width. Low is a soft pillow, high a steep round edge. |
| `gloss` | Surface, 0 to 2 (0): a specular highlight where the surface faces halfway between the light and you. Shows best on a coloured ink; a near-white ink has nowhere brighter to go. |
| `shine` | Surface, 0 to 1 (0.6): how tight the highlight is, from broad satin to a pin-point. |
| `rim` | Surface, 0 to 2 (0): light where the surface turns away at the edge, as a liquid glows at its rim. |
| `ambient` | Surface, 0 to 1 (0): lifts the shaded side. |
| `core` | A colour the middle of the liquid glows toward, like a lava lamp: the thick, front-facing middle of each stroke turns to it and the edges keep the ink. Unset: none. A lighter, warmer core than the ink reads as light inside the liquid. |
| `core-depth` | 0 to 0.5 (0.14): how far in from the edge the core colour is reached. Past half a stroke's width only the thickest middles and the joins reach it, which gives the slow lava-lamp fade. |
| `core-amount` | 0 to 1 (1): how far toward `core` the middle goes. |
| `orbit` | 0 to 2 (0): on a clock's colon, the size of the nodules that circle its two dots, a share of a dot's radius (0.45 reads well): the top one goes round every 15 s, the bottom one every 60 s. On a goo each is a bump that runs into its dot, part of the liquid; on a `cloud` look each is a bulge of the dot's own cloud, the rim pulled outward over the dot's picture and lit with it, so there is no seam and no separate puff. The goo's colon is drawn as a picture of its own (so it does not run into the digits); every picture of its loop is made once, on a worker, as a normal map and lit by the light of now, so both follow the sun. A look's loop of bulge pictures is baked once off the screen thread from the picture that has just landed, and cost nothing as it turns. On the Quick board (`LEVITY_QUICK_BOARD`; `LEVITY_QUICK_SPRITES` on) each dot's baked loop is one sprite atlas played by Quick itself (`QuickBoard.setSprite`), not a scene item, so nothing is re-captured per frame; `LEVITY_QUICK_SPRITES=0` falls back to the scene items. |
| `orbit-top`, `orbit-bottom` | 0, or 2 to 300 (15 and 60): seconds for the top and the bottom nodule to go round its dot; 0 leaves that dot alone. The picture rate follows, so a nodule moves about the same pixels a frame at any speed: 10 frames a second for a 15 s top orbit and 3 for a 60 s bottom one. |
| `orbit-radius` | 0 to 6 (unset): how far the nodule's centre is from its dot's, in dot radii. Unset sits it just over the dot's edge; 1 is on the edge, more runs wide into the digits. |
| `icon` | on a clock: the weather now as an icon that runs into the first digit from the left. `true` follows `environment.condition.weatherCode`; a key follows that one (a WMO code, or a condition's name such as `partly-cloudy-day`); a name (`clear`, `clear-night`, `partly`, `partly-night`, `cloud`, `fog`, `rain`, `storm`, `snow`) shows that icon always. Or a mapping: `{key, kind, size: 0.64, gap: 0.075, neck: 0.1}`, the sizes shares of the text's height. A clear night is a star, since a board often has the real moon beside its clock. It is drawn left of the text's box and takes no room in a layout, so leave space for it or let it run off the screen. No reading, no icon. On a goo it is liquid with the letters, melting with them when the minute changes, and drawn on the CPU even when `LEVITY_GOO_GPU` is on; on the `cloud` look it is the same joined outline drawn as cloud: the digits and neck stay in the label's ink, and the icon takes its parts' own colours from the goo icon (`gooicon.py` — sun warm yellow `#ffbf3f`, cloud pale `#e6ecf7`, dark cloud `#c2cee4`, rain `#6fc3ff`, star `#cfd8ff`, bolt `#ffd84a`, snow `#f4faff`, mist `#d5dcea`), still lit and shaded by the cloud and softened through the same vapour; the picture is remade when the weather changes. |
| `strength` | 0 to 1: the blob's opacity. |
| `wobble`, `wobble-size`, `wobble-speed`, `wobble-frames` | How far the liquid's outer edge wobbles, the size of a ripple, ripples a second, and pictures in the loop (10). The letters never move, only the liquid past them. |


Every size is a share of the text's height, never pixels, so a label looks the same at any size. A size written in pixels is rejected. The property cascades through `shared:` like any label property.

## Looks

A look draws the letters as something else. It is one still picture made from their outline, and it replaces the plain letters.

| Look | The letters are |
|---|---|
| `cloud` | Puffs of cloud. |
| `water` | Water, with drops around it. |
| `neon` | Bent neon tube, glowing. |
| `moss` | Grown over with moss. |
| `dirt` | Heaped out of garden soil, with pebbles and roots. Moss can grow over it, from bare soil to fully covered. |
| `snow` | Heaped with snow. |
| `wind` | Blown into streaks. |
| `wool` | Knitted from chunky wool. |
| `mercury` | Poured in liquid mercury. |
| `wood` | Built from wood: hefty logs, thin sticks, thick bark or nailed planks, of six kinds of tree, with twigs and leaves if you like. |
| `fireflies` | Glowing fireflies that hover round the letters and blink (an overlay: it draws over the letters and any other effect, never replaces them). `fairy` adds fluttering wings and a sparkle trail. |

```yaml
- type: text
  text: 72°
  text-effect: {style: cloud, puff: 0.4, light: sun}
```

`text-effect: cloud` takes every default. Besides `style` and `light` (as for the other styles), a look takes only its own settings, which are listed below (`SETTINGS` in `src/LevityDash/lib/ui/textlooks/<name>.py`); `depth`, `color`, `strength` and the rest of the keys above do not apply unless a look lists one of the same name. A look whose module sets `ORBIT` (`cloud`) also takes the colon's `orbit`, `orbit-top`, `orbit-bottom` and `orbit-radius` keys; one that sets `ICON` (`cloud`) takes `icon` too. Settings are fixed values and cannot be bound to data. A `shadow` stacked with a look (`[shadow, cloud]`) is the shadow of the plain letters.

Pictures are made off the screen's thread: the plain letters show until the first one is ready, and after a value changes the old picture stays up until the new one is. A look that replaces the letters does not play a `change-animation` (it would roll plain letters with the look gone); an overlay look such as `fireflies` still lets the letters animate under it. A look does not change the size the text is fitted at, so it may spill a little past its box.

### Settings of each look

**`cloud`**

| Setting | Default | Range | |
|---|---|---|---|
| `puff` | 0.7 | 0 to 1.5 | How far the billows swell past the letters; above 1 they get bigger and fewer |
| `detail` | 0.6 | 0 to 1 | How much fine lumps break up the big ones |
| `wisps` | 0.5 | 0 to 1 | Ragged tufts around the rim |
| `softness` | 0.5 | 0 to 1 | How soft the rim is |
| `shade` | 0.55 | 0 to 1 | How dark the undersides are |
| `storm` | 0.0 | 0 to 1 | From fair-weather white to a dark thundercloud base |
| `orbit` | 0.0 | 0 to 2 | On a clock's colon, the size of the bulges that circle its two dots, a share of a dot's radius (0.45 reads well); each is a bulge of the dot's own cloud, baked into a loop from the still picture and swapped over it |
| `orbit-top`, `orbit-bottom` | 15, 60 | 0, or 2 to 300 | Seconds for the top and the bottom bulge to go round its dot; 0 leaves that dot alone |
| `orbit-radius` | unset | 0 to 6 | How far the bulge's centre is from its dot's, in dot radii; unset sits it just over the dot's edge, 1 is on the edge |
| `icon` | unset | `true`, a key, a kind, or a mapping | The weather icon joined to the first digit, drawn as part of the cloud; its parts keep the goo icon's colours, lit by the cloud and fading into the label's ink over the neck, while the digits stay ink; the sun's rays are swelled to meet its disc so a solid look does not draw them as loose puffs (see `icon` above) |

**`water`**

| Setting | Default | Range | |
|---|---|---|---|
| `droplets` | 0.5 | 0 to 1 | How many separate drops lie around the letters |
| `body` | 0.5 | 0 to 1 | How much the middle of the water shows |
| `gloss` | 0.7 | 0 to 1 | Strength of the glints and the bright rim |
| `caustic` | 0.7 | 0 to 1 | Strength of the crescent gathered on the far side and the light thrown into the shadow |
| `tint` | #62a9ea |  | Colour of the water |
| `wobble` | 0.4 | 0 to 1 | How uneven the outline is |

**`neon`**

| Setting | Default | Range | |
|---|---|---|---|
| `colour` | unset |  | The gas, '#rrggbb'; empty takes the ink, or cyan for white ink |
| `tube` | 0.042 | 0.02 to 0.07 | Radius of the tube, a share of the height |
| `glow` | 0.55 | 0 to 1 | Strength of the light on the wall |
| `reach` | 0.42 | 0.1 to 0.45 | How far that light falls, a share of the height |
| `flicker` | 0.0 | 0 to 1 | How unevenly the tube burns |
| `ends` | 1.0 | 0 to 1 | Blacked-out electrode ends |

**`moss`**

| Setting | Default | Range | |
|---|---|---|---|
| `wet` | 0.7 | 0 to 1 | Dry, pale and curled (0) to lush with beads of dew (1) |
| `fuzz` | 0.5 | 0 to 1 | Length of the shoots |
| `spores` | 0.6 | 0 to 1 | How many spore stalks stand on the top edges, up to 12 |
| `glow` | 0.0 | 0 to 1 | Tiny bioluminescent mushrooms and their light |

**`dirt`**

| Setting | Default | Range | |
|---|---|---|---|
| `grow` | 0.0 | 0 to 1 | How far moss has grown over it: bare soil (0), patches that spread, fully covered (1) |
| `wet` | 0.5 | 0 to 1 | Dry, pale dust (0) to dark wet soil (1); also how lush the moss is |
| `clods` | 0.5 | 0 to 1 | Fine, sifted soil (0) to coarse lumps (1) |
| `stones` | 0.4 | 0 to 1 | How many small pebbles lie in it |
| `roots` | 0.3 | 0 to 1 | How many thin roots come out of it |
| `fuzz` | 0.5 | 0 to 1 | Length of the moss shoots |
| `spores` | 0.6 | 0 to 1 | How many spore stalks the grown moss has |

The moss is the `moss` look's own, planted on the soil. Every shoot keeps its place at every `grow`, so two values close together are the same plants a little bigger.

**`snow`**

| Setting | Default | Range | |
|---|---|---|---|
| `cap` | 0.5 | 0 to 1 | Thickness of the drifted snow on the top edges |
| `grain` | 0.5 | 0 to 1 | Fine grain where the light grazes |
| `sparkle` | 0.5 | 0 to 1 | How many single crystals glint |
| `soft` | 0.6 | 0 to 1 | How wide the rounded shoulders are |
| `blue` | 0.6 | 0 to 1 | How blue the shadows are |
| `crumbs` | 0.25 | 0 to 1 | Loose snow fallen along the base |

**`wool`**

| Setting | Default | Range | |
|---|---|---|---|
| `chunk` | 0.5 | 0 to 1 | Size of the stitches, fine to chunky |
| `fuzz` | 0.5 | 0 to 1 | How many stray fibres stand out of the wool |
| `twist` | 0.6 | 0 to 1 | How much the plied yarn shows its twist |

Rows of knit V stitches follow the strokes, so a bend in a digit bends the knitting, and the yarn rolls over at the edge, with stray fibres around it. A small round part such as a decimal point becomes a pompom. The yarn is the label's `color`, so a colour scale turns it from cool to warm with the reading. A heavy font (`font-axes: {wght: 900, ROND: 100}`) gives the stitches room.

**`mercury`**

| Setting | Default | Range | |
|---|---|---|---|
| `beads` | 0.2 | 0 to 1 | How many loose beads lie around the letters |
| `contrast` | 0.75 | 0 to 1 | How dark the dark parts of the reflection are |
| `tint` | 0.5 | 0 to 1 | How much of the label's colour shows in the metal |
| `ripple` | 0.4 | 0 to 1 | How uneven the surface is |

Made for a barometer. The metal mirrors a bright ceiling, a dark horizon and a floor in the label's `color`. Set `beads: 0` on a number with a decimal point, so no loose bead is read as one.

**`wind`**

| Setting | Default | Range | |
|---|---|---|---|
| `speed` | 0.45 | 0 to 1 | How hard it blows: 0 calm and tidy, 1 a gale with long streamers |
| `angle` | 0.0 | -180 to 180 | Where the wind blows to on screen, degrees anticlockwise from rightward |
| `density` | 0.5 | 0 to 1 | How many threads |
| `fine` | 0.5 | 0 to 1 | How fine the threads are: 0 thick yarn, 1 hair |
| `curl` | 0.35 | 0 to 1 | How turbulent the air is |
| `body` | 0.6 | 0 to 1 | How solid the letter is beneath the threads |

**`wood`**

| Setting | Default | Range | |
|---|---|---|---|
| `build` | `logs` | `logs`, `sticks`, `bundle`, `bark`, `lumber`, `cut` | One hefty gnarled branch for each stroke, with forks, stumps and sawn or broken ends, one thin stick bent along each stroke, many of them laid across each other, torn and curled pieces of bark, planks sawn to length and nailed together, or the letter cut in one piece from glued boards |
| `kind` | `oak` | `oak`, `walnut`, `pine`, `birch`, `cherry`, `drift` | The tree. It sets the bark, the colour and grain of the wood, and the leaves. `drift` is grey driftwood without bark |
| `twigs` | -1 | -1 to 1 | How many side twigs grow out of it, on any build. -1 is a few on logs, and none on the others or on small text |
| `leaves` | 0.0 | 0 to 1 | How many leaves the twigs have: lobed on oak, needles on pine. Leaves bring twigs with them |
| `thick` | 1.0 | 0.5 to 1.2 | How thick logs, sticks and planks are, a share of the stroke |
| `bend` | 0.4 | 0 to 1 | How crooked logs and sticks are. At 0 a log follows the letter |
| `bark` | 0.7 | 0 to 1.5 | How deep the bark is, or how strongly the grain of lumber stands up |
| `knots` | 0.5 | 0 to 1 | How many knots there are |
| `tint` | 0.0 | 0 to 1 | How much the label's colour shows through the wood |

```yaml
text-effect: {style: wood, kind: birch}
text-effect: {style: wood, build: sticks, kind: pine, leaves: 0.5}
text-effect: {style: wood, build: lumber, kind: walnut}
```

In logs and sticks the middle line of every stroke is a branch. It is split where it turns a corner, so a 7 is two logs with one lying over the other. A ring is one branch bent round until its end lies on its start, and a dot is a short piece of a log standing on its end. You look from the left and a little from below, so each log shows its sawn end only where that end faces you. Lumber is cut out of a tree that grew for it: the arches, the knots and the end grain on the cut sides are the same year rings. Lumber and `kind: birch` are the easiest to read on a dark card, also when small. On shapes, logs and sticks suit thin outlines (bars, arcs and icons), because a wide filled card has no stroke to follow; `bark` and `lumber` suit any shape.

![The six looks](../../design-references/text-looks.png)

Pictures of a look without the app: `python src/LevityDash/devtools/text_looks.py cloud out.png --vary puff=0.2,0.5,0.8`.

### Fireflies

`fireflies` is different from the other looks: it is an **overlay**, so it never draws the letters and never hides them. It
stacks over any look or effect, and in a list it is moved last, so `[moss, fireflies]` and `[fireflies, moss]` both sit
fireflies over moss:

```yaml
text-effect: [moss, {style: fireflies, count: 8}]
text-effect: [moss, {style: fairy, count: 8}]
```

Write `fireflies` for the glow alone, or `fairy` for the same glow with two tiny fluttering wings and a faint sparkle trail
of the last three positions. `firefly` is the same as `fireflies`. (The parser's `style` key names the look, so the variant
is written as the style name: `{style: fairy, ...}`, not a second `style` key.)

The still half (a row of glow sprites and the home points, taken from the band round the outline and favouring the side
away from the light) is drawn once per text, size and light, like any other look. The moving half is a tiny item per looked
item: each firefly is one small pixmap of the sprite, moved along a slow Lissajous path round its home and blinked (a
smooth on and off, each its own period of 2 to 7 s). One shared timer ticks every field on the board at the fastest `fps`
asked for (12 by default, never above 20); a dot that has not moved or changed enough for a tick is left alone, and when
nothing is visible, in a scene and on screen the timer stops. Moving never makes a new look picture: only a change of
light, size, ink or text does that, once, as for any look.

| Setting | Default | Range | |
|---|---|---|---|
| `style` | firefly | firefly \| fairy | The sprite (`fairy` adds wings and a trail) |
| `count` | 6 | 0 to 20 | Fireflies per square text-height, capped at 40 per item; the whole board is capped at 120 dots (the rest are dropped with one warning) |
| `size` | 0.05 | 0.02 to 0.15 | How large the glow is, a share of the text's height |
| `color` | unset | | A warm tint, `#rrggbb`; empty follows the light: amber with the sun low, yellow-green as it dies, pale by day. The label's ink tints it a little |
| `blink` | 0.6 | 0 to 1 | How deep the blink goes; 0 is steady |
| `speed` | 0.5 | 0 to 2 | How fast they drift |
| `drift` | 0.25 | 0 to 0.4 | How far from home they wander, a share of the text's height (a dot is clamped inside the picture, so a larger drift only wanders as far as the look reaches) |
| `fps` | 12 | 4 to 20 | Frames a second (the field never runs above 20) |
| `glow` | 0.7 | 0 to 2 | How bright the glow is |
| `night` | 1.0 | 0 to 2 | How much stronger at night than by day |

**Night.** Fireflies follow `canvas.light` (`lib/light.py`): by day they are almost nothing (about a tenth of `night`),
and from civil twilight to deep night they are at full strength. The sprite colour and brightness are part of the still
picture (made again, once, when the light changes enough, like any look); the field also reads `lib/light.py` once a
minute and fades each dot's opacity without remaking the picture, so a live sunset brings them out without a rebuild.
Under cloud they are dimmer and fewer (`overcast` scales the count and the glow). With a fixed `light` (or no
`[Location]`) the light is neutral daylight, so they stay faint: fireflies are a dusk-and-night effect.

**On shapes** the habitat is the outline of the bar, gauge, graph fill or card, and every size is a share of the shape's
thickness (so `size: 0.15` on a card, where the thickness is a fifth of its shorter side, is about 3% of that side). On a
bar or gauge the field is a child of the layer inside the reveal clip, so dots outside the value are hidden for free and a
moving value makes nothing new. A card's fireflies may glow a little past its edge, as moss does.

**Cost.** The sprites are `QPixmap`s made once and never redrawn; a tick moves and fades a few tiny pixmap items and Qt
repaints only their own rectangles, never the field or the look picture. One timer serves the whole board, and it stops
when no fireflies are visible, in a scene and on screen. Measured on a dev board (1440x900, offscreen raster, event loop
pumped for 8 s, three runs): one field of 12 dots adds about 0.05 to 0.15 s of CPU over the idle loop (roughly 0.5 to 2% of
one core); six fields and 91 dots add about 0.3 s (3 to 4%). Keep `count` modest on cards and bars: with a card's thickness
as the unit, the default 6 per square text-height reaches the 40-dot cap on any card, and the board cap is 120.

On the Quick board (`LEVITY_QUICK_BOARD`; `LEVITY_QUICK_SPRITES` on) the whole field is instead baked into one looping
sprite atlas played by Quick itself: 4 s at the field's `fps` (12 by default, 48 frames; the last half second cross-fades
into the start so the loop has no seam), at most 8 MiB per field (a bigger field is baked at a lower resolution). It is
one Quick-drawn sprite, not a scene item per dot, so a moving field no longer dirties a tile or re-captures its card;
the Python tick only follows the picture and the once-a-minute night fade. A field inside a clipping ancestor (a bar's
or gauge's reveal clip) still uses the scene field above, because a Quick sprite cannot be cut by that clip.
`LEVITY_QUICK_SPRITES=0` and other boards keep the scene field as described above.

## The sun

An overcast sky spreads the light: with OpenMeteo's `environment.light.irradiance.direct` and `.diffuse` the share of diffuse light decides it (else `environment.clouds.cover.cover`, once well over half), and shadows grow up to four times softer and fade to almost nothing (`lib/light.overcast`).


A `shadow` falls away from the real sun above your `[Location]`: long and sideways at sunrise and sunset, short and straight down at noon, and it swings through the day. At night the moon throws a faint one, scaled by how much of it is lit. With both down there is no light and the shadow fades out. The sun is faded in over the last few degrees of twilight, so it does not snap.

`[Display] facing-direction` (see [Application configuration](../app.md)) says which compass direction the screen looks toward, south if unset. A sun to the right of that direction lights the text from the right, so the shadow falls left. With the sun in line with the screen the shadow still drops a little downward, so it never disappears. A fixed `light` ignores the time and the facing direction.

The shadow follows the sun: once a minute its strength is set again, and its picture is made again when the sun has moved it a pixel or its softness has changed. A sun-lit `emboss`, `bevel` or `extrude` (`light: sun`) is rebuilt when the light has turned 4 degrees.

## Stacking

A list stacks effects, drawn in order:

```yaml
text-effect:
  - {style: goo, spread: 0.012}
  - {style: bevel, depth: 0.04, color: '#8f98b0'}
  - {style: shadow, depth: 0.2, softness: 0.09}
```

A `goo` in the list draws the bevel and the shadow itself, from the blob, so they follow the blob and not the letters (see below). Other lists are simply layered. An overlay look (`fireflies`) is always moved to the end of the list, so it draws over the rest: `[moss, fireflies]` and `[fireflies, moss]` are the same stack.

## How it is drawn

Nothing here uses `paint()` in Python or a `QGraphicsEffect`, so a dashboard full of text stays smooth.

**Vector styles** (`shadow`, `emboss`, `deboss`, `bevel`, `extrude`). Each look is one or a few child items of the text item, built once from the letters' outline. A child inherits the text's transform, so it scales and turns with the letters and every size is naturally a share of the height. Layers behind the text have a negative z and `ItemStacksBehindParent`; the lit and dark edges of a `bevel` sit above it.

- `shadow` is one picture behind the letters: the outline blurred three times, tight, middle and far (`lib/shadowstack.py` has the ratios, `lib/ui/shadows.py` paints them). It is made when the text or the light changes and only copied after that. Cards with `raised`, a goo's `cast` and a graph's lines, icons, bars and value labels use the same three layers; on a graph each is sized by the mark that throws it, and a fill or a glow throws none.
- `bevel` is six nested strips: each is the part of the letters within a distance of the edge toward (lit) or away from (shaded) the light, found by subtracting the outline moved toward the light from itself. The strips pile up at the edge, so the light fades smoothly inward.
- `extrude` sweeps the outline along the shadow direction in six steps.

**Goo.** One picture, made in `numpy`/`scipy` when the text is built (capped at 160,000 pixels before supersampling):

1. The letters are drawn into a mask at `supersample` × the display's pixel scale.
2. **The eroded core.** The letters are pulled in by `erode` (a distance transform, keeping what is deeper than that).
3. **The field** (`model: field`). Each connected part of the core gets its own signed distance field *dᵢ*, and the parts are joined with an exponential smooth minimum, *−k·log Σ exp(−dᵢ/k)* with *k* = `merge`. That is a sum of falloffs, one per part: a part alone keeps its exact shape (its own term is the whole sum), and two parts' pulls add up only where they are close, which is where a neck forms. It is computed from the nearest part outward so it never overflows, and each part's distance only in its box plus 12·*k*, past which its pull is under e⁻¹².
4. `round` blurs that distance field: convex corners pull in, concave ones and necks fill.
5. The field is grown back by `erode + spread`, the wobble added in the band outside the letters only, and turned into coverage with a one-pixel anti-aliased edge.
6. **The finish** (optional, `blur` > 0): the coverage is blurred with the chosen kernel and cut again at `finish-cut` ± `finish-range`/2. This is the classic "blur then threshold" goo filter, with its own knob.
7. The eroded core grown back (the letters, with rounded corners) is laid over the result with `max`, so the picture can never thin away.
8. **The surface.** The distance in from the blob's edge becomes a height: a quarter circle `dome` wide and `relief` × `dome` high, softened so the middle of a stroke has no crease. Its normals are lit by the bevel's light: diffuse (mixed toward white facing the light and toward the bevel's `color` away from it, by the bevel's `strength`), Blinn-Phong specular (`gloss`, `shine`) and a Fresnel-like rim (`rim`).
9. A `shadow` is the blob moved along the shadow direction and blurred, composited under it.
10. The picture is averaged back down by `supersample` (it is premultiplied, so a plain mean is right) and shown as one pixmap item.

The `ramp` model replaces 3 to 5 with the first goo: a linear ramp out from the eroded core to `erode + spread`, moved by `cut`/`range` and shaped by `edge`, then always blurred and cut with the same `cut`/`range`. Because the ramp and the finish share one cut, they cannot be tuned apart; that and the nearest-letter ramp (letters do not add up, so a bridge is only blur) are why the field model replaced it.

**Wobble.** `wobble` adds a smooth noise field to the distance field in the band outside the letters, so the blob's outer edge ripples. The field is a handful of travelling sine waves of different directions, each with a whole number of cycles over the loop, so it repeats seamlessly. `wobble-size` is the wavelength, `wobble` the amplitude (as a shift of the cut, scaled by the blur radius so it moves the edge by about that share of the height). The letters are laid back over the blob after the cut, so wobble can only move the edge outward from them. With `wobble-speed` above 0, `wobble-frames` frames of the loop are made up front (so a build costs ten times more) and one timer swaps the pictures at about 15 per second; with it at 0 there is one frame and no timer.

The result is one pixmap item, so a minute change is one picture swap. A vector version (stroking the outline out and back, a morphological closing) was tried first and abandoned: Qt's path booleans leave thin strings between letters where two strokes overlap, and it took tens of seconds to build a clock.

## Goo as a change animation

`change-animation: goo` uses the same technique to move between two texts. At the start of a change, the old and new text are drawn into two masks. For each of 8 to 16 frames the masks are mixed (`old * (1 - k) + new * k`), blurred (the blur grows to a peak in the middle and back to nothing), and cut at `0.3 * max(1 - k, k)`: the threshold follows whichever text is stronger, so neither vanishes while the other is still weak. The first and last frames are the plain masks, so the change starts and ends exactly on the text. Every frame is made up front as a pixmap; playing it is one `setPixmap` per tick. With `text-effect: goo` the final blob and the last frame of the transition share one threshold, so the text settles into the same shape.

Tuning lives at the top of `texteffect.py` (`MAX_GOO_PIXELS`) and in `_Goo` in `valuechange.py` (`BLUR`, `GAIN`). A higher gain is a harder edge; a lower cut is fatter blobs.

## Making milk

For the look of hovering spilled milk (the `milk-clock` preset):

```yaml
font: Allo Variable
font-axes: {wght: 900, ROND: 100}   # heavy and fully round
corner: 0.05
color: '#fbf7ec'                    # cream, not white
text-effect:
  - {style: goo, spread: 0.012}
  - {style: bevel, depth: 0.04, color: '#8f98b0', strength: 0.9}
  - {style: shadow, depth: 0.2, softness: 0.09, color: '#0c1424'}
```

Keep the goo `spread` small so the digits stay legible: past about 0.03 the 4's hole fills and neighbours fuse. For milk that pools, raise `liquidity` (or `merge`) rather than `spread`. For a glossy liquid, use a coloured ink with `gloss: 0.8`; a near-white ink cannot show a highlight. A cream face with a cool grey-blue shade and a dark blue shadow reads as milk; pure white and black read as plastic.

## Thermal goo

A goo can follow a temperature, made for a temperature value (`72°`): lava-lamp wax when it is warm, cut ice when it is cold, the plain goo across your comfort band. It is opt-in, one more key on the `goo`; nothing changes without it:

```yaml
text-effect:
  style: goo
  spread: 0.015
  thermal: {temperature: 38}                  # °C, or '100°F'
  # thermal: {temperature: -8, solid-at: 0.5, rond-cold: 0, bevel-hardness: 1, hot-above: 14}
```

The comfort band is `[Comfort] low` and `high` of the config (12 to 22 °C when the config says nothing; `comfort-low` and `comfort-high` override it here). The look is full `hot-above` degrees over the high end and `cold-below` under the low end, and eases in between (`softness`, `curve`).

- **Colour** near comfort is the app's own temperature scale (`$temperature`, moved with `[Comfort]`, mixed in Oklab), so the number is the colour of the same temperature on a gauge or a graph. Further out (`palette-reach`) the ends are clamped to a lava palette and an ice palette, so hot never goes pink or purple and cold never goes violet. `colour-amount: 0` keeps the label's ink.
- **Gradient**: each glyph carries a colour gradient, never a flat fill. Wax is lit from inside and below: `wax-core` (yellow-orange) in the hot middle and low part, through `wax-mid` (red-orange), to `wax-edge` (deep red) at the top and the edges. `wax-angle` (where the heat comes from, 270 below), `wax-inside` (how much deeper in is hotter), `wax-contrast`, `wax-bias` and `wax-shade` (the side turned from the light) shape it. Ice runs from `ice-top` (pale, near-white blue on the lit face) through `ice-mid` to `ice-deep` (deeper cold blue lower and inside), with `ice-angle`, `ice-inside`, `ice-contrast` and `ice-bias`.
- **Roundness**: the label's `ROND` font axis follows the temperature, so the outline itself changes: `rond-cold` (default 0, sharp) at full cold, the label's own at comfort (`rond-own`, else the `font-axes` ROND, else 100), `rond-hot` (default 100) at full heat, reached by `rond-reach` of the way out. A font without a `ROND` axis keeps its outline.
- **Weight**: the `wght` axis follows too: `wght-cold` (default 500, thinner) at full cold, the label's own at comfort (`wght-own`, else the `font-axes` wght, else its font weight), `wght-hot` (default 900, Allo's maximum) at full heat, reached by `wght-reach` of the way out. The lava palette arrives gradually: `wax-reach` (default 0.9) is how far over comfort it has fully taken over, so about 29 °C is warm amber wax and 45 °C full lava.
- **Hot** is lava-lamp wax: smooth and glossy, with no texture. The letters merge and spread more as it warms (`spread-hot`, `liquidity-hot`, `viscosity-hot`, `dome-hot`), the glow is `wax-depth` deep and the edge stirs slowly (`wobble-hot`).
- **Cold** is sharper and less merged as it gets colder: the goo fades out, and from `solid-at` of the way to full cold it is gone. The letters are then solid ice drawn as one picture (`thermal_overlay.ice`): a hard chamfer `solid-depth` wide, cut in flat facets, the ones facing the light (`bevel-angle`) bright (`bevel-lit`) and the ones facing away dark (`bevel-shade`) with a sharp line along each edge (`bevel-line`). `bevel-hardness` goes from a smooth ramp (0) to two flat tones (1), `bevel-facets` cuts a curved edge into n flat facets (0 keeps it smooth), `solid-spread` blurs the edge (0 is crisp) and `solid-strength` scales the contrast. A light frost sits on the flat face (`frost-amount`, `frost-grain`, `frost-reach`). No crystals, no cracks.

`temperature` is a number today; binding it to a live data key is not built yet (`TextEffectLayer._thermalTemperature` is where it would go). Both ends have a gradient the goo's own surface lighting is laid over, which the GPU path cannot make, so a thermal goo away from comfort is drawn on the CPU (`lib/ui/thermal_overlay.py`).

The thermal lab (`poetry run python src/LevityDash/devtools/thermal_lab.py`) slides a temperature through a temperature reading (in °C or °F), with the whole range in small previews under it, a control for every key, and `--filmstrip out.png --from -20 --to 45` to write the sweep without a window.

## Trying it

The text effect lab is a dev-only window for playing with these numbers and copying the result out:

```sh
poetry run python src/LevityDash/devtools/text_effect_lab.py
```

It draws a real label on a gradient ground (the dusky `milk-clock` ground by default; a toggle for the live sky, a light or a dark ground) and edits it through the label's own properties, so the preview is what a dashboard gets. On the right: the text and its font (`wght`, `ROND`, `corner`, `tracking`, colour); the effects list (add, remove, reorder; each entry shows only the controls its style reads); the light (a fake sun swept through a day, the facing direction, the moon or no light, or the real sky); and the change animation, with a button that changes the value so it plays. *Presets* starts from the shipped looks in [`text-effects.levity`](https://github.com/noblecloud/LevityDash/blob/docs/docs/design-references/text-effects.levity) or the `milk-clock` preset.

*Copy code* puts the `text-effect:` (and `font-axes`, `change-animation`) YAML on the clipboard with only what differs from the defaults; *Save as…* writes a one-label `.levity`; *Save PNG (2x)* writes the preview at twice its size in full colour. It runs on its own stage and reads no user config.

### Every style and look: the text playground

```sh
poetry run python src/LevityDash/devtools/text_playground.py
poetry run python src/LevityDash/devtools/text_playground.py --shot out.png [--effect cloud] [--text 72°] [--light golden] [--ground card]
poetry run python src/LevityDash/devtools/text_playground.py --selftest   # cycles every effect offscreen
poetry run python src/LevityDash/devtools/text_playground.py --list       # every effect and look setting
```

`text_playground.py` puts every effect on one real label: each style, every look, the `firefly`/`fairy` aliases and a few stacked cases (`moss + fairy`, `cloud + fireflies`, `shadow + fireflies`, `goo + bevel + shadow`). It edits the text, font and axes (`wght`, `ROND`, text height), ink, one of four lights (day, golden, overcast, night) and a ground (day, golden, overcast, night, black, card, board, grid). A look's parameter controls are built from its module's `SETTINGS` (defaults and ranges); the vector styles show the common keys and the goo's own. The animation controls drive the board's real timers — the fireflies field, the goo's wobble/hover and the colon's orbit (the other looks are still pictures on the board, and the window says so): Play/Pause, a time scrubber, fps and a still toggle. It reads out the render time and whether the picture was drawn on the GPU (`render_gpu`) or the CPU, puts the paste-able `text` / `font-axes` / `color` / `text-effect` YAML on the clipboard, and resets. `--shot`, `--selftest` and `--list` never show a window or take the front.

## Notes

- A label can have a `text-effect` and a `change-animation` at the same time. A look that replaces the letters keeps its picture up instead of animating the change: the animation would have to hide the look and roll plain letters.
- `light: sun` effects need a `[Location]` in the config. Without one the light falls back to the top left.

## Lava and ice

`lava-ice: true` on a temperature's `valueLabel` turns the number to moving lava at 86°F and above and to clear ice at 34°F and below. Between the two the label keeps its own look, `text-effect` included. Set the limits with `lava-ice: {lava-from: 90°F, ice-until: 28°F}`; any temperature unit works.

Add `stone: true` (`lava-ice: {stone: true}`, or with your own `lava-from`/`ice-until`) and the number is a carved block of stone in the mild range instead of the label's own look. Its cracks tell the temperature: they glow below the lava end, go dark and dry around 60°F, let water out that soaks the stone and runs down it from about 55°F, and below freezing that water grows into ice from the cracks and edges until only clear ice is left (14°F at the default limits). The lava itself crusts over as it cools from 97°F to 86°F. It moves only while the cracks glow (20 fps) or water runs (15 fps). It needs the Quick board, and it is off by default, so every existing label keeps its look. The table is in `devtools/lava_quick/README.md` (Stone).

To see it live, `python src/LevityDash/devtools/thermal_playground.py` opens a playground with one -10..110 °F control on the board's own path: the numeral follows the temperature, and a readout lists the look, how far each thing has gone, the bake and the fps cap. `--shot OUT.png [--temp F] [--ground G]` and `--selftest` are non-focusing and open no visible window; `--list` prints the scenarios, grounds and boundaries.

It needs the optional `wgpu` package (`poetry run pip install "wgpu==0.25.0"`). Without it the label simply keeps its own look. The pictures are drawn on a worker thread, 12 a second for lava and 20 while a drop falls (`LEVITY_LAVA_FPS=8,16` changes both, `LEVITY_LAVA_ICE=0` turns the effect off). Ice is still: it is drawn again only when the sky behind it changes. A new number takes a second or two to prepare the first time, and the old one stays up until then. Only whole degrees are drawn this way, and only digits at least 34 px tall.

The `cloud`, `snow`, `moss`, `wool`, `wind`, `water`, `neon` and `mercury` text looks are drawn on the GPU with the same optional `wgpu` package (`poetry run pip install "wgpu==0.25.0"`). They make the same picture faster; without `wgpu`, or with no usable graphics adapter, the CPU draws them as before and the look itself does not change. The CPU still prepares each look's shape and seeded geometry (outlines, height fields, shoots, stitches, the thread lines); the per-pixel lighting, shadows, diffusion blurs and colour run in WGSL on the same float textures, and the result matches the CPU look. `dirt` and `wood` are drawn on the CPU. The remaining looks follow on the same GPU code.

## On shapes: `effect`

The same effects dress anything the board draws, not only letters. It is opt-in: a shape with no `effect` draws as it always did. The effect takes everything `text-effect` does (a style, a mapping, a list that stacks), and one code path serves both, so a look added for text works on shapes the same day.

| Where | Write |
|---|---|
| A bar's fill | `fill: {color: '#ff8a5c', effect: cloud}` |
| A gauge's fill | `fill: {weight: 16%, color: '#7ee8c8', effect: {style: neon}}` |
| The area under a graph line | `plot: {type: plot, fill: {opacity: 0.9, base: 70, effect: moss}}` |
| A card (a `border` with a `fill`) | `border: {enabled: true, radius: 14%, fill: '#3a7d44', weight: 0, effect: moss}` |
| An icon | `text-effect: neon` on the `text` item that holds it (it always worked) |

![Every effect on a gauge, a bar, a graph fill, an icon and a card](../../design-references/shape-effects/shape-effects.png)

Sheet: [`shape-effects.levity`](https://github.com/noblecloud/LevityDash/blob/docs/docs/design-references/shape-effects/shape-effects.levity), written by `make.py` beside it.

**Sizes.** On letters every share is of the text's height. On a shape it is of the shape's thickness: a bar's or an arc's weight, a graph area's height times 0.3, a card's shorter side times 0.2. So `depth: 0.07` on a 20 px bar is a 1.4 px shadow.

**Colour.** The effect is made in the fill's colour. A `color: zone` or a gradient fill takes the colour at the value's end, in steps of 16 per channel, so a creeping value does not remake the picture at every tick. `opacity` on the fill scales the effect.

### What works where

| Effect | On a shape |
|---|---|
| `shadow`, `emboss`, `deboss`, `bevel`, `extrude`, `goo`, `readable` | Any outline, as they are. Subtle on a thin bar, as on thin letters. |
| `cloud`, `water`, `moss`, `dirt`, `snow`, `wind`, `wool`, `mercury` | Any outline, as they are. `moss`, `dirt` and `mercury` have their own materials and ignore the colour's hue. A big flat area (a card) shows the material's whole pattern, which suits `moss`, `wool`, `snow` and `cloud`; `water` and `mercury` read best on a line-shaped fill. |
| `wood` | Logs, `build: sticks`, `bundle` and `lumber` take thin outlines, as they are: a bar, an arc, an icon. A wide area or a card has no strokes to follow, so use `build: cut` or `build: bark` there. |
| `neon` | A tube along the middle of the shape, which is right for a bar, an arc or an icon. For an area or a card write `{style: neon, outline: 1}`: the tube runs round the edge instead. |
| `fireflies` | Over the shape, never in place of it: the habitat is the shape's outline and the dots are clamped inside the picture. Works in a list with any look (`[moss, {style: fireflies}]`). A bar or gauge's reveal clip hides the dots outside the value for free. |
| `lava`, `ice` (the temperature look) | Not carried over: they are about a temperature reading, not a shape. |

### Moving values

A bar or an arc changes with its value, and a look takes seconds to make. So the picture is never made for the value. The whole fill (the track from its start to the end of the range) is dressed once, and the value only moves a clip that reveals it (square across the stroke at the value, with room at the sides for the glow and the shadow). A value that moves makes nothing new; a new picture is made only when the colour, the size or the light changes. While it is being made the plain shape shows, and a picture made for the old size is stretched to the new outline meanwhere, so a resize never shows the wrong size. A graph fill is dressed again when the graph's own picture is (the data changed), on the same worker as the letters' looks.

A bar's fill with `grow: true` is the exception: the picture is made for the value as it is (in steps of 1%) instead of revealed, so the end of the fill keeps the look's own edge, a cloud's puffy top rather than a straight cut. It is remade when the level moves, so use it for a value that changes slowly (cloud cover, soil moisture), not for one that ticks. A picture made for the previous level is stretched to the new one meanwhile. `fill: {color: '#fff', weight: 84%, grow: true, effect: {style: cloud, puff: 1.5, detail: 0.15, softness: 0.9, shade: 1}}` on a cloud card's three bars is the shipped example; the weight is under the track's so the swell stays inside it.

An effect on a fill with `segments` dresses the cells, revealed up to the last one the value reaches. A bar's ticks, markers and text are painted over the dressed fill. A card with `glass` keeps its glass and ignores `effect`.
