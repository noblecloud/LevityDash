"""The shipped `Ink` template: tiles of ink and paper on one grey ground, drawn with marks instead of charts.

A 12 by 7 grid. Every tile is a preset (`ink-*`): to change a tile, change its `preset:` and `props:`. The board reads
only keys that OpenMeteo, the built-in Astronomy plugin and the Govee sensors named bedroom and terrarium publish.
The tiles that need data nobody publishes are in the `InkWidgets` dashboard.
"""
from kit import *
import inkkit

FREEZE = '2026-06-21T09:20:00'
LEVITY = 'src/LevityDash/resources/example-config/templates/dashboards/Ink.levity'

T = 'environment.temperature.temperature'
P = 'environment.pressure.pressure'
W = 'environment.wind'
C = 'environment.clouds.cover'
A = 'environment.airQuality'
S = 'environment.soil'
H = 'environment.humidity.humidity'
ROOMS = [('Bedroom', '#bedroom'), ('Terrarium', '#terrarium')]
BW, BH, U, GAP = 1440, 900, inkkit.U, inkkit.GAP


def cell(col, row, c, r, mx=None, my=None, u=U, gap=GAP):
	"""The geometry of the tile whose top left cell is (col, row), counted from 1, on a board that is `BW` by `BH`."""
	mx = (BW - (12 * u + 11 * gap)) / 2 if mx is None else mx
	my = (BH - (7 * u + 6 * gap)) / 2 if my is None else my
	x, y = mx + (col - 1) * (u + gap), my + (row - 1) * (u + gap)
	w, h = c * u + (c - 1) * gap, r * u + (r - 1) * gap
	return g(x / BW * 100, y / BH * 100, w / BW * 100, h / BH * 100)


def use(preset, col, row, tone, name, **props):
	c, r = _SIZE[preset]
	return {'preset': preset, 'name': name, 'props': {'tone': tone, **props}, 'geometry': cell(col, row, c, r)}


_SIZE = {'ink-clock': (4, 1), 'ink-outside': (2, 2), 'ink-rain': (2, 2), 'ink-daylight': (4, 1), 'ink-hero': (2, 2), 'ink-ring': (2, 2),
         'ink-humidity': (2, 2), 'ink-room': (2, 1), 'ink-week': (8, 2), 'ink-dial': (1, 1), 'ink-moon': (1, 1), 'ink-state': (1, 1),
         'ink-note': (2, 2), 'ink-pill': (2, 1), 'ink-strip': (4, 1), 'ink-bars': (4, 1), 'ink-hero-wide': (4, 2)}


