# Liquid glass cards on the wall display — what was done and why

Written 2026-12-05 for whoever picks this up next. The goal was the Apple Liquid Glass dock look
(`Screenshot ... 4.43.14 PM`, the Finder/Messages dock) on the dashboard's card faces, working day **and**
night, with the sky behind them believable at both times.

## The short version

1. The GPU glass path never drew a face: `QCanvasCustomBrush` cannot bind an image pattern to its `tex`
   sampler, so the shader sampled nothing and produced a flat fill. Cards have been painted by the **CPU**
   face in `lib/ui/glass.py` all along. That is the code that matters.
2. Separately, cards were painting their CPU face *over* that GPU fill because `Panel._paintGlass` checked
   `scene.skyLayer` while the layer was only ever assigned to the window. Fixed; the GPU path still cannot
   sample a picture, so the CPU face is intentionally the one that paints (the check is removed with a
   comment rather than left lying).
3. The look was tuned into shape: a narrow bevel (~10–15% of the short side) that bites hard, a clear
   middle, per-colour magnification, smooth corners, tint from each card's own fill, and a light-following
   day/night response.
4. The sky was made night-correct: clouds are now unlit silhouettes after dark, the star field is visible
   through the glass, and the sun elevation is taken from arithmetic rather than the dispatcher's epoch
   fill during the first seconds of a run.

## Where the glass lives

- `src/LevityDash/lib/ui/glass.py` — Qt-free CPU face: `Glass` dataclass, `decode`, `render`. One image per
  card, rebuilt when the card, the style or the ground changes.
- `src/LevityDash/lib/ui/frontends/PySide/Modules/Panel.py` — `Border.glassFace()` turns a card's `glass:`
  block into a `Glass`, tinted by the card's `fill` when the block names no tint, and scaled by the light.
  `_paintGlass` builds/caches the face image; `Border.itemChange` invalidates the sky layer when a glass
  card moves.
- `src/LevityDash/lib/ui/frontends/PySide/canvas/cloudsky.py` — the sky layer: ground, clouds, stars,
  optional `[Sky] grid` ruler, and (dead-ended) the GPU glass brush.
- `src/LevityDash/devtools/glass_grid.py` — the card glass over a black grid, the way the dock reference
  reads.
- `src/LevityDash/devtools/glass_maps.py` — every intermediate map of one card: ground, bevel height, pull,
  UV maps and the single-channel samples, finished face.

## How the face is built (`_liquid`), and the shape of each fix

- **Bevel height `x`**: `clip(-sdf / depth)` from the card's own boundary. `depth` is a share of the short
  side (`0.15` on the board).
- **Pull**: `pull = 1.5 * bend * depth * u²(1+u)`, `u = 1 - x`. At the rim it drags the sample a full 1.5
  bevel widths in, which is the "bite" of the reference. This was `0.48`, then `0.9`, then `1.15`, then
  `1.5` as the reference was matched.
- **Corners**: the bend direction is the gradient of the **blurred bevel height** (`boxBlur(x, 0.22·depth)`),
  not of the raw distance field. A rounded-rectangle SDF is only C0 where an edge meets a corner arc, and
  the inset contours lose their arc once the inset passes the corner radius; either way a hard diagonal
  crease appeared at 45° and the corner went flat once a wide-corner field moved the boundary inside the
  card. Blurring the height (and taking normals from it) keeps the true boundary, keeps a full-width band in
  the corner, and removes the crease. **Do not "fix" this by widening the field's corner radius** — it
  flattens the corner; that was tried and reverted.
- **Corner emphasis**: `pull *= 1 + 0.55·into`, where `into` is a smoothstep of the distance into the
  corner. Two sides meet there, so the gather is strongest; the reference's corners mangle hardest.
- **Colour**: each channel is sampled at its own zoom (`zoom·(1 + 0.03·dispersion·k)`, k = +1/0/-1) *and*
  its own pull (`pull·(1 + 0.08·dispersion·k)`), then averaged as channels. The zoom term is what puts
  chromatic separation in the **flat middle**, not just the rim. Both splice terms are damped by `(1-into)`
  in corners: the corner gathers every pixel toward one point, and split into colours it reads as a rainbow
  blob.
- **Blur and haze**: the bevel samples the **sharp** ground; frost fades in toward the flat middle
  (`sharp·(1-x) + fuzzy·x`). Haze goes over the flat middle and the top, not the rim, so the magnified band
  is not washed out.
- **Tint**: the card's `fill` colour, `tint-amount` from the block (default: the fill's alpha), mixed with a
  rim-biased weight (`amount·(0.35 + 0.65x)`) so the rim stays clearer than the middle.
- **Shine and rim line** use the **original** SDF, not the blurred height: using the smoothed field swept
  the highlight round the corner and read as an extra-specular blob.

## Day and night (`Border.glassFace`)

A card's glass follows `lib/light.current().strength`:

- tint is darkened (`0.35 + 0.65·strength`) and shine fades (`0.4 + 0.6·strength`);
- **night clears the pane**: blur and haze are multiplied by `strength` (so zero after dark), tint amount is
  scaled by `1 - 0.55·night` (the card keeps its colour, the middle clears enough for stars), and dispersion
  is multiplied by `night` — the chromatic fringe is a night thing; by day the clouds make it noise.

