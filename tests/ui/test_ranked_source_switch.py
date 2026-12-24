"""Every item that takes any source moves to the ranked one once it arrives (a Fixture first, a higher ranked plugin late)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(not (ROOT / 'src/LevityDash/devtools/design-seed').exists(), reason='needs the design seed')
def test_a_late_ranked_source_takes_over_graphs_and_panels(tmp_path):
	import shutil
	seed = tmp_path / 'seed'
	shutil.copytree(ROOT / 'src/LevityDash/devtools/design-seed', seed)
	env = dict(os.environ, LEVITYDASH_FIXTURE='live-rain-minutely', QT_QPA_PLATFORM='offscreen')
	out = subprocess.run([sys.executable, str(Path(__file__).with_name('_ranked_source_probe.py')), str(seed)], env=env, capture_output=True, text=True, timeout=300)
	lines = [line for line in out.stdout.splitlines() if line.startswith('PROBE')]
	assert len(lines) == 2, out.stdout[-2000:] + out.stderr[-2000:]
	before, after = lines
	assert "graphs=['Fixture']" in before and "'Fixture'" in before.split('panels=')[1]
	assert "graphs=['Late']" in after, after
	assert "'Late'" in after.split('panels=')[1] and "'Fixture'" not in after.split('panels=')[1], after
