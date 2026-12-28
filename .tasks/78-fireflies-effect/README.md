# 78: fireflies / fairies that stack on any other effect

Neal asked on 12-28 for "fireflies/fairies that can be stacked on top of / combined with the other effects". Example: moss with fireflies over it. Code is paused for Claude until Saturday; Blask builds this. Read `docs/config/dashboard/text-effects.md` and, in the code, `lib/ui/text_effect.py` (`parseAll`), `frontends/PySide/texteffect.py` (`TextEffectLayer`, the wobblers and the goo's `float`), `lookpicture.py`, and `frontends/PySide/shapeeffect.py` (`ShapeEffect.layers`).

## Can effects be stacked today? Yes, with a catch

`text-effect` takes a list, stacked in order (`parseAll`: `[goo, bevel, shadow]`), and `effect:` on shapes takes the same, so `[moss, fireflies]` already parses once `fireflies` is a known name. Each entry gets its own `TextEffectLayer` (`ShapeEffect.layers`), and a look's picture is one still image made on the look worker. The catch: **stills only**. There is no motion in the look path: a picture is made once per text, size, colour and light. Fireflies move and blink, so a firefly that is a look picture would be remade at every frame (a 1 to 3 s job on lev's one worker, with a 48 MB cache): that is the thing to avoid. Designing how a layer can animate cheaply is part of this task.

## Design: sprites made once, moved by a light item

Split the effect in two:

