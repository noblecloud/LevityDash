"""The shipped `Household` template: a plain, dense board of tiles, light by day and black by night.

Most tiles stay put. The rooms take turns on a springy vertical slider, and two of the small tiles flip over. A band along the bottom turns through the rest, and a few tiles only exist while they matter: rain
on the way, frost, heat, a gale, a good hour to open the windows, a flat sensor battery. Those pin themselves to the
front of the band in a full colour and leave again by themselves.

Every position is written in points on a 1440x900 board and stored as shares, so it scales to any window.
"""
from kit import *

FREEZE = '2026-06-21T09:20:00'
LEVITY = 'src/LevityDash/resources/example-config/templates/dashboards/Household.levity'

T = 'environment.temperature.temperature'
P = 'environment.pressure.pressure'
PR = 'environment.precipitation.precipitation'
W = 'environment.wind'
C = 'environment.clouds.cover'
L = 'environment.light'
S = 'environment.soil'
A = 'environment.airQuality'
ICON = 'environment.condition.icon'
ROOMS = [('Bedroom', '#bedroom'), ('Terrarium', '#terrarium')]

BW, BH = 1440, 900     # the board the numbers below are written for
M, GAP, PAD = 12, 10, 16
CAP = 11               # height of a capital in a tile's title and in every small word
SMALL = 12.5           # digits read up close
BIG = 30               # digits read across the room
NONE = {'left': 0, 'right': 0, 'top': 0, 'bottom': 0}
COL = (BW - 2 * M + GAP) / 24
ROWS = {'a': (12, 290), 'b': (312, 310), 'c': (632, 256)}


def span(n):
	"""The width of a tile `n` of the 24 columns wide."""
	return n * COL - GAP


def tile(name, rect, items, fill=None, **kw):
	"""A card at `rect` holding `items`, whose geometry is points from the card's own corner."""
	x, y, w, h = rect
	out = []
	for item in items:
		item = dict(item)
		item['geometry'] = shares(item['geometry'], w, h)
		out.append(item)
	border = '$card' if fill is None else {'enabled': True, 'radius': '22px', 'weight': 0, 'fill': fill, 'corners': 'squircle'}
	return {'type': 'group', 'name': name, 'geometry': g(x / BW * 100, y / BH * 100, w / BW * 100, h / BH * 100), 'border': border,
	        'items': out, **kw}


def shares(rect, w, h):
	return rect if isinstance(rect, dict) else g(rect[0] / w * 100, rect[1] / h * 100, rect[2] / w * 100, rect[3] / h * 100)


def word(s, rect, color='$muted', weight='Medium', align='CenterLeft', group='global.word', **kw):
	"""A small word. The hint has no descender, so every word on the board is one size."""
	return text(s, rect, color=color, weight=weight, align=align, group=group, **{'format-hint': 'HEADING', **kw})


def title(s, w, color='$muted', **kw):
	return word(s, (PAD, PAD, w, CAP), color, weight='SemiBold', **kw)


def num(key, rect, color='$text', hint='00', weight='SemiBold', group='global.small', align='CenterLeft', precision=0, unit='Hidden', tracking=-0.02,
        **kw):
	item = val(key, rect, color, precision=precision, unit=unit, hint=hint, weight=weight, group=group, align=align, font='$display',
	           tracking=tracking, **kw)
	item['margins'] = NONE
	item['display']['valueLabel'].update({'alignment': align, 'margins': NONE})
	return item


def big(key, rect, color='$text', hint='00', group='global.big', **kw):
	return num(key, rect, color, hint, group=group, tracking=-0.045, **kw)


def row(label, key, y, w, color='$text', ink='$muted', x=PAD, **kw):
	"""A word at the left and its number at the right, on one line."""
	inner = w - 2 * PAD if x == PAD else w
	return [word(label, (x, y, inner * 0.62, CAP), ink),
	        num(key, (x + inner * 0.55, y - (SMALL - CAP) / 2, inner * 0.45, SMALL), color, align='CenterRight', **kw)]


def track(key, rect, lo, hi, color='$accent', pale='$rule', **kw):
	"""A thick round bar on a pale track."""
	return bar(key, rect, lo, hi, color=color, track={'weight': '100%', 'color': pale}, fill={'weight': '100%', **kw.pop('fill', {})}, **kw)


def spark(key, rect, color='$accent', hours=24, past=True, weight=0.55, **kw):
	kw = {'opacity': 1, 'fill': 0, 'top': '10%', 'bottom': '10%', **kw}
	return flat(mini(key, rect, color=color, hours=hours, past=past, weight=weight, **kw))


def flat(graph):
	"""No sun shadows: these tiles are plain paper."""
	graph['shadow'] = False
	return graph


def bars(key, rect, color='$accent', hours=24, past=False, width=0.62, hi=None, **kw):
	m = mini(key, rect, color=color, hours=hours, past=past, kind='bar', smooth=False, opacity=1, lo=0, hi=hi, top='4%', bottom='0%', **kw)
	m['figures'][0][key]['plot'].update({'width': width, 'radius': 0.5})
	return flat(m)


def arc(key, rect, lo, hi, color):
	return ring(key, rect, lo, hi, color=color, weight='14%', start=-130, end=130)


def heat(key):
	return {'scale': '$temperature', 'of': key}


