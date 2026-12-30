# 79: the cloud clock — cloud digits, same orbiting nubs on the colon

Neal asked on 12-29: "switching the goopy clock to a cloud clock keeping the same moving nubs on the `:`".

## What it is

The clock's big time label (`name: time`, format `%-I:%M`) on the repo seed board and on lev wears the goo look:
`text-effect: {style: goo, depth: 0.015, spread: 0.015, rim: 0.11, dome: 0.155, orbit: 0.45, orbit-radius: 0.9, icon: true}`.
Make the digits the `cloud` look (`text-effect: {style: cloud, ...}`, `lib/ui/textlooks/cloud.py`) and keep the two
colon dots' orbiting nubs — the motion the goo's `orbit` gives today: one nodule circles the top dot every 15 s and one
the bottom every 60 s (`orbit-top` / `orbit-bottom`, seconds), each sized `orbit` (share of the dot's radius, 0.45 on the
clock) and sitting `orbit-radius` (0.9 dot radii) from the dot's centre.

## Where things stand (checked on dev, 12-29)

- `orbit`, `orbit-top`, `orbit-bottom`, `orbit-radius` are `TextEffect` fields (`lib/ui/text_effect.py`), but goo-only:
  - parsing rejects them on a look: `text_effect.parse({'style': 'cloud', 'orbit': 0.45})` →
    `ValueError: text-effect cloud takes style, light, puff, detail, wisps, softness, shade, storm, not orbit`
    (a look's allow-list is its `SETTINGS` in `lib/ui/textlooks/cloud.py`).
  - the orbit code is all on the goo path of `frontends/PySide/texteffect.py`: `TextEffectLayer._build_orbit` (started
    from `_refreshLook` when `effect.style == 'goo' and effect.orbit > 0`), `_bake_orbit`, `_orbitDelta`,
    `_orbitLetters`, `_orbitImage`, the `goo-orbit` / `goo-orbit-light` workers and the tick timer. It bakes a window
    per dot as a goo normal map at each moment of the loop, lights each frame from a lit table, and shows only what
    the nodule adds (`_orbitDelta`) over the still.
  - `icon: true` (the weather condition glyph joined to the first digit, `gooicon.py`) is goo-only too. The cloud look
    does not take `icon`: drop it from the clock's cloud `text-effect` and say so in the report.
- The cloud look is one still picture made on the look worker (`frontends/PySide/lookpicture.py`, `lookpicture.request`
  → `textlooks.load('cloud').render(canvas, **settings)`); the old picture stays up until a new one lands; 48 MB
  cache; 700k-pixel cap. `render` takes tens to hundreds of ms (a volumetric render — measure it).
- Docs: `docs/config/dashboard/text-effects.md` — the looks section (`cloud`'s settings table) and the orbit rows
  (they say "a goo bump"; widen to the look).
- The board's other clock pieces stay as they are: `format-hint: ['0:00', '10:00']`, the font and alignment, the 17%
  moon/am-pm column, the moon's align-to nudges, the am/pm goo.

## What is open — design it

- How the nub is drawn for a cloud look without re-rendering a cloud frame per frame: e.g. a small cloud-lit puff
  sprite (made once from the same look and light) on a child item orbiting each dot, like the goo's tick but blitted;
  or a look-rendered window at a few coarse angles; or generalising orbit so any look can have it. Keep the goo orbit
  working unchanged.
- Light: the nub follows the sun like everything else (`lib/light.py`, the look's `Lit`); a new light must not leave
  the nub stale.
- Cost on lev (2014 Intel MacBook, one look worker): no look render per frame; measure CPU with the clock up.
- The colon dots belong to the look picture; nubs may only add a bump, never cut a hole (the goo's `_orbitDelta` /
  `_orbitLetters` carry that lesson: no opaque black).
- Whether `change-animation` does anything on a look; keep or drop it knowingly.

## Board, docs, tests

- Repo seed `src/LevityDash/devtools/design-seed/saves/dashboards/default.levity`: the clock's `time` text-effect →
  cloud look, keeping the orbit keys. Do NOT edit lev's board — the parent deploys.
- Docs: `docs/config/dashboard/text-effects.md` — the cloud settings table and the orbit rows.
- Tests: parse accepts orbit on cloud (and rejects out-of-range as goo does); a behaviour test that the nub moves and
  leaves no opaque black; `tests/ui/test_text_looks.py`, `test_text_effect.py`, `test_goo_lut.py`,
  `test_shape_effect.py` still pass. Known failures on this machine (also fail on clean dev): `test_font_axes`,
  `test_goo_wgpu`, `test_icons`, `test_canvas_renderer` conical gradient; `test_memwatch` can hang.

## Rules (from the repo)

Read AGENTS.md. Tabs in Python; sizes relative to the text's height, never pixels; opt-in; work on branch
`feat/cloud-clock` off `dev`, commit (`type(Scope): summary`), push the branch; do NOT merge to dev, do NOT touch
lev, no PR. Verify with renders at 1440x900 (`render_dashboard.py --size 1440x900 --scenario live-week
--freeze-time ...`) and look at the pictures; report the commit, tests run, measurements, image paths and open
questions.

## 2026-12-30 — condition icon colours on the cloud look

- The cloud look's joined weather icon now keeps the goo icon's per-part colours (`gooicon.py`: SUN `#ffbf3f`,
  CLOUD `#e6ecf7`, DARK `#c2cee4`, RAIN `#6fc3ff`, STAR `#cfd8ff`, BOLT `#ffd84a`, SNOW `#f4faff`, MIST
  `#d5dcea`) instead of the single cream ink. The digits, colon and neck stay the label's ink.
- Where: `lookpicture.py` — `_job` carries the `IconGoo` parts (and the plain letters' outline) from
  `layer._iconOf(path)`; `_tint` rasterises each part, builds soft distance-blended part colours (front parts cover
  behind, colours run into each other over `ICON_BLEND`), fades them out over `ICON_REACH` of the vapour heaped on
  the icon, and never crosses onto the letters. It recolours the look's own picture by recovering the renderer's
  shading from the ink, so both the CPU (`cloud.render`) and GPU (`cloudgpu.render_gpu`) pictures get the same
  treatment; GPU and CPU pictures remain close (mean abs diff ~0.1/255 on the prototype sheet).
- Tests: `tests/ui/test_text_looks.py::test_the_cloud_icon_takes_its_parts_colours` (job parts, box, tint applied,
  digits untouched); `tests/ui/test_look_gpu.py::test_cloud_look_icon_parts_take_their_own_colours` (all nine kinds,
  exact part colours), `test_cloud_look_icon_is_coloured_on_the_cpu`, and
  `test_cloud_look_icon_is_coloured_on_the_gpu_and_matches_the_cpu`.
- Docs: `docs/config/dashboard/text-effects.md` (`icon` rows for the goo/cloud properties and the cloud table).
- Prototype renders: `~/.hermes/cache/scratch/look-icon-sheet.png` and `look-icon-<kind>-{before,after}.png` for
  clear, partly, rain, snow, storm and clear-night.
- Caveat: the pale `CLOUD`/`DARK`/`MIST`/`STAR` parts read as cool blue-grey rather than strongly distinct hues
  against the cream cloud; sun, rain drops and bolt read most clearly. The gentle cream transition at the neck is
  intentional (colours fade into the label's ink).
