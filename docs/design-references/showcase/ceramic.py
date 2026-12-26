"""The shipped `Ceramic` template: glazed tiles raised off a pale ground, wells pressed into them, one orange.

Raised things are live readings; wells hold history, graphs and scales; the knob on a channel is the live value. Light
by day and dark after dusk (`ceramic-night`). The shadows follow the sun (`raised: ceramic` and `sunken:` in
`lib/ui/raised.py`).

Every position is written in points on a 1440x900 board (12 columns, 24 round the edge, 20 between tiles) and stored
as shares, so it scales to any window.
"""
from calendar import timegm
from datetime import datetime

from kit import *

FREEZE = '2026-12-22T13:00:00'
LEVITY = 'src/LevityDash/resources/example-config/templates/dashboards/Ceramic.levity'

T = 'environment.temperature.temperature'
HI, LOW = 'environment.temperature.high', 'environment.temperature.low'
P = 'environment.pressure.pressure'
PR = 'environment.precipitation.precipitation'
DAILY = 'environment.precipitation.daily'
W = 'environment.wind'
C = 'environment.clouds.cover'
L = 'environment.light'
A = 'environment.airQuality'
H = 'environment.humidity.humidity'
DEW = 'environment.temperature.dewpoint'
CONDITION = 'environment.condition.condition'
ROOMS = [('Bedroom', '#bedroom'), ('Terrarium', '#terrarium')]

BW, BH = 1440, 900                    # the board the numbers below are written for
M, GAP = 24, 20
COL = (BW - 2 * M - 11 * GAP) / 12
ROW = (BH - 2 * M - 2 * GAP) / 3
CAP = 11                              # the height of a capital in every small word (household's)
SMALL = 13.5                          # digits read up close
BIG = 36                              # digits read across the room
NONE = {'left': 0, 'right': 0, 'top': 0, 'bottom': 0}
WGHT = {'font-axes': {'wght': 600, 'fallback': {'wght': 600}}}   # Allo is a variable face: the weight is an axis
DEG = {'hint': '000°', 'unit': 'Inline'}
PCT = {'hint': '000%', 'unit': 'Inline'}


def place(col, n, row):
	"""The tile `n` columns wide at column `col` (0 based) of row `row`."""
	return (M + col * (COL + GAP), M + row * (ROW + GAP), n * COL + (n - 1) * GAP, ROW)


def shares(rect, w, h):
	return rect if isinstance(rect, dict) else g(rect[0] / w * 100, rect[1] / h * 100, rect[2] / w * 100, rect[3] / h * 100)


def radius(px, w, h):
	"""A corner of `px` points on a box `w` by `h`, as the share of the shorter side the border takes."""
	return f'{round(px / min(w, h) * 100, 2)}%'


def shape(px, w, h):
	"""`radius` with circular corners, so a pill is a pill and a dish is round."""
	return {'radius': radius(px, w, h), 'corners': 'round'}


def glazed(px, w, h, lift=1.0, fill='$surface'):
	"""A tile standing off what it lies on: `lift` is 1 for a tile and 0.38 for a small thing on one."""
	return {'enabled': True, **shape(px, w, h), 'weight': 0, 'fill': fill,
	        'raised': {'style': 'ceramic', 'shade': '$shade', 'shine': '$shine', 'lip': '$lip', 'glaze': '$gloss', **({'lift': lift} if lift != 1 else {})}}


def pressed(px, w, h, depth=1.0):
	"""A well."""
	return {'enabled': True, **shape(px, w, h), 'weight': 0, 'fill': '$well',
	        'sunken': {'shade': '$shade', 'shine': '$shine', **({'depth': depth} if depth != 1 else {})}}


def box(name, rect, items, border=None, **kw):
	"""A group at `rect` (points from its holder's corner) whose items are written in points from its own."""
	_, _, w, h = rect
	out = []
	for item in items:
		item = dict(item)
		item['geometry'] = shares(item['geometry'], w, h)
		out.append(item)
	group = {'type': 'group', 'geometry': rect, 'items': out, **({'name': name} if name else {}), **kw}
	if border:
		group['border'] = border
	return group


def tile(name, rect, items, corner=28, **kw):
	"""A raised card of the board."""
	group = box(name, rect, items, glazed(corner, rect[2], rect[3]), **kw)
	group['geometry'] = g(rect[0] / BW * 100, rect[1] / BH * 100, rect[2] / BW * 100, rect[3] / BH * 100)
	return group


def well(rect, items=(), corner=20, depth=1.0, name=None, **kw):
	_, _, w, h = rect
	return box(name, rect, list(items), pressed(corner, w, h, depth), **kw)


