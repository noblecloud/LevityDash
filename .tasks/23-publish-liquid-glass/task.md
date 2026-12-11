---
status: TODO
priority: normal
depends_on: []
finishes_after: []
assignee: null
claimed_by: null
claimed_at: null
claimed_session: null
created: "2026-12-11T19:30:00Z"
updated: "2026-12-11T19:30:00Z"
---

# Publish the liquid glass as its own package, wired into the usual Qt hooks

Neal's ask (12-11): package the liquid glass in a separate repo, publish it, and make it usable wherever Qt people already
set styles and effects. Plan first, then build in the stages below. Ask Neal the questions under "Decisions" before
creating the repo or picking a licence.

## What it is ("a plugin? extension? mod?")

A **Python library for Qt (PySide6)**, published on PyPI, with an **optional compiled extension module** (the Rust wheel)
for speed. It is not a Qt plugin in Qt's own sense: a Qt plugin is a C++ shared library that Qt loads through its plugin
system (styles, image formats, platform plugins). It is not a mod either. Users `pip install` it and import it.
It can also ship a **QML module** (registered from Python with `QmlElement`), which Qt Quick users import like any QML
module. A real C++ Qt plugin (a `QStylePlugin` or a C++ QML plugin) is possible later and out of scope here.

## What exists today (verify on dev, `21e08239`)

- `src/LevityDash/lib/ui/glass.py`: the model. `Glass` dataclass, `decode()` (YAML/dict in), liquid (Snell refraction
  through a squircle bevel, index 1.5, `SNELL_LUT` 257-entry table) and frost; `edge` curves (`decodeEdge`, `EDGES`,
  `pchip`, `edgeTable`, width/height on every shape, chamfer angle); `look: apple` preset; `middle-dispersion`;
  `roundedRectDistance` (squircle corners). numpy only, no Qt. This is the core of the package.
- `src/LevityDash/lib/native/`: C kernels (`kernels.c`, compiled with the system `cc` on first use, loaded by ctypes;
  arm64 needs `c_long` for stack ints) and the dispatcher `backend()`: Rust > C > numpy.
  `LEVITY_RUST=0` / `LEVITY_NATIVE=0` switch tiers off.
- `rust/liquidglass/`: PyO3 + maturin + rayon crate, abi3 (cp39+). Matches C within 1/255. 19 ms per 600x600 face on an
  M-series Mac (C ties), ~32 ms in a cloud container.
- `src/LevityDash/devtools/glass_gpu.py`: the GPU tier. `QOpenGLWidget`, GLSL 4.1 core; ground as a mipmapped texture;
  per-card fragment pass (`GLASS` liquid with the edge table as `uniform float uSnell[257]`, `FROST`); composites through
  scene/copy FBOs so a card refracts every card under it. Neal: "way way faster, fully real time". **Primary tier**
  (Neal 12-11: use the custom GPU path for most things; native macOS glass is a demo only).
- `src/LevityDash/devtools/glass_playground.py` (+ `glass_curve_editor.py`): the interactive example. One engine per
  window (`--engine gpu|rust|c|numpy|native`, "Open in…" starts another window with the same cards via `--state`),
  live sliders, spline edge editor with `Copy edge`, metrics graph, native `NSGlassEffectView` / `NSVisualEffectView`
  cards with tint/opacity/material (macOS, PyObjC).
- `src/LevityDash/devtools/glass_checker.py`: still renders on a detailed black/white grid, numpy + Pillow only; `--bench`.
- Tests: `tests/test_glass.py`, `tests/test_glass_rust.py`, `tests/test_glass_playground.py`.
- Stays in LevityDash, do NOT move: `lib/ui/frontends/PySide/canvas/shaders/glass.frag` (Canvas Painter port inside the
  cloud layer), `Border` glass in the app, `lib/ui/rainglass.py`. LevityDash should later depend on the new package
  instead of carrying its own copy (stage 6).

## Package layout (proposal)

```
<name>/                       repo root
  python/<name>/
    model.py                  Glass, decode, edges, pchip, Snell tables, SDF      (from glass.py)
    cpu.py                    render(): numpy face + dispatch to native           (from glass.py / lib/native)
    _native/                  C kernels + ctypes loader (fallback when no wheel)
    gpu/shaders/*.frag|.vert  GLSL 440 sources + prebuilt .qsb (Qt RHI)
    gpu/rhi.py                QRhiWidget renderer (Metal/Vulkan/D3D/GL via Qt RHI)
    widgets.py                GlassView, GlassEffect (QGraphicsEffect), GlassItem (QGraphicsItem)
    qml/                      QML module: GlassEffect / GlassRectangle (ShaderEffect)
    style.py                  QProxyStyle + dynamic-property integration
  rust/                       the liquidglass crate (PyO3, maturin), built as <name>._rust
  examples/playground.py      the playground, unchanged features
  examples/checker.py
  tests/
```

## Wire it into the normal Qt places

