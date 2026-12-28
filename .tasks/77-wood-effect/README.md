# 77: a stick / branch / wood look (`text-effect: wood`)

Neal asked for it on 12-28 ("a stick/branch/wood effect"), next to the existing looks (cloud, water, neon, moss, snow, wind, wool, mercury). Code is paused for Claude until Saturday; Blask builds this. Read `docs/config/dashboard/text-effects.md` (the looks and the "On shapes: `effect`" section) first, and `src/LevityDash/lib/ui/textlooks/moss.py` and `wool.py`, which are the closest in kind.

## What it is

Letters (and, through `effect:`, bar and gauge fills, graph areas, card shapes and icons) built from twigs and branches: each stroke is a bundle of thin sticks laid along it, with bark, knots, a few small side twigs and cut ends. Opt-in, never a default. Same rules as every look: one still picture made on the look worker, then just a picture.

Two readings, pick one and name it in the docs: **`wood`** = the shape carved or cut from a branch (a dense, lit, barked surface, cut ends visible) and **`twigs`** (a second style setting, `style: twigs`, not a new look name) = loose sticks laid along each stroke, gaps showing between them. Start with the first and make the second a setting (`build: solid | twigs`, default `solid`). If it takes too long, ship `solid` only.

## Where it goes (own code, no new machinery)

- `src/LevityDash/lib/ui/textlooks/wood.py`: `REACH`, `SETTINGS` (name: (default, low, high, doc)) and `render(canvas, **settings)` returning premultiplied RGBA. Numpy and scipy only, no Qt.
- Register it: add `'wood'` to `LOOKS` in `lib/ui/textlooks/__init__.py` and to the "Looks" list in the docs. `text_effect.parse` finds a look by that tuple (`_lookSettings`), so settings, validation and the error messages come for free.
- Docs: a settings table in `docs/config/dashboard/text-effects.md` like the others, and a one-line entry in the looks list at its top.
- Test: `tests/ui/test_text_looks.py` has one parametrised case per look (renders, right size, not empty, seed stable). Add `wood`. Add the oversized-bounds check below.
- Try it without the app: `devtools/text_looks.py wood out.png [--vary build=twigs,wet=.2]`.

## What a look is given

