---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-18T16:10:00Z"
updated: "2026-12-18T16:10:00Z"
---

# Learn how macOS merges glass panes (the metaball join), then do it in our GPU glass

Neal (12-18): find out how `NSGlassEffectContainerView` joins nearby glass panes into one blob, and which optimisations
make it cheap, so our own GPU glass can do the same. Research first. Write a short report, then a prototype.

## What we have (dev, `devtools/glass_gpu.py`)

- One fragment pass per card, scissored to the card. Each card is an analytic rounded-rect / squircle SDF
  (`boxDistance`, `uShape`). The rim bands use `sdfN` (sdf divided by the gradient length).
- The bevel comes from the SDF and its gradient (`d0`, `grad`), then a Snell table (`uSnell[257]`, from
  `lib/ui/glass.py edgeTable`) maps distance-in to displacement. Then dispersion, a 13-tap blur over a mip chain at a
  fractional level (`blur13`, `blur-rim`), tint, haze, the key rim (sun) and the fill rim (`uFill`, sky colour),
  vibrancy and edge bleed.
- Before each card, the scene drawn so far is copied to a mipmapped texture, so a card refracts the cards under it.
- Try it in the playground: `devtools/glass_playground.py --engine gpu`.

**Where a merge plugs in**: replace the per-card SDF with a *group* SDF, `smin(sdf_a, sdf_b, k)` (polynomial or
exponential smooth-min, `k` = merge distance in px). Everything downstream (gradient, bevel, Snell, rims) already reads
only the SDF, so it follows. That means one pass per *group* over the union of the members' rects grown by `k`, instead
of one pass per card.

## What to look for in Apple's version

1. **Merge distance bound**: does a join only happen within a fixed distance (a container `spacing`)? How does it pick
   groups? It is probably a cheap rect-overlap test on the CPU before any GPU work.
2. **One pass per group**: is a merged blob drawn as one quad with every member's shape in a uniform array, or as tiles?
   How many members before it falls back?
3. **Culling**: is each pixel's smooth-min done only over the members near it (tiles or bins), or over all of them?
4. **SDF caching**: is the group's distance field baked to a texture once per layout change and only sampled per frame?
   This matters most for refraction, which needs the gradient: a baked field gives it from one fetch.
5. **Stability while morphing**: when panes slide apart, does the bevel's width or the refraction pop? Watch whether
   `k` eases in and out with distance, whether the bevel depth is clamped where the neck is thin, and whether the
   backdrop is snapshotted once per group (one blur for the whole blob) or per pane.
6. **Backdrop cost**: one backdrop capture and blur per container, or per pane? Do the mip levels reuse a shared chain?

## Method

- On Orca (macOS 27.3, arm64, the Glass Playground app is in `~/glass-playground`), build a tiny Swift test app of your
  own: two or more `NSGlassEffectView`s in an `NSGlassEffectContainerView`, draggable, over a busy backdrop (the
  checker grid from `devtools/glass_checker.py`). Earlier tests are in `/tmp/glasstest` (may be gone).
- **Observe, and capture your own process only**: Xcode's Metal frame capture (GPU Frame Debugger) and Instruments
  (Metal System Trace, Time Profiler) on that test app. Count passes, render targets, texture sizes, draw calls per
  group, and frame time with 1, 2, 5 and 10 merged panes. Note what changes when the panes touch or separate.
- Black-box measurements: record the blob's outline at known distances (screenshots of your own window), then fit
  `k` and the smooth-min family (polynomial or exponential) by comparing with our `smin` in the playground.
- Compare side by side with our playground on the same grid, same sizes.

## Limits (do not cross)

- Learn the **technique** only. Write every line of code ourselves. Copy no Apple shader code, disassembly or
  assets into the repo, not even "for reference". Describe findings in our own words.
- No private APIs and no `CABackdropLayer` or other private-class hacks in anything we ship (Neal 12-11). No patching
  of system frameworks, no disabling SIP.
- Keep to observation and our own process's captures. Do not decompile or disassemble Apple frameworks: the macOS
  licence restricts that and it is not needed for this.
- Native glass stays a demo; our GPU shader is the product.

## Deliverables

1. `docs/research/glass-merge.md`: findings 1-6 with numbers, and the merge design for our shader.
2. A prototype in `glass_gpu.py`: `merge` distance setting, group detection on the CPU, one pass per group with `smin`,
   panes that slide apart smoothly in the playground. Behind a flag, default off.
3. Frame times for 1, 2, 5 and 10 panes, ours vs Apple's, on Orca.