def moment(fmt, rect, color='$text', weight='SemiBold', align='CenterLeft', group='global.word', offset=None, hint=None, **kw):
	"""One line of the clock: a date, a day's name, the time."""
	cell = {'format': fmt, 'alignment': align, 'color': color, 'weight': weight, 'font': '$display', 'geometry': g(0, 0, 100, 100),
	        'margins': NONE, **kw}
	if group:
		cell['matchingGroup'] = {'group': group, 'matchAll': True}
	if offset:
		cell['offset'] = offset
	if hint:
		cell['format-hint'] = hint
	return {'type': 'clock', 'geometry': rect, 'items': [cell]}


def glyph(key, rect, color='$icon'):
	return {'type': 'realtime.text', 'key': key, 'title': False, 'alignment': 'Center', 'geometry': rect, 'display': {'valueLabel': {'color': color}}}


# ------------------------------------------------------------------ the tiles that stay

def now(rect):
	_, _, w, h = rect
	return tile('now', rect, [
		moment('%A, %B %-d', (PAD, PAD, w - 2 * PAD, CAP), '$muted', hint='HEADING'),
		{'type': 'clock', 'geometry': (PAD - 2, 42, w - 2 * PAD, 62), 'items': [
			{'name': 'time', 'format': '%-I:%M', 'format-hint': '10:00', 'alignment': 'BottomLeft', 'font': '$display', 'weight': 'SemiBold', 'tracking': -0.05,
			 'color': '$text', 'margins': NONE, 'geometry': g(0, 0, 66, 100)},
			{'format': '%p', 'format-hint': 'AM', 'alignment': 'BottomRight', 'font': '$display', 'weight': 'SemiBold', 'color': '$muted', 'margins': NONE,
			 'geometry': g(80, 70, 20, 30), 'align-to': {'to': 'time', 'y': 'baseline'}}]},
		glyph(ICON, (PAD, 126, 54, 46)),
		big(T, (PAD + 64, 128, 96, 44), '$text', hint='000°', unit='Inline', group=None),
		{'type': 'realtime.text', 'key': 'environment.condition.condition', 'title': False, 'alignment': 'CenterRight',
		 'geometry': (PAD + 172, 143, w - PAD * 2 - 172, 14), 'margins': NONE,
		 'display': {'format-hint': 'Partly Cloudy', 'valueLabel': {'margins': NONE, 'color': '$text', 'font': '$display', 'weight': 'SemiBold', 'alignment': 'CenterRight'}}},
		*row('Feels like', 'environment.temperature.feelsLike', 200, w, hint='000°', unit='Inline'),
		*row('High', 'environment.temperature.high', 223, w, hint='000°', unit='Inline'),
		*row('Low', 'environment.temperature.low', 246, w, hint='000°', unit='Inline'),
	], frozen=True)


def ahead(rect, hours=36):
	"""The temperature as one thick line in its own heat colours, over the rain."""
	_, _, w, h = rect
	return tile('ahead', rect, [
		title(f'Next {hours} hours', 300),
		word('temperature, and rain in blue', (w - PAD - 300, PAD, 300, CAP), align='CenterRight'),
		{'type': 'graph', 'name': 'aheadGraph', 'geometry': (PAD - 4, 36, w - 2 * PAD + 8, h - 52), 'scrollable': False, 'shadow': False,
		 'timeframe': {'hours': hours, 'lookback': {'hours': 0}, 'offset': {'hours': 0}},
		 'indicator': {'opacity': 0},
		 'annotations': {'dayLabels': {'enabled': False}, 'lines': {'enabled': False},
		                 'hourLabels': {'alignment': 'BottomCenter', 'spacingIntervals': '3, 6', 'height': '6%', 'color': '$muted', 'font': '$display', 'weight': 'Medium'}},
		 'figures': [
			 {'figure': 'aheadRain', 'margins': {'top': '58%', 'bottom': '14%'}, 'min': 0, 'max': 0.4,
			  PR: {'plot': {'type': 'bar', 'color': '$info', 'width': 0.6, 'radius': 0.5}, 'smooth': False}},
			 {'figure': 'aheadTemperature', 'margins': {'top': '16%', 'bottom': '44%'},
			  T: {'labels': {'enabled': True, 'height': '7%', 'font': '$display', 'weight': 'SemiBold'},
			      'plot': {'type': 'plot', 'gradient': '$temperature', 'weight': 1.2, 'fill': {'opacity': 0.16, 'fade': True}}}},
		 ]},
	])