def word(s, rect, color='$muted', weight='SemiBold', align='BottomLeft', group='global.word', **kw):
	"""A small word. The hint has no descender, so every word on the board is one size."""
	return text(s, rect, color=color, weight=weight, align=align, group=group, **{'format-hint': 'HEADING', 'margins': NONE, **WGHT, **kw})


def num(key, rect, color='$text', hint='00', weight='SemiBold', group='global.num', align='BottomLeft', precision=0, unit='Hidden', tracking=-0.02,
        **kw):
	item = val(key, rect, color, precision=precision, unit=unit, hint=hint, weight=weight, group=group, align=align, font='$display',
	           tracking=tracking, **kw)
	item['margins'] = NONE
	item['display']['valueLabel'].update({'alignment': align, 'margins': NONE, **WGHT})
	return item


def big(key, rect, color='$text', hint='00', group='global.big', **kw):
	kw.setdefault('tracking', -0.035)
	return num(key, rect, color, hint, group=group, **kw)


def pair(label, key, y, w, x=22, color='$text', **kw):
	"""A word at the left and its number at the right, both on the baseline at `y`."""
	inner = w - 2 * x
	return [word(label, (x, y - CAP, inner * 0.62, CAP)),
	        num(key, (x + inner * 0.5, y - SMALL, inner * 0.5, SMALL), color, align='BottomRight', **kw)]


def title(s, w, x=22, y=22, **kw):
	return word(s, (x, y, w - 2 * x, CAP), **kw)


def switch(name, rect, faces, **kw):
	"""Faces that share one place, the first whose `when` holds. Each fills it."""
	for face in faces:
		face['geometry'] = g(0, 0, 100, 100)
	return {'type': 'switch', 'name': name, 'geometry': rect, 'hold': 0, **kw, 'items': faces}


def says(s, color, align='BottomRight', when=None, weight='SemiBold', group='global.say'):
	t = word(s, g(0, 0, 100, 100), color=color, align=align, group=group, weight=weight)
	return {**t, 'when': when} if when else t


def clockLine(fmt, rect, color='$text', align='BottomLeft', name=None, hint=None, weight='SemiBold', group=None, offset=None, tracking=-0.02):
	"""A `clock` holding one formatted line."""
	cell = {'format': fmt, 'alignment': align, 'color': color, 'weight': weight, 'font': '$display', 'geometry': g(0, 0, 100, 100), 'margins': NONE,
	        'tracking': tracking}
	if name:
		cell['name'] = name
	if hint:
		cell['format-hint'] = hint
	if group:
		cell['matchingGroup'] = {'group': group, 'matchAll': True}
	if offset:
		cell['offset'] = offset
	return {'type': 'clock', 'geometry': rect, 'items': [cell]}


def clockFace(rect):
	"""The time, in the dish. A `type: liquid-clock` named `clock-face` can take this place."""
	return {**clockLine('%-I:%M', rect, align='Center', name='time', hint='10:00', weight='Bold', tracking=-0.04), 'name': 'clock-face'}


# ------------------------------------------------------------------ row 1

def now(rect):
	_, _, w, h = rect
	inner = w - 44
	dish = (22, 40, inner, 108)
	chipW = (inner - 20) / 3
	chips = []
	for i, (label, key) in enumerate((('Feels like', 'environment.temperature.feelsLike'), ('High', HI), ('Low', LOW))):
		chips.append(well((22 + i * (chipW + 10), 204, chipW, 52), [
			word(label, (13, 9, chipW - 20, CAP)), num(key, (13, 27, chipW - 20, SMALL + 1), **DEG)], corner=14))
	return tile('now', rect, [
		clockLine('%A, %B %-d', (22, 22, inner * 0.7, CAP), '$muted', hint='HEADING', tracking=0),
		{'type': 'realtime.text', 'key': CONDITION, 'title': False, 'alignment': 'BottomRight', 'geometry': (w - 22 - 140, 24, 140, CAP), 'margins': NONE,
		 'display': {'format-hint': 'Partly Cloudy', 'valueLabel': {'margins': NONE, 'color': '$muted', 'font': '$display', 'weight': 'SemiBold',
		                                                        'alignment': 'BottomRight'}}},
		well(dish, [
			clockFace((0, 8, inner - 76, 92)),
			clockLine('%p', (inner - 72, 66, 48, 20), '$muted', hint='PM', group='global.ampm'),
		], corner=24, name='dish'),
		big(T, (22, 163, 130, 33), '$accent', weight='Bold', group='global.now', **DEG),
		word('vs yesterday', (w - 22 - 150, 158, 150, CAP), align='BottomRight'),
		num(f'{T} - at({T}, -24h)', (w - 22 - 150, 176, 150, 18), align='BottomRight', hint='+00°', unit='Inline', fmt='+.0f', group='global.delta'),
		*chips,
	], corner=32)


