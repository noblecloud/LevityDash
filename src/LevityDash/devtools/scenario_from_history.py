"""Dev: turn a `history_export.py` folder into a Fixture scenario of real days (no place, no aircraft, no names).

    python3 scenario_from_history.py EXPORT_DIR OUT.yaml [--tz America/New_York] [--indoor bedroom,terrarium]

What goes in:

- the newest stored OpenMeteo forecast response (`raw/OpenMeteo__forecast__latest.json`) and air quality response, every hourly
  series under the key the OpenMeteo plugin gives it (`sourceKey` in its schema), in its own units, so the scenario leaves out
  `unit` and the plugin's schema supplies it; the daily series (sunrise, sunset, daily radiation) repeated for each hour;
- the indoor sensors' log (`log.csv`, 5 minute means in UTC), turned into hourly means in local time. The last two full
  local days are repeated over the whole length, which is a daily rhythm, not a forecast;
- the made-up aircraft of `aircraft-near.yaml` (never the real ones).

The scenario sets `date` to the first day and no `value` on a series key, so every key reads its value from the series at
the app clock's hour: render it with `--freeze-time` anywhere inside the days (see the header the script writes).

Nothing in the output names a place: OpenMeteo's response has already had coordinates, elevation and time zone removed by the
exporter, and this script checks the result once more for the numbers it finds in `latitude`/`longitude` of any raw file.
"""
import argparse
import csv
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

# The OpenMeteo schema is imported below, which builds LevityDash's config at import: keep it in a throwaway folder.
os.environ.setdefault('LEVITYDASH_CONFIG_DEBUG', '1')

import yaml

SCENARIOS = Path(__file__).resolve().parents[3] / 'docs' / 'design-references' / 'scenarios'
INDOOR_KEYS = {
	'indoor.temperature.temperature': ('c', 1, 1),
	'indoor.temperature.dewpoint': ('c', 1, 1),
	'indoor.temperature.heatIndex': ('c', 1, 1),
	'indoor.humidity.humidity': ('%', 1, 1),
	'indoor.battery.battery': ('%', 0, 1),
}
HOURLY_SECONDS = 3600
#: Keys whose value must not be blended between two hours (codes, angles, text, clock times).
STEPPED = re.compile(r'(weatherCode|direction|condition|icon|sunrise|sunset|airQuality\.index|freezingLevel)')
#: Keys Open-Meteo sends as a share of one (0.31 is 31%).
SHARES = re.compile(r'soil\.moisture\.(moisture|[\d-]+cm)$')
#: The seed's own place (a public one): the sun keys the Astronomy plugin would publish come from here.
SEED_PLACE = (40.7128, -74.0060)


def openMeteoMap() -> dict[str, str]:
	"""{sourceKey: levity key} for every OpenMeteo key that reads a response column."""
	from LevityDash.lib.plugins.builtin.OpenMeteo import schema
	return {
		spec['sourceKey']: key
		for key, spec in schema.items()
		if isinstance(spec, dict) and 'sourceKey' in spec and 'sourceUnit' in spec
	}


def hours(times: list[str]) -> list[datetime]:
	return [datetime.strptime(t, '%Y-%m-%dT%H:%M') for t in times]


def clean(value):
	if isinstance(value, float):
		return round(value, 3)
	return value


