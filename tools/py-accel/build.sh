#!/bin/bash
# Exploratory builds from docs/reviews/python-acceleration.md. Not used by the app: nothing here
# is imported unless you copy a built .so into the source tree yourself. Requires mypy (mypyc),
# Cython and setuptools in the Python you run it with, e.g. a dev venv:
#   python -m pip install mypy cython setuptools
#
#   tools/py-accel/build.sh mypyc-shim  [OUT]   compiled canvas/shim.py (mypy 2.5.0, Python 3.14)
#   tools/py-accel/build.sh cython-shim [OUT]   compiled canvas/shim.py (Cython 3.3.2)
#   tools/py-accel/build.sh cython-cloud [OUT]  compiled ui/textlooks/cloud.py (Cython 3.3.2)
#
# OUT defaults to build/py-accel/<target>. Run with the venv's python (PYTHON=... build.sh ...).
# The .so files are named for the interpreter that built them (cp314-...-darwin.so): one build per
# CPython minor version and platform. Copy both shim*.so from a mypyc-shim build into
# src/LevityDash/lib/ui/frontends/PySide/canvas/ to measure; remove them to go back to the .py.
set -euo pipefail
target=${1:?usage: build.sh mypyc-shim|cython-shim|cython-cloud [OUT]}
root=$(cd "$(dirname "$0")/../.." && pwd)
out=${2:-$root/build/py-accel/$target}
py=${PYTHON:-python}
here=$(cd "$(dirname "$0")" && pwd)

mkdir -p "$out/LevityDash/lib/ui/frontends/PySide/canvas" "$out/LevityDash/lib/ui/textlooks"
for d in LevityDash LevityDash/lib LevityDash/lib/ui LevityDash/lib/ui/frontends LevityDash/lib/ui/frontends/PySide; do
	touch "$out/$d/__init__.py"
done

case $target in
mypyc-shim)
	src=$root/src/LevityDash/lib/ui/frontends/PySide/canvas
	cp "$src/shim.py" "$src/effects.py" "$src/__init__.py" "$out/LevityDash/lib/ui/frontends/PySide/canvas/"
	(cd "$out" && patch -p1 --quiet < "$here/mypyc-shim.patch")
	cat > "$out/mypy.ini" <<'EOF'
[mypy]
ignore_missing_imports = True
follow_imports = skip
allow_untyped_defs = True
allow_untyped_globals = True
disable_error_code = assignment, var-annotated, misc, union-attr, return-value, arg-type, attr-defined, operator, index, call-arg, override, type-var, valid-type, name-defined, no-redef, unreachable, import-untyped
EOF
	cat > "$out/setup.py" <<'EOF'
from setuptools import setup
from mypyc.build import mypycify
setup(name='shim', ext_modules=mypycify(['LevityDash/lib/ui/frontends/PySide/canvas/shim.py'], opt_level='3', debug_level='0'))
EOF
	;;
cython-shim)
	src=$root/src/LevityDash/lib/ui/frontends/PySide/canvas
	cp "$src/shim.py" "$src/effects.py" "$src/__init__.py" "$out/LevityDash/lib/ui/frontends/PySide/canvas/"
	(cd "$out" && patch -p1 --quiet < "$here/cython-shim.patch")
	cat > "$out/setup.py" <<'EOF'
from setuptools import setup
from Cython.Build import cythonize
setup(name='shim', ext_modules=cythonize(['LevityDash/lib/ui/frontends/PySide/canvas/shim.py'],
    compiler_directives={'language_level': '3', 'annotation_typing': False, 'binding': False}, force=True))
EOF
	;;
cython-cloud)
	src=$root/src/LevityDash/lib/ui/textlooks
	cp "$src/cloud.py" "$src/__init__.py" "$out/LevityDash/lib/ui/textlooks/"
	cat > "$out/setup.py" <<'EOF'
from setuptools import setup
from Cython.Build import cythonize
setup(name='cloud', ext_modules=cythonize(['LevityDash/lib/ui/textlooks/cloud.py'],
    compiler_directives={'language_level': '3', 'binding': False}, force=True))
EOF
	;;
*)
	echo "unknown target: $target" >&2
	exit 2
	;;
esac

(cd "$out" && env -u PYTHONPATH "$py" setup.py build_ext --inplace)
find "$out/LevityDash" -name "*.so"
