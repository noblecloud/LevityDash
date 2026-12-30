# 82: graphics on the GPU — the remaining looks (stage 2)

Stage 1 landed on dev (`b99351a2`): `lib/ui/textlooks/gpu.py` (wgpu substrate: engine, pipelines, textures, blur,
float + 8-bit premultiplied readback) and `textlooks/cloudgpu.py` + `cloud.render_gpu` as the worked example;
`lookpicture._render` calls `look.render_gpu` when `gpu.available()`, CPU `render` stays the fallback and the truth.

Now the rest of the looks, on the same substrate:

- **wood** (`wood.py` — sticks/bark/knots/twigs; heavy multi-pass compositing)
- **moss**, **snow**, **wool**, **wind** (soft/fibrous covered looks)
- **water**, **neon**, **mercury** (liquid / light looks)

## Each look

- New `textlooks/<name>gpu.py`: the WGSL passes (built on `textlooks/gpu.py` — read it, and `cloudgpu.py` for the
  shape of a port: how mask/uniforms go up, what stays CPU, readback format, determinism from `canvas.seed`).
  The look's `SETTINGS` keep their names, defaults and ranges; `<name>.py` gets `render_gpu(...)` that calls it
  (same wrapper shape as `cloud.render_gpu`). Atomic: the CPU `render` function stays untouched as the reference.
- Same picture as the CPU look: compare both on the same `Canvas` (mask, px, ink, light, seed) and report mean/p99/max
  abs diff, share within 2/255, opaque share, premultiplied validity, zero opaque black. Save CPU, GPU and diff
  images to `~/.hermes/cache/scratch/gpulook-<name>-{cpu,gpu,diff}.png`.
- Measure (M2 Pro): CPU ms, GPU warm ms, GPU first call (compile), on one board-like canvas (e.g. `72°` at the
  look's typical size: px 150–320). Report what stayed on the CPU and why.
- Tests in `tests/ui/test_look_gpu.py`: a parametrised case per ported look (GPU vs CPU close, deterministic with the
  seed, premultiplied, no opaque black), skip cleanly without wgpu. The existing look tests stay on the CPU path.
- Docs: `docs/config/dashboard/text-effects.md` — the performance note (looks drawn on the GPU when `wgpu` is
  installed, CPU otherwise; the optional `wgpu==0.25.0` line is already there).

## Rules

- One branch per group off `dev` (`feat/gpu-wood`, `feat/gpu-soft-looks`, `feat/gpu-fluid-looks`), commit
  (`type(Scope): summary`), push the branch; no merge, no PR, do not touch lev or other worktrees
  (`/Users/noblecloud/.worktrees/LevityDash/*` — each group has its own).
- Python tabs; look sizes are shares of the text height; deterministic per seed; no GUI-thread blocking; wgpu stays
  optional with a quiet CPU fallback; no weakening of `MAX_LOOK_PIXELS`, caching keys, or the CPU look's output.
- Known failures on clean dev (ignore): `test_font_axes`, `test_goo_wgpu`, `test_icons`, `test_canvas_renderer`
  conical gradient, `test_goo_lut::test_a_flat_colon_orbits_too` (flaky), `test_memwatch` (hangs);
  `test_a_change_animation_with_a_look` is flaky under load.
- Report per look: picture diff numbers, CPU/GPU/first timings, what stayed CPU, tests run, image paths, open
  questions.
