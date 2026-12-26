"""The `InkWidgets` template: every `ink-*` preset on one screen, to pick from and swap into the `Ink` board.

Tiles that read keys the app publishes show them; tiles that need data nobody publishes yet (electricity, water, the
calendar, chores, a drive, the internet, sleep, parcels, garage, dryer, bin, fridge) read made-up keys and are captioned
"needs a source". Sixteen columns, so everything fits one screen.
"""
from kit import *
import ink
import inkkit
from ink import T, P, W, C, A, S, H, cell as _cell

FREEZE = ink.FREEZE
LEVITY = 'src/LevityDash/resources/example-config/templates/dashboards/InkWidgets.levity'
BW, BH = ink.BW, ink.BH
UG, GAP = 79, 8
MX, MY = 28, 56
CAPH = 34          # the room under a tile for its caption
E = 'home.energy'

# (preset, columns, rows, tone, props, source): a row of tiles is a list of these; `source` False means it needs one
ROWS = [
	(2, [('ink-outside', 2, 'dark', {}, True), ('ink-rain', 2, 'light', {}, True), ('ink-humidity', 2, 'dark', {}, True),
	     ('ink-hero', 2, 'light', {'key': 'environment.temperature.dewpoint', 'label': 'Dew point', 'row_label': 'Feels like',
	                               'row_key': 'environment.temperature.feelsLike', 'row2_label': 'Humidity', 'row2_key': H}, True),
	     ('ink-ring', 2, 'dark', {}, True),
	     ('ink-ring', 2, 'light', {'label': 'Soil moisture', 'key': f'{S}.moisture.3-9cm', 'lo': 0, 'hi': 50, 'step': 50 / 60, 'hint': '000%', 'unit': 'Inline',
	                               'row_label': 'Surface', 'row_key': f'{S}.temperature.temperature', 'row2_label': '18 cm deep',
	                               'row2_key': f'{S}.temperature.18cm'}, True),
	     ('ink-hero', 2, 'dark', {'key': f'{E}.kw', 'label': 'Electricity', 'hint': '0.0', 'precision': 1, 'unit': 'Hidden', 'row_label': 'Today, kWh',
	                              'row_key': f'{E}.today', 'row2_label': 'This month', 'row2_key': f'{E}.month', 'row_unit': 'Hidden',
	                              'spark': f'{E}.kw', 'kind': 'bar', 'offset': -24, 'lookback': 48}, False),
	     ('ink-ring', 2, 'light', {'label': 'Water', 'key': 'home.water.used', 'hint': '000%', 'unit': 'Inline',
	                               'row_label': 'Litres, today', 'row_key': 'home.water.litres', 'row2_label': 'Of', 'row2_key': 'home.water.budget'}, False)]),
	(2, [('ink-week', 8, 'dark', {}, True),
	     ('ink-note', 2, 'light', {'label': 'Today', 'headline': '11:00', 'caption': 'Dentist · in 2 h 5 min', 'item1': 'Pick up the parcel',
	                               'item2': 'Call the plumber', 'item3': 'School run, 3:30', 'item4': 'Dinner at 7'}, False),
	     ('ink-note', 2, 'dark', {'label': 'Chores', 'headline': '2 of 5', 'caption': 'done today', 'item1': 'Bins out', 'item2': 'Dishwasher',
	                              'item3': 'Water the plants', 'item4': 'Hoover'}, False),
	     ('ink-ring', 2, 'light', {'label': 'Cloud', 'key': f'{C}.cover', 'hint': '000%', 'unit': 'Inline', 'row_label': 'High', 'row_key': f'{C}.high',
	                               'row2_label': 'Low', 'row2_key': f'{C}.low'}, True),
	     ('ink-hero', 2, 'dark', {'key': P, 'label': 'Pressure', 'hint': '00.00', 'precision': 2, 'unit': 'Hidden', 'row_label': 'Yesterday',
	                              'row_key': f'at({P}, -24h)', 'row2_label': 'Tomorrow', 'row2_key': f'at({P}, 24h)', 'row_unit': 'Hidden',
	                              'spark': P}, True)]),
	(1, [('ink-clock', 4, 'dark', {}, True), ('ink-daylight', 4, 'light', {}, True),
	     ('ink-bars', 4, 'light', {'key': 'home.drive.minutes', 'caption': 'drive home, minutes', 'hint': '00', 'unit': 'Hidden', 'spark': 'home.drive.minutes',
	                               'hours': 12, 'offset': -12, 'lookback': 24}, False),
	     ('ink-strip', 4, 'dark', {'key': 'home.internet.mbps', 'caption': 'Mbps down', 'hint': '000', 'unit': 'Hidden', 'spark': 'home.internet.mbps',
	                               'offset': -24, 'lookback': 48}, False)]),
	(1, [('ink-bars', 4, 'dark', {'key': 'home.sleep.hours', 'caption': 'hours slept, last week', 'hint': '0.0', 'precision': 1, 'unit': 'Hidden',
	                              'spark': 'home.sleep.hours', 'hours': 168, 'offset': -168, 'lookback': 336}, False),
	     ('ink-strip', 4, 'light', {'key': 'home.parcels.count', 'caption': 'parcels on the way', 'hint': '0', 'unit': 'Hidden', 'spark': 'home.parcels.count',
	                                'hours': 24}, False),
	     ('ink-bars', 4, 'dark', {'key': f'{W}.speed.gust', 'caption': 'mph gusts, 12 h', 'hint': '00', 'unit': 'Hidden', 'spark': f'{W}.speed.gust',
	                              'hours': 12}, True),
	     ('ink-strip', 4, 'light', {'key': 'at(environment.temperature.high, 1d)', 'caption': 'tomorrow, high', 'hours': 48}, True)]),
	(1, [('ink-pill', 2, 'dark', {'key': f'{W}.speed.speed', 'caption': 'mph wind', 'hint': '00', 'unit': 'Hidden', 'spark': f'{W}.speed.speed'}, True),
	     ('ink-pill', 2, 'light', {'key': P, 'caption': 'inHg', 'hint': '00.00', 'precision': 2, 'unit': 'Hidden', 'spark': P}, True),
	     ('ink-room', 2, 'dark', {'label': 'bedroom', 'key': 'indoor.temperature.temperature#bedroom', 'row_key': 'indoor.humidity.humidity#bedroom'}, True),
	     ('ink-room', 2, 'light', {'label': 'terrarium', 'key': 'indoor.temperature.temperature#terrarium', 'row_key': 'indoor.humidity.humidity#terrarium',
	                               'lo': 70, 'hi': 90, 'band': [76, 84]}, True),
	     ('ink-state', 1, 'dark', {'value': 'Open', 'caption': 'garage', 'on': True}, False),
	     ('ink-dial', 1, 'light', {'key': 'home.dryer.progress', 'caption': 'dryer'}, False),
	     ('ink-dial', 1, 'dark', {'key': 'indoor.battery.battery#bedroom', 'caption': 'bed cells'}, True),
	     ('ink-dial', 1, 'light', {'key': f'{A}.index', 'caption': 'air', 'hint': '000', 'unit': 'Hidden'}, True),
	     ('ink-moon', 1, 'light', {'caption': 'the moon'}, True),
	     ('ink-state', 1, 'dark', {'value': 'Tue', 'caption': 'recycling', 'on': True}, False),
	     ('ink-dial', 1, 'light', {'key': 'environment.humidity.humidity', 'caption': 'outside'}, True),
	     ('ink-dial', 1, 'dark', {'key': 'home.fridge.temperature', 'caption': 'fridge', 'lo': 30, 'hi': 50, 'step': 20 / 60, 'segments': 60, 'hint': '00.0°',
	                              'precision': 1, 'unit': 'Hidden'}, False)]),
]