Board cards: `glass: {style: liquid, haze: 0.6, tint-amount: 0.9, depth: 0.15, bend: 1, dispersion: 0.7}`.

## Sky fixes that belong with this work

- **Stars in the glass source**: the glass shader samples one texture and the stars are drawn after the
  accumulated sky, so the layer composes a second picture (`_composeGlassSource`, in `prePaint` — canvas
  painting is not valid in `paint`) holding sky + stars, stars added twice because the source canvas is at
  cloud resolution.
- **Night clouds unlit**: the cloud shader kept 5% of daylight ambient after dark (floor now 0.8%), **and**
  overlay mode normalised the accumulated colour by the cloud's own cover, which tone-mapped a 2%-cover wisp
  with 0.8% ambient to white. The normalisation is daylight-only now (`norm = mix(cover, 1, 1-day)`).
- **Epoch sun**: the dispatcher answers with the schema's epoch fill (`40°`) for the first seconds of a run,
  so the clouds came up lit and went dark a moment later. A reading more than 5° from the computed sun is
  ignored in favour of `lib/light.current().altitude`.
- **`[Sky] grid`** (dev aid, default `false`): a white rule over the sky *and* into `scene.groundArray`, so
  every card bends the same lines the sky shows. It must be read as a flag (`_flag`), not through the numeric
  settings loop.

## Card lifecycle fixes (all needed for glass to look continuous)

- `Band._freeze` skips items containing a glass card: a frozen bitmap cannot contain a face painted by the
  layer behind the scene.
- A glass border invalidates the sky layer on `ItemScenePositionHasChanged`, so a sliding card's face travels
  with it instead of staying behind; the glass checker runs at 120 ms for moves that do not fire that.
- A glass border registers with the layer when its glass is set and when it joins the scene, not from inside
  its own paint: the next card on a sliding band is off screen and never painted, so it arrived bare.

## Dev tools

- `PYTHONPATH=src .venv/bin/python src/LevityDash/devtools/glass_grid.py --out /tmp/x.png` — the board's
  cards (their tints, night settings) on a black grid. This is the reference-comparison surface.
- `PYTHONPATH=src .venv/bin/python src/LevityDash/devtools/glass_maps.py --out /tmp/x.png` — ground, bevel
  height, pull, UV maps, per-channel samples, finished face. `render(..., collect=maps)` is the hook.
- `glass_grid.py` earlier carried a depth sweep (0.05…0.9); 0.15 was chosen from it, 0.9 is a dome by
  definition and always looked wrong.

## Known open items

1. **Beautiful but bright patch behind the Rain card** — a bright area in the ground at night still shows
   through that card's face. Ground brightness, not glass; not yet traced.
2. **WeatherMap panel brightness** — the radar board (`WeatherMap.levity`, RainViewer tiles) has its own
   brightness; it is not this sky. `picker: true` gives layer buttons (radar/temperature/wind/clouds).
3. The GPU glass brush is still built and still cannot sample a picture. Either remove it, or find a Qt way
   to bind the image (nothing in `QCanvasCustomBrush`'s API suggests one today).
4. Day-time look of the new bevel has not been compared against the reference yet.
5. Performance of the CPU face on a large board has not been measured since the per-channel zoom was added.

## Handoff: performance (Opus)

The face is CPU and built per card, then cached (`Border._face`, keyed on size, position, style, ground
version). It is rebuilt when the card or the ground changes, and the sky asks the scene to refresh glass at
most every `glass-refresh` seconds (30 by default). So the cost is in **builds**, not frames — but builds
got heavier and nothing has been measured.

Where the time goes in `lib/ui/glass.py` `_liquid`, in rough order:

- three `_bilinear` reads per pixel (one per colour) plus a fourth on the flat part (sharp + fuzzy blend),
  each sampling a `(h + 2·pad) × (w + 2·pad)` image with `np.take`-style fancy indexing — the biggest line;
- `boxBlur` passes: `soft` over `big` (three passes per axis), the bevel-height blur, and the smoothed field;
  each is O(n) but allocates float64 cumsums over the padded image;
- `np.gradient` over the card twice-sized arrays, and the per-pixel `np.hypot`/normalise;
- the shine block (exponentials and powers over the whole card).

Cheap wins worth trying before anything structural: compute the R/G/B single-channel samples as one 3-channel
read by stacking the three coordinate fields and sampling once with advanced indexing; skip the `soft` blur
entirely when `glass.blur == 0` (night) rather than blurring with radius 1; cache `x` and its gradient per
(card size, depth, radius, squircle) since they depend only on geometry, not on the picture; and measure a
rebuild with `time.perf_counter` around `glassFaces.render` (there is no timing in the code today).

A rebuild happens on every `skyChanged` too (ground generation moves), which the sky layer triggers for all
glass cards at once — a board of seven cards rebuilds seven faces together. Measure the wall-clock of one
`render()` for a 320×420 card first; that number decides whether the work is worth it.

## Supervisor change from the same session (separate concern)

`devtools/supervisor.py`: after `--max-restarts` (default 5) consecutive short-run failures a child is left
down (`gave_up`), `/status` reports it, `/health` answers 503, and `POST /retry` (or Ctrl+R) resets the
counter and restarts. Added because the display was crash-looping during this work and the loop buried the
log line that explained it.
