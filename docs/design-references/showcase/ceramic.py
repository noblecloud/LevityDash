"""The shipped `Ceramic` template: glazed tiles raised off a pale ground, wells pressed into them, one orange.

Raised things are live readings; wells hold history, graphs and scales; the knob on a channel is the live value. Light
by day and dark after dusk (`ceramic-night`). The shadows follow the sun (`raised: ceramic` and `sunken:` in
`lib/ui/raised.py`).

Every position is written in points on a 1440x900 board (12 columns, 24 round the edge, 20 between tiles) and stored
as shares, so it scales to any window.
"""
from calendar import timegm
from datetime import datetime

from inkkit import digits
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
CAP = 10                              # the height of a capital in every small word
DROP = 1.28                           # a box that holds a capital and a descender, in capital heights
BAND = 'Hy'                           # what every word is fitted to, so words with and without a descender are one size on one baseline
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
	        'raised': {'style': 'ceramic', 'shade': '$shade', 'shine': '$shine', 'lip': '$lip', 'glaze': '$gloss', 'edge': '$edge', **({'lift': lift} if lift != 1 else {})}}


def pressed(px, w, h, depth=1.0, lens=None):
	"""A well; `lens` 'pane' or 'dome' lays a glass lens in it when the board's `lens` variable is true."""
	glass = {'lens': {'enabled': '$lens', 'shape': lens}} if lens else {}
	return {'enabled': True, **shape(px, w, h), 'weight': 0, 'fill': '$well',
	        'sunken': {'shade': '$shade', 'shine': '$shine', 'edge': '$edge', **({'depth': depth} if depth != 1 else {}), **glass}}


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


def well(rect, items=(), corner=20, depth=1.0, name=None, lens=None, **kw):
	_, _, w, h = rect
	return box(name, rect, list(items), pressed(corner, w, h, depth, lens), **kw)


def word(s, rect, color='$muted', weight='SemiBold', align='BottomLeft', group='global.word', **kw):
	"""A small word. The hint has no descender, so every word on the board is one size."""
	if not isinstance(rect, dict):
		rect = (rect[0], rect[1], rect[2], rect[3] * DROP)    # down only: the baseline stays `rect[3]` under the top
	return text(s, rect, color=color, weight=weight, align=align, group=group, **{'format-hint': BAND, 'margins': NONE, **WGHT, **kw})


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


def clockLine(fmt, rect, color='$text', align='BottomLeft', name=None, hint=None, weight='SemiBold', group=None, offset=None, tracking=-0.02, **kw):
	"""A `clock` holding one formatted line."""
	cell = {'format': fmt, 'alignment': align, 'color': color, 'weight': weight, 'font': '$display', 'geometry': g(0, 0, 100, 100), 'margins': NONE,
	        'tracking': tracking, **WGHT, **kw}
	if name:
		cell['name'] = name
	if hint:
		cell['format-hint'] = hint
	if hint == BAND:
		cell['text-scale-type'] = 'auto'    # fitted to the band alone, as the other words are
	if group:
		cell['matchingGroup'] = {'group': group, 'matchAll': True}
	if offset:
		cell['offset'] = offset
	return {'type': 'clock', 'geometry': rect, 'items': [cell]}


def clockFace(rect):
	"""The time, in the dish, in the theme's liquid (`liquid:` in its sizes; a board's own `vars:` can say `orange`)."""
	return {'type': 'liquid-clock', 'name': 'clock-face', 'geometry': rect, 'fluid': '$liquid', 'ground': '$well'}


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
		clockLine('%A, %B %-d', (22, 22, inner * 0.7, CAP * DROP), '$muted', hint=BAND, tracking=0, group='global.word'),
		{'type': 'realtime.text', 'key': CONDITION, 'title': False, 'alignment': 'BottomRight', 'geometry': (w - 22 - 140, 22, 140, CAP * DROP), 'margins': NONE,
		 'display': {'format-hint': BAND, 'valueLabel': {'margins': NONE, 'color': '$muted', 'font': '$display', 'weight': 'SemiBold',
		                                                  'alignment': 'BottomRight', 'matchingGroup': {'group': 'global.word', 'matchAll': True}, **WGHT}}},
		well(dish, [
			clockFace((8, 1, 318, 106)),
			clockLine('%p', (inner - 74, 69, 50, 19), '$muted', align='BottomLeft', hint='PM', group='global.ampm'),
		], corner=24, name='dish'),
		big(T, (22, 163, 130, 33), '$accent', weight='Bold', group='global.now', **DEG),
		word('vs yesterday', (w - 22 - 150, 158, 150, CAP), align='BottomRight'),
		num(f'{T} - at({T}, -24h)', (w - 22 - 150, 176, 150, 18), align='BottomRight', hint='+00°', unit='Inline', fmt='+.0f', group='global.delta'),
		*chips,
	], corner=32)


