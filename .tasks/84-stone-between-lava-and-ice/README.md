# 84: stone between lava and ice — one material that changes state with the temperature

Neal, 12-31: "that sounds good, write up a task for blask with detailed instructions on how to do the textures and
transitions/animations". The idea (from the "Finish lava and frost temperatures" line of work): the mild range of a
`lava-ice` temperature label stops being "the label's own look" and becomes ONE material the temperature walks through.
Neal has not confirmed the moss detail (see "Moss"); everything else here is what he heard and approved.

> **Replaced 12-31, same day.** Neal on the flat stone below 44 °F: "at the lower temps it looks like pavement". The carved block (`rock.py`, `Rock.qml`)
> now goes all the way from lava to ice and its cracks carry the melt, the water and the ice. `Stone.qml`, `stone.frag`, `thermal_state.py` and the baked
> tiles named below are gone. What is true now is in `devtools/lava_quick/README.md`, "Stone". The rest of this file is history.

**Temperature values only, never the clock.** Opt-in; the default look of every label stays as it is today.

## The story, hot to cold

Water arrives on the stone; the stone never turns into water. Read the table as one continuous slide, not as bands.
Anchors are °F and are defaults (they scale with `lava-from` / `ice-until`, see "Config").

| °F | what you see |
|----|--------------|
| 86 and up | Molten lava, exactly today's look (`Lava.qml`, Neal's pasted defaults). Not touched by this task. |
| 86 → 78 | The crust spreads (it already exists in `bake.crust()`), the glowing seams between crust plates narrow and dim. The plates are dark basalt. Still orange in the seams, still faint heat shimmer. |
| 78 → 68 | Seams go from orange to dull red to cold dark; the glow is gone by ~68. Basalt: dark grey, matte, a little relief. Warm tint lingers in the deepest seams only. |
| 68 → 56 | **Comfortable: plain quiet stone.** Dry, matte, fine grain, a few pits. Nothing moves. This must look good as the resting state because it is on screen most of the year. |
| 56 → 44 | **Cool:** the stone darkens and goes glossy with damp (a film, not puddles). Beads of water start in the seams and pits, small and few, then more and bigger. Sun glints slide on the wet surface. |
| 44 → 34 | Cold and wet: beads gather along the seams and run now and then (one slow drip per digit, sometimes). Rim of the digits shines. |
| 34 → 26 | **Near freezing:** beads turn to frost one by one (clear bead → white), frost creeps out of the seams and WIDENS them (cracks open up white), powdery rime settles on the upward-facing sides. Ice starts to grow from the outline inward as fur and roots (the ice look's `veins`). |
| 26 → 14 | **Cold:** the stone core fades, from the thin parts and the edges inward, leaving dark specks that break up and vanish. The ice gets clearer and crisper as it gets colder (`freeze.weather()` already does that for the ice itself). |
| 14 and down | Clear ice, exactly today's look (`Ice.qml`). Not touched by this task. |

**The frame Neal liked most** is the half state around 24-30 °F: dark rock trapped in clear ice, frost fur growing in from
the edges, the stone showing through the ice slightly offset (the ice's `deep` parallax) and slightly blurred. That frame
must be good; if one frame gets the most care, it is this one.

At both ends the stone must meet the existing looks without a pop (see "Handing over to Lava and Ice").

## Read first

- `src/LevityDash/devtools/lava_quick/` — `README.md` (all of it), `Lava.qml` + `shaders/lava.frag`, `Ice.qml` +
  `shaders/ice.frag`, `bake.py` (`crust`, `light`, `boil`, `frost`, `lines`, `_picture`: how the opaque two-halves
  pictures work), `freeze.py` (`chip`, `breaks`, `veins`, `lens`, `weather`), `bakery.py` (low-priority bake process,
  disk cache, bakes ±1 degree ahead), `playground.py` / `playground.qml`.
- `lib/ui/lava_ice.py` (config + reading), `lib/ui/frontends/PySide/canvas/quickthermal.py` and
  `glass_quick/ThermalValue.qml` (how it sits on the Quick board; `inner` = own light on a dark sky; digits under
  34 px keep their own look; `LEVITY_LAVA_TEST=98,99,60,31,8` in `devtools/quick_board.py`).
- `lib/light.py`: the shared sun/sky light. Everything is sun-reactive to an extent (Neal's rule 12-06); the stone's
  sheen, shadows and glints take their direction and colour from it, like Ice does. Shadows get longer and softer as the
  sun gets lower and nearly vanish on overcast days.
- `docs/design-guide.md` and `AGENTS.md`.

## Neal's standing rules that apply (do not re-litigate)

- Opt-in. New looks never replace the default; the mild range keeps "the label's own look" unless `stone` is set.
- Lava: round, no squared sides; orange never too red; glow comes from INSIDE; faint sun-like grain; no plastic shine;
  no yellow wisps. A few hard dark crust patches with real thickness, not loose slabs, not on top like snow.
- Ice: clear, see-through middle, white glow and fur growing in from the edges, calm (few lines, small chips, powdery
  frost); judge clearness on a black grid with white lines, not on a soft sky. "Rounded edges" means the front face
  curves into the sides (`bevel`), NOT the outline corners, and there must be no band where it starts. No snow unless
  it is snowing.
- Cards/looks: sizes relative to the text height, never pixels. Stills only for things that do not move; motion needs
  a clip or the playground. Share PNGs full colour (no palette quantising).
- Font: the ice font ("Allo is just bad") is awaiting Neal's pick from `v18/ice-fonts.png`. Use whatever the label's
  lava/ice use today and make the font a parameter of the bake; do not pick one yourself.
- Lev (2014 MacBook Pro, Intel GT 750M) is the budget: four lava numbers cost ~16 ms GPU, four ice ~3.7 ms. Stone
  must cost no more than ice when still. Keep quality settings scalable.

## Config (opt-in)

`lava-ice: {stone: true}` (also `lava-ice: {lava-from: 90°F, ice-until: 28°F, stone: true}`).
Extend `lib/ui/lava_ice.py`: `stone` bool, default false; with it the label is drawn by the stone look for every
whole-degree reading between `ice-until` and `lava-from` instead of keeping its own look, and the state table above is
stretched to those two anchors (anchor distances in the table are fractions of that span; keep 86/34 as the numeric
defaults). `Reading.look` gains `'stone'`. Non-integer text still keeps the label's own look, like today. Parse
errors follow the existing style (`lava-ice takes ...`). Docs: the label-key docs where `lava-ice` is documented.

## One pure function: temperature to state

New Qt-free `lib/ui/thermal_state.py`: `stateAt(celsius, span) -> State`, a dataclass of 0..1 channels, every channel
a smoothstep of the temperature (no if/else bands, no discontinuity anywhere):

`molten` (seam glow), `crust` (plate cover), `matte` (1 dry stone → 0 wet), `damp` (film), `beads` (count/size
threshold), `drip` (rare runners, only when damp and above freezing), `rime` (frost on beads and seams), `crackWiden`
(white cracks opening), `skin` (how far the ice has grown in from the edges), `core` (1 stone → 0 gone), `clarity`
(ice clearness, from `freeze.weather`), `thaw` (round/wet ice near 32).

Smooth in both directions; a test sweeps -10..110 °F in 0.1 steps and asserts no channel moves more than a small bound
per step, that `molten` is 0 below ~68, `skin` is 0 above ~34, `core` is 1 above ~28 and 0 below ~12, and the two ends
equal what `Lava.qml` / `Ice.qml` use today.

The Quick item follows `stateAt` through a critically damped smoother (about 1.2 s) so a first reading, or a jump
from 98 to 60, glides instead of snapping. Steady degrees are static (see "Animation").

## Textures: what to make

All new data pictures follow the existing convention: opaque PNG, data in the channels (Qt premultiplies alpha on
load and would destroy it), tiles repeat with an 8 px border (`size + 16`), upper/lower half trick for per-number
pictures. Generate in numpy/scipy in `bake.py` like the existing ones (no new dependencies). Seeds are deterministic.

### Tiles (made once, shared by every number): `bake.py --tiles` additions

1. `stone.png`, 512 px seamless. Basalt, built from layers, all periodic:
   - R **height**: low-frequency strata/facets (fbm, 3 octaves, anisotropic a little) + vesicle pits (Worley/Voronoi
     F1 → small round pits, 6-10 per 512 px, depth varies) + fine grain (2 octaves of high-frequency noise).
   - G **flecks**: sparse bright mineral specks (threshold of high-frequency noise, ~1 % of pixels) for sparkle.
   - B **porosity**: where water soaks in and beads gather; correlated with the pits and the low spots of R.
   Normals are derived in the shader from R (two taps) so the sun can move; do not bake lighting.
2. `stonecolour` is NOT a picture: albedo = a mix of two uniforms, dark basalt `#25272b` and lighter grey `#4b4e54`
   by height + a slight cool/warm shift per fleck. Keep it dark, not black (a dashboard on a night sky must still read),
   never saturated, and let the sky/sun tint it a little (`lib/light.py`).
3. `beads.png`, 512 px seamless. Poisson-disk droplet centres. R = sphere height (hemisphere profile, normalised
   radius), G = per-bead **threshold** (random 0..1) so `beads` (a uniform) turns on beads one at a time and grows
   their radius continuously instead of fading a whole layer, B = per-bead random for the frost-over order. Three radii
   classes in one picture (many tiny, some medium, few large). Droplets must not overlap.
4. Reuse `frost.png` (crystals/grain) and `lines.png` (frost plumes) as they are for rime and the white cracks.

### Per-number pictures (made per displayed number): extend `bake.py` / `freeze.py` / `bakery.py`

Reuse `shape.png` and `light.png` as they are (same silhouette as the lava/ice for that number, so the hand-over is
exact; the number's silhouette comes from `outline()` with `melted`, `rounded` set the way the lava's is: round, soft,
no squared sides, plus the chips from `freeze.chip()` at the ice's small size so the stone looks hewn, not cast).

New `stoneseams.png` (opaque, upper/lower halves like `shape.png`), made from the lava's `crust()` run at full cover:
- upper R: **seam distance** (signed, 0 on the seam centre line, /0.06 + 0.5) — the plates' borders;
- upper G: seam width at each point (narrow ends, wider at junctions: this is where beads gather and frost widens);
- upper B: plate id hash (so each plate can have its own slight tone and its own bead/frost threshold);
- lower R: plate thickness, as the lava's `crust thickness`;
- lower G: **ice reach** — distance to the outline and to the nearest seam, normalised; the ice and the frost grow in
  along this (small near edges and seams, large in the middle of a thick stroke);
- lower B: spare (leave 0.5).
The plates must be fewer and larger than the lava's crust patches (stone, not scales); cracks "not too straight" (Neal's
rule for the ice) — reuse the wander/jitter in `breaks()`; calm: few lines.

Everything above must bake in about the same time as one ice number (1.75-2.55 s on lev) and sit behind `Bakery` with
the same disk cache and ±1 degree look-ahead; extend the cache key with `look='stone'` and the bake code hash
(`bakery._code()`).

## The shader: `shaders/stone.frag` + `Stone.qml` (same box and conventions as `Ice.qml` / `Lava.qml`)

One pass, painted back to front in the fragment shader. Compile with `pyside6-qsb` exactly like the others and commit the
`.qsb`.

Layers, in order (all driven by `State` uniforms):

1. **Ground** (what is behind the label) sampled through the ice later.
2. **Stone body** (`core`): normal from `stone.png.R`; diffuse from the sun light and the dark↔light albedo; matte
   `1-damp`; a very low specular for dry basalt. Relief amount `relief` (default 0.5, slider). Inside the seams the
   stone is lower (seams are recessed grooves: drop the height by a groove profile of the seam distance), so the sun
   rakes and shades them: this single trick sells "cracked stone" and costs one subtraction.
3. **Seam glow** (`molten`): emissive from inside the groove, `edgeColour` (#ff932c) at the centre to a darker orange
   at the walls, faint grain from `lava`'s `noise.png` so it matches the lava next to it, brightness falls off with
   thickness like the lava's (glow from inside, never plastic). Adds a soft spill onto the nearby plate surface
   (the lava has this as "spill" in `light.png`: reuse the same light.png channels, do not recompute).
4. **Damp** (`damp`): multiply albedo by `1 - 0.45*damp*porosity` (wet stone is darker, more where porous), lower the
   roughness (sharper specular lobe and a thin Fresnel rim), and blur nothing. This is the whole "glossy" step; resist
   adding a clear-coat layer, it reads as plastic (Neal rejected plastic shine on lava).
5. **Beads** (`beads`, `drip`): look up `beads.png` at the tile scale `beadScale` (0.6 of the digit stroke width, tune
   so a large bead is about 1/8 of a stroke); a bead is present where its threshold < `beads`, radius grows with
   `beads - threshold`; each bead is a tiny lens: refracts the stone and ground below by its sphere normal
   (shift of ~0.4 × height), darker ring at the rim, sharp white specular dot from the sun, small contact shadow on the
   side away from the sun (stacked soft shadow, Neal's design rule: 2-3 layers, softer and longer as the sun gets lower).
   Beads prefer the seams and pits: multiply the threshold by `1 + k*(1 - seamProximity) + k2*(1 - porosity)` so the
   first beads appear in the seams. Runners (`drip`): see Animation.
6. **Frost** (`rime`, `crackWiden`): frost grows from the seams outward. Mask = `smoothstep` of
   (`reach * rime` − seamDistance) shaped by `frost.png` crystals (so the front edge is feathery, not a clean offset),
   widening the cracks white: inside the widened band draw `lines.png` plumes + white powder. A bead freezes when
   its B random < `rime`: it turns from clear to opaque white with a tiny sparkle, same radius, keeping its lit side
   (a frozen bead is a small white dome, not a flat dot). Powder rime lies on faces that point up (use the normal's
   up component) and along the digit rim like the ice's `powder`. Calm: low density, not a snow cap. Never snow caps.
7. **Ice skin** (`skin`, `clarity`, `thaw`): reuse the ice code path rather than rewriting it: factor the ice's front
   (refraction by `lens.png`, blue depth, `veins.png` fur and roots, `breaks.png` cracks, `bevel`, `rim`, `shade`) into
   a shared GLSL include or function and call it with `skin` as the growth: ice exists where
   `ice reach (stoneseams lower G) < skin` plus the fur from `veins.png` growing in from the edges. Where the ice is
   thin it is milky white-blue (frost-like), where thick it is clear and bends what is behind (the stone, then the
   ground). The `deep` parallax offsets the stone BEHIND the ice, so the stone seems embedded. Blur the stone a little with
   ice depth (2-3 taps of its own height/albedo, not a separate pass). If sharing code with `ice.frag` is hard, copy the
   functions into `stone.frag` and add a test that fails if the shared pieces drift apart; do NOT change `ice.frag`'s
   output (its pictures are approved).
8. **Core fade** (`core`): not an alpha fade. The stone survives longest deep inside thick strokes and along the plate
   centres (use `ice reach` as a distance from the nearest ice front) and breaks into specks: threshold = `core` against
   `stone.png.R` + fleck noise, so what is left is dark inclusions suspended in the ice, then nothing. Specks are
   darker than the ice and refract slightly; they never look like holes (Neal's earlier lesson: no opaque black, no
   cut-outs).

Per-pixel texture reads on the common path: shape (2), light (2), stoneseams (2), stone (1), beads (1 when beads>0),
frost (1 when rime>0), ground (1-3), plus the ice ones only when `skin>0`. Branch on the uniforms so a dry comfortable
stone does about 8 reads. If a state's uniforms are zero skip that block with a plain `if` (uniform branch, cheap).

## Handing over to Lava and Ice

- ≥ 86: Lava.qml draws. 86 → ~83: Stone is drawn with `molten` and `crust` at the values that equal the lava's
  silhouette crust, and the two cross-dissolve (draw both for ≤ 4 °F worth of change, `opacity` blend); the baked
  `shape.png` is shared so the digits do not move. Check that the plate pattern at the hand-over is the same pattern
  (`stoneseams` derived from the same `crust()` seed the lava bake uses for that number) or the crossfade will look like a
  different rock. If it cannot be identical, grow the crust on the Stone side over the hand-over instead.
- ≤ 14: Ice.qml draws; Stone at `core = 0` is exactly the Ice picture because it runs the same ice code with the same
  `freeze.weather(celsius)` values, so the swap is pixel-identical (add a test that renders both at 12 °F and asserts a
  tiny difference).
- Keep Lava and Ice independent of Stone: the hand-over lives in `ThermalValue.qml` / `quickthermal.py`.

## Animation

Almost everything is still. Redraw only when something moves (`still: true` with a layer keeps the picture, like `Ice`).

- **Steady comfortable stone (56-68 °F): zero animation, zero cost.** Do not add a breathing glow here.
- **Warm seams (68-86):** a slow ember breathe in the seam glow, ±8 % brightness, period 9 s (it must divide the hour
  like the lava's rates: `3600 / 9 = 400`), plus the lava's own faint shimmer scaled by `molten`. Redraw at the lava's
  20 fps only while `molten > 0.05`.
- **Damp (44-56):** no motion; sun glints move only as the sun moves (the board already re-lights when the light
  changes; do not add a timer).
- **Runners (34-48):** one bead per digit now and then (random gap 20-45 s, seeded per digit so the digits are out of
  step) swells, creeps down the stroke following gravity (screen down), leaves a darker wet trail of fixed length that
  dries over ~25 s, and merges the beads it touches (the touched beads vanish into it). Reuse the shape of
  `Lava.qml motion()` (swell → run → stretch) so it is the same family of motion; ~2.5 s per run, drawn at 15 fps only
  while a runner is active, otherwise the layer is still. Never more than one runner per digit at a time.
- **Freezing (24-34):** beads turn white one by one over a few degrees (it follows the temperature, not a clock); no
  looping animation. When the temperature stands still the picture is still. Add a tiny sparkle: two or three glints per
  digit, each lasting ~0.6 s, one new glint every ~8 s, only on frozen beads and fleck pixels, driven by a hash of
  (time/8 s, position) so it needs no state; 10 fps while any glint is alive.
- **Ice end (≤24):** nothing moves (the ice is static today).
- **Temperature change (uniform glide):** the state follows the target with the 1.2 s critically damped smoother; a
  glide of any size redraws at 30 fps until it settles (Quick's 30 fps ceiling, `LEVITY_THERMAL_FPS`).
- **Number change** (62 → 61; the label text changes): the stone must not liquefy. Do a **crumble dissolve** of 0.8 s,
  ease-in-out: the old digit sinks below a threshold of its own height (`stone.png.R` + the plate hash) while the new one
  rises, so the digits trade places grain by grain from the seams outward; the front of the dissolve is a thin wet dark
  line (damp ring) that is also where a brief bright rim catches the sun. Use two `shape/light` pairs (`nextShape`,
  `nextLight`, as `Lava.qml` already does for `melt`) and a `swap` uniform 0..1. At the lava end the lava's own `melt`
  does the work; at the ice end follow what `Ice` does today (check; if it has no number-change effect, use the same
  crumble dissolve but with a frosted front).
- **Reading goes missing / back (hidden label):** the existing rule (`hides`, `shown`, `LINGER`) stays.

## Moss (optional, Neal did not confirm)

The coordinator suggested quiet stone by default and a touch of moss only when it is also humid. Implement it as a
`moss` uniform (0 = none, default 0) tied to nothing yet: a matte green-grey stipple (use `frost.png` grain
recoloured, `#4f6b3a` → `#7d9a54`) that lies in the pits and along the lower edges of the plates where porosity is
high, 0..0.6 coverage, only visible between ~44-68 °F. Expose it in the playground as a slider and note in the report
what key would drive it (`humidity` of the same place). Do NOT wire it to data in this task; Neal will say if he wants it.

## Playground (`devtools/lava_quick/playground.py` + `.qml`)

Add a "Stone" tab: temperature slider -10..110 °F (shows the `State` channels live), a **sweep** button that runs
98 → 10 → 98 in 24 s, a pin-a-channel mode (hold `damp`, `beads`, `rime`, `skin`, `core` at a value while the rest follow
the temperature) to tune each layer on its own, a black-grid-and-white-lines ground (default) and the sky ground, and
sliders for every named constant above (`relief`, `beadScale`, `reach`, stone colours, `moss`). Keep the "Copy for
Claude" export so Neal can paste settings back, and make his pasted settings the defaults.

## Board and docs

- Quick board: `quickthermal.py` / `ThermalValue.qml` choose Stone for `Reading.look == 'stone'`, and keep the
  existing cheap-label rules (digits under 34 px keep their own look; Lava at 20 fps; the 30 fps glide).
- Do NOT edit lev's board or `home.levity` on lev. The repo seed board may get `lava-ice: {stone: true}` on one
  temperature label so it can be seen; say which.
- Docs: where `lava-ice` is documented, and `devtools/lava_quick/README.md` (the new pictures, the state table, the new
  `stone.frag` rebuild line).

## Tests

- `tests/ui/test_thermal_state.py`: the sweep test above; monotone/continuity; the anchors.
- `tests/ui/test_lava_ice.py` (or wherever the existing ones are): `stone` parse (true, with anchors, bad values),
  `read()` returns `'stone'` in the mild range only with `stone` on, and the label keeps its own look with it off.
- A bake test: the new pictures are opaque, the right size, deterministic for one number, seam distance is 0.5-ish
  on the seams, `stoneseams` does not change `shape.png` / `light.png` byte for byte.
- An offscreen render test (as the ice ones do, if there is one) for 98, 84, 76, 62, 50, 40, 32, 28, 22, 12 °F: no
  NaN, opaque-black share ~0, alpha valid, Stone at 12 °F ≈ Ice at 12 °F.
- Known failures on clean dev (ignore): `test_font_axes`, `test_goo_wgpu`, `test_icons`, `test_canvas_renderer` conical
  gradient, `test_goo_lut::test_a_flat_colon_orbits_too` (flaky), `test_memwatch` (hangs).

## Show Neal (what to produce and where)

Save under `~/.hermes/cache/scratch/stone-<name>.png|mp4` and list the paths; also copy them to
`/Users/noblecloud/Code/LevityDash/.tasks/84-stone-between-lava-and-ice/renders/` (not committed; it is on his Mac)
so Claude can attach them for him:

1. `stone-strip.png`: one number at 98, 90, 84, 78, 72, 66, 60, 54, 48, 42, 36, 32, 28, 24, 18, 12 °F on black grid
   with white lines, then the same on the dark sky and a day sky. Full colour, no palette reduction.
2. `stone-half.png`: the half state (26-28 °F) large, black grid and sky. This is the frame to get right.
3. `stone-sweep.mp4`: 98 → 10 → 98, 24 s, 30 fps, from the playground sweep.
4. `stone-runner.mp4`: a damp digit (46 °F) with one runner, 10 s.
5. `stone-crumble.mp4`: a number change at 62 and at 30 (two clips or one split), 0.8 s slowed 4×.
6. Timings on lev through the existing test (`LEVITY_LAVA_TEST=98,84,70,62,50,40,30,22,12`): idle CPU, sliding CPU, GPU ms
   for four numbers per state vs ice (3.7 ms) and lava (16.5 ms). Every test on lev must restore the live board from its
   own script and confirm it is ON SCREEN (capture started inside a Terminal window; an ssh capture shows only
   wallpaper); the thread that runs lev owns deploy, so ask the parent. If lev is unavailable, report that and measure
   what you can locally.

## Rules (from the repo and Neal)

Read `AGENTS.md`. Tabs in Python; sizes relative; opt-in; work on branch `feat/stone-temperature` off `dev`, commit
(`type(Scope): summary`), push the branch; no PR; do not merge to dev until Neal has seen the stills and said yes (he
approves looks, not code); do not touch lev. Delegate heavy implementation to Sonnet subagents (Neal's rule), keep
the design decisions here. Report: the commit, tests run and results, the numbers in (6), image paths, what stayed
open, and any place the table above had to change and why.

## Out of scope / do not duplicate

- The morning dew / condensation / frost-on-glass task is being written separately: no changes to the glass or the
  sky from here. Stone frost is on the stone only.
- The clock (goo digits) is not touched.
- No new fonts, no snow, no moss wiring to data.
- The old non-Quick frontend (`thermalpicture.py`) keeps the mild range as it is.
