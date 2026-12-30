# Compiled Python and acceleration libraries for LevityDash

**Question (Neal, 2026-12-30):** would compiling the Python hot paths — or dropping in compiled-extension
libraries — actually speed the app up? Exploration and measured prototypes only; nothing here changes the
shipped app.

**Short answer: not enough to ship compiled Python for the Canvas record.** The measured work in the
Python record is 44% C/Qt/numpy calls, 10% stdlib `enum` flag machinery and 44% our own Python (mostly
`canvas/shim.py`). Compiling `shim.py` with mypyc (non-native shim class) cuts the recorded walk phases by
about 10–23%, i.e. **~0.2–0.35 ms per record (~0.4–0.6 ms/frame, ~3–4% of a ~14 ms frame, 5–8% of the
4.7 ms record)**, for a per-CPython-version/arch compiled module, a 200-line compatibility patch and a
mypyc native-class GC crash that stays out of the way only when the shim class is non-native. Plain
Cython on the same file is a net **loss** (+6% record): CPython 3.14's adaptive interpreter is faster than
Cython's generic untyped code on the `Qt.*` enum attribute chains in `walk:state`. The CPython 3.14
experimental JIT made no measurable difference on either the record or a look render.

The only place with a bigger potential win is **look prep on the CPU** (`textlooks/*.py`): 29–36% of a
look render's own time is Python in the module (hundreds of scalar-loop iterations per picture —
`cloud._Draws.uniform` 565k calls, `_Spots.take` 148k, `wool._sprites`; rest is scipy/numpy C, e.g. wool's
`correlate1d` blurs are ~35% of the picture). Plain Cython compile of `cloud.py` measured **0% change**;
the gain there needs a typed rewrite of the scalar loops (typed Cython, or a small Rust/C extension),
not a compile flag. GPU looks already exist (`*gpu.py` via wgpu) and are the better lever when wgpu is
installed; the CPU path is the fallback.

Recommendation: **do not ship compiled Python for `canvas/shim.py` now.** Keep using a PGO+LTO CPython
build (the 3.14.9 venv already is one); if look-picture CPU latency matters on machines without wgpu,
prototype a typed kernel for `cloud.py`/`wool.py` scalar loops (2–3 functions) and measure that — that
is the only place where a compiled extension plausibly saves 100+ ms per picture. Re-open mypyc only if
a later profiling round shows shim Python time growing again; the recipe and patch are in
`tools/py-accel/`.

---

## 1. Where the Python CPU time is

