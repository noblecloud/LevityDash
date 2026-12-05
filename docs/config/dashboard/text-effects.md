# Text effects

`text-effect` gives a label's letters a lit look: a drop shadow thrown by the real sun, emboss, bevel, 3D extrusion, or gooey letters that run together like spilled milk. It is opt-in. Text with no `text-effect` draws as it always did.

```yaml
- type: text
  text: 72°
  text-effect: shadow
```

![The effects side by side](../../design-references/text-effects.png)

Examples: [`text-effects.levity`](https://github.com/noblecloud/LevityDash/blob/dev/docs/design-references/text-effects.levity) (every style), [`milk-clock.levity`](https://github.com/noblecloud/LevityDash/blob/dev/docs/design-references/milk-clock.levity) (all three stacked) and the `milk-clock` [preset](presets.md).

## Styles

| Style | Looks like |
|---|---|
| `shadow` | A soft drop shadow thrown by the sun. |
| `emboss` | The letters stand out of the surface: a bright edge toward the light, a dark one away from it. |
| `deboss` | The same, pressed in. |
| `bevel` | A chamfered edge, lit on the side toward the light and shaded on the other. |
| `extrude` | Solid 3D letters, extruded away from the light with a darker side. |
| `goo` | Neighbouring letters run together into rounded blobs. |

## Properties

Write a style (`shadow`), a style and a depth (`shadow 0.08`), or a mapping:

```yaml
text-effect: {style: extrude, depth: 0.12, light: top-left, color: "#334"}
```

| Key | Meaning |
|---|---|
| `style` | One of the styles above. |
| `depth` | How far the effect reaches, as a share of the text's height. Every style has its own default (shadow 0.07, emboss 0.03, bevel 0.035, extrude 0.14, goo 0.06). |
| `softness` | `shadow` only: how blurred it is, as a share of the text's height (0.05). |
| `spread` | `bevel` only: how large and soft the shading is, a share of the text height (0, a crisp edge). |
| `strength` | 0 to 3: how visible it is (1); past 1 the lit and dark edges overdrive. |
| `color` | The shadow, the dark side of an emboss or bevel, or the extruded side. Black, or a darker tone of the text, when unset. |
| `erode` | `goo` only: how far the solid core pulls in from the letters, as a share of the text height (0.03). Raise it to open a gap between the core and the glow; independent of `depth`. |
| `wobble` | `goo` only: how far the blob's outer edge wobbles, as a share of the text height (0, smooth). The letters themselves never move: only the goo around them. |
| `wobble-size` | `goo` only: the size of one ripple of the edge, as a share of the text height (0.3). Small is fizzy, large is a slow swell. |
| `wobble-speed` | `goo` only: wobbles per second, 0 to 4 (0). At 0 the edge is irregular but still; above 0 it ripples. |
| `liquidity` | `goo` only, 0 to 1 (0.5): how readily the letters flow together. Low is stiff: the goo hugs the letters. High is runny: it pools across gaps and fills in thin strokes. It sets where the finish cut lands. |
| `viscosity` | `goo` only, 0 to 1 (0.5): how thick the liquid is. Low is watery: crisp edge, thin necks between letters, lively wobble. High is syrup: round, soft, thick, and the wobble is small and slow. It sets the width of the cut, the size of the smoothing and the wobble. |
| `spread` | `goo`: how far the liquid reaches past the letters, a share of the text height; `depth` when not set. (`bevel`: how soft its shading is.) |
| `blur` | `goo` only: the width of the smoothing, a share of the text height. Unset, it follows `spread` and `viscosity`. |
| `blur-shape` | `goo` only: the kernel of the smoothing: `box` (flat, quick, squarer bridges), `tent`, `gaussian` (soft, the default) or `exponential` (long tails: letters far apart still pull on each other, so it bridges wider gaps and looks the most like liquid). |
| `blur-aspect` | `goo` only, 0.25 to 4 (1): the smoothing's height over its width. Above 1 the liquid pools downward like a drip, below 1 it spreads sideways. |
| `smooth` | `goo` only: a last softening of the edge after the cut, a share of the text height (0). |
| `erode`, `edge`, `cut`, `range` | `goo` only, the finer controls the three above are built from. `erode`: how far the solid core pulls in from the letters. `edge`: how fast the halo dies off. `cut` and `range`: where the finish cut lands and how wide it is; when set they override `liquidity` and `viscosity`. |
| `light` | Where the light comes from: `sun`, `top`, `top-left`, `top-right` or `{azimuth: 120, altitude: 30}` in degrees. A `shadow` follows the sun unless told otherwise; the other styles are lit from the top left unless you write `light: sun`. |

Every size is a share of the text's height, never pixels, so a label looks the same at any size. A size written in pixels is rejected. The property cascades through `shared:` like any label property.

## The sun

A `shadow` falls away from the real sun above your `[Location]`: long and sideways at sunrise and sunset, short and straight down at noon, and it swings through the day. At night the moon throws a faint one, scaled by how much of it is lit. With both down there is no light and the shadow fades out. The sun is faded in over the last few degrees of twilight, so it does not snap.

`[Display] facing-direction` (see [Application configuration](../app.md)) says which compass direction the screen looks toward, south if unset. A sun to the right of that direction lights the text from the right, so the shadow falls left. With the sun in line with the screen the shadow still drops a little downward, so it never disappears. A fixed `light` ignores the time and the facing direction.

The shadow follows the sun once a minute by moving its layers, which costs nothing. A sun-lit `emboss`, `bevel` or `extrude` (`light: sun`) is rebuilt when the light has turned 4 degrees.

## Stacking

A list stacks effects, drawn in order:

```yaml
text-effect:
  - {style: goo, depth: 0.035}
  - {style: bevel, depth: 0.04, color: '#8f98b0'}
  - {style: shadow, depth: 0.2, softness: 0.09}
```

A `goo` in the list draws the bevel and the shadow itself, from the blob, so they follow the blob and not the letters (see below). Other lists are simply layered.

## How it is drawn

Nothing here uses `paint()` in Python or a `QGraphicsEffect`, so a dashboard full of text stays smooth.

**Vector styles** (`shadow`, `emboss`, `deboss`, `bevel`, `extrude`). Each look is a few child path items of the text item, built once from the letters' outline. A child inherits the text's transform, so it scales and turns with the letters and every size is naturally a share of the height. Layers behind the text have a negative z and `ItemStacksBehindParent`; the lit and dark edges of a `bevel` sit above it.

- `shadow` is nine stacked copies, each wider and fainter than the last (a stroke around the outline), so the falloff is soft with no blur filter.
- `bevel` is six nested strips: each is the part of the letters within a distance of the edge toward (lit) or away from (shaded) the light, found by subtracting the outline moved toward the light from itself. The strips pile up at the edge, so the light fades smoothly inward.
- `extrude` sweeps the outline along the shadow direction in six steps.

**Goo.** Gooey letters are a *metaball*: blur a mask of the letters and cut it at a threshold, and shapes that are close run together into rounded blobs. It is done in `numpy` on one picture the size of the text, made when the text is built:

1. The letters are drawn into an 8 bit mask at the display's pixel scale (capped at 160,000 pixels).
2. The mask is blurred and cut a little under 0.5, with a steep gain (the edge is only about 1/40 of the intensity wide, so it stays crisp). The cut is under half so thin strokes keep their weight.
3. The letters are laid back over the blob, so a stroke is never thinner than the font draws it.

A `bevel` in the same list is shaded from this blob: blur the blob into a height field, take its gradient, and light it from the light's direction. Where the surface tilts toward the light it is mixed toward white, away from it toward `color`. The blur radius is the bevel's `depth`, so a bigger depth is a rounder, softer edge. A `shadow` is the blob moved along the shadow direction and blurred, composited under it, so it floats clear of the blob like a hovering drop.

**Wobble.** `wobble` adds a smooth noise field to the blurred mask before the cut, so the threshold contour, which is the blob's outer edge, ripples. The field is a handful of travelling sine waves of different directions, each with a whole number of cycles over the loop, so it repeats seamlessly. `wobble-size` is the wavelength, `wobble` the amplitude (as a shift of the cut, scaled by the blur radius so it moves the edge by about that share of the height). The letters are laid back over the blob after the cut, so wobble can only move the edge outward from them. With `wobble-speed` above 0, ten frames of the loop are made up front (so a build costs ten times more) and one timer swaps the pictures at about 15 per second; with it at 0 there is one frame and no timer.

The result is one pixmap item, so a minute change is one picture swap. A vector version (stroking the outline out and back, a morphological closing) was tried first and abandoned: Qt's path booleans leave thin strings between letters where two strokes overlap, and it took tens of seconds to build a clock.

## Goo as a change animation

`change-animation: goo` uses the same technique to move between two texts. At the start of a change, the old and new text are drawn into two masks. For each of 8 to 16 frames the masks are mixed (`old * (1 - k) + new * k`), blurred (the blur grows to a peak in the middle and back to nothing), and cut at `0.3 * max(1 - k, k)`: the threshold follows whichever text is stronger, so neither vanishes while the other is still weak. The first and last frames are the plain masks, so the change starts and ends exactly on the text. Every frame is made up front as a pixmap; playing it is one `setPixmap` per tick. With `text-effect: goo` the final blob and the last frame of the transition share one threshold, so the text settles into the same shape.

Tuning lives at the top of `texteffect.py` (`GOO_CUT`, `GOO_GAIN`, `MAX_GOO_PIXELS`) and in `_Goo` in `valuechange.py` (`BLUR`, `GAIN`). A higher gain is a harder edge; a lower cut is fatter blobs.

## Making milk

For the look of hovering spilled milk (the `milk-clock` preset):

```yaml
font: Allo Variable
font-axes: {wght: 900, ROND: 100}   # heavy and fully round
corner: 0.05
color: '#fbf7ec'                    # cream, not white
text-effect:
  - {style: goo, depth: 0.035}
  - {style: bevel, depth: 0.04, color: '#8f98b0'}
  - {style: shadow, depth: 0.2, softness: 0.09, color: '#0c1424'}
```

Keep the goo `depth` small so the digits stay legible: at 0.07 the 4's hole fills and neighbours fuse. A cream face with a cool grey-blue shade and a dark blue shadow reads as milk; pure white and black read as plastic.

## Trying it

The text effect lab is a dev-only window for playing with these numbers and copying the result out:

```sh
poetry run python src/LevityDash/devtools/text_effect_lab.py
```

It draws a real label on a gradient ground (the dusky `milk-clock` ground by default; a toggle for the live sky, a light or a dark ground) and edits it through the label's own properties, so the preview is what a dashboard gets. On the right: the text and its font (`wght`, `ROND`, `corner`, `tracking`, colour); the effects list (add, remove, reorder; each entry shows only the controls its style reads); the light (a fake sun swept through a day, the facing direction, the moon or no light, or the real sky); and the change animation, with a button that changes the value so it plays. *Presets* starts from the shipped looks in [`text-effects.levity`](https://github.com/noblecloud/LevityDash/blob/dev/docs/design-references/text-effects.levity) or the `milk-clock` preset.

*Copy code* puts the `text-effect:` (and `font-axes`, `change-animation`) YAML on the clipboard with only what differs from the defaults; *Save as…* writes a one-label `.levity`; *Save PNG (2x)* writes the preview at twice its size in full colour. It runs on its own stage and reads no user config.

## Notes

- A label can have a `text-effect` and a `change-animation` at the same time.
- `light: sun` effects need a `[Location]` in the config. Without one the light falls back to the top left.