1. **The look side (made once, like any look).** `lib/ui/textlooks/fireflies.py` (register `'fireflies'` in `LOOKS`; `SETTINGS`, `REACH`, `render`) renders what does not move: a small set of **glow sprites** (a soft warm disc with a bright core, plus a faint halo, in a few sizes, premultiplied, each about 0.05 text-heights across) and the **habitat**: where fireflies may be (the letters' outline and a margin round it, from `canvas.distance`: `-0.02 < distance < reach`, or the sheltered side away from the light), returned as an alpha mask and a list of home points. The render returns one RGBA picture that holds the sprites in an atlas row, plus the home points in the picture's metadata (extend `render` to allow a tuple `(image, extras)`, or put the points in the picture's first rows; pick the least invasive way and document it). Because it is a look, it is made once per size and light and lit by `canvas.light` (sprite colour from the light: warm yellow-green at dusk and night, nearly invisible by day).
2. **The motion side (cheap, every frame).** A small QGraphicsItem child of the layer (`FireflyField`, in a new `frontends/PySide/fireflies.py`) that holds the sprites and the home points and, on **one shared timer** for every field on the board (the pattern of `texteffect._wobblers`: one QTimer, ticking all fields), moves N dots (`count`, default 6 per text-height squared, capped at 40 per item) along slow Lissajous or noise paths around their homes, and blinks them (a smooth on and off, each its own period, 2 to 7 s, not in phase). Each tick draws only the dots (`drawPixmap` of the sprite at a position with opacity), and invalidates only the small rectangles the dots covered before and after, not the item. Tick rate: `fps` 12 (a firefly drifts slowly: 12 is plenty; never above 20). When the board is hidden or the item is off screen, the timer does not run for it.
   - Because the sprites come from the look picture and never change, motion never touches `lookpicture`. A change of light or size remakes the picture once, as for any look.
   - No remake loop: the field reads the sprites from the layer, and the layer calls it only when a new picture lands (`lookpicture._show` already calls into the layer; hook there). The field never asks for a remake.
3. **Stacking order.** `fireflies` should be drawn over the other effects. Document `[moss, fireflies]`; if someone writes `[fireflies, moss]`, move it last (or warn once). A fireflies entry never hides the letters or the layer under it (`_lookInk`: it is an overlay: it must not set the letters' opacity to 0 or replace the ink, unlike cloud or moss). Check in `texteffect.py` where `isLook` sets the ink hidden and give the overlay look a flag (`overlay = True` in the look module, read by `TextEffect.isOverlay`).
4. **Shapes.** `effect: fireflies` on a bar, gauge, graph or card goes through `ShapeEffect` like any look; the habitat is the shape's outline. For a moving value (bars, gauges) the field belongs to the whole fill and the reveal clip hides the dots outside the value for free (the clip is `ItemClipsChildrenToShape`, and the dots are children of the layer's item).

Fairies: a second sprite (`style: fairy`): the same glow with two tiny translucent wing shapes that flutter (swap between 2 or 3 wing frames in the sprite atlas, no extra drawing cost), and a faint sparkle trail (the last 3 positions as smaller, dimmer copies). Default `style: firefly`.

## Settings (defaults in parentheses)

`style` (firefly | fairy), `count` (6, 0..20 per square text-height, capped at 40 per item), `size` (0.05, 0.02..0.15: of the text's height), `color` (warm: a hue between yellow-green and amber; `ink` tints it a little), `blink` (0.6, how deep the blink goes; 0 steady), `speed` (0.5, how fast they drift), `drift` (0.25, how far from home, a share of the text's height), `fps` (12, 4..20), `glow` (0.7), `night` (1.0: how much stronger at night than by day; they should be nearly invisible by day, strong at dusk and night, since this follows `canvas.light.level`; for a live change of light the field reads `lib/light.py` and fades its opacity without remaking the picture, only the sprites' tint comes from the still), `seed` follows the label.

## How it follows sun and night

By day almost nothing (opacity about 0.1 times `night`); from civil twilight to deep night full strength. The field's opacity comes from `lib/light.py` (`level`), checked once a minute (as the shadow does: `texteffect` moves shadows once a minute), changed by `setOpacity`, which costs a repaint of the dots only. Overcast, rain and snow: fewer and dimmer (`overcast` scales count and glow down), none in heavy rain if the `environment.precipitation` key says so (optional, `when:`-style gate left to the board).

## Cost on lev, and keeping it low

lev has little spare CPU: the board runs at ~60 to 70% already. Budget: under 1% CPU per field at 12 fps with 12 dots. Rules: one timer for all fields; dirty rectangles per dot, not whole items; sprites are `QPixmap`s made once (device resolution), drawn with `drawPixmap` and `setOpacity`, no per-frame QImage, no numpy, no glow blur at run time; stop the timer when no field is visible; cap the total dots on a board (`MAX_DOTS` 120, then the rest are dropped with one warning). Measure with `LEVITY_FRAME_LOG` and `devtools/perf_probe.py`; show the numbers before and after, in the container and, if the Quick thread lets you, on lev. On the Qt Quick board the dots are scene items: they land in tiles/faces as part of the card, and a moving dot dirties its tile at 12 fps. Check the Quick board's tile-upload counts (`devtools/quick_board.py`, `LEVITY_BENCH_*`) with fireflies on one card; if it costs too much there, draw the fireflies as one Quick sprite layer instead (see how the rain and snow layer does it, `canvas/quickthermal.py` and the glass thread notes in `docs/tasks/`), and ask the Quick thread.

## The oversized-bounds trap (read this)

On 12-28 the cloud bars took lev's board down: the shape effect's "show everything" made a clip item the shape's bounds grown by 1e4, so the card's children bounds were ~20 000 units square and the Quick board captured a 1.6 billion pixel face (6.4 GB). A field of dots is exactly the kind of item that tempts a "huge rect": **`boundingRect` of the field is the habitat (the layer's picture rect), never the scene, and the dirty rects are the dots' own**. A wandering dot is clamped to the habitat. Test: with fireflies on a label, a bar fill and a card, the owner's `childrenBoundingRect()` stays within ~3x the owner's own size (`tests/ui/test_shape_effect.py::_near`). Also keep dots from moving the item's bounds as they move (set `boundingRect` once, from the picture).

## Files and tests

- `lib/ui/textlooks/fireflies.py` (the sprites and the habitat, Qt-free), registered in `LOOKS`; an `overlay` flag.
- `frontends/PySide/fireflies.py` (`FireflyField`, the shared timer), hooked from `lookpicture._show` and from `ShapeEffect` the same way as the picture.
- Docs: a section in `docs/config/dashboard/text-effects.md`: the settings table, "stacks over any look: `text-effect: [moss, {style: fireflies, count: 8}]`", the night behaviour, the cost note.
- Tests: `tests/ui/test_text_looks.py` (the sprites render, habitat non-empty, seed stable), a new `tests/ui/test_fireflies.py` (a field made once, ticking moves dots but makes no new look picture: count `lookpicture._render` calls as `test_shape_effect.py` does; the timer stops when hidden; the cap; bounds), and the stack case `[moss, fireflies]` parses and builds two layers.
- Show: `devtools/text_looks.py` for the still sprites; for motion, a short GIF or three frames a second apart from the offscreen board (set the clock with `--freeze-time` at dusk: `2026-12-22T16:28` is sunset in the scenarios). Look at each picture before showing anyone.

## Credit and licence

Own code only. Inspirations to credit if used: boids and flocking (Reynolds, an idea, not code); glow sprites as in most particle systems. No copied code, textures or data.

## Rules (from Neal)

New looks are opt-in; sizes relative; plain over over-designed; don't make everything glow (be smart about where it goes); tabs in Python; commit messages `type(Scope): summary`; straight to `dev` once tests are green, no PRs; never leave lev's board down.
