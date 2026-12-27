#!/usr/bin/env python
"""Dev-only: check an add-on folder and show what it publishes.

    poetry run python src/LevityDash/devtools/check_addon.py ~/my-plugins/power-meter
    poetry run python src/LevityDash/devtools/check_addon.py FOLDER --set host=10.0.0.7 --seconds 30
    poetry run python src/LevityDash/devtools/check_addon.py FOLDER --no-start      # read and import only

It copies the folder into a throwaway config, so your own dashboards and settings are neither read nor changed, and then

1. reads the manifest and the presets, themes and icons it names,
2. imports the code and lists the keys it declares,
3. starts it for `--seconds` (10), and lists the value each key has at the end and what the plugin logged.

A `config.toml` in the folder is used as it is, with `enabled` set. `--set NAME=VALUE` changes one setting for this run.
The exit status is 1 when something has to be fixed: a wrong manifest, code that does not load, a declared
key the manifest does not name, or no value at all.

The plugin really runs, with your rights, as it would in the app. Read the code of one that is not yours first.
"""
import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from fnmatch import fnmatch
from pathlib import Path


def arguments(argv=None) -> argparse.Namespace:
	parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0], formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument('folder', type=Path, help='the add-on: a folder with a plugin.toml in it')
	parser.add_argument('--seconds', type=float, default=10, help='how long it runs')
	parser.add_argument('--no-start', action='store_true', help='do not start it')
	parser.add_argument('--set', action='append', default=[], metavar='NAME=VALUE', help='a setting for this run')
	return parser.parse_args(argv)


def prepare(folder: Path, seed: Path) -> Path:
	"""A config folder that holds this add-on alone. Returns the copy of the add-on."""
	copy = seed / 'plugins' / folder.name
	shutil.copytree(folder, copy, ignore=shutil.ignore_patterns('.git', '__pycache__', '.venv', 'node_modules'))
	shutil.copy(Path(__file__).with_name('design-seed') / 'config.toml', seed)  # a fixed place on the map, nothing of yours
	config = seed / 'config.toml'
	config.write_text(config.read_text().replace('level = "INFO"', 'level = "WARNING"'))
	return copy


def main() -> int:
	args = arguments()
	folder = args.folder.expanduser().resolve()
	if not folder.is_dir():
		print(f'{folder} is not a folder')
		return 1
	# The config's place is decided while LevityDash is imported, so the check runs in a process that starts with it set.
	with tempfile.TemporaryDirectory(prefix='levity-addon-') as seed:
		prepare(folder, Path(seed))
		env = {
			**os.environ, 'LEVITYDASH_CONFIG_DEBUG': '1', 'LEVITYDASH_CONFIG_SEED': seed, 'LEVITYDASH_HISTORY': 'off',
			'LEVITYDASH_BACKEND_MODE': 'live', 'QT_QPA_PLATFORM': 'offscreen', 'LEVITY_LOG_PLAIN': '1',
			'_LEVITY_CHECK_ADDON': json.dumps({'id': folder.name, 'seconds': 0 if args.no_start else args.seconds, 'set': args.set}),
		}
		env.pop('LEVITYDASH_FIXTURE', None)
		return subprocess.run([sys.executable, '-P', __file__], env=env).returncode


# --------------------------------------------------------------------------- in the second process

class Report:
	def __init__(self):
		self.wrong = 0

	def head(self, text: str) -> None:
		print(f'\n{text}')

	def good(self, text: str) -> None:
		print(f'  ok     {text}')

	def note(self, text: str) -> None:
		print(f'  note   {text}')

	def bad(self, text: str) -> None:
		self.wrong += 1
		print(f'  FIX    {text}')


class Heard(logging.Handler):
	"""What the plugin logs at warning or above."""

	def __init__(self):
		super().__init__(logging.WARNING)
		self.lines = []

	def emit(self, record: logging.LogRecord) -> None:
		self.lines.append(f'{record.levelname.lower()}: {record.getMessage()}')


def checkContents(addon, report: Report) -> None:
	from LevityDash.lib import presets
	from LevityDash.lib.ui.colors import theme
	for what, load in (('presets', presets.load), ('themes', theme.load)):
		if (place := addon.contents(what)) is None:
			continue
		for file in sorted(place.glob('*.yaml')):
			name = f'{addon.id}/{file.stem}'
			try:
				if load(name) is None:
					raise ValueError('it is not found by its name')
				report.good(f'{what[:-1]} {name}')
			except Exception as e:  # noqa: BLE001 - said, whatever it is
				report.bad(f'{what[:-1]} {name}: {e}')


def shown(value) -> str:
	text = str(value)
	return 'no reading' if text == 'NoValue' else text


