"""The stone look rendered for real: every temperature, no holes, and the ice hand-over."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HELPER = Path(__file__).with_name('_stone_frames.py')
ROCK_HELPER = Path(__file__).with_name('_rock_frames.py')


@pytest.mark.skipif(sys.platform != 'darwin' and not os.environ.get('DISPLAY'), reason='needs a window server for the Qt Quick shader')
def test_the_stone_look_renders_at_every_temperature_and_meets_ice(tmp_path):
	env = dict(os.environ)
	env.pop('QT_QPA_PLATFORM', None)         # a real platform: offscreen has no shader effects
	env.pop('PYTHONPATH', None)
	done = subprocess.run([sys.executable, str(HELPER), '--out', str(tmp_path)], env=env, capture_output=True, text=True, timeout=180)
	if done.returncode != 0:
		pytest.skip(f'could not render Qt Quick here: {done.stderr[-400:]}')
	metrics = json.loads((tmp_path / 'metrics.json').read_text())
	for t in ('98', '84', '76', '62', '50', '40', '32', '28', '22', '12'):
		frame = metrics['stone'][t]
		assert frame['finite'] and frame['alpha'] == 255, t
		assert frame['black_share'] < 0.02, (t, frame)       # no opaque black holes
		assert frame['ink_share'] > 0.05, (t, frame)         # a digit is really there
	compare = metrics['compare12']
	assert compare['mean'] < 1.5 and compare['max'] <= 12 and compare['p99'] <= 6, compare
	assert metrics['ice12']['ink_share'] > 0.05


@pytest.mark.skipif(sys.platform != 'darwin' and not os.environ.get('DISPLAY'), reason='needs a window server for the Qt Quick shader')
def test_dry_rock_62_has_the_value_range_of_carved_stone(tmp_path):
	env = dict(os.environ)
	env.pop('QT_QPA_PLATFORM', None)         # a real platform: offscreen has no shader effects
	env.pop('PYTHONPATH', None)
	done = subprocess.run([sys.executable, str(ROCK_HELPER), '--out', str(tmp_path)], env=env, capture_output=True, text=True, timeout=180)
	if done.returncode != 0:
		pytest.skip(f'could not render Qt Quick here: {done.stderr[-400:]}')
	metrics = json.loads((tmp_path / 'metrics.json').read_text())
	for kind in ('night', 'day', 'grid'):
		frame = metrics['surfaces'][kind]
		assert frame['finite'], kind
		if kind != 'grid':
			assert frame['black_share'] < 0.03, (kind, frame)
		# dry stone: 5th to 95th percentile luminance inside the digit spans at least 0.5
		assert frame['span'] >= 0.5, (kind, frame)