def forecastKeys(export: Path, first: datetime, length: int, zone: ZoneInfo) -> dict:
	"""The series of the newest OpenMeteo pulls, laid on `length` hours from `first`."""
	names = openMeteoMap()
	keys: dict[str, dict] = {}
	for stem in ('OpenMeteo__forecast__latest', 'OpenMeteo__air_quality__latest'):
		path = export / 'raw' / f'{stem}.json'
		if not path.exists():
			continue
		body = json.loads(path.read_text())['body']
		stamps = hours(body['hourly']['time'])
		offset = int((stamps[0] - first).total_seconds() // HOURLY_SECONDS)
		for column, values in body['hourly'].items():
			key = names.get(column)
			if key is None or column == 'time':
				continue
			series = [None] * length
			for i, v in enumerate(values):
				if 0 <= i + offset < length:
					series[i + offset] = clean(v)
			keys[key] = {'series': series}
			if SHARES.search(key):
				# a fixture's plain numbers are read in the key's own unit, which is percent
				series[:] = [None if v is None else round(v * 100, 1) for v in series]
			if not STEPPED.search(key):
				keys[key]['interpolate'] = True
		if 'daily' in body:
			days = hours([d if 'T' in d else d + 'T00:00' for d in body['daily']['time']])
			for column, values in body['daily'].items():
				key = names.get(column)
				if key is None or column == 'time' or key in keys:
					continue
				series = [None] * length
				for day, v in zip(days, values):
					start = int((day - first).total_seconds() // HOURLY_SECONDS)
					for h in range(24):
						if 0 <= start + h < length:
							series[start + h] = clean(v)
				keys[key] = {'series': series}
				if column in ('sunrise', 'sunset'):
					# Clock times as epoch seconds (what a display reads); the response's local wall time is `zone`'s.
					keys[key] = {
						'unit': 'epoch', 'type': 'datetime',
						'series': [
							int(datetime.strptime(v, '%Y-%m-%dT%H:%M').replace(tzinfo=zone).timestamp()) if v else None
							for v in series],
					}
	return keys


def indoorKeys(export: Path, first: datetime, length: int, zone: ZoneInfo, rooms: list[str]) -> dict:
	"""Hourly means of the sensors' log in local time, the last two whole days repeated over `length` hours."""
	sums: dict = defaultdict(lambda: defaultdict(list))
	with open(export / 'log.csv', newline='') as file:
		for row in csv.DictReader(file):
			key, _, room = row['key'].partition('#')
			if room not in rooms or key not in INDOOR_KEYS or not row['number']:
				continue
			when = datetime.strptime(row['ts'][:19], '%Y-%m-%dT%H:%M:%S').replace(tzinfo=timezone.utc).astimezone(zone)
			sums[(key, room)][when.replace(tzinfo=None, minute=0, second=0, microsecond=0)].append(float(row['number']))
	out = {}
	for (key, room), by in sorted(sums.items()):
		unit, digits, scale = INDOOR_KEYS[key]
		latest = max(by)
		# whole local days only: the last 48 hours that end on the newest complete hour
		end = latest - timedelta(hours=1)
		base = [end - timedelta(hours=47 - i) for i in range(48)]
		pattern = [sum(by[t]) / len(by[t]) * scale if t in by else None for t in base]
		known = [v for v in pattern if v is not None]
		if not known:
			continue
		mean = sum(known) / len(known)
		pattern = [round(v if v is not None else mean, digits) for v in pattern]
		# line the 48 h pattern's hour of day up with the scenario's
		shift = (first.hour - base[0].hour) % 24
		series = [pattern[(i + shift) % 48] for i in range(length)]
		spec = {'unit': unit, 'series': series}
		if key == 'indoor.temperature.temperature':
			spec['title'] = room.capitalize()
		out[f'{key}#{room}'] = spec
	return out


def publicSunTimes(first: datetime, length: int, zone: ZoneInfo) -> dict:
	"""Sunrise and sunset at the seed's public place, by the hour. The forecast's own pair gives away its latitude
	and longitude to a few miles, so a scenario never carries it."""
	import ephem
	here = ephem.Observer()
	here.lat, here.lon, here.elevation, here.pressure, here.horizon = str(SEED_PLACE[0]), str(SEED_PLACE[1]), 0, 0, '-0:34'
	rises, sets = [], []
	for i in range(length):
		noon = (first + timedelta(hours=i)).replace(hour=12, minute=0, tzinfo=zone)
		here.date = noon.astimezone(timezone.utc).replace(tzinfo=None)
		for out, when in (
			(rises, here.previous_rising(ephem.Sun(), use_center=True)), (sets, here.next_setting(ephem.Sun(), use_center=True)),
		):
			stamp = when.datetime().replace(tzinfo=timezone.utc).timestamp()
			out.append(round(stamp / 60) * 60)
	return {
		'environment.light.sunrise': {'unit': 'epoch', 'type': 'datetime', 'series': rises},
		'environment.light.sunset': {'unit': 'epoch', 'type': 'datetime', 'series': sets},
	}


def sunKeys(first: datetime, length: int, zone: ZoneInfo, sunrise: list, sunset: list) -> dict:
	"""astronomy.sun.hour / remaining / elevation by the hour; a scenario's keys win over the plugin.

	Remaining follows the given sunrise and sunset (epoch lists); elevation is the seed's place (a public one).
	"""
	import ephem
	here = ephem.Observer()
	here.lat, here.lon, here.elevation, here.pressure = str(SEED_PLACE[0]), str(SEED_PLACE[1]), 0, 0
	sun = ephem.Sun()
	hour, remaining, elevation = [], [], []
	for i in range(length):
		local = (first + timedelta(hours=i)).replace(tzinfo=zone)
		utc = local.astimezone(timezone.utc).replace(tzinfo=None)
		here.date = utc
		sun.compute(here)
		elevation.append(round(float(sun.alt) * 180 / 3.141592653589793, 2))
		hour.append(float(local.hour))
		rise, sets = sunrise[i], sunset[i]
		stamp = local.timestamp()
		remaining.append(round((sets - stamp) / 60) if rise is not None and sets is not None and rise <= stamp < sets else 0)
	return {
		'astronomy.sun.hour': {'unit': 'int', 'title': 'Hour of day', 'series': hour, 'interpolate': True},
		'astronomy.sun.remaining': {'unit': 'int', 'title': 'Daylight left (minutes)', 'series': remaining},
		'astronomy.sun.elevation': {'unit': 'int', 'title': 'Sun elevation (degrees)', 'series': elevation, 'interpolate': True},
	}


def checkNoPlace(export: Path, text: str) -> None:
	"""Refuse to write a scenario that holds a coordinate named anywhere in the export's raw files."""
	for path in (export / 'raw').glob('*.json'):
		raw = path.read_text()
		for number in re.findall(r'"(?:latitude|longitude|lat|lon)":\s*(-?\d+\.\d+)', raw):
			if re.search(rf'(?<![0-9]){re.escape(f"{abs(float(number)):.2f}")}', text):
				raise SystemExit(f'refused: a coordinate from {path.name} appears in the scenario')


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	p.add_argument('export')
	p.add_argument('out')
	p.add_argument('--tz', default='America/New_York')
	p.add_argument('--indoor', default='bedroom,terrarium')
	args = p.parse_args()
	export, zone = Path(args.export), ZoneInfo(args.tz)
	body = json.loads((export / 'raw' / 'OpenMeteo__forecast__latest.json').read_text())['body']
	first = hours(body['hourly']['time'])[0]
	length = len(body['hourly']['time'])
	keys = forecastKeys(export, first, length, zone)
	# The condition text and glyph are derived from the codes by the plugin; a scenario has to say them itself.
	codes = keys['environment.condition.weatherCode']['series']
	keys['environment.condition.condition'] = {'series': list(codes), 'type': 'WeatherCode'}
	keys['environment.condition.icon'] = {'series': list(codes)}
	keys.update(publicSunTimes(first, length, zone))
	keys.update(sunKeys(first, length, zone, keys['environment.light.sunrise']['series'], keys['environment.light.sunset']['series']))
	keys.update(indoorKeys(export, first, length, zone, [r for r in args.indoor.split(',') if r]))
	aircraft = yaml.safe_load((SCENARIOS / 'aircraft-near.yaml').read_text())['keys']
	keys.update({k: v for k, v in aircraft.items() if k.startswith('aircraft.')})
	last = first + timedelta(hours=length - 1)
	header = (
		'# Real days of weather, from one stored OpenMeteo pull (12-24 02:41 UTC) and two indoor sensors. Made by\n'
		'# devtools/scenario_from_history.py; nothing here names a place, and the aircraft are made up.\n'
		f'# Covers {first:%Y-%m-%d} to {last:%Y-%m-%d} local, hourly. Render it with --freeze-time inside those days:\n'
		'#   2026-12-22T13:00:00  bright, clear, cold          2026-12-22T16:28:00  sunset\n'
		'#   2026-12-23T22:30:00  night, cloud arriving        2026-12-24T13:00:00  heavy rain, warm and windy\n'
		'#   2026-12-25T14:00:00  snow showers, cooling        2026-12-29T12:30:00  clear, frosty\n'
		'# Indoor sensors repeat one daily rhythm over every day. Values read the series at the app clock.\n'
	)
	scenario = {
		'name': 'live-week',
		'description': 'Real week: clear, then a warm storm with heavy rain, then cold with a little snow. Two rooms indoors.',
		'date': first.strftime('%Y-%m-%d'),
		'keys': keys,
	}
	text = yaml.dump(scenario, sort_keys=False, width=1000, default_flow_style=None, allow_unicode=True)
	checkNoPlace(export, text)
	Path(args.out).write_text(header + text)
	print(f'{args.out}: {len(keys)} keys, {length} hours from {first}')
	return 0


if __name__ == '__main__':
	sys.exit(main())