def check(id_: str, seconds: float, settings: list) -> int:
	from LevityDash.lib import addons
	report = Report()
	report.head('Manifest')
	addon = addons.refresh().get(id_)
	if addon is None:
		report.bad('there is no plugin.toml in it')
		return 1
	settingsGiven = addon.configPath.is_file()
	if addon.manifest is not None:
		addons.setEnabled(addon, True)  # in the copy: its presets and themes are found only while it is on
		addons.recheck(addon)
	if addon.manifest is None or addon.state == 'failed':
		report.bad(addon.message)
		return 1
	manifest = addon.manifest
	report.good(f'{manifest.title} {manifest.version}, a {manifest.kind}'.replace(' ,', ','))
	for name in ('description', 'version', 'author', 'license'):
		if not getattr(manifest, name):
			report.note(f'it has no {name}')
	checkContents(addon, report)
	if not addon.hasCode:
		return report.wrong and 1
	if manifest.kind == 'extension':
		report.note('extensions are listed but their code is not run yet')
		return report.wrong and 1

	from LevityDash import LevityDashboard
	from PySide6.QtCore import QCoreApplication
	LevityDashboard.init()
	for name in [None, *logging.root.manager.loggerDict]:  # what the plugin says is listed at the end
		for handler in logging.getLogger(name).handlers:
			handler.setLevel(logging.CRITICAL)
	plugins = LevityDashboard.plugins
	report.head('Code')
	heard = Heard()
	text = addon.configPath.read_text()
	if not settingsGiven:
		try:
			text = getattr(plugins._pluginClass(addon), '__defaultConfig__', '') or ''
		except (Exception, SystemExit):  # noqa: BLE001 - `load` below says it
			pass
	addon.configPath.write_text(withSettings(addons.withEnabled(text, True), settings))
	addons.recheck(addon)
	loaded = plugins.load(addon)
	if addon.state != 'loaded':
		report.bad(addon.message)
		return 1
	for plugin in loaded:
		plugin.pluginLog.addHandler(heard)
		report.good(f'{plugin.name} loads')
	if seconds:
		for plugin in loaded:
			plugin.start()
		end = time.monotonic() + seconds
		while time.monotonic() < end:
			QCoreApplication.processEvents()
			time.sleep(0.02)
	for plugin in loaded:
		checkKeys(plugin, manifest, report, bool(seconds))
	if heard.lines:
		report.head('It logged')
		for line in dict.fromkeys(heard.lines):
			print(f'  {line}')
	print(f'\n{report.wrong} to fix' if report.wrong else '\nNothing to fix')
	return report.wrong and 1


def withSettings(text: str, settings: list) -> str:
	"""`text` with each `name=value` in place of the line that sets it, or added to `[settings]`."""
	import re
	from LevityDash.lib.configfile import _scalar
	for setting in settings:
		name, _, value = setting.partition('=')
		line = f'{name.strip()} = {_scalar(value.strip())}'
		text, found = re.subn(rf'(?m)^\s*{re.escape(name.strip())}\s*=.*$', lambda _: line, text, count=1)
		if not found:
			text = re.sub(r'(?m)^\[settings\]\s*$', lambda _: f'[settings]\n{line}', text, count=1) if '[settings]' in text else f'{text}\n[settings]\n{line}\n'
	return text


def checkKeys(plugin, manifest, report: Report, ran: bool) -> None:
	report.head(f'Keys of {plugin.name}')
	declared = getattr(plugin, '_declared', {})
	values = {str(key.withoutIdentity if not key.identity else f'{key.withoutIdentity}#{key.identity}'): value for key, value in plugin.realtime.items() if key != 'timestamp'}
	have = 0
	for name in sorted(set(declared) | set(values)):
		key = declared.get(name.partition('#')[0])
		value = shown(values[name].value) if name in values else ('nothing yet' if ran else '')
		have += value not in ('nothing yet', 'no reading', '')
		print(f'  {name:<36} {"" if key is None else str(key.unit):<10} {"" if key is None else key.title or "":<24} {value}')
		if manifest.keys and not any(fnmatch(name.partition('#')[0], pattern) for pattern in manifest.keys):
			report.bad(f'{name} is not in the manifest\'s keys ({", ".join(manifest.keys)})')
		if key is not None and not key.title:
			report.note(f'{name} has no title, so a board shows the last word of its name')
	from LevityDash.lib.points import openPoints
	for name, kind in sorted(getattr(plugin, '_points', {}).items()):
		places = len(openPoints(f'{plugin.name}:{name}').points)
		have += bool(places)
		print(f'  {name:<36} {"points":<10} {kind.title:<24} {places if ran else ""}')
		if manifest.keys and not any(fnmatch(name, pattern) for pattern in manifest.keys):
			report.bad(f'{name} is not in the manifest\'s keys ({", ".join(manifest.keys)})')
	if not declared and not values and not getattr(plugin, '_points', {}):
		report.bad('it declares no keys')
	elif ran and not have:
		report.bad('no key had a value; give it longer with --seconds, or see what it logged')


if __name__ == '__main__':
	if (job := os.environ.pop('_LEVITY_CHECK_ADDON', None)) is None:
		sys.exit(main())
	job = json.loads(job)
	code = check(job['id'], job['seconds'], job['set'])
	sys.stdout.flush()
	os._exit(code)  # threads of the plugin and of Qt do not hold the check up
