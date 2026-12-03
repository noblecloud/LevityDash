---
status: DONE
priority: high
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-03T12:55:00Z"
updated: "2026-12-03T13:56:06Z"
---

# Finish the brighter sky: white star cores, a solid moon, no giant Venus

## Description

**Status:** open, filed 2026-12-03 (Neal). **Branch:** `fix/sky-brightness-cores`. **Urgent:** the display is currently worse than before #400. Neal: "significantly worse", "Venus is HUGE". This needs a real render loop; do not tune numbers blind (that is how #400 went wrong).

Goal (Neal): stars, planets and moon much brighter and brilliant in the sky, crisp Apple-style look unchanged. Stars should read white, the moon solid and bright, and brightness adjustable with a setting. Neal does not want screenshots from Claude threads (token budget), but you should look at your own renders before pushing.

## Where things stand (all on dev, file `src/LevityDash/lib/ui/colors/starsky.py`)
- #398: EXPOSURE 3.8 -> 6.5, crisp faint stars x1.8, planet peak cap 3.0, moon bloom 0.25, moon daytime floor 0.6. Neal: not nearly enough; it only enlarged the haze.
- #399: `[Sky] luminosity` (config.toml, default 2.0, range 0.1 to 20; dashboard `star-luminosity:`), applied as `acc *= luminosity` before the tone curve in `_stars`. Docs in docs/config/config.md.
- #400 (the bad one): added a "whitening" step after the tone curve (pixels past ~0.3 of full light pulled to white, `white = clip((max - 0.3)/0.55)`), drew the moon into a separate `disc` buffer screened over the stars, moon MOON_BASE/CONTRAST 0.82/0.14. Neal: "significantly worse", "Venus is HUGE".

## What I think went wrong (unverified, I never saw a render)
1. Whitening is applied to everything in `acc`, including planet and star blooms. Planets are drawn with peak up to 3.0 and, at luminosity 2, the whole skirt and halo clear the 0.3 threshold and turn solid white, so Venus becomes a big white disc.
2. Luminosity multiplies the bloom as much as the core, so more luminosity = bigger glow. The core (sigma ~1 px) cannot grow like that; the skirt (2.6 sigma) and halo (7 sigma) do.
3. The moon fix may be fine, but check it separately from the stars.

## What to do
1. Make a local render loop first. In a venv: `pip install PySide6-Essentials numpy scipy pillow`, plus system libs `libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3` on Linux. Then, with `QT_QPA_PLATFORM=offscreen` and `LEVITYDASH_CONFIG_DEBUG=1` set before import, call `starsky._stars((1400,800), 1, lat, lon, when, 6.0, crisp=True, view=(180.0,120.0), luminosity=L)` and composite the QImage over a dark blue ground (about rgb 14,22,48), save a PNG. Pick a time when Venus and the moon are both up (Venus is a morning object this week; use the `skymap.planets` and `skymap.moon` calls to check). Render luminosity 1, 2, 4 and compare sheets.
2. Fix the structure instead of tuning numbers blind:
   - Keep `luminosity` for the star cores and the faint dust (peak), but scale bloom (skirt/halo) by something much gentler, such as `sqrt(luminosity)` or a fixed share, so the glow does not balloon.
   - Restrict whitening to the core: compute it from the core buffer only (render cores and blooms into separate buffers in `_splat`, whiten the core one), or raise the threshold so only pixels near full light go white. Never whiten planet blooms; give planets a fixed small core size and cap their pixel radius so Venus cannot grow (the earlier code kept planets "small, steady, crisp dots on purpose, Venus must not swallow its neighbours").
   - One glow law for moon, planets and stars (Neal flagged this earlier): glow follows the core's size and peak, same function for all.
3. Moon: keep it near-white and solid (alpha close to 1), subtle maria, no high contrast, no yellow tint, no posterised steps (his earlier rejections; see moon style "M", #394). It must not lose its shape as luminosity rises; bloom may grow slightly.
4. Success looks like: stars have small, pure-white cores and a modest halo; Venus is the brightest dot but a dot; the moon is a bright, clean disc. luminosity 1 should look like today's look, higher values brighter without growing blobs.
5. Update the `[Sky] luminosity` doc if its meaning changes. Add or adjust a tiny test only if one exists for this code. Run the existing starsky tests, not the full suite.

## Git and delivery
- Repo noblecloud/LevityDash, branch off `dev`, open a PR to dev, squash-merge once checks are green (standing rule from Neal: merge to dev without asking once green). Commit style: `fix(Sky): ...`.
- Redeploy: `git push lambda dev` from the LevityDash checkout (the `lambda` remote is the display Mac, `LevityDashDisplay`), then restart `LevityDash-run` there. Screenshot for your own check: `ssh LevityDashDisplay curl -s localhost:8671/screenshot > shot.png` (add `?scale=2`; keep full-colour PNG, never quantize).
- Neal's display config may carry `[Sky] luminosity`; read the live config before assuming 2.0.

## Acceptance criteria

- [ ] A render sheet (luminosity 1, 2 and 4, with Venus and the moon in view) before and after, full-colour PNGs.
- [ ] Venus is a bright dot, not a disc; stars have small pure-white cores; the moon is a clean near-white disc at any luminosity.
- [ ] luminosity 1 looks like the pre-#398 look or brighter, and higher values grow brightness more than blob size.
- [ ] `starsky` tests green; `docs/config/config.md` `[Sky] luminosity` matches the final meaning.
- [ ] Push the branch and stop (Neal/Claude merges once green).

## Notes

- 2026-12-03, noblecloud: Diagnosis 2026-12-03 (Neal + Blask): the regression is compositing, not brightness. (1) _stars returns _pack(light, light.max(axis=0)) — alpha IS luminance, premultiplied, so glow is semi-transparent paint and at sunrise mixes to grey haze; luminosity raises opacity, not light. (2) lines 365-366 whiten by max channel after the tone curve, including planet bloom — Venus's skirt crosses 0.3 and becomes a disc. (3) the moon is inverse-toned (_untone), re-toned at 368, screened at 369, then globally whitened — double tone mapping pins the face at clipping. (4) _compose draws the Milky Way SourceOver and adds stars with CompositionMode_Plus in 8-bit display space, so layers clip before a shared tone curve and plateau to white. Fix the pipeline: one linear buffer, one tone map, coverage-derived alpha, hue-preserving shoulder. Live display config: [Sky] luminosity = 5.0.
- 2026-12-03, noblecloud: Prior art (Neal): ~/Code/color_sphere/demo.html displayColor() lines 381-394 — ACES filmic curve applied to luminance only, one scalar for all channels, gamma 1/2.2. Preserves hue/chroma through highlights; starsky's per-channel (1-exp(-E*acc))**ENCODE plus max-channel white-pull is the defect. Same project AGENTS.md line 44: full additive glow sums to white; keep source-over in the segment colour, additive only for one capped bloom pass.