def ahead(rect, hours=36):
	"""The temperature as one orange line in a well, over the rain."""
	_, _, w, h = rect
	graph = {'type': 'graph', 'name': 'aheadGraph', 'geometry': (10, 8, w - 44 - 20, h - 61 - 16 - 8), 'scrollable': False, 'shadow': False,
	         'timeframe': {'hours': hours, 'lookback': {'hours': 0}, 'offset': {'hours': 0}},
	         'indicator': {'opacity': 0},
	         'annotations': {'dayLabels': {'enabled': False}, 'lines': {'enabled': False},
	                         'hourLabels': {'alignment': 'BottomCenter', 'spacingIntervals': '6', 'height': '6%', 'color': '$muted', 'font': '$display',
	                                        'weight': 'SemiBold'}},
	         'figures': [
		         {'figure': 'aheadRain', 'margins': {'top': '66%', 'bottom': '14%'}, 'min': 0, 'max': 0.4,
		          PR: {'plot': {'type': 'bar', 'color': '$info', 'width': 0.45, 'radius': 0.5, 'opacity': 0.8}, 'smooth': False}},
		         {'figure': 'aheadTemperature', 'margins': {'top': '18%', 'bottom': '22%'},
		          T: {'labels': {'enabled': True, 'height': '9%', **WGHT, 'font': '$display', 'weight': 'Bold'},
		              'plot': {'type': 'plot', 'color': '$accent', 'weight': 0.85, 'glow': '$glow', 'fill': {'opacity': 0.22, 'fade': True}}}},
	         ]}
	return tile('ahead', rect, [
		title('Next 36 hours', w, y=30),
		word('temperature and rain', (w - 22 - 260, 30, 260, CAP), align='BottomRight'),
		well((22, 57, w - 44, h - 57 - 16), [graph], corner=20),
	])


def roomBlock(name, sfx, y, w):
	"""One room in the Rooms tile: temperature, humidity and dew, and the humidity on a channel. `y` is the top of its name."""
	t, rh = f'indoor.temperature.temperature{sfx}', f'indoor.humidity.humidity{sfx}'
	return [
		word(name, (22, y, 150, CAP)),
		word('battery', (w - 22 - 70, y, 70, CAP), align='BottomRight'),
		num(f'indoor.battery.battery{sfx}', (w - 22 - 100, y - 1, 52, CAP + 1), '$muted', align='BottomRight', group='global.note', **PCT),
		big(t, (22, y + 26, 100, 34), group='global.room', **DEG),
		word('Humidity', (w - 22 - 133, y + 30, 96, CAP), align='BottomRight'),
		num(rh, (w - 22 - 40, y + 29, 40, CAP + 1), '$muted', align='BottomRight', group='global.note', **PCT),
		word('Dew', (w - 22 - 99, y + 47, 62, CAP), align='BottomRight'),
		num(f'indoor.temperature.dewpoint{sfx}', (w - 22 - 40, y + 46, 40, CAP + 1), '$muted', align='BottomRight', group='global.note', **DEG),
		*channel(rh, (28, y + 74, w - 56, 12), 0, 100),
	]


def channel(key, rect, lo, hi, pale=None, knob=22, weight=12):
	"""A sunken channel holding an orange level, with a raised knob at the live value."""
	x, y, w, h = rect
	slot = well(rect, [], corner=h / 2, depth=0.38)
	if pale:
		slot['border']['fill'] = pale
	over = max(0, knob - h)
	level = bar(key, (-knob / 2, -over / 2, w + knob, h + over), lo, hi, color='$accent',
	            track={'weight': f'{weight / (h + over) * 100:.1f}%', 'color': {'color': '$well', 'alpha': 0}}, fill={'weight': f'{weight / (h + over) * 100:.1f}%', 'glow': '$glow'},
	            pointer={'type': 'knob', 'size': f'{knob / (h + over) * 100:.1f}%'})
	level['geometry'] = shares(level['geometry'], w, h)
	slot['items'] = [level]
	return [slot]


