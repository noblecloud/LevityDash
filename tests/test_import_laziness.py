"""Start-up does not import scipy until a smoothing/scipy-backed feature actually asks for it."""
import os
import subprocess
import sys
import textwrap

SCRIPT = textwrap.dedent('''
	import sys
	import LevityDash
	import LevityDash.lib.utils.data
	from LevityDash.lib.ui import textlooks
	from LevityDash.lib.ui.retro import materials
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays import Graph
	bad = sorted(m for m in sys.modules if m == 'scipy' or m.startswith('scipy.'))
	print('SCIPY', len(bad), bad[:3])
	print('GOLDEN', Graph._GOLDEN)
	print('LAZY', textlooks.lazyModule('json').loads('[1, 2]'))
''')


def test_scipy_is_not_imported_during_startup():
	full = {k: v for k, v in os.environ.items() if not k.startswith('LEVITY_LOG') and k != 'PYTHONPATH'}
	full.update({'QT_QPA_PLATFORM': 'offscreen', 'LEVITY_NO_FRONT': '1', 'LEVITYDASH_CONFIG_DEBUG': '1'})
	out = subprocess.run([sys.executable, '-c', SCRIPT], env=full, capture_output=True, text=True, timeout=120)
	assert out.returncode == 0, out.stderr[-2000:]
	lines = out.stdout.strip().splitlines()
	assert 'GOLDEN 1.618033988749895' in lines
	assert 'LAZY [1, 2]' in lines
	assert any(line.startswith('SCIPY 0 ') for line in lines), [line for line in lines if line.startswith('SCIPY')]
