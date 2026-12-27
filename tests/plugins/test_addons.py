"""Add-ons in the plugins folder: the manifest is read first, and nothing of an add-on runs until it is on."""
import json
import os
import subprocess
import sys
import textwrap

import pytest

from LevityDash.lib import addons, presets
from LevityDash.lib.addons import ManifestError, parseManifest, withEnabled

GOOD = 'id = "power-meter"\napi = 1\nentry = "power.py"\n'


def write(root, files):
	for name, text in files.items():
		path = root / name
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text(textwrap.dedent(text), encoding='utf-8')


@pytest.fixture
def folder(tmp_path, monkeypatch):
	root = tmp_path / 'plugins'
	root.mkdir()
	monkeypatch.setattr(addons, 'pluginsFolder', lambda: root)
	yield root
	monkeypatch.undo()
	addons.refresh()


# -- the manifest --

def test_a_good_manifest():
	manifest = parseManifest(GOOD + 'name = "Power meter"\nneeds = ["network"]\npresets = "cards"\n[extends]\nitems = ["knob"]\n')
	assert (manifest.id, manifest.kind, manifest.title, manifest.needs, manifest.presets) == ('power-meter', 'plugin', 'Power meter', ('network',), 'cards')
	assert manifest.adds == ['items']


@pytest.mark.parametrize('text, says', [
	('id = ', 'not valid TOML'),
	('api = 1\nentry = "a.py"', 'has no id'),
	('id = "a b"\napi = 1\nentry = "a.py"', 'may only hold letters'),
	('id = "../up"\napi = 1\nentry = "a.py"', 'may only hold letters'),
	('id = "a"\nentry = "a.py"', 'has no api'),
	('id = "a"\napi = 1', 'has no entry'),
	('id = "a"\napi = "1"\nentry = "a.py"', 'whole number'),
	('id = "a"\nkind = "widget"\napi = 1\nentry = "a.py"', 'kind must be one of'),
	('id = "a"\nkind = "pack"\nentry = "a.py"\napi = 1', 'a pack has no code'),
	(GOOD + 'needs = ["magic"]', 'does not know magic'),
	(GOOD + 'packages = "aiohttp"', 'packages must be a list'),
	(GOOD + 'colour = "red"', 'unknown entries colour'),
	(GOOD + '[extends]\nsounds = ["ping"]', 'unknown entries sounds'),
])
def test_a_wrong_manifest_says_what_is_wrong(text, says):
	with pytest.raises(ManifestError, match=says):
		parseManifest(text)


def test_needs_are_the_requirements_a_plugin_knows():
	from LevityDash.lib.plugins.plugin import Plugin
	assert set(addons.NEEDS) == {r.value for r in Plugin.Requirement}


def test_every_shipped_plugin_has_a_manifest():
	import pkgutil
	from LevityDash.lib.plugins import builtin
	assert list(addons.builtins()) == sorted(m.name for m in pkgutil.iter_modules(builtin.__path__))
	assert all(a.entry.is_file() and a.manifest.description for a in addons.builtins().values())


# -- what state each one is in --

def states():
	return {id_: (addon.state, addon.message) for id_, addon in addons.refresh().items()}


def test_code_is_off_until_its_settings_say_so_and_a_pack_is_on(folder):
	write(folder, {
		'power-meter/plugin.toml': GOOD, 'power-meter/power.py': '',
		'solar/plugin.toml': GOOD.replace('power-meter', 'solar'), 'solar/power.py': '', 'solar/config.toml': '[plugin]\nenabled = true\n',
		'loose.py': '', 'other.py': '', 'other.toml': '[plugin]\nenabled = true\n',
		'autumn/plugin.toml': 'id = "autumn"\nkind = "pack"\nthemes = "themes"', 'autumn/themes/leaf.yaml': '',
		'winter/plugin.toml': 'id = "winter"\nkind = "pack"', 'winter/config.toml': '[plugin]\nenabled = false\n',
	})
	assert {k: v[0] for k, v in states().items()} == {'autumn': 'on', 'loose': 'off', 'other': 'on', 'power-meter': 'off', 'solar': 'on', 'winter': 'off'}
	assert 'plugins/power-meter/config.toml' in states()['power-meter'][1]
	assert 'plugins/loose.toml' in states()['loose'][1]
	assert addons.enabledFolders('themes') == [('autumn', folder / 'autumn' / 'themes')]