def rooms(rect):
	"""Both rooms; one room if only one answers; tomorrow on a board with none."""
	_, _, w, h = rect
	have = [f'indoor.humidity.humidity{sfx} > 0%' for _, sfx in ROOMS]

	def face(items, when=None):
		f = box(None, (0, 0, w, h), [title('Rooms', w, y=23), *items])
		return {**f, 'when': when} if when else f

	at = lambda key: f'at({key}, 1d)'
	tomorrow = box(None, (0, 0, w, h), [
		title('Tomorrow', w, y=23),
		big(at(HI), (22, 58, 130, 36), group='global.room', **DEG), word('high', (22, 102, 120, CAP)),
		big(at(LOW), (w / 2, 58, 130, 36), '$muted', group='global.room', **DEG), word('low', (w / 2, 102, 120, CAP)),
		well((22, 126, w - 44, 78), [flat(spark(T, (6, 6, w - 56, 66), hours=48, past=False, weight=0.7, fill=0.18))], corner=16),
		*pair('Wind', f'at({W}.speed.speed, 24h)', 232, w), *pair('Cloud', f'at({C}.cover, 24h)', 253, w, **PCT),
	])
	return tile('rooms', rect, [switch('roomsOrTomorrow', g(0, 0, 100, 100), [
		face([*roomBlock(ROOMS[0][0], ROOMS[0][1], 49, w), *roomBlock(ROOMS[1][0], ROOMS[1][1], 162, w)], f'{have[0]} and {have[1]}'),
		*(face(roomBlock(name, sfx, 76, w), have[i]) for i, (name, sfx) in enumerate(ROOMS)),
		tomorrow,
	])])


# ------------------------------------------------------------------ row 2

def flat(graph):
	graph['shadow'] = False
	return graph


def spark(key, rect, hours=24, past=True, weight=0.55, color='$accent', lo=None, fill=0, **kw):
	return flat(mini(key, rect, color=color, hours=hours, past=past, weight=weight, opacity=1, fill=fill, top='8%', bottom='8%', lo=lo, **kw))


def dayName(i, y, w):
	if i == 0:
		return word('Today', (0, y, w, CAP), '$accent', align='Bottom', group='global.word')
	return clockLine('%a', (0, y, w, CAP), '$muted', align='Bottom', hint='HEADING', offset=f'{24 * i}h', tracking=0)


def weekBar(low, high):
	"""The day's low to high as a pill. The scale follows today's high, so a hot or cold week still fits."""
	faces = []
	for lo, hi, when in ((45, 105, f'{HI} > 72°F'), (5, 60, f'{HI} < 50°F'), (28, 72, None)):
		face = bar(high, (0, 0, 14, 62), lo, hi, color='$accent', track={'weight': '100%', 'color': {'color': '$well', 'alpha': 0}},
		           fill={'weight': '100%', 'from': low, 'to': high, 'glow': '$glow'}, orientation='vertical')
		faces.append({**face, 'when': when} if when else face)
	return switch(None, (0, 0, 14, 62), faces)


def week(rect, days=5):
	_, _, w, h = rect
	inner = (22, 57, w - 44, h - 57 - 19)
	_, _, iw, ih = inner
	colW = (iw - 16 - 4 * (days - 1)) / days
	out = []
	for i in range(days):
		x = 8 + i * (colW + 4)
		at = (lambda key: key) if i == 0 else (lambda key, i=i: f'at({key}, {i}d)')
		low, high = at(LOW), at(HI)
		lift = 0 if i == 0 else 4
		rain = at(DAILY)
		column = [
			dayName(i, 15 + lift, colW),
			num(high, (0, 34 + lift, colW, 15), hint='000°', unit='Inline', align='Bottom', group='global.day'),
			well((colW / 2 - 7, 59 + lift, 14, 62), [
				weekBar(low, high)], corner=7, depth=0.38),
			num(low, (0, 133 + lift, colW, 15), '$muted', hint='000°', unit='Inline', align='Bottom', group='global.day'),
			switch(None, (0, 163 + lift, colW, CAP + 1), [
				{'type': 'group', 'when': f'{rain} * 1d > 0.02in', 'items': [
					num(rain, g(0, 0, 58, 100), '$info', hint='0.0', precision=1, align='BottomRight', group='global.note'),
					word('in', g(63, 0, 37, 100), '$info', align='BottomLeft', group=None, **{'format-hint': 'in'})]},
				says('dry', '$faint', align='Bottom', group='global.word'),
			]),
		]
		_, _, cw, ch = (0, 0, colW, ih - 9)
		if i == 0:
			out.append(box('today', (x, 4.5, colW, ih - 9), column, glazed(18, colW, ih - 9, lift=0.38)))
		else:
			out.append(box(f'day{i}', (x, 4.5, colW, ih - 9), column))
	return tile('week', rect, [
		title('This week', w), word('rain in inches', (w - 22 - 140, 22, 140, CAP), align='BottomRight'),
		well(inner, out, corner=22),
	])