def room(name, sfx, rect):
	"""One room with a tile to itself: its temperature over its last day, then its humidity, dew point and sensor battery."""
	_, _, w, h = rect
	t, rh = f'indoor.temperature.temperature{sfx}', f'indoor.humidity.humidity{sfx}'
	third = (w - 2 * PAD) / 3
	cells = (('Lowest', f'min({t}, 24h)', DEG), ('Highest', f'max({t}, 24h)', DEG), ('Battery', f'indoor.battery.battery{sfx}', PCT),
	         ('Humidity', rh, PCT), ('Dew point', f'indoor.temperature.dewpoint{sfx}', DEG), ('An hour ago', f'at({t}, -1h)', DEG))
	return tile(f'room{name}', rect, [
		title(name, w - 2 * PAD),
		big(t, (PAD, 42, 110, BIG), **DEG), word('last 24 hours', (PAD + 110, 60, w - 2 * PAD - 110, CAP), align='CenterRight'),
		spark(t, (PAD, 88, w - 2 * PAD, 94), '$warn', weight=0.8, fill=0.14),
		*(part for i, (label, key, kw) in enumerate(cells) for part in (
			word(label, (PAD + i % 3 * third, 196 + i // 3 * 44, third - 4, CAP)),
			num(key, (PAD + i % 3 * third, 215 + i // 3 * 44, third - 4, SMALL), **kw)))],
	            when=f'{rh} > 0%')


def tomorrow(rect):
	"""What stands in the rooms' place on a board with no room sensors."""
	_, _, w, h = rect
	at = lambda key: f'at({key}, 1d)'
	each = (w - 2 * PAD) / 3
	cells = (('Rain, inches', at('environment.precipitation.daily'), {'hint': '0.00', 'precision': 2}),
	         ('Wind', f'at({W}.speed.speed, 24h)', {}), ('Cloud', f'at({C}.cover, 24h)', {'hint': '000%', 'unit': 'Inline'}))
	return tile('tomorrow', rect, [
		title('Tomorrow', w - 2 * PAD),
		big(at('environment.temperature.high'), (PAD, 42, 110, BIG), hint='000°', unit='Inline'), word('high', (PAD, 84, 110, CAP)),
		big(at('environment.temperature.low'), (w / 2, 42, 110, BIG), '$muted', hint='000°', unit='Inline'), word('low', (w / 2, 84, 110, CAP)),
		spark(T, (PAD, 112, w - 2 * PAD, 104), '$warn', hours=48, past=False, weight=0.7, fill=0.14),
		*(part for i, (label, key, kw) in enumerate(cells) for part in (
			word(label, (PAD + i * each, 236, each - 4, CAP)), num(key, (PAD + i * each, 255, each - 4, SMALL), **kw)))])


def inTurn(name, rect, faces, **kw):
	"""Tiles that share one place and trade it: each fills `rect` in its turn."""
	x, y, w, h = rect
	for face in faces:
		face['geometry'] = g(0, 0, 100, 100)
	return {'type': 'switch', 'name': name, 'geometry': g(x / BW * 100, y / BH * 100, w / BW * 100, h / BH * 100), **kw, 'items': faces}


def roomsOr(rect):
	"""The rooms one at a time on a springy vertical slider, or tomorrow's weather on a board with no room sensors."""
	anyRoom = ' or '.join(f'indoor.humidity.humidity{sfx} > 0%' for _, sfx in ROOMS)
	slider = inTurn('rooms', (0, 0, BW, BH), [room(name, sfx, rect) for name, sfx in ROOMS],
	                style='spring', direction='up', bounce=0.7, cycle='12s', **{'cycle-offset': '0s'})
	return inTurn('roomsOrTomorrow', rect, [{**slider, 'when': anyRoom}, tomorrow(rect)])


def week(rect, days=6):
	_, _, w, h = rect
	out = [title('This week', 80), word('inches', (PAD + 82, PAD, 44, CAP), '$accent-text', align='CenterRight')]
	step = (h - 44 - 8) / days
	for i in range(days):
		y = 46 + i * step + step / 2
		at = (lambda key: key) if i == 0 else (lambda key, i=i: f'at({key}, {i}d)')
		low, high = at('environment.temperature.low'), at('environment.temperature.high')
		day = word('Today', (PAD, y - CAP / 2, 52, CAP), '$text', 'SemiBold') if i == 0 else \
			moment('%a', (PAD, y - CAP / 2, 52, CAP), offset=f'{24 * i}h', hint='HEADING')
		out += [
			day,
			glyph(at(ICON) if i else f'at({ICON}, 0h)', (PAD + 50, y - 13, 30, 26)),
			num(at('environment.precipitation.daily'), (PAD + 86, y - SMALL / 2, 40, SMALL), '$accent-text', hint='0.00', precision=2,
			    align='CenterRight'),
			num(low, (PAD + 130, y - SMALL / 2, 38, SMALL), '$muted', hint='000°', unit='Inline', align='CenterRight', weight='Medium'),
			track(high, (PAD + 178, y - 4, w - 2 * PAD - 178 - 44, 8), 10, 100, fill={'from': low, 'to': high, 'gradient': '$temperature'}),
			num(high, (w - PAD - 38, y - SMALL / 2, 38, SMALL), hint='000°', unit='Inline', align='CenterRight'),
		]
	return tile('week', rect, out)


def dialBox(w, h, side=136):
	return ((w - side) / 2, 44, side, side)


def small(name, rect, label, items, note=None, **kw):
	_, _, w, h = rect
	out = [title(label, w - 2 * PAD), *items]
	return tile(name, rect, out, **kw)


def wind(rect):
	_, _, w, h = rect
	x, y, d, _ = dialBox(w, h)
	mid = y + d / 2
	return small('wind', rect, 'Wind', [
		num(f'{W}.direction.direction', (w - PAD - 60, PAD - 1, 60, SMALL), hint='WWW', align='CenterRight'),
		{'type': 'realtime.gauge', 'key': f'{W}.direction.direction', 'title': False, 'geometry': (x, y, d, d), 'display': {
			'radius': '96%', 'range': {'min': 0, 'max': 360, 'wrap': True},
			'arc': {'start-angle': 0, 'end-angle': 360, 'weight': '1%', 'color': {'color': '$rule', 'alpha': 0}},
			'major': {'interval': 90, 'length': '14%', 'width': '3px', 'color': '$text', 'labels': {'enabled': False}},
			'minor': {'interval': 10, 'length': '80%', 'width': '2.4px', 'color': '$rule'}, 'micro': {'enabled': False},
			'needle': {'type': 'triangle', 'length': '26%', 'width': '22%', 'color': '$accent'},
			'value-label': {'visible': False}, 'unit-label': {'visible': False}}},
		big(f'{W}.speed.speed', (w / 2 - 34, mid - BIG / 2 - 5, 68, BIG), align='Center'),
		word('mph', (w / 2 - 30, mid + 18, 60, CAP), align='Center'),
		*row('Gusts', f'{W}.speed.gust', 206, w),
		*row('Top today', f'max({W}.speed.gust, today)', 229, w),
		spark(f'{W}.speed.speed', (PAD, 252, w - 2 * PAD, 42), '$accent', lo=0, fill=0.12),
	])


def daylight(rect):
	"""The sun by day; the moon once it is down."""
	_, _, w, h = rect
	mid = h / 2
	common = [*row('Sunrise', f'{L}.sunrise', 252, w, hint='00:00', fmt='%-I:%M'), *row('Sunset', f'{L}.sunset', 275, w, hint='00:00', fmt='%-I:%M')]
	sunny = [
		big('astronomy.sun.remaining', (PAD, 42, w - 2 * PAD, BIG - 4), hint='00h 00m', fmt='duration', group=None),
		word('of light left', (PAD, 80, w - 2 * PAD, CAP)),
		{'type': 'mini-graph', 'geometry': (PAD, 106, w - 2 * PAD, 124),
		 'timeframe': {'hours': 24, 'lookback': {'hours': 24}, 'offset': {'hours': -12}},
		 'annotations': {'dayLabels': {'enabled': False}, 'hourLabels': {'enabled': False}, 'lines': {'enabled': False}},
		 'indicator': {'color': {'color': '$muted', 'alpha': 0.5}, 'weight': '1px'}, 'shadow': False,
		 'figures': [{'figure': 'sunHeight', 'margins': {'top': '6%', 'bottom': '6%'},
		              'rule': {'at': 0, 'color': '$faint', 'opacity': 0.6, 'weight': 0.4},
		              'astronomy.sun.altitude': {'series': 'sun-altitude', 'plot': {'type': 'plot', 'color': '$sun', 'weight': 0.8}}}]},
		*common]
	dark = [{'type': 'moon', 'geometry': (w / 2 - 62, 62, 124, 124), 'glow': False, 'interval': {'minutes': 20}}, *common]
	faces = [{'type': 'group', 'geometry': g(0, 0, 100, 100), 'when': 'astronomy.sun.remaining > 0',
	          'items': [{**i, 'geometry': shares(i['geometry'], w, h)} for i in [title('Daylight', w - 2 * PAD), *sunny]]},
	         {'type': 'group', 'geometry': g(0, 0, 100, 100),
	          'items': [{**i, 'geometry': shares(i['geometry'], w, h)} for i in [title('Moon', w - 2 * PAD), *dark]]}]
	return tile('daylight', rect, [{'type': 'switch', 'name': 'sunOrMoon', 'fade': '0.6s', 'geometry': g(0, 0, 100, 100), 'items': faces}])


def humidity(rect):
	_, _, w, h = rect
	x, y, d, _ = dialBox(w, h)
	H = 'environment.humidity.humidity'
	return small('humidity', rect, 'Humidity', [
		arc(H, (x, y, d, d), 0, 100, '$series-6'),
		big(H, (w / 2 - 42, y + d / 2 - BIG / 2 - 2, 84, BIG), hint='00%', unit='Inline', align='Center', group='global.dial'),
		*row('Dew point', 'environment.temperature.dewpoint', 206, w, hint='000°', unit='Inline'),
		*row('In 6 hours', f'at({H}, 6h)', 229, w, hint='000%', unit='Inline'),
		spark(H, (PAD, 252, w - 2 * PAD, 42), '$series-6', fill=0.12),
	])


def dewpoint(rect):
	"""The back of the humidity tile: how the air feels."""
	_, _, w, h = rect
	D = 'environment.temperature.dewpoint'
	feel = lambda s, when=None: {**text(s, g(0, 0, 100, 100), color='$text', weight='SemiBold', font='$display', group='global.word', **{'format-hint': 'HEADING'}),
	                             **({'when': when} if when else {})}
	return small('dewpoint', rect, 'Dew point', [
		big(D, (PAD, 42, w - 2 * PAD, BIG - 4), group=None, **DEG),
		{'type': 'switch', 'name': 'feel', 'geometry': (PAD, 80, w - 2 * PAD, CAP), 'items': [
			feel('Muggy', f'{D} > 68°F'), feel('Sticky', f'{D} > 60°F'), feel('Comfortable', f'{D} > 40°F'), feel('Dry')]},
		spark(D, (PAD, 106, w - 2 * PAD, 124), '$series-6', hours=24, weight=0.7, fill=0.14),
		*row('Yesterday', f'at({D}, -24h)', 252, w, **DEG),
		*row('Tomorrow', f'at({D}, 24h)', 275, w, **DEG),
	])


def pressure(rect):
	_, _, w, h = rect
	word_ = lambda s, when=None: {**text(s, g(0, 0, 100, 100), color='$text', weight='SemiBold', font='$display', group='global.word', **{'format-hint': 'HEADING'}),
	                              **({'when': when} if when else {})}
	return small('pressure', rect, 'Pressure', [
		big(P, (PAD, 42, w - 2 * PAD, BIG - 4), hint='00.00', precision=2, group=None),
		{'type': 'switch', 'name': 'tendency', 'geometry': (PAD, 80, w - 2 * PAD, CAP), 'items': [
			word_('Rising', f'{P} - at({P}, -3h) > 0.6 hPa'), word_('Falling', f'at({P}, -3h) - {P} > 0.6 hPa'), word_('Steady')]},
		spark(P, (PAD, 106, w - 2 * PAD, 124), '$series-4', hours=24, weight=0.7, fill=0.14),
		*row('Yesterday', f'at({P}, -24h)', 252, w, hint='00.00', precision=2),
		*row('Tomorrow', f'at({P}, 24h)', 275, w, hint='00.00', precision=2),
	])


def air(rect):
	_, _, w, h = rect
	x, y, d, _ = dialBox(w, h)
	mark = arc(f'{A}.index', (x, y, d, d), 0, 200, '$text')
	del mark['display']['fill']
	mark['display']['zones'] = [{'to': 50, 'color': '$good'}, {'from': 50, 'to': 100, 'color': '$warn'}, {'from': 100, 'color': '$bad'}]
	mark['display']['needle'] = {'type': 'dot', 'width': '11%', 'length': '11%', 'color': '$text', 'halo': '4%', 'halo-color': '$surface'}
	return small('air', rect, 'Air quality', [
		mark,
		big(f'{A}.index', (w / 2 - 42, y + d / 2 - BIG / 2 - 2, 84, BIG), hint='000', align='Center', group='global.dial'),
		*row('In 6 hours', f'at({A}.index, 6h)', 206, w, hint='000'),
		*row('Tomorrow', f'at({A}.index, 24h)', 229, w, hint='000'),
		spark(f'{A}.index', (PAD, 252, w - 2 * PAD, 42), '$good', past=False, fill=0.12),
	])


def dust(rect):
	"""The back of the air tile: what is in it, each on a bar that is full at the level health agencies call too much for a day."""
	_, _, w, h = rect
	out = []
	for i, (label, key, limit) in enumerate((('Fine dust', 'pm25', 35), ('Dust', 'pm10', 150), ('Ozone', 'ozone', 140))):
		y = 48 + i * 60
		out += [*row(label, f'{A}.{key}', y, w, hint='000'), track(f'{A}.{key}', (PAD, y + 21, w - 2 * PAD, 8), 0, limit, '$good')]
	return small('dust', rect, 'In the air', [
		*out,
		word('micrograms a', (PAD, 252, w - 2 * PAD, CAP)), word('cubic metre', (PAD, 271, w - 2 * PAD, CAP))])


def sky(rect):
	_, _, w, h = rect
	out = [big(f'{C}.cover', (PAD, 42, w - 2 * PAD, BIG), hint='000%', unit='Inline')]
	for i, (name, key) in enumerate((('High', 'high'), ('Middle', 'mid'), ('Low', 'low'))):
		y = 100 + i * 42
		out += [*row(name, f'{C}.{key}', y, w, hint='000%', unit='Inline'), track(f'{C}.{key}', (PAD, y + 19, w - 2 * PAD, 8), 0, 100, '$icon')]
	out += [*row('In 6 hours', f'at({C}.cover, 6h)', 229, w, hint='000%', unit='Inline'),
	        spark(f'{C}.cover', (PAD, 252, w - 2 * PAD, 42), '$icon', hours=24, past=False, lo=0, hi=1, fill=0.2)]
	return small('sky', rect, 'Cloud', out)


def flip(name, rect, front, back, offset):
	"""A tile with two sides that turns over like a flap clock. `offset` keeps two of them from turning together."""
	return inTurn(name, rect, [front(rect), back(rect)], style='flap', direction='down', cycle='12s', **{'cycle-offset': f'{offset}s'})


# ------------------------------------------------------------------ the band

CW, CH = span(6), ROWS['c'][1]


def slot(name, label, items, note=None, fill=None, ink='$muted', **kw):
	"""A card of the band, which gives it its place."""
	out = [title(label, CW - 2 * PAD, ink), *items]
	card = tile(name, (0, 0, CW, CH), out, fill=fill, **kw)
	del card['geometry']
	return card


def columns(entries, y, ink='$muted', color='$text', n=None):
	"""Small readings side by side: a word over its number."""
	each = (CW - 2 * PAD) / (n or len(entries))
	out = []
	for i, (label, key, kw) in enumerate(entries):
		x = PAD + i * each
		out += [word(label, (x, y, each - 6, CAP), ink), num(key, (x, y + 19, each - 6, SMALL), color, **kw)]
	return out


def inch(expression):
	return f"to({expression}, 'in')"


RAIN = {'hint': '0.00', 'precision': 2}
DEG = {'hint': '000°', 'unit': 'Inline'}
PCT = {'hint': '000%', 'unit': 'Inline'}
# The next hours of a key. A window looks back, so what is still to come is read hour by hour.
coming = lambda fn, key, hours: f"{fn}({', '.join(f'at({key}, {h}h)' for h in hours)})"
WET = f'{PR} > 0.1 mm/hr or {coming("max", PR, (1, 2))} > 0.1 mm/hr'
LOWEST, GUSTIEST = coming('min', T, (1, 3, 6, 9, 12, 15, 18)), coming('max', f'{W}.speed.gust', (1, 2, 3, 4, 6))
FREEZE_SOON = f'{T} > 32°F and {LOWEST} <= 32°F'
FLAT = ' or '.join(f'indoor.battery.battery{sfx} < 15%' for _, sfx in ROOMS)
IN = f'indoor.temperature.temperature{ROOMS[0][1]}'
OPEN = f'{T} > 60°F and {T} < 76°F and {IN} > 70°F and {IN} > {T} and {PR} < 0.1 mm/hr and {W}.speed.gust < 20 mph'
DRYING = (f'astronomy.sun.elevation > 0 and environment.humidity.humidity < 60% and {T} > 45°F and {PR} < 0.1 mm/hr '
          f'and {coming("max", PR, (1, 2, 3, 4, 5, 6))} < 0.1 mm/hr')
INK = '$alert-ink'


def alert(name, label, fill, headline, items, when):
	"""A tile in full colour that exists only while `when` holds, and pins itself to the front of the band."""
	return slot(name, label, [*headline, *items], fill=fill, ink=INK, sticky=when, when=when)


def alerts():
	inner = CW - 2 * PAD
	yield alert('rainSoon', 'Rain', '$alert-rain', [
		big(inch(f'event({PR}, 6h)'), (PAD, 42, 120, BIG), INK, **RAIN),
		word('inches this storm', (PAD + 118, 60, inner - 118, CAP), INK, align='CenterRight'),
	], [bars(PR, (PAD, 88, inner, 84), INK, hours=12),
	    word('now', (PAD, 178, 80, CAP), INK), word('in 12 hours', (PAD + inner - 120, 178, 120, CAP), INK, align='CenterRight'),
	    *columns([('An hour now', PR, RAIN), ('In 3 hours', f'at({PR}, 3h)', RAIN), ('Whole day', inch(f'sum({PR}, today)'), RAIN)], 206, INK, INK)], WET)
	yield alert('frost', 'Frost tonight', '$alert-cold', [
		big(LOWEST, (PAD, 42, 120, BIG), INK, **DEG),
		word('lowest in 18 hours', (PAD + 118, 60, inner - 118, CAP), INK, align='CenterRight'),
	], [spark(T, (PAD, 88, inner, 84), INK, hours=18, past=False, weight=0.8, fill=0.2),
	    word('now', (PAD, 178, 80, CAP), INK), word('in 18 hours', (PAD + inner - 120, 178, 120, CAP), INK, align='CenterRight'),
	    *columns([('Now', T, DEG), ('In 6 hours', f'at({T}, 6h)', DEG), ('Wind', f'{W}.speed.speed', {})], 206, INK, INK)], FREEZE_SOON)
	yield alert('heat', 'Heat', '$alert-hot', [
		big('environment.temperature.feelsLike', (PAD, 42, 120, BIG), INK, **DEG),
		word('feels like', (PAD + 118, 60, inner - 118, CAP), INK, align='CenterRight'),
	], [spark('environment.temperature.feelsLike', (PAD, 88, inner, 84), INK, hours=12, past=False, weight=0.8, fill=0.2),
	    word('now', (PAD, 178, 80, CAP), INK), word('in 12 hours', (PAD + inner - 120, 178, 120, CAP), INK, align='CenterRight'),
	    *columns([('Shade', T, DEG), ('High today', 'environment.temperature.high', DEG), ('Humidity', 'environment.humidity.humidity', PCT)], 206, INK, INK)],
	            'environment.temperature.feelsLike > 95°F')
	yield alert('gale', 'Strong wind', '$alert-wind', [
		big(GUSTIEST, (PAD, 42, 84, BIG), INK, hint='00'),
		word('mph gusts to come', (PAD + 84, 60, inner - 84, CAP), INK, align='CenterRight'),
	], [bars(f'{W}.speed.gust', (PAD, 88, inner, 84), INK, hours=12),
	    word('now', (PAD, 178, 80, CAP), INK), word('in 12 hours', (PAD + inner - 120, 178, 120, CAP), INK, align='CenterRight'),
	    *columns([('Gusts now', f'{W}.speed.gust', {}), ('Wind now', f'{W}.speed.speed', {}), ('From', f'{W}.direction.direction', {'hint': 'WWW'})], 206, INK, INK)],
	            f'max({W}.speed.gust, {GUSTIEST}) > 35 mph')


def radar():
	"""The rain round the house, beside the rain tile. The map takes its place from `[Location]` in the config."""
	return tileless('radar', 'Rain radar', {'type': 'map', 'name': 'radarMap', 'layer': 'radar', 'scheme': 'darksky', 'zoom': 7, 'borders': 1.6,
	                                        'legend': False, 'place': False, 'radius': '6%', 'hide-when-clear': True,
	                                        'geometry': (PAD, 40, CW - 2 * PAD, CH - 40 - PAD)}, sticky=WET)


def tileless(name, label, item, **kw):
	return slot(name, label, [item], **kw)


def cards():
	inner = CW - 2 * PAD
	yield from alerts()
	yield radar()
	yield slot('windows', 'Open the windows', [
		big(T, (PAD, 42, 110, BIG), '$good', **DEG), word('outside', (PAD, 84, 110, CAP)),
		big(IN, (PAD + inner / 2, 42, 110, BIG), **DEG), word('inside', (PAD + inner / 2, 84, 110, CAP)),
		spark(T, (PAD, 110, inner, 84), '$good', hours=12, past=False, weight=0.8, fill=0.14),
		*columns([('In 3 hours', f'at({T}, 3h)', DEG), ('In 6 hours', f'at({T}, 6h)', DEG), ('Humidity', 'environment.humidity.humidity', PCT)], 206)], when=OPEN)
	yield slot('battery', 'Sensor battery', [
		*(part for i, (name, sfx) in enumerate(ROOMS) for part in (
			*row(name, f'indoor.battery.battery{sfx}', 60 + i * 62, CW, **PCT),
			{**track(f'indoor.battery.battery{sfx}', (PAD, 82 + i * 62, inner, 12), 0, 100),
			 'display': {'range': {'min': 0, 'max': 100}, 'track': {'weight': '100%', 'color': '$rule'}, 'fill': {'weight': '100%', 'color': 'zone'},
			             'zones': [{'to': 15, 'color': '$bad', 'opacity': 0}, {'from': 15, 'to': 40, 'color': '$warn', 'opacity': 0},
			                       {'from': 40, 'color': '$good', 'opacity': 0}], 'value-label': {'visible': False}}})),
		word('One of these needs new cells.', (PAD, 206, inner, CAP), '$text', 'SemiBold')], when=FLAT, sticky=FLAT)
	yield slot('rainTotals', 'Rain so far', [
		big(inch(f'sum({PR}, 24h)'), (PAD, 42, 120, BIG), '$accent-text', **RAIN),
		word('inches in 24 hours', (PAD + 118, 60, inner - 118, CAP), align='CenterRight'),
		bars(PR, (PAD, 88, inner, 100), '$accent', hours=24, past=True),
		*columns([('Today', inch(f'sum({PR}, sofar)'), RAIN), ('Last storm', inch(f'event({PR}, 6h)'), RAIN), ('Tomorrow', "to(at(environment.precipitation.daily, 1d) * 1d, 'in')", RAIN)], 206)],
	           when=f'max({PR}, 24h) > 0.05 mm/hr')
	yield slot('compare', 'Yesterday and today', [
		big(f'{T} - at({T}, -24h)', (PAD, 42, 110, BIG), hint='-00°', unit='Inline'),
		word('degrees since yesterday', (PAD + 100, 60, inner - 100, CAP), align='CenterRight'),
		spark(T, (PAD, 88, inner, 100), '$warn', hours=48, past=True, weight=0.7, fill=0.14),
		*columns([('Yesterday', f'max({T}, yesterday)', DEG), ('Today', 'environment.temperature.high', DEG), ('Tomorrow', 'at(environment.temperature.high, 1d)', DEG)], 206)])
	yield slot('sunlight', 'Sunlight', [
		big(f'{L}.irradiance.irradiance', (PAD, 42, 96, BIG), hint='000'),
		word('watts a square metre', (PAD + 100, 60, inner - 100, CAP), align='CenterRight'),
		bars(f'{L}.irradiance.irradiance', (PAD, 88, inner, 100), '$sun', hours=24, past=False, hi=900),
		*columns([('Direct', f'{L}.irradiance.direct', {'hint': '000'}), ('Through cloud', f'{L}.irradiance.diffuse', {'hint': '000'}),
		          ('Best today', f'max({L}.irradiance.irradiance, today)', {'hint': '000'})], 206)], when='astronomy.sun.elevation > 0')
	yield slot('washing', 'Good day to dry washing', [
		big('environment.humidity.humidity', (PAD, 42, 110, BIG), '$good', **PCT), word('humidity', (PAD + 100, 60, inner - 100, CAP), align='CenterRight'),
		spark(f'{W}.speed.speed', (PAD, 88, inner, 84), '$accent', hours=12, past=False, weight=0.8, lo=0, fill=0.14),
		word('wind now', (PAD, 178, 100, CAP)), word('in 12 hours', (PAD + inner - 120, 178, 120, CAP), align='CenterRight'),
		*columns([('Wind', f'{W}.speed.speed', {}), ('Outside', T, DEG), ('In 6 hours', f'at({T}, 6h)', DEG)], 206)], when=DRYING)
	yield moonCard()
	depth = (('Surface', 'temperature', 'moisture'), ('6 cm', '6cm', '3-9cm'), ('18 cm', '18cm', '9-27cm'), ('54 cm', '54cm', '27-81cm'))
	yield slot('soil', 'Soil', [
		*(part for i, (name, t, m) in enumerate(depth) for part in (
			word(name, (PAD, 52 + i * 50, 70, CAP), '$text', 'SemiBold'),
			num(f'{S}.temperature.{t}', (PAD + 72, 51 + i * 50, 48, SMALL), **DEG),
			track(f'{S}.moisture.{m}', (PAD + 134, 53 + i * 50, inner - 134 - 50, 9), 0, 50),
			num(f'{S}.moisture.{m}', (PAD + inner - 44, 51 + i * 50, 44, SMALL), '$accent-text', align='CenterRight', **PCT)))], when=f'{S}.moisture.3-9cm > 0%')
	yield slot('windDay', 'Wind, last day', [
		{'type': 'polar', 'name': 'rose', 'plot': 'rose', 'direction': f'{W}.direction.direction', 'speed': f'{W}.speed.speed', 'window': '24h',
		 'legend': False, 'rings': 3, 'compass': 4, 'gradient': 'WindSpeedGradient', 'geometry': (CW - PAD - 196, 34, 196, 206)},
		big(f'max({W}.speed.gust, 24h)', (PAD, 42, 84, BIG)), word('mph top gust', (PAD, 84, 110, CAP)),
		word('Average', (PAD, 120, 100, CAP)), num(f'avg({W}.speed.speed, 24h)', (PAD, 139, 90, SMALL)),
		word('In 6 hours', (PAD, 163, 100, CAP)), num(f'at({W}.speed.speed, 6h)', (PAD, 182, 90, SMALL)),
		word('Tomorrow', (PAD, 206, 100, CAP)), num(f'at({W}.speed.speed, 24h)', (PAD, 225, 90, SMALL))], when=f'max({W}.speed.gust, 24h) > 0')


def moonCard():
	inner = CW - 2 * PAD
	return slot('moonCard', 'Moon', [
		{'type': 'moon', 'geometry': (PAD + 14, 62, 140, 140), 'glow': False, 'interval': {'minutes': 20}},
		*(part for i, (label, key, kw) in enumerate((
			('Sunset', f'{L}.sunset', {'hint': '00:00', 'fmt': '%-I:%M'}), ('Cloud then', f'at({C}.cover, 6h)', PCT), ('Low tonight', LOWEST, DEG)))
		  for part in (word(label, (PAD + 200, 62 + i * 52, inner - 200, CAP)), num(key, (PAD + 200, 81 + i * 52, inner - 200, SMALL), **kw)))],
		when='astronomy.sun.elevation > 0')


def board():
	(ya, ha), (yb, hb), (yc, hc) = ROWS['a'], ROWS['b'], ROWS['c']
	at = lambda col, n, row: (M + col * COL, ROWS[row][0], span(n), ROWS[row][1])
	items = [
		now(at(0, 6, 'a')), ahead(at(6, 12, 'a')), roomsOr(at(18, 6, 'a')),
		week(at(0, 6, 'b')), wind(at(6, 3, 'b')), daylight(at(9, 3, 'b')), flip('humid', at(12, 3, 'b'), humidity, dewpoint, 4), pressure(at(15, 3, 'b')),
		flip('breath', at(18, 3, 'b'), air, dust, 8), sky(at(21, 3, 'b')),
		{'type': 'band', 'name': 'cards', 'mode': 'step', 'visible': 4, 'gap': f'{GAP / (BW - 2 * M) * 100:.3f}%', 'dwell': '14s', 'transition': '900ms', 'direction': 'right',
		 'step': 1, 'sticky-slot': 'first', 'geometry': g(M / BW * 100, yc / BH * 100, (BW - 2 * M) / BW * 100, hc / BH * 100), 'items': list(cards())},
	]
	return {'theme': 'household', 'night': {'theme': 'household-night', 'dim': 0, 'sun': [2, -6]}, 'background': '$background',
	        'items': [{'type': 'group', 'name': 'board', 'shared': {'display': {'valueLabel': {'change-animation': 'roll'}}}, 'items': items}]}


def data():
	"""The default board's made-up June day, with a bedroom and a terrarium and the air."""
	import default
	d = default.data([(n.upper(), sfx, '$good') for n, sfx in ROOMS], 'household')
	d.add(f'{A}.index', 'int', d.series(lambda h, day, t: 38 + 9 * daily(h, 17), digits=0))
	for key, v in (('pm25', 8), ('pm10', 14), ('ozone', 61)):
		d.add(f'{A}.{key}', 'ug/m^3', d.series(lambda h, day, t, v=v: v * (1 + 0.2 * daily(h, 16)), digits=0))
	for key, v in (('high', 74), ('low', 58)):
		d.keys[f'environment.temperature.{key}']['series'] = [v + (i // 24 * 3) % 7 for i in range(d.n)]
	d.add('environment.precipitation.daily', ['in', 'day'], [0.0, 1.1, 0.0, 0.2, 0.0][0:1] * 24 + [1.1] * 24 + [0.0] * 24 + [0.2] * 24 + [0.0] * 24, type='precipitationDaily', digits=2)
	return d


HEADER = """
A household board: plain tiles, light by day and black after dark, for a screen everybody walks past.

The clock, the next hours, the week, two rooms and the dials stay put. The band along the bottom turns through the rest.
Rain on the way, frost, heat, a gale and a flat sensor battery bring their own tile: it pins to the front of the band in
full colour while it matters and leaves by itself. The daylight tile turns into the moon after sunset.
Needs OpenMeteo and the built-in Astronomy plugin; the rooms are Govee sensors named bedroom and terrarium.
"""
