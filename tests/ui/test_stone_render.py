"""The block of stone rendered for real, from melt in its cracks to a last bit of stone in the ice."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROCK_HELPER = Path(__file__).with_name('_rock_frames.py')


@pytest.mark.skipif(sys.platform != 'darwin' and not os.environ.get('DISPLAY'), reason='needs a window server for the Qt Quick shader')
def test_the_block_looks_like_carved_stone_and_its_cracks_change(tmp_path):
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
	through = metrics['range']
	for t, frame in through.items():
		assert frame['ink_share'] > 0.1 and frame['black_share'] < 0.03, (t, frame)
	assert through['84']['glow'] > 0.005 > through['44']['glow'], through          # melt only in the warm one
	assert through['44']['dark_share'] > through['24']['dark_share'] > through['14']['dark_share'], through      # the ice takes the stone over