1. **`GlassView` widget** (start here): a widget that draws glass panes over whatever is behind it. Settings are
   PySide `Property`s (`depth`, `bend`, `dispersion`, `middleDispersion`, `tint`, `tintAmount`, `blur`, `haze`, `shine`,
   `edge`, `look`, `radius`, `squircle`), so they work from Designer and from **QSS** as `qproperty-depth: 0.12;`.
2. **GPU renderer on Qt RHI, not raw OpenGL**: port `glass_gpu.py` from `QOpenGLWidget`/GLSL 4.1 to `QRhiWidget`
   (Qt 6.7+) with Vulkan-style GLSL 440 compiled by `pyside6-qsb` (as `devtools/sky_clouds/build_shaders.py` does), so
   macOS runs Metal (OpenGL is deprecated there) and Windows D3D. Keep the GL path only if RHI blocks something.
3. **`QGraphicsEffect` subclass** (`GlassEffect`) for widgets and `QGraphicsItem`s. Caveat to design around: an effect's
   `sourcePixmap()` is only the item's own pixels, but glass needs the **backdrop**. For scene items, render the scene
   under the item's rect with the item hidden (cache it, refresh on `scene.changed`); for widgets, grab the parent's
   background. CPU tier here (QPainter), GPU when the view's viewport is RHI. Document the cost.
4. **Qt Quick / QML**: a `GlassEffect` item built on `ShaderEffect` with a `ShaderEffectSource` of the item behind it
   (Quick's natural backdrop path, GPU everywhere). Same property names. Register with `QmlElement` so
   `import <Name> 1.0` works.
5. **Styles**: a `QProxyStyle` (`GlassStyle`) that paints glass behind widgets that set a dynamic property
   (`setProperty("glass", "liquid")`, or in QSS `*[glass="liquid"] { … }` selectors to choose which widgets) for menus,
   popups, toolbars and group boxes. Plain QSS cannot add an effect by itself; property selectors plus the style are
   the supported route. Mark this stage experimental.
6. **LevityDash** imports the package (optional dependency, LevityDash keeps working without it) instead of its copy.

## Engine chain at runtime

GPU (RHI) -> Rust wheel -> C (only when a compiler exists; never compile on import in a published package without a
switch, default off) -> numpy. One `backend()` call says which, as today. Native macOS glass is not a tier: keep it in
the playground example only.

## Packaging and CI

- `maturin` builds the Rust extension; ship **abi3 wheels** (cp310+ to match PySide6's floor): macOS arm64 and x86_64
  (Intel matters: Neal's display "lev" is an Intel Mac), manylinux x86_64 and aarch64, Windows x64. Use
  `PyO3/maturin-action` in GitHub Actions; a pure-Python fallback (numpy only) must still install when no wheel fits.
- Prebuilt `.qsb` shaders checked in and rebuilt by a script in CI (needs PySide6-Addons for `qsb` and
  qtcanvaspainter's `customfrag.glsl` only for the LevityDash canvas shader, not this package).
- CI: tests on all three OSes, a golden-image check with `examples/checker.py` (CPU tiers must agree within 1/255),
  an offscreen GPU smoke test (llvmpipe on Linux; it renders the liquid cards with odd colours there, so compare GPU
  output only on real hardware or loosen the threshold).
- Publish to TestPyPI first; Neal publishes to PyPI himself (needs his account; do not create accounts or tokens).

## Decisions for Neal (ask before stage 1)

1. **Name** (check PyPI and crates.io first; `liquidglass` may be taken).
2. **Licence**: LevityDash is GPLv3 + commercial. For a library people embed, MIT/Apache-2.0 gets the most use; LGPLv3
   keeps changes open but allows closed apps; GPLv3 + commercial keeps his dual-licence model. Technique credits:
   Glisse (MIT, technique only), kube.io, Duoasa and bilalgursen references (technique only, no code copied).
3. **Repo**: new `noblecloud/<name>`, history fresh (no need to carry LevityDash history).
4. Minimum Qt / Python (proposal: PySide6 >= 6.8, Python >= 3.10).

## Stages (each ends green and demoable)

1. Repo skeleton, model + CPU tiers + Rust wheel + tests moved, checker example. LevityDash untouched.
2. `GlassView` on the RHI GPU path; playground example ported to it.
3. `GlassEffect` (QGraphicsEffect) for widgets and scene items.
4. QML module.
5. `GlassStyle` + QSS property integration (experimental).
6. CI wheels, TestPyPI, README with screenshots (full-colour PNGs, never quantised). Then LevityDash depends on it.

## Done when

- `pip install <name>` on macOS arm64/Intel, Linux and Windows gives a working `GlassView` with the GPU tier and falls
  back to Rust or numpy without errors.
- Same look on every tier: CPU tiers within 1/255; GPU visually matching on the checker grid.
- Playground runs from the package with every current feature.
- README documents every property and the backdrop caveat.