def wind(rect):
	_, _, w, h = rect
	d = 132
	x, y = (w - d) / 2, 53
	direction = f'{W}.direction.direction'
	dial = {'type': 'realtime.gauge', 'key': direction, 'title': False, 'geometry': (3, 3, d - 6, d - 6), 'display': {
		'radius': '96%', 'range': {'min': 0, 'max': 360, 'wrap': True},
		'arc': {'start-angle': 0, 'end-angle': 360, 'weight': '1%', 'color': {'color': '$rule', 'alpha': 0}},
		'major': {'interval': 90, 'length': '17%', 'width': '2.4px', 'color': '$muted', 'labels': {'enabled': False}},
		'minor': {'interval': 7.5, 'length': '8%', 'width': '1.4px', 'color': '$faint'}, 'micro': {'enabled': False},
		'needle': {'type': 'dot', 'width': '15%', 'length': '15%', 'color': '$accent'},
		'value-label': {'visible': False}, 'unit-label': {'visible': False}}}
	return tile('wind', rect, [
		title('Wind', w), num(direction, (w - 22 - 70, 19, 70, 14), hint='WWW', align='BottomRight', group='global.num'),
		well((x, y, d, d), [dial,
		                    big(f'{W}.speed.speed', (d / 2 - 34, 40, 68, 32), align='Bottom', group='global.dial'),
		                    word('mph', (d / 2 - 30, 83, 60, CAP), align='Bottom')], corner=d / 2),
		*pair('Gusts', f'{W}.speed.gust', 214, w), *pair('Top today', f'max({W}.speed.gust, today)', 246, w),
	])


def daylight(rect):
	_, _, w, h = rect
	sun = {'hint': '00:00', 'fmt': '%-I:%M'}
	inner = (22, 92, w - 44, 92)
	_, _, iw, ih = inner
	arcBox = ((iw - 140) / 2, -20, 140, 140)

	def arcGauge(fill):
		display = {'radius': '96%', 'arc': {'start-angle': -90, 'end-angle': 90, 'weight': '8%', 'color': '$rule', 'cap': 'round'},
		           'range': {'min': 0, 'max': 100},
		           'major': {'enabled': False, 'labels': {'enabled': False}}, 'minor': {'enabled': False}, 'micro': {'enabled': False},
		           'needle': {'visible': False}, 'value-label': {'visible': False}, 'unit-label': {'visible': False}}
		if fill:
			display['fill'] = {'weight': '8%', 'color': '$accent', 'cap': 'round'}
			display['needle'] = {'type': 'dot', 'width': '14%', 'length': '14%', 'color': '$surface', 'halo': '4%', 'halo-color': '$accent'}
		return {'type': 'realtime.gauge', 'key': 'astronomy.sun.progress', 'title': False, 'geometry': g(0, 0, 100, 100), 'display': display}

	arcs = switch('sunArc', arcBox, [{**arcGauge(True), 'when': 'astronomy.sun.remaining > 0'}, arcGauge(False)])
	left = switch('sunLeft', (22, 46, w - 44, 33), [
		{**big('astronomy.sun.remaining', g(0, 0, 100, 100), hint='0h 00m', fmt='duration', group='global.big'), 'when': 'astronomy.sun.remaining > 0'},
		says('Dark', '$text', align='BottomLeft', weight='Bold', group='global.dark'),
	])
	return tile('daylight', rect, [
		title('Daylight left', w), left,
		well(inner, [arcs], corner=20),
		*pair('Sunrise', f'{L}.sunrise', 214, w, **sun), *pair('Sunset', f'{L}.sunset', 246, w, **sun),
	])


def air(rect):
	_, _, w, h = rect
	index = f'{A}.index'
	return tile('air', rect, [
		title('Air quality', w),
		big(index, (22, 46, 62, 33), hint='00', group='global.big'), word('US index', (92, 68, 80, CAP)),
		*channel(index, (28, 114, w - 56, 14), 0, 150, pale='$accent-soft', weight=14),
		*pair('Fine dust', f'{A}.pm25', 182, w), *pair('Ozone', f'{A}.ozone', 214, w), *pair('In 6 hours', f'at({index}, 6h)', 246, w),
	])


def humidity(rect):
	_, _, w, h = rect
	return tile('humidity', rect, [
		title('Humidity', w),
		big(H, (22, 46, w - 44, 33), **PCT),
		well((22, 103, w - 44, 80), [spark(H, (6, 8, w - 56, 64), hours=24, past=False, weight=0.8)], corner=16),
		*pair('Dew point', DEW, 214, w, **DEG), *pair('In 6 hours', f'at({H}, 6h)', 246, w, **PCT),
	])


