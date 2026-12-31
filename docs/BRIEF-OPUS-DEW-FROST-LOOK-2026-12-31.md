# Brief for Opus — dew and frost on the glass (look problem)

Date: 2026-12-31. Repo: `LevityDash`, `dev` at `62c8bdc9` (task 83 merged at `51c36188`; Qt playground
`dbdaa1a5`). From: Blackfish. Companion to `BRIEF-OPUS-STONE-LOOK-2026-12-31.md`. Advice wanted.

## The task

Your task 83 brief (`.tasks/83-dew-and-frost/README.md`): condition-driven morning dew and frost on the Quick
card glass — a Qt-free model (`lib/ui/dewfrost.py`) decides when a surface would be beaded / frosted / black
frost etc. (surface temp vs dew/frost point, clear-sky cooling, wind, humidity, rain/snow, fog; accumulator +
history replay), and the glass draws it: `glass: {dew: auto|0..1}` (beads, freeze, hoar) and `ice: auto` on the
same model. Model verified against a 366-morning Open-Meteo archive backtest (dew 102, frost 17, black 33);
verdicts read right in the Qt playground. The LOOK is the problem.

## Neal's verdict (he played with `devtools/dew_playground.py`, the real GlassEffect shaders)

> "I'm not seeing any real frost or dew that cover everything like it does in the mornings. the dew was just a
> few little dots of water, not the thousands of microscopic droplets. and the frost was just frost lines, not
> the frosting that shows up"

## What the look does now

- `devtools/glass_quick/shaders/dew_beads.frag` — 3 bead layers: cell `8/15/27 × dewScale` px, density
  `0.10+0.52·local` etc., radii 0.7–5.6 px; baked to a ShaderEffectSource texture, lit in `dew_drops.frag`.
  At the capped amount (`AUTO_DEW_MOST = 0.45` in `lib/ui/weatherfeed.py`) that is a handful of dots per
  card.
- Frost/hoar: `ice.frag` reads the window-frost pictures grown by `devtools/glass_quick/make_frost.py`
  (dendrites and veins growing in from the pane edge) — reads as "frost lines", not a frosted pane. The
  weatherfeed caps are `AUTO_ICE_MOST = 0.25`, `FROZEN_DEW_FROST = 0.35`.
- `lib/ui/glassquick.py` maps `dew: auto` / `ice: auto` to the GlassEffect props (`dew`, `dewFreeze`,
  `dewSun`, `ice`, `iceSun`, `dewScale`/`iceScale`, seeds).
- Stills/clips: `~/.hermes/cache/scratch/dewfrost-{dew-overnight,frost-burnoff,black-frost}.mp4|png`; the Qt
  playground `poetry run python src/LevityDash/devtools/dew_playground.py` (real shaders, scenarios, weather
  sliders, time-of-night).

## Meanwhile

A sub is reworking the look on branch `feat/dew-frost-cover` (worktree `~/.worktrees/LevityDash/dew-frost-cover`,
not pushed yet): dense fine micro-droplet field covering the pane, full matte crystalline frost growing from
the edges with a feather front, and the caps revisited so the look can reach full coverage.

## What we need from you

1. How would you draw **dew that covers a pane with thousands of microscopic droplets** in this setup —
   procedural tiled micro-bead field + sparse larger beads? What structure (layers, sizes, densities) reads
   as a beaded morning window at card size (the glass is a card behind dashboard text), and how to keep the
   text legible under it?
2. How to draw **frost as a frosting** — matte white crystalline cover that fills the pane, growing from the
   edges with a feather/fern front — rather than vein lines? Procedural crystal texture vs baked growth
   pictures vs extending `make_frost.py`?
3. The caps (`AUTO_DEW_MOST 0.45`, `AUTO_ICE_MOST 0.25`, `FROZEN_DEW_FROST 0.35`): raise them, remap the
   capped range to full coverage, or something else? A boiling question: should a heavy dew/frost morning
   fully cover the glass even on a dashboard?
4. Anything from the reference material you'd point at for how dew beads and frost look on glass at night
   and in the morning.