def tiles():
	yield use('ink-clock', 1, 1, 'dark', 'clock')
	yield use('ink-outside', 1, 2, 'dark', 'outside')
	yield use('ink-rain', 3, 2, 'light', 'rain')
	yield use('ink-daylight', 1, 4, 'light', 'daylight')
	yield use('ink-hero', 1, 5, 'dark', 'feelsLike', spark='environment.temperature.feelsLike')
	yield use('ink-pill', 3, 5, 'light', 'wind', key=f'{W}.speed.speed', caption='mph wind', hint='00', unit='Hidden', spark=f'{W}.speed.speed')
	yield use('ink-pill', 3, 6, 'dark', 'pressure', key=P, caption='inHg', hint='00.00', precision=2, unit='Hidden', spark=P)
	for i, (name, sfx) in enumerate(ROOMS):
		yield use('ink-room', 1 + 2 * i, 7, 'dark' if i == 0 else 'light', name.lower(), label=name.lower(), key=f'indoor.temperature.temperature{sfx}',
		          row_key=f'indoor.humidity.humidity{sfx}')
	yield use('ink-week', 5, 1, 'dark', 'week')
	yield use('ink-ring', 5, 3, 'light', 'cloud', label='Cloud', key=f'{C}.cover', hint='000%', unit='Inline', row_label='High', row_key=f'{C}.high',
	          row2_label='Low', row2_key=f'{C}.low')
	yield use('ink-humidity', 7, 3, 'dark', 'humidity')
	yield use('ink-ring', 9, 3, 'dark', 'soil', label='Soil moisture', key=f'{S}.moisture.3-9cm', lo=0, hi=50, step=50 / 60, hint='000%', unit='Inline',
	          row_label='Surface', row_key=f'{S}.temperature.temperature', row2_label='18 cm deep', row2_key=f'{S}.temperature.18cm')
	yield use('ink-ring', 11, 3, 'light', 'air')
	yield use('ink-bars', 5, 5, 'light', 'gusts', key=f'{W}.speed.gust', caption='mph gusts, 12 h', hint='00', unit='Hidden', spark=f'{W}.speed.gust', hours=12)
	yield use('ink-strip', 9, 5, 'dark', 'dewPoint', key='environment.temperature.dewpoint', caption='dew point', spark='environment.temperature.dewpoint')
	yield use('ink-strip', 5, 6, 'light', 'tomorrow', key='at(environment.temperature.high, 1d)', caption='tomorrow, high', hours=48)
	yield use('ink-bars', 9, 6, 'dark', 'sunlight', key='environment.light.irradiance.irradiance', caption='watts a square metre', hint='000', unit='Hidden',
	          spark='environment.light.irradiance.irradiance')
	for i, (name, sfx) in enumerate(ROOMS):
		yield use('ink-dial', 5 + i, 7, 'dark' if i == 0 else 'light', f'{name.lower()}Battery', key=f'indoor.battery.battery{sfx}', caption=('bed' if i == 0 else 'terra') + ' cells')
	yield use('ink-dial', 7, 7, 'dark', 'bedroomHumidity', key='indoor.humidity.humidity#bedroom', caption='bedroom')
	yield use('ink-dial', 8, 7, 'light', 'terrariumHumidity', key='indoor.humidity.humidity#terrarium', caption='terrarium')
	yield use('ink-moon', 9, 7, 'light', 'moon', caption='the moon')
	yield use('ink-dial', 10, 7, 'dark', 'windFrom', key=f'{W}.direction.direction', lo=0, hi=360, step=6, segments=60, hint='000°', unit='Hidden', caption='wind from')
	yield use('ink-dial', 11, 7, 'light', 'outsideHumidity', key='environment.humidity.humidity', caption='outside')
	yield use('ink-dial', 12, 7, 'dark', 'rainToday', key='environment.precipitation.daily', lo=0, hi=1, step=1 / 60, segments=60, hint='0.0', precision=1,
	          unit='Hidden', caption='rain today')


def board():
	return {'theme': 'ink', 'background': '$background',
	        'items': [{'type': 'group', 'name': 'board', 'shared': {'display': {'valueLabel': {'change-animation': 'roll'}}}, 'items': list(tiles())}]}


def data():
	"""The default board's made-up June day, with a bedroom and a terrarium and the air."""
	import household
	d = household.data()
	d.name = 'ink'
	# a week and a bit of days, so every column of the week tile has its own high, low and rain (the first day is yesterday)
	highs, lows = [74, 71, 77, 80, 76, 73, 69, 75], [58, 56, 60, 64, 60, 58, 55, 59]
	rain = [0.0, 1.1, 0.0, 0.2, 0.0, 0.4, 0.0, 0.1]
	for key, days in (('high', highs), ('low', lows)):
		entry = d.keys[f'environment.temperature.{key}']
		entry['series'] = [v for v in days for _ in range(24)]
		entry['value'] = days[1]
	entry = d.keys['environment.precipitation.daily']
	entry['series'] = [v for v in rain for _ in range(24)]
	return d


HEADER = """
Ink: tiles of ink and paper on a grey ground, drawn with marks (lines, dots, ticks, waves) rather than charts.

One tile is one preset (`ink-clock`, `ink-outside`, `ink-ring`, ...). To change a tile, change its `preset:` and its `props:`;
`tone: dark | light` flips its side and `accent` its one red-orange mark. The `InkWidgets` template shows every preset,
including the ones that need a source nobody publishes yet. Needs OpenMeteo and the built-in Astronomy plugin; the rooms
are Govee sensors named bedroom and terrarium. The `marks` tiles need a build that has the `marks` display.
"""
