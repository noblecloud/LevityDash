# liquidglass

Rust port of LevityDash's liquid-glass CPU kernels (`src/LevityDash/lib/native/kernels.c`), as a Python extension
(PyO3, abi3, so one wheel per platform serves every Python from 3.9). GPL-3.0-or-later.

## What it does

- `liquid_face(big, soft, pad, fx, fy, bev, ox, oy, into, sdf, rim_light, hairline, params)` returns the `h x w x 3`
  float32 face of a liquid-glass card: the tail of `glass._liquid`, the same formulas as the C `glass_liquid` (f64
  inside, same clamps and bilinear reads). rayon spreads the rows over every core and the GIL is released for the call.
- `box_blur(a, radius)` is `glass.boxBlur`: three vertical then three horizontal clamped-edge box passes over a 2D or
  3D float32 array, rounded to float32 after each pass like the C.

Both are optional: LevityDash falls back to the C kernels (system `cc`), then to numpy.

## Build

```bash
pip install maturin
cd rust/liquidglass
maturin develop --release        # into the active virtualenv (set VIRTUAL_ENV, or use a .venv)
maturin build --release          # a wheel in target/wheels, then pip install it
```

Wheels for distribution (needs a Rust toolchain on each target):

```bash
# macOS, both architectures (or one universal wheel)
rustup target add aarch64-apple-darwin x86_64-apple-darwin
maturin build --release --target aarch64-apple-darwin
maturin build --release --target x86_64-apple-darwin
maturin build --release --target universal2-apple-darwin
# Linux (manylinux, in the maturin docker image or with zig)
maturin build --release --manylinux 2_17 --zig
# Windows
maturin build --release
```

## How LevityDash picks it

`lib/native/__init__.py`: `native.rust()` imports `liquidglass` once and answers the module or None.
`LEVITY_NATIVE=0` turns off every native path, `LEVITY_RUST=0` only this one. `glass._liquidNative` and
`native.boxBlur` use Rust when it is there, else C, else numpy; `native.backend()` returns `'rust'`, `'c'` or `'numpy'`.

Tests: `pytest tests/test_glass_rust.py` (skipped without the extension) compares faces with the numpy path
(at most 1/255) and the blur with scipy.
