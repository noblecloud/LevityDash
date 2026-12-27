#!/bin/sh
# Render a .levity dashboard to a PNG, headless, on fixed fake data. Run from the repository root.
#   docs/design-references/starter/render.sh BOARD.levity OUT.png [SCENARIO] [THEME] [SIZE]
# SCENARIO is a name from docs/design-references/scenarios (default week-ahead); THEME is optional;
# SIZE is the screen in points (default 1440x900, drawn at 2x so the picture is 2880x1800).
BOARD=${1:?board.levity} OUT=${2:?out.png} SCENARIO=${3:-week-ahead} THEME=$4 SIZE=${5:-1440x900}
ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
PY=$ROOT/.venv/bin/python; [ -x "$PY" ] || PY=python
# A file that is not valid YAML makes the renderer hang until its timeout, so read it first.
"$PY" -c 'import sys,yaml
try: yaml.safe_load(open(sys.argv[1]))
except yaml.YAMLError as e: sys.exit("not valid YAML: %s" % e)' "$BOARD" || exit 1
LEVITY_LOG_PLAIN=1 timeout 240 "$PY" "$ROOT/src/LevityDash/devtools/render_dashboard.py" "$OUT" --levity "$BOARD" --scenario "$SCENARIO" \
	--size "$SIZE" --scale 2 --freeze-time 2026-10-07T15:40:00 ${THEME:+--theme "$THEME"} 2>&1 | grep -E 'rendered|ERROR|Traceback|Error|failed|WARNING' | grep -v 're-check' | tail -20