# ------------------------------------------------------------------ row 3

def around(key, rect, **kw):
	"""A line from 12 hours ago to 12 hours ahead."""
	graph = spark(key, rect, hours=24, past=False, **kw)
	graph['timeframe'] = {'hours': 24, 'lookback': {'hours': 24}, 'offset': {'hours': -12}}
	return graph


def footer(entries, w, y=249):
	"""Words and their numbers side by side, on one baseline."""
	out = []
	for label, key, x, labelW, valueW, kw in entries:
		out += [word(label, (x, y - CAP, labelW, CAP)), num(key, (x + labelW + 6, y - SMALL, valueW, SMALL), **kw)]
	return out


def pressure(rect):
	_, _, w, h = rect
	tendency = switch('tendency', (w - 22 - 90, 61, 90, 17), [
		says('Rising', '$accent', when=f'{P} - at({P}, -3h) > 0.6 hPa'), says('Falling', '$accent', when=f'at({P}, -3h) - {P} > 0.6 hPa'),
		says('Steady', '$accent')])
	two = {'hint': '00.00', 'precision': 2}
	return tile('pressure', rect, [
		title('Pressure', w),
		big(P, (22, 46, 170, 36), **two), tendency,
		well((22, 104, w - 44, 116), [around(P, (8, 10, w - 60, 96), weight=0.8)], corner=16),
		*footer((('Yesterday', f'at({P}, -24h)', 22, 68, 50, two), ('Tomorrow', f'at({P}, 24h)', w - 22 - 126, 68, 52, two)), w),
	])


def sunlight(rect):
	_, _, w, h = rect
	graph = around(f'{L}.irradiance.irradiance', (10, 6, w - 64, 104), lo=0, kind='bar', smooth=False)
	graph['figures'][0][f'{L}.irradiance.irradiance']['plot'].update({'width': 0.5, 'radius': 0.5})
	whole = {'hint': '000'}
	return tile('sunlight', rect, [
		title('Sunlight', w),
		big(f'{L}.irradiance.irradiance', (22, 46, 120, 36), hint='000'),
		word('watts per square metre', (w - 22 - 210, 71, 210, CAP), align='BottomRight'),
		well((22, 104, w - 44, 116), [graph], corner=16),
		*footer((('Direct', f'{L}.irradiance.direct', 22, 56, 36, whole), ('Through cloud', f'{L}.irradiance.diffuse', w - 22 - 132, 94, 36, whole)), w),
	])


def cloudOrRain(rect):
	"""Cloud cover by height; while it rains, the rain instead."""
	_, _, w, h = rect
	rows = []
	for i, (name, sub, key) in enumerate((('High', 'above 20,000 ft', 'high'), ('Middle', '6,500 to 20,000 ft', 'mid'), ('Low', 'below 6,500 ft', 'low'))):
		y = 20 + i * 49
		value = switch(None, (w - 44 - 16 - 60, y - 2, 60, 15), [
			{**num(f'{C}.{key}', g(0, 0, 100, 100), align='BottomRight', **PCT), 'when': f'{C}.{key} > 0%'},
			says('clear', '$muted', group='global.say')])
		rows += [num_name(name, (16, y, 60, 13)), word(sub, (16 + (66 if name == 'Middle' else 48), y + 3, 170, CAP - 1.5), group='global.sub'), value]
		if i:
			rows.append(well((16, y - 17, w - 76, 2), corner=1, depth=0.2))
	clouds = box(None, (0, 0, w, h), [
		title('Cloud cover', w, y=41),
		big(f'{C}.cover', (w - 22 - 110, 24, 110, 30), align='BottomRight', hint='000%', unit='Inline', group='global.cloud'),
		well((22, 72, w - 44, 145), rows, corner=18),
		*footer((('In 6 hours', f'at({C}.cover, 6h)', 22, 72, 50, PCT),), w),
	])
	wet = f'{PR} > 0.1 mm/hr or max(at({PR}, 1h), at({PR}, 2h)) > 0.1 mm/hr'
	rain = box(None, (0, 0, w, h), [
		title('Rain', w, y=41),
		big(f"to(event({PR}, 6h), 'in')", (w - 22 - 140, 24, 140, 30), '$info', hint='0.00', precision=2, align='BottomRight', group='global.cloud'),
		well((22, 72, w - 44, 145), [flat(mini(PR, (10, 8, w - 64, 129), color='$info', hours=12, kind='bar', smooth=False, opacity=1, lo=0, top='4%',
		                                      bottom='0%'))], corner=18),
		*footer((('An hour now', PR, 22, 82, 50, {'hint': '0.00', 'precision': 2}),), w),
		word('inches this storm', (w - 22 - 150, 238, 150, CAP), align='BottomRight'),
	])
	return tile('sky', rect, [switch('cloudOrRain', g(0, 0, 100, 100), [{**rain, 'when': wet}, clouds])])


