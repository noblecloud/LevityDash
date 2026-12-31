"""Backtest the dew and frost model on a year of real weather: how many mornings it calls dew or frost, and when.

  python src/LevityDash/devtools/dewfrost_backtest.py [--days 365] [--cache FILE] [--json OUT] [--config DIR_OR_TOML]

Location comes from `[Location]` in the app's config.toml (or `--config`), never from the command line, and the coordinates
are never printed. Hourly data comes from Open-Meteo's archive (archive-api.open-meteo.com), which needs the network; a
`--cache` file keeps the answer so the report can be re-run offline. The model is loaded straight from `lib/ui/dewfrost.py`
so this script does not boot the app.

For each local date the morning window is 04:00-09:00: dew if liquid beads reached 0.1 with no ice, frost if ice reached 0.1
(hoar or frozen dew), and black frost if the surface was under 0 C but above the frost point with nothing on the glass.
"""
from __future__ import annotations

import argparse
import calendar
import importlib.util
import json
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODEL_PATH = HERE.parent / 'lib' / 'ui' / 'dewfrost.py'
ARCHIVE = 'https://archive-api.open-meteo.com/v1/archive'
VARIABLES = ('temperature_2m', 'dewpoint_2m', 'cloud_cover', 'cloud_cover_low', 'cloud_cover_mid', 'cloud_cover_high',
             'wind_speed_10m', 'shortwave_radiation', 'rain', 'snowfall')
MORNING = range(4, 10)       # local hours 04:00 to 09:00 inclusive
THRESHOLD = 0.1
MAX_GAP_HOURS = 6.0          # a hole in the archive does not stand in for weather for longer than this


def loadModel():
	spec = importlib.util.spec_from_file_location('dewfrost_model', MODEL_PATH)
	module = importlib.util.module_from_spec(spec)
	sys.modules[spec.name] = module
	spec.loader.exec_module(module)
	return module


def configLocation(path: str | None = None) -> tuple:
	"""(latitude, longitude) from the app's config.toml `[Location]`, or a directory or file given with `--config`."""
	import tomllib
	if path:
		file = Path(path).expanduser()
		if file.is_dir():
			file = file / 'config.toml'
	else:
		try:
			from appdirs import AppDirs
			folder = Path(AppDirs(appname='LevityDash', appauthor='LevityDash.app').user_config_dir)
		except Exception:  # noqa: BLE001
			folder = Path.home() / 'Library' / 'Application Support' / 'LevityDash'
		file = folder / 'config.toml'
	if not file.is_file():
		raise SystemExit(f'no config.toml at {file} (pass --config DIR_OR_TOML)')
	data = tomllib.loads(file.read_text(encoding='utf-8'))
	location = data.get('Location', {})
	lat, lon = location.get('latitude', location.get('lat')), location.get('longitude', location.get('lon'))
	if lat is None or lon is None:
		raise SystemExit('the config has no [Location] latitude/longitude')
	return float(lat), float(lon)


def fetch(lat: float, lon: float, days: int, cache: str | None = None, timeout: float = 60.0) -> dict:
	"""The archive's hourly arrays for the last `days`, cached as JSON when `cache` is given. The cache never holds the
	coordinates (only the values the report needs)."""
	if cache and Path(cache).is_file():
		return json.loads(Path(cache).read_text(encoding='utf-8'))
	end = date.today() - timedelta(days=2)
	start = end - timedelta(days=days)
	query = urllib.parse.urlencode({
		'latitude': f'{lat:.4f}', 'longitude': f'{lon:.4f}', 'start_date': start.isoformat(), 'end_date': end.isoformat(),
		'hourly': ','.join(VARIABLES), 'timezone': 'auto', 'wind_speed_unit': 'ms', 'temperature_unit': 'celsius',
		'precipitation_unit': 'mm',
	})
	request = urllib.request.Request(f'{ARCHIVE}?{query}', headers={'User-Agent': 'LevityDash-dewfrost-backtest/1'})
	try:
		with urllib.request.urlopen(request, timeout=timeout) as response:
			data = json.loads(response.read().decode('utf-8'))
	except Exception as error:  # noqa: BLE001 - offline or the archive refused: say so plainly
		raise SystemExit(f'Open-Meteo archive unreachable ({type(error).__name__}: {error}); the backtest needs the network (or a --cache file from an earlier run)')
	if 'hourly' not in data:
		raise SystemExit(f'Open-Meteo archive answer has no hourly data: {data.get("reason", data)}')
	out = {'start': start.isoformat(), 'end': end.isoformat(), 'hourly': {name: data['hourly'].get(name, []) for name in ('time', *VARIABLES)}}
	if cache:
		Path(cache).parent.mkdir(parents=True, exist_ok=True)
		Path(cache).write_text(json.dumps(out), encoding='utf-8')
	return out


def number(value):
	try:
		return None if value is None else float(value)
	except (TypeError, ValueError):
		return None


