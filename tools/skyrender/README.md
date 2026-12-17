# skyrender (spike)

Out-of-process sky renderer for LevityDash. Runs the **same** `clouds.frag` the Qt layer uses (one source of truth,
`#version`/`QC_INCLUDE` swapped for a small shim) through [wgpu](https://wgpu.rs): Metal on macOS (Intel too),
Direct3D 12 on Windows, Vulkan on Linux. Finished frames go into a memory-mapped ring file; the app maps it and
wraps the newest frame in a `QImage` with no copy.

    cargo build --release                       # needs Rust (rustup, no Homebrew needed)
    ./target/release/skyrender --frames 20 --width 1440 --height 900 --out /tmp/sky   # timing + PNGs
    python bench_gui_side.py target/release/skyrender 5                                # GUI-side cost

`skyclient.py` is the app side (`SkyRing`): `set_params(data1..data4)`, `latest_image()`.
Uniform packing is exactly the shader's `data1..data4` (see the header of `clouds.frag`); the renderer owns `data4.w`
(sky time) and free-runs it from the time given in `set_params`.

## Sky jobs: the Qt host's multi-pass protocol on wgpu (`skyjob`, `src/sky.rs`)

`clouds.frag` is no longer one pass (light cache, noise tile, realism pack, rebuilt contrails; see its header and CLAUDE.md "Light cache").
`src/sky.rs` (`Engine`) runs the same protocol with the same shader, unmodified (no edits to `clouds.frag` were needed; naga takes it as is):

1. noise tile (mode 5) into its own 1152x768 texture, once (kept per flip / NOISE_TILE build);
2. when the cache is on and a bake is due: clear the 1152x2304 atlas, light bake (mode 3/4) into rows 0..767 reading the noise texture as `tex`,
   copy the noise tile to rows 768..1535, second page (mode 6/7) into rows 1536..2303;
3. the frame (mode 0/2) at `pixels` size with the atlas as `tex` (`frameData`: flip bit and bake age added);
4. each contrail segment (mode 1) as a quad over its stroke rectangle (`width`, a to b, butt caps), premultiplied over the frame, in order.

The Qt header's `tex` (sampler2D at binding 2) becomes a separate texture + sampler and a `tex` macro; `fragCoord` is computed from `gl_FragCoord`
per pass from a pass uniform (x origin, y sign, y offset), so a sub-rectangle of the atlas sees the canvas coordinates Qt gives it. One
pipeline serves every pass: all draw over a cleared transparent target, where premultiplied blending leaves the shader's output (the bake
passes' data in alpha included) exactly as is. `NOISE_TILE` (flag bit 6 in the data) selects the second build of the shader, as the Qt host loads
`clouds-tile.frag.qsb`. Pipelines, atlas and noise stay alive between frames, so a long-running process pays compile and bake once.

**Orientation**: Qt's `fragCoord` counts rows from the top of the picture. The old shim here (`data1.y - gl_FragCoord.y`) drew the sky upside
down against the new shader (`engine` and `skyrender` now use `sky.rs`, which fixes that). `flip` (atlas stored bottom-up) is honoured both ways.

    cargo build --release
    VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.json \      # software Vulkan, no GPU
    ./target/release/skyjob JOB.json --out out.png [--frames N --step 1 --rebake-every K]
    ./target/release/skyjob jobs/*.json --out outdir --compare cmpdir     # one engine, compares each job's `reference`

Job: `{name, pixels:[w,h], data:[16 floats = data1..4 of SkySource._skyData, frame mode 0 or 2, cache flags set], light:bool, flip:bool,
contrails:[{data:[16], width, a:[x,y], b:[x,y]}], reference:"path.png"}`. Parity against the Qt references (640x400): 0.0006 to 0.0025 /255 mean
for all ten jobs (cache off or on, the three contrail frames; differences are llvmpipe float rounding); `flip: true` gives the same picture.
The ring process (`skyrender`) draws through the same engine: it rebakes when the app writes a parameter block and after 60 s; contrail
strokes and the host's rebake policy (`rebakeDue`) are not on the ring yet.