def num_name(s, rect):
	return text(s, rect, color='$text', weight='Bold', align='BottomLeft', group='global.layer', **{'format-hint': 'HEADING', 'margins': NONE, **WGHT})


def moon(rect):
	_, _, w, h = rect
	x = 172
	return tile('moon', rect, [
		well((22, (h - 132) / 2, 132, 132), [{'type': 'moon', 'geometry': (20, 20, 92, 92), 'glow': True, 'glowStrength': 0.35, 'interval': {'minutes': 20}}],
		     corner=66),
		word('Moon', (x, 66, w - x - 22, CAP)),
		{'type': 'realtime.text', 'key': 'astronomy.moon.phase', 'title': False, 'alignment': 'BottomLeft', 'geometry': (x, 88, w - x - 14, 20), 'margins': NONE,
		 'display': {'format-hint': 'Waxing gibbous', 'valueLabel': {'margins': NONE, 'color': '$accent', 'font': '$display', 'weight': 'Bold',
		                                                        'alignment': 'BottomLeft'}}},
		*pair_at('Lit', 'astronomy.moon.lit', x, 163, w, **PCT),
		*pair_at('Sunset', f'{L}.sunset', x, 199, w, hint='00:00', fmt='%-I:%M'),
	])


def pair_at(label, key, x, y, w, **kw):
	inner = w - x - 22
	return [word(label, (x, y - CAP, inner * 0.6, CAP)), num(key, (x + inner * 0.45, y - SMALL, inner * 0.55, SMALL), align='BottomRight', **kw)]


def board():
	items = [
		now(place(0, 4, 0)), ahead(place(4, 5, 0)), rooms(place(9, 3, 0)),
		week(place(0, 4, 1)), wind(place(4, 2, 1)), daylight(place(6, 2, 1)), air(place(8, 2, 1)), humidity(place(10, 2, 1)),
		pressure(place(0, 3, 2)), sunlight(place(3, 3, 2)), cloudOrRain(place(6, 3, 2)), moon(place(9, 3, 2)),
	]
	return {'theme': 'ceramic', 'night': {'theme': 'ceramic-night', 'dim': 0, 'sun': [2, -6]}, 'background': '$background',
	        'items': [{'type': 'group', 'name': 'board', 'shared': {'display': {'valueLabel': {'change-animation': 'roll'}}}, 'items': items}]}