Measured on the seeded home board (`orca-seed/home.levity`, `LEVITYDASH_FIXTURE=live-week`, 907x567,
`LEVITY_RENDERER=canvas`, PySide6 6.12.1, `.venv314-qt612` = Python 3.14.9, macOS arm64 M2 Pro, box
under other agents' load avg 5–17). The harness booted the windowed app and pumped the event loop
(no frontmost-window requirement, unlike the real-window A/B driver), 12 s settle then 25 s window,
`LEVITY_CANVAS_CPU=1` (thread CPU clock) and `LEVITY_CANVAS_PROFILE_AFTER=12`.

### 1.1 Canvas steady record — profile

cProfile over 940 records, no `LEVITY_CANVAS_TIMERS` (the timers themselves add ~0.7 ms/record of Python
`tick`/`thread_time` calls and would swamp this). Profiled own time 7.97 s = 8.48 ms/record profiled;
the same runs' CPU-clock record was 4.2–7.0 ms/record depending on load and effects builds, so cProfile
inflates the Python side; the **shares** are the useful part:

| bucket | own time | share | calls |
|---|---|---|---|
| pure-Python src (`src/LevityDash/**/*.py`) | 3.48 s | **43.7%** | 1.36 M |
| C (Qt, shiboken, numpy/scipy, builtins, Python-slot trampolines) | 3.47 s | **43.5%** | 3.40 M |
| stdlib `.py` — almost all `enum` flag ops | 0.77 s | **9.7%** | 1.98 M |
| other `.py` (PySide/shiboken modules) | 0.19 s | 2.3% | 168 k |
| numpy/scipy `.py` wrappers | 0.06 s | 0.8% | 2.4 k |

Top own-time functions in that profile (ms own over 940 records; `~` = C/builtin):

| function | own ms | share of total | calls |
|---|---|---|---|
| `QGraphicsScene.items` | 883 | 11.1% | 940 |
| `shim.py` (whole file) | **1528** | **19.2%** | 320 k |
| — `_paintScene` | 535 | 6.7% | 941 |
| — `_effectRoot` | 167 | 2.1% | 77 k |
| — `_clipRect` | 122 | 1.5% | 68 k |
| — `_paintBrush` | 79 | 1.0% | 6.6 k |
| — `_state` | 63 | 0.8% | 12 k |
| — `_drawImageLike` | 61 | 0.8% | 2.5 k |
| `Panel.py` (whole file) | 612 | 7.7% | 398 k |
| — `Panel.boundingRect` (called by Qt during `scene.items`) | 386 | 4.8% | **225,583** |
| — `Panel._canvasPaintEmpty` | 71 | 0.9% | 29 k |
| `effects.py` (whole file) | 421 | 5.3% | 149 k |
| stdlib `enum` (`__call__` 188, `__and__` 174, `__new__` 129, `_get_value` 118) | **726** | **9.1%** | 1.96 M |
| `color.py` + `theme.py` | 308 | 3.9% | 277 k |

Other C calls that are visibly large and *not* Python-bound: `QPainter.fillPath` 188 ms (the effect source
pictures), `QCanvasPainter.addImage` 134 ms, `QGraphicsItem.flags` 128 ms, `getattr` 118 ms, `isinstance`
92 ms, `hasFocus` 85 ms, `shiboken.getCppPointer` 59 ms, `round` 63 ms, `parentItem` 62 ms, `shape` 60 ms,
`drawImage` 57 ms.

Notes:

- The shim file is the single largest Python target, but even in a profiled record it is only 19% of own
  time, and a good part of that is calls *into* Qt that no compiler removes.
- The 9.1% `enum` bucket is PySide's C-returned flag/enum values combined with `&`/`|` in Python
  (`item.flags() & _CLIPS_CHILDREN` in `_clipRect`/`_paintScene`, 164k `__and__` calls) and is stdlib
  `enum` code; compiling `shim.py` does not compile stdlib `enum`. Replacing those with `.value` ints
  would be an algorithmic fix, not a compiler one.
- `Panel.boundingRect` is called 225k times per 940 records (240/record) by Qt's own `scene.items`
  scan; that is a Python override of a virtual called from C++ (`hasFocus()` + `super().boundingRect()`).
  A compiled `Panel` would speed the override, but mypyc cannot natively compile a Qt-derived class
  (mypy sees `QGraphicsItem` as `Any`; a native class cannot inherit from an `Any` base), so this would
  be Cython-only territory — left unprototyped.

### 1.2 Canvas steady record — phase timers (`LEVITY_CANVAS_TIMERS=1`, quiet lines)

Baseline, ms/record, two separate py pairs (12 s settle + 20 s window, quiet lines with no effects
builds and ≥10 records/s):

| phase | pair 1 | pair 2 |
|---|---|---|
| query (`scene.items`) | 1.34 | 1.11 |
| background (ground + stars) | 0.39 | 0.33 |
| walk:root (includes effect lookup/builds) | 0.50 | 0.45 |
| walk:blank | 0.27 | 0.24 |
| walk:vis | 0.14 | 0.13 |
| walk:clip | 0.42 | 0.39 |
| walk:state | 0.14 | 0.12 |
| walk:xform | 0.053 | 0.045 |
| effects branch | 0.055 | 0.048 |

The walk phases plus shim item paints are the compile-able part; `query`, `background`, animated item
paints and C++ picture work are not. `record_ms` in the same quiet lines was 4.8–5.4 ms/record.

### 1.3 Look prep (CPU text looks) — profile

`devtools/text_looks.py` (shipped CPU `render` path, no wgpu in `.venv314-qt612`) with one text at
300 px, day light; CPU per picture (process CPU, no import/PNG cost, warm):

| look | CPU per 300 px picture |
|---|---|
| moss | ~597 ms |
| wool | ~1250 ms |
| cloud | ~824 ms |

cProfile of the `render` call tree (two texts per run; own time, includes cProfile's Python inflation):

| look | profiled tree own | pure-Python `*look.py` | C (scipy/numpy/builtins) | numpy/scipy `.py` wrappers | other |
|---|---|---|---|---|---|
| moss | 2.49 s | 29% | 53% | 8% | 9% |
| wool | 3.62 s | 30% | 58% | 6% | 6% |
| cloud | 2.98 s | 36% | 54% | 6% | 6% |

The pure-Python time is real call volume, not just profile distortion:

- **cloud**: `_Draws.uniform` 564,936 calls (135 ms own), `_Draws.raw` 771,713 calls (84 ms), `_Spots.take`
  147,600 calls (99 ms), `_balls` 177 ms, `_noise3` 127 ms, `_union` 52 ms — scalar loops over thousands
  of pixels calling tiny RNG/spot helpers.
- **wool**: `_sprites` 475 ms (2 calls), `render` 430 ms, `_Spots.take` 133 ms (24k calls); scipy
  `correlate1d` alone is **1270 ms** (the Gaussian blurs, 35% of the profiled tree).
- **moss**: `_tuft` 228 ms (320 calls), `render` 282 ms, `_double` 81 ms; scipy/the C side 53%.

So compiling the Python side can at most touch 29–36% of look prep (and profile inflation means the
real share is likely half that), while scipy's blurs/interpolations are already C and would need a
different kernel (MLX/JAX/Taichi or GPU looks) to move.

---

## 2. Survey of the options against our constraints

Constraints: CPython 3.13/3.14 (app ships both; lev runs 3.13, Orca 3.14), PySide6 6.11/6.12 (shiboken
C++ wrappers, Qt-derived Python subclasses), arm64 macOS (plus the PyInstaller build-to-app pipeline for
macOS/Linux/Windows), mostly *untyped* application code, a single GUI thread that must stay fast, and a
small team that should not own a new toolchain for a few percent.

| option | what it is | verdict for LevityDash |
|---|---|---|
| **mypyc 2.5** (mypy) | AOT-compiles selected pure-Python modules to C extensions | **Best measured fit for `shim.py` only.** Works on untyped code only after `Any` annotations on instance/module fields, method aliases rewritten, `continue` in `try/finally` restructured, and a `mypy.ini` suppressing 18 error codes. Native classes: cannot inherit from a Qt/`Any` base (so not `Panel`), weakrefs need `@mypyc_attr(weakrefs=True)`, generator expressions become list comps, and a native `CanvasPainterShim` **segfaulted in `CanvasPainterShim_traverse` during GC** on Python 3.14.9/mypy 2.5.0 (3 of 7 runs); marking it `native_class=False` fixed it. `.so` per Python minor version + arch (cp313, cp314; arm64/x86_64); PyInstaller bundles it as an extension module. Build 9 s, patch 200 lines. ~5–8% record. |
| **Cython 3.3.2** | Python→C compiler; typed `cdef` loops or plain compile of `.py` | Two compiler crashes (genexpr inside a subscript index in `shim.py`; hoist the expression) and, untuned with `annotation_typing=False`, **6% slower record** because generic attribute lookups miss CPython 3.14's specialization on `Qt.*` enums (`walk:state` +0.44 ms/record). With types/rewrite it can be fast (esp. `cloud.py` scalar loops), but that is a rewrite of the hot loops, not a compile step. No class-layout or Qt-subclass problem (normal Python classes with compiled methods), so it *could* compile `Panel.py` too. Same per-version `.so` packaging. |
| **CPython 3.14 experimental JIT** | copy-and-patch JIT built into CPython, off by default (`PYTHON_JIT=1`) | The 3.14.9 python-build-standalone venv has `--enable-experimental-jit=yes-off`; enabled it is `sys._jit.is_enabled()==True`. Canvas quiet record medians: off 4.84 / 4.96 ms, on 6.71 / 4.19 ms (noise, no win); cloud look 810.8 vs 824.7 ms, wool 1280 vs 1250 (within ±2%). Upstream is removing the JIT after 3.15 (web, Oct 2026). **No.** |
| **PGO/LTO/BOLT Python builds** | optimized CPython builds (python-build-standalone / uv) | Our 3.14.9 venv already is `--enable-optimizations --with-lto=full` (PGO+LTO). No app code change; worth using such a build when packaging/shipping (the 3.14.3 pyenv build in `.venv` has neither and JIT off). BOLT is ELF/Linux-focused and not an Apple-silicon option. **Free baseline hygiene, not a speed project.** |
| **Numba 0.63** | LLVM JIT for numeric functions (`@njit`), numpy-aware | Python 3.14 support only arrived in 0.63 (Dec 2025), llvmlite adds ~30 MB + PyInstaller hidden imports/compiler paths, JIT compile cost ~0.3–1 s per function per process (painful for one-shot look renders), and scalar loops over Python dicts/objects (`_Draws`, `_Spots`) don't fit njit without rewriting to typed arrays. No canvas benefit. **No.** |
| **Pythran 0.19** | AOT compile of numpy-annotated kernels to C++ | Good for pure array-loop kernels; our look kernels are already vectorized numpy/scipy or object/dict scalar loops, so little to compile; needs C++17 toolchain at build time, per-version extensions, no wheel for the app. **No.** |
| **Rust + PyO3 / C++ nanobind / C extension** | hand-written native module for one kernel | Max speed and can use the stable ABI (PyO3 `abi3`) so one wheel covers 3.13+3.14; the repo already ships Rust (`rust/liquidglass`, skyrender). But it is a rewrite: the only worthwhile kernel is look-prep scalar loops (~`_Draws`/`_Spots`/cloud loops), which is ~100–250 ms/picture at best. **Best fallback if CPU look latency is prioritised**, after a typed prototype. |
| **HPy** | C-API replacement for writing extensions (portable ABI) | A toolkit for writing a new C extension, not a Python compiler; no existing kernels; ecosystem/PySide not on HPy. **No.** |
| **Codon (exaloop)** | Python-like AOT to LLVM; `-pyext` extension mode, `@codon.jit`, CPython bridge | Compiles typed Codon, not arbitrary Python/PySide; standalone binary or extension linked against Codon runtime (docs: local build, not a self-contained wheel); `pyext` wrappers need typed functions; importing Python libraries runs them through CPython, not faster. arm64 macOS binaries exist. Only plausible as another way to write a look kernel, more exotic than Cython/Rust. **No.** |
| **Mojo (Modular)** | Python-syntax language with CPython interop | Mojo calls *into* CPython; it cannot compile existing CPython modules or host a PySide6 app; a speedup means rewriting a kernel in Mojo and calling it from Python, adding a toolchain/runtime. **No.** |
| **GraalPy** | GraalVM Python, experimental CPython C-API support | PySide6/shiboken (C++ extension using CPython internals) is not supported; huge runtime, packaging replaces CPython, startup/JIT characteristics differ. **No.** |
| **Pyjion** | CPython JIT plugin (LLVM) | Targets older CPython (3.9–3.11-era; no 3.13/3.14), maintenance stalled, JIT as a pip extension; no arm64 macOS 3.14 story. **No.** |
| **Pyston** | Dropbox/Anaconda JIT fork, Pyston-lite | **Archived / no longer maintained** (README, CPython 3.8 fork, lite up to 3.10). **No.** |
| **Nuitka** | AOT Python→C whole-program compiler (packaging-oriented) | Supports 3.14 and PySide6 now, and its real value is standalone packaging. It compiles everything untyped: gains on our Qt/C-heavy code would be small (marketing/large-app reports ~10–30%, mostly pure-Python apps), build times are minutes, and it replaces the PyInstaller pipeline we already have. **No for hot paths.** |
| **Shed Skin** | Restricted Python subset → C++ | No numpy/scipy/PySide; static subset; cannot compile our modules. **No.** |
| **Taichi** | Embedded DSL JIT for CPU/GPU kernels | Would mean rewriting noise/blur kernels in Taichi script, JIT compile per process, big dependency; GPU looks via wgpu already cover the same need. **No.** |
| **MLX / JAX (Metal)** | Apple-silicon GPU array frameworks | Real potential for the scipy-blur share (community benchmarks claim 100× on isolated `gaussian_filter`; JAX-metal plugin exists), but that is porting every look to another array framework, huge dependency and startup cost, and wgpu GPU looks already exist. **Watch, don't adopt for CPU fallback.** |
| **numbagg / bottleneck** | Numba/accelerated numpy reductions (rolling, nan*) | Only reductions; our hotspots are `ndimage` Gaussian blurs, `map_coordinates`, `take`, `argsort`, plus Python scalar loops — not what they replace. **No.** |
| **Free-threaded CPython 3.13t/3.14t** | GIL-free CPython builds | PySide6 free-threaded wheels are only in 6.13 snapshots (Dec 2026 dev notes), not 6.11/6.12 on PyPI; numpy/scipy would need 14t builds; the GUI thread is single-threaded and our look work already runs on worker threads (the GIL limits parallel *Python loops* only). Not a speedup for the measured hot path today. **No now; revisit with PySide6 6.13.** |
| **`.so` dependency / packaging** | any compiled module | Each CPython minor version and CPU arch has its own file; the app ships Python 3.13 and 3.14, on macOS arm64 (and Linux/Windows builds exist). Either build in `build-to-app` per target (needs mypy/Cython at release time) or commit prebuilt `.so` artefacts (ABI maintenance). PyInstaller picks up a module next to its `.py` automatically once it exists. |

---

## 3. Prototypes (measured)

All prototype work is on branch `feat/py-accel`, in `tools/py-accel/` (build script, README, patches);
built `.so` files were placed next to the sources only for the measurements and removed. The app's
default behaviour is unchanged. Commands below assume the worktree at
`/Users/noblecloud/.worktrees/LevityDash/py-accel` and `env -u PYTHONPATH`.

Harness: windowed boot of the seeded home board (`orca-seed/home.levity`, `live-week`, 907x567,
`LEVITY_RENDERER=canvas`, `LEVITY_CANVAS_CPU=1`, `LEVITY_CANVAS_TIMERS=1` or `0`,
`LEVITY_CANVAS_LOG`), 10 s settle + 20 s window per run, alternating `.py` and compiled `.so` runs.
Box load average was 5–17 throughout (other agents), so record medians are noisy; the phase timers
measure the same code paths in the same conditions and are the controlled number. `LEVITY_CANVAS_TIMERS`
adds ~0.7 ms/record of Python tick overhead to both sides.

### 3.1 mypyc on `canvas/shim.py`

Toolchain: mypy 2.5.0 / mypyc (Python 3.14.9, clang 23, arm64 macOS), `opt_level=3, debug_level=0`.
Build: `PYTHON=.venv314-qt612/bin/python tools/py-accel/build.sh mypyc-shim` — 9.3 s, produces
`shim.cpython-314-darwin.so` (50 KB) + `shim__mypyc.cpython-314-darwin.so` (1.07 MB).

**What had to change to compile** (`tools/py-accel/mypyc-shim.patch`, 211 lines, no runtime behaviour
change):

1. `mypy.ini` disables 18 error classes; 22 initial mypy errors were mostly implicit-optional defaults
   and unannotated attributes.
2. `CanvasPainterShim` and other classes get explicit `Any` annotations for 50+ instance attributes;
   without them mypyc infers `None` from `self._clip = None` and emits code that raises
   `TypeError: None object expected; got QRectF` at runtime (seen in tests).
3. Method aliases (`devicePixelRatioF = devicePixelRatio`, `height = width`, `setWorldTransform =
   setTransform`, `worldTransform = transform`) are unsupported default class attributes in native
   classes ("Unsupported default attribute value") and caused `KeyError` on construction; rewritten as
   defs. `MAX_PIXELS` needs `ClassVar[int]`; `_native = None` needs `_native: Any = None`.
4. `continue` inside `try/finally` in `_paintScene` is unimplemented in mypyc; converted to a `cls =
   None` flag.
5. **Native-class crash:** with `CanvasPainterShim` as a native class (the default), the module passed
   all 21 tests but windowed app runs segfaulted in `CanvasPainterShim_traverse` during GC (3 of 7
   runs). The crash is in the generated `tp_traverse` visiting a corrupted field (`EXC_BAD_ACCESS`,
   address 0xaf). Marking the class `@mypyc_attr(native_class=False)` (compiled module functions,
   interpreted class) removes it: 0 crashes in 8 subsequent windowed runs. Root cause not diagnosed;
   treat native classes holding PySide wrappers as unsafe on this mypyc/Python version.
6. With the non-native shim, `tests/ui/test_canvas_renderer.py` → **21 passed**.

**Measured** (phase timers, ms/record, two py/mypyc pairs; quiet lines only):

| phase | pair A py → mypyc | pair B py → mypyc | change |
|---|---|---|---|
| walk:clip | 0.418 → 0.320 | 0.513 → 0.412 | **−19…−23%** |
| walk:state | 0.140 → 0.111 | 0.168 → 0.144 | −14…−21% |
| walk:xform | 0.053 → 0.033 | 0.064 → 0.040 | **−38%** |
| walk:vis | 0.141 → 0.108 | 0.172 → 0.138 | −20…−23% |
| walk:blank | 0.273 → 0.245 | 0.343 → 0.293 | −10…−15% |
| walk:root | 0.497 → 0.422 | 0.596 → 0.561 | −6…−15% |
| query | 1.342 → 1.403 | 1.657 → 1.712 | unchanged (C) |
| background | 0.390 → 0.326 | 0.499 → 0.446 | −6…−16% (C/other) |

Sum of the changed phases: **−0.25 to −0.35 ms/record**. On the 4.7 ms calm record that is ~5–8%;
at ~1.4–1.6 records per presented frame, **~0.4–0.6 ms/frame**, i.e. ~3–4% of the ~14 ms frame (record
+ idle + RHI flush). No-timer record medians were too noisy to resolve that difference (pairs ranged
from −17% to +20% as load moved); the timer phases are the honest claim.

Costs: 9 s build, 1.12 MB of `.so`, a 211-line patch to keep in sync when `shim.py` changes, one build
per CPython minor version (3.13 and 3.14) and architecture, PyInstaller bundling works once the `.so`
is next to the `.py`. Import/startup cost is noise (loading ~1 MB shared library).

### 3.2 Cython on `canvas/shim.py` (plain, `annotation_typing=False`)

Toolchain: Cython 3.3.2, Python 3.14.9. Build: `tools/py-accel/build.sh cython-shim` — 11 s, one
`.so` 0.97 MB. Two Cython 3.3.2 internal crashes
(`AttributeError: 'ControlFlowState' object has no attribute 'update'` in ControlFlowAnalysis) on
generator expressions inside subscripts in `shim.py` (three sites: `'drawText' + repr(tuple(... for a in
args))` and two f-string `missing[...]` keys); hoisting the expression to a local (patch, 32 lines)
compiles. `tests/ui/test_canvas_renderer.py` → 21 passed.

**Measured (two pairs, quiet lines, ms/record):**

| phase | py → cython (pair 1) | py → cython (pair 2) |
|---|---|---|
| walk:clip | 0.393 → 0.323 | 0.403 → 0.344 |
| walk:vis | 0.129 → 0.106 | 0.143 → 0.114 |
| walk:blank | 0.243 → 0.237 | 0.278 → 0.245 |
| walk:root | 0.449 → 0.435 | 0.480 → 0.452 |
| walk:xform | 0.045 → 0.055 | 0.051 → 0.058 |
| **walk:state** | **0.121 → 0.520** | **0.138 → 0.577** |
| record_ms median | 4.84 → 5.43 | 5.44 → 5.78 |

Plain Cython wins ~0.1–0.15 ms/record on the clip/blank/root phases but **loses 0.4 ms/record in
`walk:state`**, netting a 6–12% slower record. The cause is structural: `walk:state` is mostly Python
attribute chains into PySide enums (`Qt.PenStyle.NoPen`, `QBrush(Qt.BrushStyle.NoBrush)`,
`QPainter.CompositionMode.CompositionMode_SourceOver`,
`QCanvasPainter.CompositeOperation.SourceOver`) which CPython 3.14's specializing interpreter
accelerates and Cython's generic `PyObject_GetAttr` path does not. Typing those lookups (`cdef` enum
values, typed locals) would be a manual rewrite of `_paintScene`, not a compile flag. **Plain Cython
compile is not a viable route for the shim.**

### 3.3 Look prep: Cython / mypyc on `cloud.py`

- **Cython** (`tools/py-accel/build.sh cython-cloud`, `annotation_typing` default so `float`
  annotations become C doubles): compiles cleanly; `text_looks` cloud picture CPU **824.7 → 825.8 ms**
  (median of 2, same pixel hash `3264282369e24562`). **0% gain** — the hot loops are untyped numpy
  expression chains and dict/attribute helpers, and scipy C is 54%.
- **mypyc** on `cloud.py`: compiles, but fails at runtime with `TypeError: float object expected; got
  numpy.ndarray` at `cloud.py:425` (`px` is a numpy scalar/value despite the `float` annotation). An
  untyped numpy module needs its parameters annotated correctly before mypyc can be trusted; not a
  drop-in compile.
- **JIT** (`PYTHON_JIT=1` on the same 3.14.9 build): cloud 810.8 ms, wool 1280 ms vs 824.7 / 1250 at
  JIT off — within noise.

A typed Cython/Rust kernel would target `_Draws.raw`/`uniform` (1.3 M calls in the cloud profile),
`_Spots.take` (148k), and the `_balls` zip loops: ~300–400 ms of the profiled cloud tree's own time
before cProfile inflation, expect **~100–250 ms per cloud/wool picture** if rewritten with C
float/int locals — the one acceleration result worth a follow-up if CPU looks matter.

### 3.4 JIT on the canvas app

Python 3.14.9 `PYTHON_JIT=1` vs off, two pairs of 20 s steady windows (quiet-line medians of
`record_ms`): off 4.84 / 4.96 ms, on 6.71 / 4.19 ms — no consistent difference; the JIT's warm-up
thresholds never pay for themselves over the ~40 s run on this workload. The 3.14.3 `.venv` (app's
default) has the JIT compiled out (`sys._jit.is_available()` False).

---

## 4. Ranked recommendation for this codebase

| rank | option | expected gain on 4.7 ms record | expected gain on look prep | effort | risk / packaging |
|---|---|---|---|---|---|
| 1 | **Typed Cython (or Rust/PyO3) kernel for `cloud.py`/`wool.py` scalar loops** (only if CPU looks matter) | none | **~100–250 ms/picture** (est.; plain compile measured 0) | M–H (rewrite 2–4 loops, keep RNG stream tests) | medium; `.so` per version or PyO3 abi3; CPU fallback only (wgpu looks already exist); PyInstaller bundles it |
| 2 | **mypyc on `canvas/shim.py`, shim class non-native** | **−5–8% (~0.2–0.35 ms/record, 0.4–0.6 ms/frame)** | none | M (patch + build per version) | medium: GC crash with native class, 211-line patch to maintain, 3.13+3.14 × arch builds, mypy pin |
| 3 | PGO+LTO CPython build for shipping | small baseline (not A/B'ed; use python-build-standalone 3.14 already used by `.venv314-qt612`) | same | S (packaging choice) | low; free hygiene |
| 4 | CPython 3.14 JIT | measured ~0 | measured ~0 | S | upstream removing it |
| 5 | Cython plain compile of `shim.py` | **−6% to −12% (worse)** | 0 (cloud measured) | S once patched | not viable untuned |
| 6 | mypyc on look modules (`cloud.py`) | none | runtime error on numpy values; needs proper types first | M | not drop-in |
| 7 | Numba / Pythran / Nuitka / Codon / Mojo / GraalPy / Taichi / MLX / JAX / numbagg / HPy / free-threaded / Pyston / Pyjion / Shed Skin | none measurable for this workload | none without a rewrite into their model | H | toolchain/dependency/packaging cost outweighs; see survey |

**What I would do next**

1. **No compiled-Python work lands for the canvas tier.** 0.4–0.6 ms/frame does not justify owning ABI
   builds for two CPython versions and a mypyc GC hazard; the remaining record gap to QPainter is in
   `scene.items` (~0.8–1.5 ms, C++/Qt), animated item paints, and the Qt RHI/idle (~3 ms + 0.5–1 ms)
   — none of which a Python compiler touches.
2. **If CPU look latency matters** (Orca without wgpu, Studio previews), write a small typed Cython
   (or Rust abi3) kernel for the cloud/wool scalar loops — start with `_Draws`, `_Spots.take`, and the
   `_balls` loops, verify the RNG stream/pixel hash stays exact, and measure per picture; target is
   the ~300–400 ms of Python in the cloud profile. A typed Cython file can live beside `cloud.py` and
   fall back to the pure-Python module if the extension is missing, so no packaging risk by default.
3. **Packaging hygiene:** build/ship with a PGO+LTO CPython (python-build-standalone) and keep the
   app's 3.13/3.14 targets in mind for any future binary; the recipes in `tools/py-accel/` rebuild the
   prototypes with `PYTHON=.venv314-qt612/bin/python tools/py-accel/build.sh ...`.
