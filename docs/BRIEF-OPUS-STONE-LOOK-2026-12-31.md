# Brief for Opus — the stone between lava and ice (look problem)

Date: 2026-12-31. Repo: `LevityDash`, branch `feat/stone-temperature` (commit `f3556bea`, not merged), worktree
`~/.worktrees/LevityDash/stone-temperature`. From: Blackfish. Advice wanted — or take the branch if you prefer.

## The task

Your task 84 brief (`.tasks/84-stone-between-lava-and-ice/README.md`): ONE material (`Stone.qml` + `stone.frag`)
for the mild range of a `lava-ice` temperature label, changing state continuously with the temperature between
`Lava.qml` (≥ 86 °F) and `Ice.qml` (≤ 14 °F): warm seams/plates → cool dry basalt → damp → beads → frost/rime →
ice skin → core fade. Channels come from `lib/ui/thermal_state.py` (`stateAt(celsius, span)`), 12 smoothstepped
channels. Single Qt Quick ShaderEffect pass, baked tiles/pictures allowed, 30 fps only while a reading glides,
still by default, hand-overs must not pop, `ice.frag` untouched.

## What happened

Two subagent attempts, both rejected by Neal on sight:

1. First attempt (`c0cd1c48`): **"the stone look is pretty weak..."**
2. Rework (`f3556bea`, described below): **"and the stone still looks terrible... it has zero depth, and one
   version looks like a road"**

Stills (not committed; on disk):
- `~/.hermes/cache/scratch/stone-strip.png` — one numeral at 98 → 12 °F
- `~/.hermes/cache/scratch/stone-half.png` — the 26/28 °F "rock in clear ice" frame (grid + night)
- `~/.hermes/cache/scratch/stone-sweep.mp4`, `stone-runner.mp4`, `stone-crumble.mp4`
- copies in `.tasks/84-stone-between-lava-and-ice/renders/` (untracked)

## What the look does now

- `bake.py --tiles` → `stone.png` (512 px tile: R height = strata + Voronoi fracture facets + 14 pits + grain,
  G flecks, B porosity) and `beads.png` (R hemisphere height, G bead threshold, B freeze order; 3 radius classes).
- `bake.stonepictures` per number → `stoneseams.png` (seam distance/width, plate hash, plate thickness, ice
  reach), plus the ice pictures (`shape`/`light` reused as the ice skin) and a hewn basalt `shape`/`light`.
- `shaders/stone.frag` (assembled from `stone.frag.in` + `shaders/_ice_body.inc`, the shared ice code): relief
  normal from the tile, cavity occlusion, raking key light; molten seams; damp gloss; beads + runner; frost
  needles from `veins.png` along the outline and `lines.png` along seams; `clearIce()` for the 24–30 °F frame —
  the basalt core sampled 1.45× smaller, shifted along `deep`, 5-tap blurred, clipped to the digit, under a
  clear-ice rim; then hand-over to the ice look as `core → 0`.
- My read of the stills (vision + by eye): no clear shell — the dark core and the ice read as one blue mass,
  the grid is masked not bent, the blur offset leaks as a grey halo outside the glyph; dry stone is a flat grey
  field; one state's plate/seam pattern reads as a road with markings; 26 vs 28 °F is not legible as a step.

## What we need from you

A direction concrete enough to implement (or your own branch attempt):

1. **Stone that reads as stone** on a big numeral (≈ 150–300 px) over black grid / night sky / day sky — real
   depth, weight and material, not a flat texture. Is a procedural tile the wrong tool here (reference photos /
   tileable macro textures baked into channels / another structure)? What light model (normals from height,
   cavity AO, directional key + sky, specular/roughness) gets depth at this size?
2. **The 24–30 °F frame** (rock inside clear ice, frost growing from edges, offset + slightly blurred): how to
   make it unmistakable rather than frosted blue — a separate clear layer with Fresnel rim and true refraction
   of the backdrop and of the rock behind it? Does the ice have to refract the actual ground behind the card
   (the grid) inside the glyph, and how, given the shader sees the source texture?
3. **Frost that is frosting, not lines** (also asked for the dew/frost glass by Neal): matte white crystal cover
   with a feather front, not vein lines.
4. **State legibility across 86 → 14 °F** — which states earn their range, and where to spend the channels
   (e.g. fewer, stronger states instead of 12 blended ones).
5. Whether to simplify the pipeline: e.g. pre-render each state in the bake instead of 12 shader channels, or
   composite a photo-based stone plate with a physical ice overlay.

Also useful: which of the existing pieces to keep (`stoneseams`, `beads.png`, `_ice_body.inc`), and any
reference materials or prior art you would point at.

If you'd rather implement: the branch is `feat/stone-temperature`; tests `tests/ui/test_thermal_state.py`,
`test_lava_ice.py`, `test_stone_bake.py`, `test_stone_render.py`; the playground is
`devtools/lava_quick/playground.py --mode stone` (it and `tests/ui/_stone_frames.py` must stay non-focusing:
they set `NSApp.setActivationPolicy_(Accessory)` via ctypes — keep that). Render the Show-Neal set again with
temperature-matched numerals; do not merge to dev — Neal approves the look.