def tiles():
	y = MY
	n = 0
	for r, row in ROWS:
		x = MX
		h = r * UG + (r - 1) * GAP
		for preset, c, tone, props, real in row:
			w = c * UG + (c - 1) * GAP
			n += 1
			yield {'preset': preset, 'name': f'{preset}{n}', 'props': {'tone': tone, **props},
			       'geometry': g(x / BW * 100, y / BH * 100, w / BW * 100, h / BH * 100)}
			short = preset[4:]
			note = short if real else (f'{short} · needs a source' if c > 1 else f'{short} *')
			yield text(note, g(x / BW * 100, (y + h + 3) / BH * 100, w / BW * 100, 11 / BH * 100), color='$text', weight='Medium', align='CenterLeft',
			           group='global.gallery', **{'format-hint': 'HEADING', 'tracking': 0.01})
			x += w + GAP
		y += h + CAPH + GAP * 0.5


def board():
	return {'theme': 'ink', 'background': '$background',
	        'items': [{'type': 'group', 'name': 'board', 'shared': {'display': {'valueLabel': {'change-animation': 'roll'}}}, 'items': list(tiles())}]}


def data():
	d = ink.data()
	d.name = 'inkwidgets'
	day = lambda f: d.series(lambda h, dd, t: f(h, t), digits=1)
	d.add(f'{E}.kw', 'float', day(lambda h, t: 0.4 + 2.4 * bell(h, 19, 2.5) + 1.2 * bell(h, 7.5, 1.5)))
	d.add(f'{E}.today', 'float', value=14.8)
	d.add(f'{E}.month', 'float', value=311.0)
	d.add('home.water.litres', 'float', value=128.0, digits=0)
	d.add('home.water.used', '%', value=85.0, digits=0)
	d.add('home.water.budget', 'float', value=150.0, digits=0)
	d.add('home.drive.minutes', 'float', day(lambda h, t: 18 + 12 * bell(h, 8, 1.5) + 14 * bell(h, 17.5, 1.8)), digits=0)
	d.add('home.internet.mbps', 'float', day(lambda h, t: 410 - 90 * bell(h, 20, 2)), digits=0)
	d.add('home.sleep.hours', 'float', day(lambda h, t: 7.3 + 0.8 * math.sin(t / 24 * 2)), digits=1)
	d.add('home.parcels.count', 'float', day(lambda h, t: 3 if h < 14 else 2), digits=0)
	d.add('home.dryer.progress', '%', value=62.0, digits=0)
	d.add('home.fridge.temperature', 'f', value=37.9)
	return d


HEADER = """
Ink widgets: every `ink-*` preset on one screen, to pick from.

A tile is `preset: ink-<name>` plus `props:`; copy one into the `Ink` dashboard and change its `props` to point at your own
keys. Tiles captioned "needs a source" read made-up keys (`home.energy.kw`, `home.water.litres`, ...) that nothing publishes
yet (a `*` on a small tile): this scenario supplies them, and a plugin or an expression has to supply them on a real dashboard.
The `marks` tiles need a build that has the `marks` display.
"""