@pytest.mark.parametrize('files, says', [
	({'power-main/plugin.toml': GOOD}, 'rename the folder to power-meter'),
	({'power-meter/plugin.toml': GOOD.replace('api = 1', 'api = 99')}, 'update LevityDash'),
	({'power-meter/plugin.toml': GOOD}, 'which is not there'),
	({'power-meter/plugin.toml': GOOD.replace('power.py', '../../power.py')}, 'outside the add-on'),
	({'power-meter/plugin.toml': GOOD + 'packages = ["no-such-package-at-all>=2"]', 'power-meter/power.py': ''}, 'no-such-package-at-all>=2, which is not installed'),
	({'power-meter/plugin.toml': GOOD + 'packages = ["numpy>=999"]', 'power-meter/power.py': ''}, r'numpy>=999, and .* is installed'),
	({'power-meter/plugin.toml': GOOD + 'presets = "cards"', 'power-meter/power.py': ''}, "'cards', which is not there"),
])
def test_what_keeps_one_from_loading_is_said_in_words(folder, files, says):
	write(folder, {**files, f'{next(iter(files)).split("/")[0]}/config.toml': '[plugin]\nenabled = true\n'})
	import re
	(state, message), = states().values()
	assert state == 'failed' and re.search(says, message), message


def test_settings_that_do_not_parse_keep_it_off(folder):
	write(folder, {'power-meter/plugin.toml': GOOD, 'power-meter/power.py': '', 'power-meter/config.toml': '[plugin\nenabled = true'})
	assert states()['power-meter'][0] == 'failed'


def test_a_shipped_plugin_keeps_its_name(folder):
	write(folder, {'host.py': '', 'twin.py': '', 'twin/plugin.toml': GOOD.replace('power-meter', 'twin'), 'twin/power.py': ''})
	found = states()
	assert found['host (plugins/host.py)'] == ('failed', 'a built-in plugin already has the name host')
	assert found['twin'][0] == 'off' and found['twin (plugins/twin.py)'][0] == 'failed'


def test_an_extension_is_listed_and_its_contents_used(folder):
	write(folder, {
		'knobs/plugin.toml': 'id = "knobs"\nkind = "extension"\napi = 1\nentry = "knobs.py"\npresets = "presets"\n[extends]\nitems = ["knob"]\n',
		'knobs/knobs.py': 'raise SystemExit', 'knobs/config.toml': '[plugin]\nenabled = true\n', 'knobs/presets/card.yaml': 'template: {type: group}',
	})
	assert states()['knobs'] == ('unsupported', 'adding items is not supported yet')
	assert not addons.find('knobs').loads
	assert 'knobs/card' in presets.available() and presets.load('knobs/card').template == {'type': 'group'}


def test_a_preset_of_one_that_is_off_is_not_found(folder):
	write(folder, {'power-meter/plugin.toml': GOOD + 'presets = "p"', 'power-meter/power.py': '', 'power-meter/p/dial.yaml': 'template: {type: group}'})
	addons.refresh()
	assert 'power-meter/dial' not in presets.available() and presets.load('power-meter/dial') is None


def test_themes_and_icons_of_a_pack(folder):
	from LevityDash.lib.ui import icons
	from LevityDash.lib.ui.colors import theme
	write(folder, {
		'autumn/plugin.toml': 'id = "autumn"\nkind = "pack"\nthemes = "themes"\nicons = "icons"',
		'autumn/themes/leaf.yaml': 'colors: {accent: "#cc5500"}',
		'autumn/icons/leaf.toml': '[leaves]\nprefix = "leaf"\n[leaves.regular.svg]\noak = "M0 0L24 0L24 24Z"\n',
	})
	addons.refresh()
	assert 'autumn/leaf' in theme.available()
	assert theme.load('autumn/leaf').color('accent').QColor.name() == '#cc5500'
	assert folder / 'autumn' / 'icons' in icons._map_dirs()


# -- the switch --

@pytest.mark.parametrize('before, after', [
	('', '[plugin]\nenabled = true\n'),
	('[plugin]\nenabled = false # not yet\n\n[settings]\nhost = "a"  # mine\n', '[plugin]\nenabled = true # not yet\n\n[settings]\nhost = "a"  # mine\n'),
	('# mine\n[plugin]\nname = "x"\n[settings]\nenabled = false\n', '# mine\n[plugin]\nenabled = true\nname = "x"\n[settings]\nenabled = false\n'),
	('[settings]\nhost = "a"\n', '[plugin]\nenabled = true\n\n[settings]\nhost = "a"\n'),
])
def test_the_switch_keeps_everything_else_in_the_file(before, after):
	assert withEnabled(before, True) == after


# -- loading them, in an app of its own --

