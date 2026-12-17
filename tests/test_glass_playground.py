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


def test_native_settings_json_round_trip():
	from types import SimpleNamespace
	card = SimpleNamespace(kind='vev', radius=55, style=0, tint=(.1, .6, .7, .35), opacity=.8, material='sidebar', blending='behindWindow', state='inactive')
	back = gp.nativeFromJson(json.loads(json.dumps(gp.nativeToJson(card))))
	assert back == {'kind': 'vev', 'radius': 55, 'style': 0, 'tint': (.1, .6, .7, .35), 'opacity': .8, 'material': 'sidebar',
	                'blending': 'behindWindow', 'state': 'inactive'}
	# an older file: the blur material was an integer, and none of the new keys exist
	old = gp.nativeFromJson({'nkind': 'vev', 'nstyle': 13, 'radius': 40, 'tint': None})
	assert old['material'] == 'hudWindow' and old['style'] == 0 and old['opacity'] == 1.0 and old['blending'] == 'withinWindow'
	assert gp.nativeFromJson({'nkind': 'glass', 'nstyle': 1})['style'] == 1


def test_native_material_and_style_resolution_with_fake_appkit():
	from types import SimpleNamespace
	appkit = SimpleNamespace(NSVisualEffectMaterialPopover=6, NSVisualEffectMaterialHUDWindow=13, NSVisualEffectMaterialSidebar=7,
	                         NSGlassEffectViewStyleClear=1)
	got = dict(gp.nativeMaterials(appkit))
	assert got == {'popover': 6, 'sidebar': 7, 'hudWindow': 13}  # case-insensitive match, missing ones skipped
	assert gp.glassStyleValue(appkit, 1) == 1 and gp.glassStyleValue(appkit, 0) == 0  # regular falls back to the integer
	assert gp.nativeMaterials(None) == []


def test_apply_native_on_fake_view():
	from types import SimpleNamespace
	calls = []

	class View:
		def __getattr__(self, name):
			return lambda *a: calls.append((name, a))
	color = SimpleNamespace(colorWithSRGBRed_green_blue_alpha_=lambda *a: ('color', a))
	appkit = SimpleNamespace(NSColor=color, NSGlassEffectViewStyleClear=1)
	gp.applyNative(View(), {'kind': 'glass', 'radius': 30, 'style': 1, 'tint': (.1, .2, .3, .4), 'opacity': .5}, appkit)
	assert ('setStyle_', (1,)) in calls and ('setAlphaValue_', (.5,)) in calls and ('setCornerRadius_', (30,)) in calls
	assert ('setTintColor_', (('color', (.1, .2, .3, .4)),)) in calls
