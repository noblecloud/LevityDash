"""The glass playground's engine plumbing (no window): which environment each engine's child gets, and the state hand-over."""
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip('PySide6')
sys.path.insert(0, str(Path(__file__).parent.parent / 'src' / 'LevityDash' / 'devtools'))
import glass_playground as gp  # noqa: E402


def test_kernel_env_per_engine(monkeypatch):
	for k in ('LEVITY_RUST', 'LEVITY_NATIVE'):
		monkeypatch.delenv(k, raising=False)
	assert 'LEVITY_RUST' not in gp.kernelEnv('rust') and 'LEVITY_NATIVE' not in gp.kernelEnv('rust')
	assert gp.kernelEnv('c')['LEVITY_RUST'] == '0' and 'LEVITY_NATIVE' not in gp.kernelEnv('c')
	assert gp.kernelEnv('numpy')['LEVITY_NATIVE'] == '0'


def test_launch_command_clears_inherited_switches(monkeypatch):
	monkeypatch.setenv('LEVITY_NATIVE', '0')
	monkeypatch.setenv('LEVITY_RUST', '0')
	argv, env = gp.launchCommand('rust', state='/tmp/s.json', script='/x/gp.py', python='py')
	assert argv == ['py', '/x/gp.py', '--engine', 'rust', '--state', '/tmp/s.json']
	assert 'LEVITY_RUST' not in env and 'LEVITY_NATIVE' not in env
	argv, env = gp.launchCommand('c', script='/x/gp.py', python='py')
	assert env['LEVITY_RUST'] == '0' and 'LEVITY_NATIVE' not in env
	argv, env = gp.launchCommand('numpy', shot='/tmp/a.png', script='/x/gp.py', python='py')
	assert env['LEVITY_NATIVE'] == '0' and argv[-2:] == ['--shot', '/tmp/a.png']


def test_style_survives_json():
	style = gp.glass.decode({'style': 'liquid', 'look': 'apple', 'tint': (.18, .55, .66), 'tint-amount': .3})
	import dataclasses
	style = dataclasses.replace(style, edge=gp.glass.decodeEdge({'shape': 'chamfer', 'width': .3, 'angle': 40}))
	back = gp.styleFromJson(json.loads(json.dumps(gp.styleToJson(style))))
	assert back.key() == style.key()


def test_best_engine_order():
	av = {e: (False, 'x') for e in gp.ENGINES}
	av['numpy'] = (True, '')
	assert gp.bestEngine(av) == 'numpy'
	av['c'] = (True, '')
	assert gp.bestEngine(av) == 'c'
	av['gpu'] = (True, '')
	assert gp.bestEngine(av) == 'gpu'
	av['native'] = (True, '')
	av['gpu'] = (False, 'x')
	av['c'] = (False, 'x')
	assert gp.bestEngine(av) == 'numpy'   # native is never the default
