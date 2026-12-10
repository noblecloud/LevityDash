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
