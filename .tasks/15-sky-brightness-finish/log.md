## 2026-12-03T13:09:01Z noblecloud
claim: TODO → IN_PROGRESS

## 2026-12-03T13:11:45Z noblecloud
note
Diagnosis 2026-12-03 (Neal + Blask): the regression is compositing, not brightness. (1) _stars returns _pack(light, light.max(axis=0)) — alpha IS luminance, premultiplied, so glow is semi-transparent paint and at sunrise mixes to grey haze; luminosity raises opacity, not light. (2) lines 365-366 whiten by max channel after the tone curve, including planet bloom — Venus's skirt crosses 0.3 and becomes a disc. (3) the moon is inverse-toned (_untone), re-toned at 368, screened at 369, then globally whitened — double tone mapping pins the face at clipping. (4) _compose draws the Milky Way SourceOver and adds stars with CompositionMode_Plus in 8-bit display space, so layers clip before a shared tone curve and plateau to white. Fix the pipeline: one linear buffer, one tone map, coverage-derived alpha, hue-preserving shoulder. Live display config: [Sky] luminosity = 5.0.

## 2026-12-03T13:13:30Z noblecloud
note
Prior art (Neal): ~/Code/color_sphere/demo.html displayColor() lines 381-394 — ACES filmic curve applied to luminance only, one scalar for all channels, gamma 1/2.2. Preserves hue/chroma through highlights; starsky's per-channel (1-exp(-E*acc))**ENCODE plus max-channel white-pull is the defect. Same project AGENTS.md line 44: full additive glow sums to white; keep source-over in the segment colour, additive only for one capped bloom pass.

## 2026-12-03T13:56:06Z noblecloud
done: IN_PROGRESS → DONE
Fixed and merged (#403, cc6889a7). Root cause: #400's max-channel whitening over the whole toned image plus alpha=luminance. Rebuilt as one linear buffer, one ACES tone map on luminance with a single scalar for RGB (pattern from ~/Code/color_sphere displayColor), coverage-mask alpha, capped planet core, moon as linear light in the same buffer. Measured at sunrise 2026-12-04 06:50 EST: Venus half-max radius 10.7/15.2/21.8/23.9px -> 4.6/5.0/5.4/5.5px at L=1/2/4/5; solid-white radius 5.0-11.0px -> 1.5px; star core 255/255/255 -> 220/243/255; halo light over bright vs dark ground 0.677 -> 1.00. tests/ui/test_backdrop.py 30 passed; CI green incl. render diff; deployed to the display (push levitydash dev, auto-reload confirmed at cc6889a7). Render sheets: ~/AIPlayground/artifacts/sky-2026-12-03/. Follow-up noted: Milky Way still composited in 8-bit display space (_compose SourceOver + Plus) — not what made Venus huge, but a second-order defect.
