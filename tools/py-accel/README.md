# py-accel prototypes (exploratory)

Throwaway build recipes behind [docs/reviews/python-acceleration.md](../../docs/reviews/python-acceleration.md).
Nothing here is imported by LevityDash; the app keeps running the `.py` modules. The builds exist to
reproduce the measurements in that review and are not a recommendation to ship compiled modules.

```sh
python -m pip install mypy cython setuptools          # in the dev venv you build with
PYTHON=.venv314-qt612/bin/python tools/py-accel/build.sh mypyc-shim
PYTHON=.venv314-qt612/bin/python tools/py-accel/build.sh cython-shim
PYTHON=.venv314-qt612/bin/python tools/py-accel/build.sh cython-cloud
```

Each target copies the module into `build/py-accel/<target>/`, applies its patch (the edits
mypyc/Cython need to accept the unmodified source) and runs `setup.py build_ext --inplace`.
Output is `.so` files tagged for the interpreter that built them (e.g. `cp314-...-darwin.so`); the app
ships 3.13 and 3.14, so each version and platform needs its own build.

To measure in-place, copy the built `.so` next to the source module and delete it afterwards:

- `mypyc-shim`: copy **both** `shim.cpython-314-darwin.so` and `shim__mypyc.cpython-314-darwin.so` to
  `src/LevityDash/lib/ui/frontends/PySide/canvas/`. The patch marks `CanvasPainterShim`
  non-native: a native class (the mypyc default) crashed intermittently in its generated
  `CanvasPainterShim_traverse` during GC on Python 3.14 / mypy 2.5.0. Keep the class non-native.
- `cython-shim`: copy `shim.cpython-314-darwin.so` to the same folder.
- `cython-cloud`: copy `cloud.cpython-314-darwin.so` to `src/LevityDash/lib/ui/textlooks/`.

The patches are only the source changes needed to compile: `mypyc-shim.patch` adds `Any` annotations
to instance/module fields, turns method aliases into real methods, marks `CanvasPainterShim`
non-native, and turns the two `continue`s inside `try/finally` in `_paintScene` into a flag;
`cython-shim.patch` hoists three generator expressions out of subscripts (Cython 3.3.2 crashes in
control-flow analysis on them). Neither changes runtime behaviour; both pass
`tests/ui/test_canvas_renderer.py` (21 passed) with the compiled module loaded.

No timing numbers live here — see the review.
