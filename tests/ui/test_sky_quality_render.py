"""Every quality preset and every feature switch renders in the Rust engine (skyjob on software Vulkan; skipped without the binary or a Vulkan device),
the defaults give the same picture as no setting at all, and each switch changes it. Small pictures: this checks that they work, not what they cost
(`devtools/sky_quality_bench.py` does that)."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BIN = ROOT / 'tools' / 'skyrender' / 'target' / 'release' / 'skyjob'
ICD = Path('/usr/share/vulkan/icd.d/lvp_icd.json')
pytestmark = pytest.mark.skipif(not BIN.exists() or not (ICD.exists() or os.environ.get('VK_ICD_FILENAMES')), reason='needs tools/skyrender built and a Vulkan device')

# data1..4 of a cache sky with realism 0.6 (flags 25), a cumulus layer, sun 40 degrees up and a little behind
DATA = [160.0, 100.0, 1.3, 2550125.0, 0.9, 0.7, -6.28, 0.67, 0.6, 0.3, 0.2, 0.0, 0.0, 0.1, 0.06, 1234.5]


def render(tmp_path, name, args=(), data=DATA, light=True):
	job = tmp_path / f'{name}.json'
	job.write_text(json.dumps({'name': name, 'pixels': [160, 100], 'data': data, 'light': light, 'contrails': []}))
	out = tmp_path / f'{name}.png'
	env = dict(os.environ, VK_ICD_FILENAMES=os.environ.get('VK_ICD_FILENAMES') or str(ICD))
	run = subprocess.run([str(BIN), str(job), '--out', str(out), *args], capture_output=True, text=True, env=env, timeout=300)
	assert run.returncode == 0, run.stderr[-800:]
	return out.read_bytes()


def test_presets_and_switches_render(tmp_path):
	base = render(tmp_path, 'base')
	assert render(tmp_path, 'high', ['--quality', 'high']) == base, 'high is the shader as it is'
	assert render(tmp_path, 'zero', ['--disable', '0']) == base
	for preset in ('low', 'medium', 'ultra'):
		assert render(tmp_path, preset, ['--quality', preset]) != base, preset
	for name, bit in {'silver': 1, 'orders': 2, 'neighbour': 4, 'occlusion': 8, 'bounce': 16, 'self-shadow': 64, 'grain': 128}.items():
		assert render(tmp_path, name, ['--disable', str(bit)]) != base, name
	assert render(tmp_path, 'wisps', ['--wisp', '0']) != base
	# the sun is in front of the view in this job, so the back-lit relief and (mode 2, the overlay) the halo have nothing to change; they must still render
	render(tmp_path, 'relief', ['--disable', '32'])
	render(tmp_path, 'halo', ['--disable', '256'])


def test_unknown_quality_is_refused(tmp_path):
	job = tmp_path / 'j.json'
	job.write_text(json.dumps({'pixels': [16, 16], 'data': DATA[:0] + [16.0, 16.0] + DATA[2:], 'light': False, 'contrails': []}))
	env = dict(os.environ, VK_ICD_FILENAMES=os.environ.get('VK_ICD_FILENAMES') or str(ICD))
	run = subprocess.run([str(BIN), str(job), '--out', str(tmp_path / 'o.png'), '--quality', 'extreme'], capture_output=True, text=True, env=env, timeout=60)
	assert run.returncode != 0 and 'unknown quality' in run.stderr