def run(hourly: dict, model=None) -> dict:
	"""Step the model through the hourly rows and summarise the morning window by month."""
	model = model or loadModel()
	Weather, step, conditions, mode = model.Weather, model.step, model.conditions, model.mode
	if 'hourly' in hourly:
		hourly = hourly['hourly']
	times = hourly.get('time') or []
	columns = {name: hourly.get(name) or [] for name in VARIABLES}
	state = model.State()
	last = None
	days = {}          # local date -> {'dew': bool, 'frost': bool, 'black': bool, 'dewPeak': float, 'frostPeak': float}
	hours = defaultdict(lambda: {'dew': 0, 'hoar': 0, 'frozen dew': 0, 'black frost': 0, 'none': 0})
	for index, text in enumerate(times):
		when = datetime.fromisoformat(text) if isinstance(text, str) else text
		def value(name):
			column = columns[name]
			return number(column[index]) if index < len(column) else None
		weather = Weather(
			air=value('temperature_2m'), dewPoint=value('dewpoint_2m'),
			cloudLow=value('cloud_cover_low'), cloudMid=value('cloud_cover_mid'), cloudHigh=value('cloud_cover_high'),
			cloudCover=value('cloud_cover'), wind=value('wind_speed_10m'), shortwave=value('shortwave_radiation'),
			rain=value('rain'), snowfall=value('snowfall'),
		)
		if last is not None:
			minutes = (when - last).total_seconds() / 60.0
			if minutes > MAX_GAP_HOURS * 60:
				state = model.State()   # too long a hole to keep carrying the last reading
			else:
				state = step(state, weather, minutes)
		last = when
		cond = conditions(weather)
		what = mode(state, cond)
		if when.hour in MORNING:
			hours[when.hour][what if what in hours[when.hour] else 'none'] += 1
			day = days.setdefault(when.date(), {'dew': False, 'frost': False, 'black': False, 'dewPeak': 0.0, 'frostPeak': 0.0})
			if state.ice >= THRESHOLD:
				day['frost'] = True
				day['frostPeak'] = max(day['frostPeak'], state.ice)
			elif state.liquid >= THRESHOLD:
				day['dew'] = True
				day['dewPeak'] = max(day['dewPeak'], state.water)
			elif what == 'black frost':
				day['black'] = True
	months = defaultdict(lambda: {'dew': 0, 'frost': 0, 'black': 0, 'days': 0, 'dewPeak': 0.0, 'frostPeak': 0.0})
	for day, info in days.items():
		row = months[day.month]
		row['days'] += 1
		row['dew'] += int(info['dew'])
		row['frost'] += int(info['frost'])
		row['black'] += int(info['black'])
		row['dewPeak'] = max(row['dewPeak'], info['dewPeak'])
		row['frostPeak'] = max(row['frostPeak'], info['frostPeak'])
	return {'days': len(days), 'months': {month: months[month] for month in sorted(months)}, 'hours': {hour: dict(hours[hour]) for hour in sorted(hours)}}


def report(result: dict) -> str:
	lines = [f"{result['days']} local mornings in the backtest (04:00-09:00 window).", '']
	lines.append(f"{'month':<7}{'dew':>6}{'frost':>7}{'black':>7}{'mornings':>10}{'dew peak':>10}{'frost peak':>11}")
	totals = {'dew': 0, 'frost': 0, 'black': 0, 'days': 0}
	for month, row in result['months'].items():
		lines.append(f"{calendar.month_abbr[month]:<7}{row['dew']:>6}{row['frost']:>7}{row['black']:>7}{row['days']:>10}{row['dewPeak']:>10.2f}{row['frostPeak']:>11.2f}")
		for key in totals:
			totals[key] += row[key]
	lines.append('')
	lines.append(f"total: dew {totals['dew']} mornings, frost {totals['frost']} mornings, black frost {totals['black']} mornings, of {totals['days']} days")
	lines.append('')
	lines.append('by local hour (04-09): dew / hoar / frozen dew / black frost')
	for hour, row in result['hours'].items():
		lines.append(f"  {hour:02d}:00  {row['dew']:>4} / {row['hoar']:>4} / {row['frozen dew']:>4} / {row['black frost']:>4}")
	return '\n'.join(lines)


def main(argv=None) -> int:
	parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	parser.add_argument('--days', type=int, default=365, help='how far back to pull, days (default 365)')
	parser.add_argument('--cache', help='JSON file to cache the archive answer in (no coordinates are stored)')
	parser.add_argument('--config', help='config.toml (or its folder) to read [Location] from, instead of the app default')
	parser.add_argument('--json', help='also write the summary here')
	parser.add_argument('--timeout', type=float, default=60.0)
	args = parser.parse_args(argv)
	model = loadModel()
	lat, lon = configLocation(args.config)
	hourly = fetch(lat, lon, args.days, args.cache, args.timeout)
	result = run(hourly, model)
	print(report(result))
	if args.json:
		Path(args.json).write_text(json.dumps(result, indent='\t'), encoding='utf-8')
		print('written', args.json)
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