def data():
	"""A clear mild December day with a made-up week of rain after it, two rooms and the air."""
	d = Data('ceramic', 'A clear December afternoon, mild now, wet later in the week.', 13.0, days=8, start=-24)
	clear = lambda t: 0.0
	highs = {-1: 38, 0: 59, 1: 67, 2: 69, 3: 51, 4: 48, 5: 46, 6: 44}
	lows = {-1: 26, 0: 35, 1: 44, 2: 51, 3: 32, 4: 30, 5: 28, 6: 29}

	def temperature(h, day, t):
		hi, lo = highs.get(day, 50), lows.get(day, 35)
		return lo + (hi - lo) * (0.5 + 0.5 * daily(h, 14.5))

	temp = d.series(temperature, noise=0.25, smooth=1)
	dew = d.series(lambda h, day, t: 35 + 8 * bell(t, 44, 24) + 3 * daily(h, 6), noise=0.2, smooth=1)
	hum = d.series(lambda h, day, t: 56 - 18 * daily(h, 13) + 25 * bell(t, 44, 14), noise=1.5, smooth=1, lo=25, hi=99, digits=0)
	speed = d.series(lambda h, day, t: 5 + 2.5 * daily(h, 15), noise=0.4, smooth=1, lo=0.5)
	gust = [round(s * 1.9 + 1, 1) for s in speed]
	direction = d.series(lambda h, day, t: 112 + 20 * math.sin((t - 13) / 9), noise=2, smooth=1, digits=0)
	pressure = d.series(lambda h, day, t: 30.27 - 0.14 * bell(t, -24, 14) - 0.2 * bell(t, 36, 14) + 0.012 * math.sin(h / 12 * math.pi), digits=2)
	rain = d.series(lambda h, day, t: 0.34 * bell(t, 43, 6) + 0.06 * bell(t, 56, 3) + 0.03 * bell(t, 33, 1.5), lo=0, digits=2)
	irradiance = d.series(lambda h, day, t: 530 * sun(h, 7.3, 16.5) ** 1.1, lo=0, digits=0)
	d.add(T, 'f', temp, value=58)
	d.add('environment.temperature.feelsLike', 'f', [round(a - 5, 1) for a in temp], value=53)
	d.add(DEW, 'f', dew, value=35)
	d.add(HI, 'f', [highs.get(i // 24 - 1, 50) for i in range(d.n)], value=59)
	d.add(LOW, 'f', [lows.get(i // 24 - 1, 35) for i in range(d.n)], value=35)
	d.add(H, '%', hum, value=42, digits=0)
	d.add(P, 'inHg', pressure, value=30.27, digits=2)
	d.add(f'{W}.speed.speed', WIND, speed, value=6, type='wind')
	d.add(f'{W}.speed.gust', WIND, gust, value=12, type='wind')
	d.add(f'{W}.direction.direction', 'º', direction, value=112, type='direction', digits=0)
	d.add(PR, ['in', 'hr'], rain, value=0.0, type='precipitationHourly', digits=2)
	d.add(DAILY, ['in', 'day'], [{2: 0.2, 3: 2.2, 4: 0.6}.get(i // 24, 0.0) for i in range(d.n)], value=0.0, type='precipitationDaily', digits=2)
	d.add(f'{C}.cover', '%c', [0.0 if i < d.index_now() + 6 else min(100.0, (i - d.index_now() - 5) * 3.0) for i in range(d.n)], value=0,
	      type='cloudcover', digits=0)
	for key in ('high', 'mid', 'low'):
		d.add(f'{C}.{key}', '%c', value=0, type='cloudcover', digits=0)
	d.add(f'{L}.irradiance.irradiance', 'W/m^2', irradiance, value=497, digits=0)
	d.add(f'{L}.irradiance.direct', 'W/m^2', [round(v * 0.84) for v in irradiance], value=416, digits=0)
	d.add(f'{L}.irradiance.diffuse', 'W/m^2', [round(v * 0.16) for v in irradiance], value=81, digits=0)
	d.add(f'{A}.index', 'int', d.series(lambda h, day, t: 39 + 5 * bell(t, 19, 6), digits=0), value=39)
	d.add(f'{A}.pm25', 'ug/m^3', value=7, digits=0)
	d.add(f'{A}.ozone', 'ug/m^3', value=68, digits=0)
	d.add('environment.condition.condition', None, value=0, type='WeatherCode')
	d.add('environment.condition.icon', None, value=0, type='icon', iconType='glyph', aliases='@conditionIcon')
	# Sunrise and sunset of a mid-latitude December day, five hours behind UTC (as the render clock is, in New York).
	for key, at in (('sunrise', '07:19'), ('sunset', '16:31')):
		d.add(f'{L}.{key}', 'epoch', value=timegm(datetime.fromisoformat(f'2026-12-22T{at}:00').timetuple()) + 5 * 3600, type='datetime')
	d.add('astronomy.sun.hour', 'int', value=13.0, title='Hour of day')
	d.add('astronomy.sun.remaining', 'int', value=211, title='Daylight left (minutes)')
	d.add('astronomy.sun.progress', 'int', value=62, title='Share of daylight passed')
	d.add('astronomy.sun.elevation', 'float', value=28.0, title='Sun elevation (degrees)')
	d.add('astronomy.moon.phase', 'str', value='Waxing gibbous', title='Moon phase')
	d.add('astronomy.moon.lit', '%', value=98, title='Moon lit', digits=0)
	for (name, sfx), (t, rh, dp, battery) in zip(ROOMS, ((75, 44, 51, 90), (79, 69, 68, 96))):
		d.add(f'indoor.temperature.temperature{sfx}', 'f', d.series(lambda h, day, _, t=t: t + 1.5 * daily(h, 17), smooth=1), value=t)
		d.add(f'indoor.humidity.humidity{sfx}', '%', d.series(lambda h, day, _, rh=rh: rh + 3 * daily(h, 6), smooth=1, digits=0), value=rh, digits=0)
		d.add(f'indoor.temperature.dewpoint{sfx}', 'f', value=dp)
		d.add(f'indoor.battery.battery{sfx}', '%', value=battery, type='battery', digits=0)
	return d


HEADER = """
A board of glazed tiles with wells pressed into them, light by day and dark after dusk, one orange.

Raised tiles are live readings; wells hold history, graphs and scales; the knob on a channel is the value now.
The rooms tile falls back to one room or to tomorrow's weather, and the cloud tile turns into the rain while it rains.
Needs OpenMeteo and the built-in Astronomy plugin; the rooms are Govee sensors named bedroom and terrarium.
"""