def ahead(rect, hours=36):
	"""The temperature as one orange line in a well, over the rain."""
	_, _, w, h = rect
	graph = {'type': 'graph', 'name': 'aheadGraph', 'geometry': (10, 8, w - 44 - 20, h - 57 - 16 - 12), 'scrollable': False, 'shadow': False,
	         'timeframe': {'hours': hours, 'lookback': {'hours': 1}, 'offset': {'hours': -0.5}},    # so the first rain bar is whole
	         'indicator': {'opacity': 0},
	         'annotations': {'dayLabels': {'enabled': False},
	                         'lines': {'style': 'solid', 'spacing': '60px', 'weight': 0.6, 'color': {'color': '$text', 'alpha': 0.4}},
	                         'hourLabels': {'alignment': 'BottomCenter', 'spacingIntervals': '6', 'height': '6%', 'offset': '1px', 'color': '$muted',
	                                        'font': '$display', 'weight': 'Bold', **WGHT}},
	         'figures': [
		         {'figure': 'aheadRain', 'margins': {'top': '66%', 'bottom': '0%'}, 'min': 0, 'max': 0.4,
		          PR: {'plot': {'type': 'bar', 'color': '$info', 'width': 0.45, 'radius': 0.5, 'opacity': 0.8}, 'smooth': False}},
		         {'figure': 'aheadTemperature', 'margins': {'top': '18%', 'bottom': '22%'},
		          T: {'labels': {'enabled': True, 'height': '9%', **WGHT, 'font': '$display', 'weight': 'Bold'},
		              'plot': {'type': 'plot', 'color': '$accent', 'weight': 0.51, 'glow': '$glow', 'fill': {'opacity': 0.22, 'fade': True}}}},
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
		num(f'indoor.battery.battery{sfx}', (w - 22 - 108, y - 1, 52, CAP + 1), '$muted', align='BottomRight', group='global.note', **PCT),
		big(t, (22, y + 26, 100, 34), group='global.room', **DEG),
		word('Humidity', (w - 22 - 129, y + 30, 96, CAP), align='BottomRight'),
		num(rh, (w - 22 - 40, y + 29, 40, CAP + 1), '$muted', align='BottomRight', group='global.note', **PCT),
		word('Dew', (w - 22 - 91, y + 47, 62, CAP), align='BottomRight'),
		num(f'indoor.temperature.dewpoint{sfx}', (w - 22 - 40, y + 46, 40, CAP + 1), '$muted', align='BottomRight', group='global.note', **DEG),
		*channel(rh, (30, y + 74, w - 60, 12), 0, 100),
	]


def channel(key, rect, lo, hi, pale=None, knob=22, weight=12):
	"""A sunken channel holding an orange level, with a raised knob at the live value."""
	x, y, w, h = rect
	slot = well(rect, [], corner=h / 2, depth=0.38)
	if pale:
		slot['border']['fill'] = pale
	over = max(0, knob - h)
	pad = 0.03 * (h + over)    # the bar keeps this much clear round itself, so its track ends where the channel does
	level = bar(key, (-pad, -over / 2, w + 2 * pad, h + over), lo, hi, color='$accent',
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
		well((22, 126, w - 44, 78), [flat(spark(T, (6, 6, w - 56, 66), hours=48, past=False, weight=0.5, fill=0.18))], corner=16),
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
	return clockLine('%a', (0, y, w, CAP * DROP), '$muted', align='Bottom', hint=BAND, offset=f'{24 * i}h', tracking=0)


def weekBar(low, high):
	"""The day's low to high as a pill. The scale follows today's high, so a hot or cold week still fits."""
	faces = []
	for lo, hi, when in ((45, 105, f'{HI} > 72°F'), (5, 60, f'{HI} < 50°F'), (28, 72, None)):
		face = bar(high, (0, 0, 14, 62), lo, hi, color='$accent', track={'weight': '100%', 'color': {'color': '$well', 'alpha': 0}},
		           fill={'weight': '100%', 'from': low, 'to': high, 'glow': '$glow'}, orientation='vertical')
		faces.append({**face, 'when': when} if when else face)
	return switch(None, (0, 0, 14, 62), faces)


def week(rect, days=5, more=()):
	"""Five days; `more` is rows of `(label, expression, number settings)` under each, for a tile that is taller than a row."""
	_, _, w, h = rect
	inner = (22, 57, w - 44, h - 57 - 19)
	_, _, iw, ih = inner
	columnH = ROW - 57 - 19 - 9    # the day columns are the same whatever the tile's height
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
			switch(None, (0, 163 + lift, colW, CAP * DROP), [
				{'type': 'group', 'when': f'{rain} * 1d > 0.02in', 'items': [
					num(rain, g(0, -16, 58, 94), '$info', hint='0.0', precision=1, align='BottomRight', group='global.note'),
					word('in', g(63, 0, 37, 100 / DROP), '$info', align='BottomLeft', group=None, **{'format-hint': 'in'})]},
				says('dry', '$faint', align='Bottom', group='global.word'),
			]),
		]
		if i == 0:
			out.append(box('today', (x, 4.5, colW, columnH), column, glazed(18, colW, columnH, lift=0.38)))
		else:
			out.append(box(f'day{i}', (x, 4.5, colW, columnH), column))
	rowH = (ih - columnH - 4.5 - 14) / max(1, len(more))
	for r, (label, key, kw) in enumerate(more):
		y = 4.5 + columnH + 4 + r * rowH
		out.append(well((16, y, iw - 32, 2), corner=1, depth=0.2))
		out.append(word(label, (16, y + 12, iw - 32, CAP), group='global.rowName'))
		for i in range(days):
			value = key if i == 0 else f'at({key}, {i}d)'
			out.append(num(value, (8 + i * (colW + 4), y + 30, colW, 15), align='Bottom', group='global.rowValue', **kw))
	return tile('week', rect, [
		title('This week', w), word('rain in inches', (w - 22 - 140, 22, 140, CAP), align='BottomRight'),
		well(inner, out, corner=22, lens='pane'),
	])


def wind(rect):
	_, _, w, h = rect
	d = 132
	x, y = (w - d) / 2, 53
	direction = f'{W}.direction.direction'
	dial = {'type': 'realtime.gauge', 'key': direction, 'title': False, 'geometry': (3, 3, d - 6, d - 6), 'display': {
		'radius': '82%', 'range': {'min': 0, 'max': 360, 'wrap': True},
		'arc': {'start-angle': 0, 'end-angle': 360, 'weight': '1%', 'color': {'color': '$rule', 'alpha': 0}},
		'major': {'interval': 90, 'length': '17%', 'width': '2.4px', 'color': '$muted', 'labels': {'enabled': False}},
		'minor': {'interval': 7.5, 'length': '8%', 'width': '1.4px', 'color': '$faint'}, 'micro': {'enabled': False},
		'needle': {'type': 'dot', 'width': '34%', 'length': '34%', 'offset': '18%', 'color': '$accent'},
		'value-label': {'visible': False}, 'unit-label': {'visible': False}}}
	off = {'enabled': False, 'labels': {'enabled': False}}
	stem = {'type': 'realtime.gauge', 'key': direction, 'title': False, 'geometry': (3, 3, d - 6, d - 6), 'display': {
		'radius': dial['display']['radius'], 'range': dict(dial['display']['range']),
		'arc': dict(dial['display']['arc']), 'major': off, 'minor': off, 'micro': off,
		'needle': {'type': 'line', 'width': '7%', 'length': '32%', 'offset': '-28%', 'color': '$accent'},
		'value-label': {'visible': False}, 'unit-label': {'visible': False}}}
	return tile('wind', rect, [
		title('Wind', w), num(direction, (w - 22 - 70, 19, 70, 14), hint='WWW', align='BottomRight', group='global.num'),
		well((x, y, d, d), [dial, stem,
		                    big(f'{W}.speed.speed', (d / 2 - 34, 40, 68, 32), align='Bottom', group='global.dial'),
		                    word('mph', (d / 2 - 30, 83, 60, CAP), align='Bottom')], corner=d / 2, lens='dome'),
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
	left = switch('sunLeft', (22, 46, w - 44, 33 * DROP), [
		{**big('astronomy.sun.remaining', g(0, 0, 100, 100), hint='0h 00m', fmt='duration', group='global.big'), 'when': 'astronomy.sun.remaining > 0'},
		says('Dark', '$text', align='BottomLeft', weight='Bold', group='global.dark'),
	])
	left['items'][0]['geometry'] = g(0, 0, 100, 100 / DROP)
	return tile('daylight', rect, [
		title('Daylight left', w), left,
		well(inner, [arcs], corner=20),
		*pair('Sunrise', f'{L}.sunrise', 214, w, **sun), *pair('Sunset', f'{L}.sunset', 246, w, **sun),
	])


#: The US air quality index in words, by the top of each band.
AIR_WORDS = ((50, 'good'), (100, 'moderate'), (150, 'sensitive'), (200, 'unhealthy'), (300, 'very unhealthy'))


def airWord(index, rect):
	faces = [says(name, '$muted', 'BottomLeft', when=f'{index} <= {top}', group='global.say') for top, name in AIR_WORDS]
	word_ = switch('airWord', rect, [*faces, says('hazardous', '$accent', 'BottomLeft', group='global.say')])
	for face in word_['items'][2:]:
		face['geometry'] = g(32 / rect[2] * 100, 0, 100, 100)    # over 100 the number has three digits: the word moves along
	return word_


def air(rect):
	_, _, w, h = rect
	index = f'{A}.index'
	return tile('air', rect, [
		title('Air quality', w),
		big(index, (22, 50, 58, 39.5), hint='00', group='global.hero'), airWord(index, (84, 89.5 - CAP, w - 90, CAP * DROP)),
		*channel(index, (30, 114, w - 60, 14), 0, 150, pale='$accent-soft', weight=14),
		*pair('Fine dust', f'{A}.pm25', 182, w), *pair('Ozone', f'{A}.ozone', 214, w), *pair('In 6 hours', f'at({index}, 6h)', 246, w),
	])


def humidity(rect):
	_, _, w, h = rect
	return tile('humidity', rect, [
		title('Humidity', w),
		big(H, (22, 50, w - 44, 39.5), group='global.hero', **PCT),
		well((22, 103, w - 44, 80), [spark(H, (6, 8, w - 56, 64), hours=24, past=False, weight=0.5)], corner=16),
		*pair('Dew point', DEW, 214, w, **DEG), *pair('In 6 hours', f'at({H}, 6h)', 246, w, **PCT),
	])


# ------------------------------------------------------------------ row 3

def around(key, rect, **kw):
	"""A line from 12 hours ago to 12 hours ahead."""
	graph = spark(key, rect, hours=24, past=False, **kw)
	graph['timeframe'] = {'hours': 24, 'lookback': {'hours': 24}, 'offset': {'hours': -12}}
	return graph


def footer(entries, w, y=249):
	"""Words and their numbers side by side, on one baseline, the number in the lighter ink. An entry whose `x` is
	negative ends that far from the right edge."""
	out = []
	for label, key, x, labelW, valueW, kw in entries:
		if x < 0:
			end = w + x
			out += [word(label, (end - valueW - 6 - labelW, y - CAP, labelW, CAP), align='BottomRight'),
			        num(key, (end - valueW, y - SMALL, valueW, SMALL), '$muted', align='BottomRight', **kw)]
		else:
			out += [word(label, (x, y - CAP, labelW, CAP)), num(key, (x + labelW + 6, y - SMALL, valueW, SMALL), '$muted', **kw)]
	return out


def pressure(rect):
	_, _, w, h = rect
	tendency = switch('tendency', (w - 22 - 90, 89.5 - 13.5, 90, 13.5 * DROP), [
		says('Rising', '$accent', when=f'{P} - at({P}, -3h) > 0.6 hPa', group='global.tend'),
		says('Falling', '$accent', when=f'at({P}, -3h) - {P} > 0.6 hPa', group='global.tend'),
		says('Steady', '$accent', group='global.tend')])
	two = {'hint': '00.00', 'precision': 2}
	return tile('pressure', rect, [
		title('Pressure', w),
		big(P, (22, 50, 190, 39.5), group='global.hero', **two), tendency,
		well((22, 104, w - 44, 116), [around(P, (8, 10, w - 60, 96), weight=0.5)], corner=16),
		*footer((('Yesterday', f'at({P}, -24h)', 22, 68, 56, two), ('Tomorrow', f'at({P}, 24h)', -22, 62, 58, two)), w),
	])


def sunlight(rect):
	_, _, w, h = rect
	graph = around(f'{L}.irradiance.irradiance', (10, 6, w - 64, 104), lo=0, kind='bar', smooth=False)
	graph['timeframe'] = {'hours': 25, 'lookback': {'hours': 25}, 'offset': {'hours': -12.5}}    # no bar cut at an end
	graph['figures'][0][f'{L}.irradiance.irradiance']['plot'].update({'width': 0.5, 'radius': 0.5})
	whole = {'hint': '000'}
	return tile('sunlight', rect, [
		title('Sunlight', w),
		big(f'{L}.irradiance.irradiance', (22, 50, 130, 39.5), hint='000', group='global.hero'),
		word('watts per square metre', (w - 22 - 210, 71, 210, CAP), align='BottomRight'),
		well((22, 104, w - 44, 116), [graph], corner=16),
		*footer((('Direct', f'{L}.irradiance.direct', 22, 40, 40, whole), ('Through cloud', f'{L}.irradiance.diffuse', -22, 92, 36, whole)), w),
	])


def cloudOrRain(rect):
	"""Cloud cover by height; while it rains, the rain instead."""
	_, _, w, h = rect
	rows = []
	for i, (name, sub, key) in enumerate((('High', 'above 20,000 ft', 'high'), ('Middle', '6,500 to 20,000 ft', 'mid'), ('Low', 'below 6,500 ft', 'low'))):
		y = 20 + i * 49
		value = switch(None, (w - 44 - 16 - 60, y - 1, 60, 13.5 * DROP), [
			{**num(f'{C}.{key}', g(0, 0, 100, 100 / DROP), align='BottomRight', **PCT), 'when': f'{C}.{key} > 0%'},
			says('clear', '$muted', group='global.clear')])
		rows += [num_name(name, (16, y + 0.5, 60, 12 * DROP)), word(sub, (16 + (66 if name == 'Middle' else 48), y + 3, 170, CAP - 1.5), group='global.sub'), value]
		if i:
			rows.append(well((16, y - 17, w - 76, 2), corner=1, depth=0.2))
	clouds = box(None, (0, 0, w, h), [
		title('Cloud cover', w, y=41),
		big(f'{C}.cover', (w - 22 - 110, 24, 110, 30), align='BottomRight', hint='000%', unit='Inline', group='global.cloud'),
		well((22, 72, w - 44, 145), rows, corner=18),
		*pair('In 6 hours', f'at({C}.cover, 6h)', 249, w, **PCT),
	])
	drops = flat(mini(PR, (10, 8, w - 64, 129), color='$info', hours=12, kind='bar', smooth=False, opacity=1, lo=0, top='4%', bottom='0%'))
	drops['timeframe'] = {'hours': 13, 'lookback': {'hours': 1}, 'offset': {'hours': -0.5}}
	wet = f'{PR} > 0.1 mm/hr or max(at({PR}, 1h), at({PR}, 2h)) > 0.1 mm/hr'
	rain = box(None, (0, 0, w, h), [
		title('Rain', w, y=41),
		big(f"to(event({PR}, 6h), 'in')", (w - 22 - 140, 24, 140, 30), '$info', hint='0.00', precision=2, align='BottomRight', group='global.cloud'),
		well((22, 72, w - 44, 145), [drops], corner=18),
		*footer((('An hour now', PR, 22, 82, 50, {'hint': '0.00', 'precision': 2, 'fmt': digits(2), 'group': 'global.rainNow'}),), w),
		word('inches this storm', (w - 22 - 150, 238, 150, CAP), align='BottomRight'),
	])
	return tile('sky', rect, [switch('cloudOrRain', g(0, 0, 100, 100), [{**rain, 'when': wet}, clouds])])


def num_name(s, rect):
	return text(s, rect, color='$text', weight='Bold', align='BottomLeft', group='global.layer', **{'format-hint': BAND, 'margins': NONE, **WGHT})


def moon(rect):
	_, _, w, h = rect
	x = 172
	return tile('moon', rect, [
		well((22, (h - 132) / 2, 132, 132), [{'type': 'moon', 'geometry': (20, 20, 92, 92), 'glow': True, 'glowStrength': 0.35, 'interval': {'minutes': 20}}],
		     corner=66, lens='dome'),
		word('Moon', (x, 66, w - x - 22, CAP)),
		{'type': 'realtime.text', 'key': 'astronomy.moon.phase', 'title': False, 'alignment': 'BottomLeft', 'geometry': (x, 88, w - x - 14, 20), 'margins': NONE,
		 'display': {'format-hint': 'Waxing gibbous', 'valueLabel': {'margins': NONE, 'color': '$accent', 'font': '$display', 'weight': 'Bold',
		                                                        'alignment': 'BottomLeft', 'font-axes': {'wght': 700, 'fallback': {'wght': 700}}}}},
		*pair_at('Lit', 'astronomy.moon.lit', x, 163, w, **PCT),
		*pair_at('Sunset', f'{L}.sunset', x, 199, w, hint='00:00', fmt='%-I:%M'),
	])


def pair_at(label, key, x, y, w, **kw):
	inner = w - x - 22
	return [word(label, (x, y - CAP, inner * 0.6, CAP)), num(key, (x + inner * 0.45, y - SMALL, inner * 0.55, SMALL), align='BottomRight', **kw)]


def unfolding(rect):
	"""The week tile as a card that grows over the row below, showing more of each day (`style: unfold`)."""
	x, y, w, h = rect
	tall = 2 * h + GAP
	# (`avg` of a percentage comes out wrong, so humidity and cloud give the day's peak)
	more = (
		('Top gust, mph', f'max({W}.speed.gust, today)', {'hint': '00'}),
		('Dew point, day average', f'avg({DEW}, today)', DEG),
		('Humidity, day high', f'max({H}, today)', PCT),
		('Cloud cover, day high', f'max({C}.cover, today)', PCT),
	)
	faces = [week(rect), week((x, y, w, tall), more=more)]
	for name, face, share in zip(('week', 'week-month'), faces, (h / tall * 100, 100)):
		face['name'] = name
		face['geometry'] = g(0, 0, 100, share)
		face['items'][-1]['name'] = 'week-well'
	return {'type': 'switch', 'name': 'weekUnfold', 'geometry': g(x / BW * 100, y / BH * 100, w / BW * 100, tall / BH * 100),
	        'style': 'unfold', 'well': 'week-well', 'anchor': 'today', 'hold': 0, 'items': faces}


def board(expand=False):
	"""The board. With `expand` the This week tile grows over the row below when clicked."""
	items = [
		now(place(0, 4, 0)), ahead(place(4, 5, 0)), rooms(place(9, 3, 0)),
		(unfolding if expand else week)(place(0, 4, 1)), wind(place(4, 2, 1)), daylight(place(6, 2, 1)), air(place(8, 2, 1)), humidity(place(10, 2, 1)),
		pressure(place(0, 3, 2)), sunlight(place(3, 3, 2)), cloudOrRain(place(6, 3, 2)), moon(place(9, 3, 2)),
	]
	return {'theme': 'ceramic', 'night': {'theme': 'ceramic-night', 'dim': 0, 'sun': [2, -6]}, 'background': '$background',
	        # `lens: true` lays glass lenses in three wells: the wind dial and the moon (domes) and the week (a pane)
	        # `view: angled` turns the board, tiles and wells showing their thickness; `edge:` flared, curved (rounded on top too) or crisp
	        'vars': {'view': 'flat', 'turn': 10, 'edge': 'flared', 'lens': expand},
	        'items': [{'type': 'group', 'name': 'board', 'view': '$view', 'turn': '$turn', 'shared': {'display': {'valueLabel': {'change-animation': 'roll'}}}, 'items': items}]}


UNFOLD_HEADER = """
The Ceramic board with a This week tile that grows: click it and the card unfolds over the row below, and more of each
day comes out from under the rim of its well, passing under a glass pane. Click again to fold it up.
Needs what Ceramic.levity needs.
"""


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
	d.add('astronomy.moon.phase', 'str', value='Waxing gibbous', title='Moon phase')
	d.add('astronomy.moon.lit', '%', value=98, title='Moon lit', digits=0)
	for (name, sfx), (t, rh, dp, battery) in zip(ROOMS, ((75, 44, 51, 90), (79, 69, 68, 96))):
		d.add(f'indoor.temperature.temperature{sfx}', 'f', d.series(lambda h, day, _, t=t: t + 1.5 * daily(h, 17), smooth=1), value=t)
		d.add(f'indoor.humidity.humidity{sfx}', '%', d.series(lambda h, day, _, rh=rh: rh + 3 * daily(h, 6), smooth=1, digits=0), value=rh, digits=0)
		d.add(f'indoor.temperature.dewpoint{sfx}', 'f', value=dp)
		d.add(f'indoor.battery.battery{sfx}', '%', value=battery, type='battery', digits=0)
	# The sun: what is left of the day in minutes, the share of it passed and its height, hour by hour.
	rise, sunset = 7 + 19 / 60, 16 + 31 / 60
	up = lambda h: rise <= h <= sunset
	d.add('astronomy.sun.remaining', 'int', d.series(lambda h, day, t: round((sunset - h) * 60) if up(h) else 0, digits=0), title='Daylight left (minutes)')
	d.add('astronomy.sun.progress', 'int', d.series(lambda h, day, t: min(100, max(0, (h - rise) / (sunset - rise) * 100)), digits=0),
	      title='Share of daylight passed')
	d.add('astronomy.sun.elevation', 'float', d.series(lambda h, day, t: 29 * math.sin((h - rise) / (sunset - rise) * math.pi) if up(h) else
	      -6 - 30 * min(1, min(abs(h - rise), abs(h - sunset), 24 - abs(h - sunset)) / 6)), title='Sun elevation (degrees)')
	# A key without a `value` is read from its series at the clock, so a render at night shows the night.
	noon = d.index_now()
	for key, at_noon in ((T, 58), ('environment.temperature.feelsLike', 53), (f'{L}.irradiance.irradiance', 497), (f'{L}.irradiance.direct', 416),
	                     (f'{L}.irradiance.diffuse', 81), (PR, 0.0), ('astronomy.sun.remaining', 211), ('astronomy.sun.progress', 62),
	                     ('astronomy.sun.elevation', 28.0)):
		entry = d.keys[key]
		entry['series'][noon] = at_noon
		del entry['value']
	# 22:00 the mockup's night: 44 degrees, feeling like 39
	d.keys[T]['series'][noon + 9], d.keys['environment.temperature.feelsLike']['series'][noon + 9] = 44.0, 39.0
	return d


HEADER = """
A board of glazed tiles with wells pressed into them, light by day and dark after dusk, one orange.

Raised tiles are live readings; wells hold history, graphs and scales; the knob on a channel is the value now.
The rooms tile falls back to one room or to tomorrow's weather, and the cloud tile turns into the rain while it rains.
Needs OpenMeteo and the built-in Astronomy plugin; the rooms are Govee sensors named bedroom and terrarium.
"""