`canvas.mask` (the letters, already padded by `REACH`), `canvas.px` (text height in samples: every size is a share of it), `canvas.distance` (signed distance to the outline, in text heights, negative inside), `canvas.stroke` (half the main stroke width), `canvas.ink` (the label's colour), `canvas.light` (`Lit`: direction `toward`, colour `key`, sky `ambient`, `level` 0 night to 1 day, `overcast`), `canvas.seed` (the same for the same label: the picture must not reshuffle when it is made again), `canvas.noise(size, salt, octaves)` and `canvas.rng(salt)`. Work at a higher resolution and average down, as moss does (`k = ceil(160 / px)`).

## Technique (build it in this order)

1. **A skeleton along each stroke.** The ridge of the inside distance (`distance` local maxima, as `Canvas.stroke` finds them) is the stroke's middle line. Take it as the main branch. A glyph is a handful of ridges; follow them, don't try to trace the font.
2. **Sticks.** Per stroke, lay 2 to 4 sticks along the ridge (a `bundle` setting), each offset sideways inside the stroke by a random share of its width, each a tapered capsule (width from `thick` at the middle to 0.6 of it at the ends), slightly bent (low-frequency noise on the offset, a share of the stroke width) and ending in a **cut end**: a flat pale disc with a few rings. Draw them back to front (a random order) so they overlap like a pile. Their union must cover the mask (stroke edges stay inside the letters' outline by about a tenth of the stroke, so the number reads), and nothing may leave `REACH`.
3. **Bark.** Along each stick, anisotropic noise: long in the stick's direction (stretch the coordinates by ~8:1 using the stick's local frame), two octaves, plus fine furrows (thresholded ridged noise, thin, a little darker). Colour from a small ramp (dark brown through grey-brown to a warm tan), mixed by the noise; `ink` pulls the average colour a little (`tint`, default 0.25) so a coloured label still reads as its colour.
4. **Knots and twigs.** A few knots per stick: a darker elliptical ring pair in the bark with the furrows bending round it (warp the furrow coordinates by a radial bump). A few short side twigs (`twigs`, default 0.5): thin capsules branching at 30 to 50 degrees, only near the outer edge, 1 to 2 text-heights long at most... no: at most a stroke width long, so a digit stays a digit. Leave leaves out; a `buds` setting (small green dots) is a nice extra, off by default.
5. **Light.** Treat each stick as a cylinder: normal from the distance across its width (`n = (u, sqrt(1 - u^2))` in the stick's frame), lit by `canvas.light.toward` with `key`, the shaded side lit by `ambient`, plus a small rim. Cast a soft contact shadow of the pile onto the sticks below (blur of the union shifted away from the light, 0.3 of a stick width). Night (`level` low): the same picture, darker and bluer, never black; moonlight is already folded into `Lit` by `lib/light.py`.
6. **Wet / mossy variants** are not needed here: combine with `moss` by stacking (see task 78 for how stacking works).

## Settings (defaults in parentheses, all shares of the text's height unless said)

`build` (solid | twigs), `bundle` (3, 1..6 sticks per stroke), `thick` (0.8, 0.3..1: stick width as a share of the stroke), `bend` (0.25), `bark` (0.7: furrow strength), `knots` (0.5), `twigs` (0.4), `tint` (0.25), `warm` (0.5: from grey driftwood to warm brown), `cut` (0.6: how visible the cut ends are). Keep the defaults readable at 1/10 of the screen's height; a number made of sticks must still read across a room (Neal's rule: big readable numbers).

## Cost on lev, and keeping it low

lev is a 2014 Intel MacBook (Retina, little spare CPU, ~1.2 to 1.6 GB resident). A look is made once per text, size, colour and light, on the single look worker; the cache is 48 MB (`lookpicture.CACHE_BYTES`), the size limit `MAX_LOOK_PIXELS` 700k. Aim for under 2 s for a 360 px number in the container (moss ~1 to 2 s, wool 3 to 6). Don't build per-pixel Python loops: draw sticks as a few dozen vectorised capsules per stroke (distance to a segment in numpy over its bounding box only), not over the whole canvas each. Never remake a picture for a value that ticks: use the number whole (`precision: 0`) on a hero value, or a label that changes slowly, as with the other looks. Do not put it on more than a few readings on one board.

## Shapes, not only letters

`effect: wood` works on bars, gauges, graph areas, cards through `frontends/PySide/shapeeffect.py` with no work in the look; the look sees a mask. A wide filled shape (a card) has no strokes to follow: the ridge of a fat shape is a blob. Either skip it (document: "wood is for text, icons and thin bars") or fall back to laying sticks in parallel rows across the area. Do the first.

## The oversized-bounds trap (read this)

On 12-28 the cloud bars took lev's board down: the shape effect's "show everything" set its clip item to the shape's bounds grown by 1e4, and the Quick board captured the card at the size of its children's bounds: 1.6 billion pixels, 6.4 GB. Rules for any look or item you add:
- No item may report bounds far outside the card it belongs to (`boundingRect`, `childrenBoundingRect`). A look's picture is the mask padded by `REACH` and nothing more; keep `REACH` honest and small (0.1 to 0.2 of the text's height: twigs stick out a little, no more).
- Never use a "huge rectangle" to mean "everything".
- Test it: in `tests/ui/test_shape_effect.py` (see `_near` and the bounds tests) the card's `childrenBoundingRect` must stay within about 3x the card. Add a case for `wood` on a text label and on a bar fill.

## Verify

1. `devtools/text_looks.py wood out.png` at three sizes, three lights (`--light sun|golden|overcast|moon` as the tool allows) and a few seeds. Look at each picture yourself before showing anyone. Full-colour PNG, never quantized.
2. `poetry run pytest tests/ui/test_text_looks.py tests/ui/test_text_effect.py tests/ui/test_shape_effect.py`. Known failures that also fail on clean `dev`: `test_font_axes`, `test_goo_wgpu`, `test_icons`, `test_canvas_renderer::test_conical_gradient...`; `test_memwatch` hangs in the container.
3. On the real board copy (never the live one): a hero value or an icon with `text-effect: wood`, rendered with `docs/design-references/starter/render.sh` or `render_dashboard.py --size 1440x900 --scale 2` (lev is 1440x900 points at 2x; at 1x px and mm sizes come out half as big).
4. On lev's Qt Quick board nothing extra is needed (tiles come from `scene.render`), but check CPU and memory for a few minutes after turning it on, and have the restore ready.

## Credit and licence

Own code only. Ideas to look at, credited as inspiration in `LICENSING.md` if you use one: procedural bark in the shader literature (anisotropic noise along a growth direction), generic L-system branching. No code, textures or data copied, even where licences allow it.

## Rules (from Neal)

New looks are opt-in; sizes relative; plain over over-designed; tabs in Python; commit messages `type(Scope): summary`; work goes straight to `dev` once tests are green, no PRs; never leave lev's board down.