TOY = '''
	import pathlib
	pathlib.Path(__file__).with_name('ran').write_text('')
	from .numbers import watts
	from LevityDash.lib.plugins.api import Key, SourcePlugin

	class Power(SourcePlugin):
		keys = {'power.now': Key('W', 'House power')}
		settings = {'host': 'meter.local'}

		def start(self):
			self.publish({'power.now': watts})

	__plugin__ = Power
'''

BOOT = textwrap.dedent('''
	import json, sys
	from LevityDash import LevityDashboard
	LevityDashboard.init()
	plugins = LevityDashboard.plugins
	plugins.load_all()
	from LevityDash.lib import presets
	from LevityDash.lib.plugins.categories import CategoryItem
	out = {
		'plugins': sorted(p.name for p in plugins),
		'states': {k: [a.state, a.message] for k, a in plugins.addOns.items()},
		'preset': presets.load('power-meter/dial') is not None,
		'imported': [m for m in sys.modules if m.startswith('levitydash_addon')],
		'source': str(plugins.get('power-meter')), 'unknown': plugins.get('nobody') is None,
	}
	if 'power-meter' in plugins:
		power = plugins['power-meter']
		out['enabled'], out['host'] = power.enabled, power.setting('host')
		power.start()
		out['value'] = str(power.realtime[CategoryItem('power.now')].value)
	if 'sleeper' in plugins.addOns and plugins.dispatcher.backend_mode == 'live':
		plugins.enable('sleeper')
		out['after'] = [plugins.addOns['sleeper'].state, 'sleeper' in plugins]
		out['settings'] = plugins.addOns['sleeper'].configPath.read_text()
	print('RESULT_JSON:' + json.dumps(out))
	sys.stdout.flush()
	import os; os._exit(0)
''')


@pytest.fixture(scope='module')
def seed(tmp_path_factory):
	root = tmp_path_factory.mktemp('seed')
	on = '[plugin]\nenabled = true\n[settings]\nhost = "10.0.0.7"\n'
	write(root / 'plugins', {
		'power-meter/plugin.toml': 'id = "power-meter"\nkind = "plugin"\nname = "Power meter"\napi = 1\nentry = "power.py"\npresets = "presets"\n',
		'power-meter/power.py': TOY, 'power-meter/numbers.py': 'watts = 420', 'power-meter/config.toml': on,
		'power-meter/presets/dial.yaml': 'template: {type: realtime.gauge, key: power.now}',
		'sleeper/plugin.toml': 'id = "sleeper"\napi = 1\nentry = "power.py"\n', 'sleeper/power.py': TOY, 'sleeper/numbers.py': 'watts = 1',
		'broken/plugin.toml': 'id = "broken"\napi = 1\nentry = "b.py"\n', 'broken/b.py': 'import nothing_of_the_sort', 'broken/config.toml': on,
		'quitter.py': 'raise SystemExit(3)', 'quitter.toml': on,
	})
	return root


def boot(seed, mode):
	for ran in seed.rglob('ran'):
		ran.unlink()
	env = {**os.environ, 'QT_QPA_PLATFORM': 'offscreen', 'LEVITYDASH_CONFIG_DEBUG': '1', 'LEVITYDASH_CONFIG_SEED': str(seed), 'LEVITYDASH_BACKEND_MODE': mode}
	proc = subprocess.run([sys.executable, '-c', BOOT], capture_output=True, text=True, timeout=90, env=env)
	line = next((l for l in proc.stdout.splitlines() if l.startswith('RESULT_JSON:')), None)
	assert line is not None, proc.stdout[-3000:] + proc.stderr[-3000:]
	return json.loads(line[len('RESULT_JSON:'):])


def test_live(seed):
	out = boot(seed, 'live')
	assert out['value'].startswith('420') and out['enabled'] and out['host'] == '10.0.0.7'
	assert out['preset'] and out['unknown'] and out['source'] == 'power-meter'
	assert out['states']['sleeper'][0] == 'off' and 'levitydash_addon_sleeper' not in out['imported']
	assert out['states']['broken'][0] == out['states']['quitter'][0] == 'failed'
	assert 'nothing_of_the_sort' in out['states']['broken'][1]
	assert {'OpenMeteo', 'Astronomy', 'power-meter'} <= set(out['plugins'])
	assert out['after'] == ['loaded', True]
	assert out['settings'].startswith('[plugin]\nenabled = true') and 'host = "meter.local"' in out['settings']


def test_a_remote_frontend_uses_the_preset_without_the_code(seed):
	out = boot(seed, 'remote')
	assert out['imported'] == [] and 'power-meter' not in out['plugins']
	assert out['preset'] and out['source'] == 'power-meter'
