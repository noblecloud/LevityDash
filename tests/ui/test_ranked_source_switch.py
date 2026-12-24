"""Every item that takes any source moves to the ranked one once it arrives (a Fixture first, a higher ranked plugin late)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _run(tmp_path, *flags):
	import shutil
	seed = tmp_path / 'seed'
	if not seed.exists():
		shutil.copytree(ROOT / 'src/LevityDash/devtools/design-seed', seed)
	env = dict(os.environ, LEVITYDASH_FIXTURE='live-rain-minutely', QT_QPA_PLATFORM='offscreen')
	out = subprocess.run([sys.executable, str(Path(__file__).with_name('_ranked_source_probe.py')), str(seed), *flags], env=env, capture_output=True, text=True, timeout=400)
	lines = [line for line in out.stdout.splitlines() if line.startswith('PROBE')]
	assert len(lines) == 2, out.stdout[-2000:] + out.stderr[-2000:]
	return lines


NEEDS_SEED = pytest.mark.skipif(not (ROOT / 'src/LevityDash/devtools/design-seed').exists(), reason='needs the design seed')


@NEEDS_SEED
def test_a_late_ranked_source_takes_over_graphs_panels_gauges_and_polar_plots(tmp_path):
	before, after = _run(tmp_path)
	assert "graphs=['Fixture']" in before and "values=Fixture" in before and "feed=Fixture" in before
	assert "'Fixture'" in before.split('panels=')[1]
	assert "graphs=['Late']" in after, after
	assert "'Late'" in after.split('panels=')[1].split(' values=')[0] and "'Fixture'" not in after.split('panels=')[1].split(' values=')[0], after
	assert 'values=Late' in after and 'feed=Late' in after, after


@NEEDS_SEED
def test_the_timed_recheck_finds_the_ranked_source_when_the_announcement_was_missed(tmp_path):
	"""The announcement of the late source goes by before anything listens (lev: the graph connected after the last hourly event)."""
	_, after = _run(tmp_path, '--missed-events')
	assert 'values=Late' in after and 'feed=Late' in after, after
