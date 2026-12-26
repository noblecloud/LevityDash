"""The shipped `Slabs` template: a wall of thick frosted glass slabs, lit only by what is drawn on them.

Smoked glass after dark, pale glass by day. Colour appears as light and nowhere else: green for now, amber for the sun and
heat, blue for rain and humidity. Every position is a point on the 1440x900 picture this board was designed as, stored as a
share, so it scales to any window.
"""
from kit import *

FREEZE = '2026-06-21T21:40:00'
LEVITY = 'src/LevityDash/resources/example-config/templates/dashboards/Slabs.levity'

T = 'environment.temperature.temperature'
H = 'environment.humidity.humidity'
W = 'environment.wind.speed'
ROOMS = [('Bedroom', '#bedroom'), ('Terrarium', '#terrarium')]

BW, BH = 1440, 900
NONE = {'left': 0, 'right': 0, 'top': 0, 'bottom': 0}
P = 26           # from a slab's edge to its words
B1 = 40          # the first line of words, measured to its baseline
CAPITAL = 0.70   # the height of an Urbanist capital or digit, in em
OVER = 0.012     # how far a round digit passes the line at the top and the foot

# type: a few sizes and no others
HERO, CLOCK, BIG, WORD, SMALL = 158, 186, 54, 18, 15


def slab(name, rect, items, radius=34, **kw):
	"""A slab at `rect` holding `items`, whose geometry is points from the slab's own corner."""
	x, y, w, h = rect
	out = []
	for item in items:
		gx, gy, gw, gh = item['geometry']
		out.append({**item, 'geometry': g(gx / w * 100, gy / h * 100, gw / w * 100, gh / h * 100)})
	return {'type': 'slab', 'name': name, 'radius': radius, 'geometry': g(x / BW * 100, y / BH * 100, w / BW * 100, h / BH * 100), **kw, 'items': out}


def line(x, baseline, size, width, align):
	"""The box of one line of type: as high as a capital, standing on `baseline`. `x` is the side `align` names."""
	x = {'left': x, 'right': x - width, 'center': x - width / 2}[align]
	return (x, baseline - size * CAPITAL, width, size * CAPITAL)


def figures(x, baseline, size, width, align):
	"""`line` for figures: a round digit stands a little over and under the line, and Levity fits the whole of it."""
	x, y, width, height = line(x, baseline, size, width, align)
	return x, y - OVER * size, width, height + 2 * OVER * size


SIDE = {'left': 'CenterLeft', 'right': 'CenterRight', 'center': 'Center'}


def word(s, x, baseline, size=WORD, width=160, align='left', color='$muted', weight=450, **kw):
	return text(s, line(x, baseline, size, width, align), align=SIDE[align], color=color,
	            **{'format-hint': 'H', 'font-axes': {'wght': weight}, 'weight': 'Regular', 'margins': NONE, **kw})


def title(s, **kw):
	return word(s, P, B1, color='$text', weight=500, **kw)


def num(key, x, baseline, size=WORD, width=90, align='left', color='$text', weight=500, hint='00°', precision=0, unit='Inline', **kw):
	label = {'font-axes': {'wght': weight}, 'margins': NONE, 'alignment': SIDE[align], **kw.pop('label', {})}
	box = (figures if hint[0] == '0' else line)(x, baseline, size, width, align)
	item = val(key, box, color, precision=precision, unit=unit, hint=hint, font='$display',
	           align=SIDE[align], **label)
	item['margins'] = NONE
	item['display'].update(kw)
	return item


def moment(fmt, x, baseline, size=WORD, width=300, align='left', color='$text', weight=500, hint='H', **kw):
	cell = {'format': fmt, 'format-hint': hint, 'alignment': SIDE[align], 'color': color, 'font': '$display', 'font-axes': {'wght': weight},
	        'geometry': g(0, 0, 100, 100), 'margins': NONE, **kw}
	return {'type': 'clock', 'geometry': (figures if hint[0][0] in '01' else line)(x, baseline, size, width, align), 'items': [cell]}


def outside(rect):
	_, _, w, h = rect
	return slab('outside', rect, [
		{'type': 'lamp-scale', 'key': T, 'geometry': (0, 0, w, h)},
		title('Outside'),
		num(T, P - 2, h - 62, HERO, 190, weight=350, hint='00', format='format:{value}', label={'tracking': -0.038, 'fill-gradient': {'fade': 0.74}}),
		num('environment.temperature.feelsLike', P, h - P - 1, width=190, color='$muted', weight=450, hint='H', format='format:Feels like {value}°'),
	])


def sky(rect):
	_, _, w, h = rect
	return slab('sky', rect, [
		{'type': 'sky-picture', 'geometry': (0, 0, w, h)},
		{'type': 'forecast-phrase', 'line': 'sky', 'weight': 500, 'color': '#f4f9f8', 'geometry': (P, 24, 200, 19)},
		num('environment.clouds.cover.cover', w - P, B1, width=160, align='right', color='#f4f9f8b8', weight=450, hint='H', format='format:{value}% cloud'),
		{'type': 'forecast-phrase', 'line': 'headline', 'geometry': (P - 1, h - 156.2, w - 2 * P, 38)},
		{'type': 'forecast-phrase', 'line': 'detail', 'geometry': (P, h - 118.3, w - 2 * P, 24)},
		{'type': 'rain-wave', 'geometry': (P, h - 83, w - 2 * P, 63)},
	])


def clock(rect):
	_, _, w, h = rect
	return slab('clock', rect, [
		moment('%A, %B %-d', P, B1, width=300),
		moment('Day %-j', w - P, B1, width=100, align='right', color='$muted', weight=450),
		{**moment('%-I:%M', P - 5, h - 38.5, CLOCK, 440, weight=300, hint=['0:00', '10:00'], tracking=-0.043, **{'fill-gradient': {'fade': 0.6}}), 'name': 'time'},
		moment('%p', w - P, h - 44, 32, 60, align='right', color='$muted', weight=350, hint='AM', filters=['Lower']),
		{'type': 'minute-ticks', 'geometry': (P, h - 30.5, w - 2 * P, 15)},
	])


def sun(rect):
	return slab('sun', rect, [{'type': 'sun-arc', 'geometry': (0, 0, rect[2], rect[3])}])


def wind(rect):
	_, _, w, h = rect
	return slab('wind', rect, [
		{'type': 'wind-lines', 'geometry': (0, 0, w, h)},
		num(f'{W}.speed', P - 1, B1 + 22, BIG, 150, weight=350, hint='00', unit='Baseline', unitSize='36%', **{'unit-string': ' mph'}),
		{'type': 'forecast-phrase', 'line': 'gusts', 'size': SMALL, 'geometry': (P, h - 37.3, w - P - 14, 20)},
	])


def outlook(rect):
	return slab('outlook', rect, [{'type': 'outlook', 'geometry': (0, 0, rect[2], rect[3])}])


def week(rect):
	return slab('week', rect, [{'type': 'week-range', 'geometry': (0, 0, rect[2], rect[3])}])


def ringed(name, label, rect, middle, ring, notes, **kw):
	"""A number inside its own ring of ticks, with two small notes at the left."""
	_, _, w, h = rect
	x, y = w - 69 - P - 3, h / 2
	out = [{'type': 'tick-ring', 'key': ring, 'geometry': (x - 69, y - 69, 138, 138)}, title(label, width=100),
	       num(ring, x, y + 62, align='center', hint='00%', width=60)]
	out.append(num(middle, x + 4, y + 19, BIG, 100, align='center', weight=350, hint='00°'))
	for i, (what, key) in enumerate(notes):
		base = h - P - 18 + i * 22
		out.append(num(key, P, base, SMALL, 90, color='$muted', weight=450, hint='H', format=f'format:{what} {{value}}°'))
	return slab(name, rect, out, **kw)


def rooms(left, right):
	"""Two rooms. Without that room's sensor its place takes the dew point or the cloud cover."""
	dew, cover = 'environment.temperature.dewpoint', 'environment.clouds.cover.cover'
	_, _, w, h = right
	others = [
		ringed('dewpoint', 'Dew point', left, dew, H, [('High', f'max({dew}, today)'), ('Low', f'min({dew}, today)')]),
		slab('cover', right, [
			{'type': 'tick-ring', 'key': cover, 'geometry': (w - 167, h / 2 - 69, 138, 138)}, title('Cloud', width=100),
			num(cover, w - 98, h / 2 + 14, 40, 110, align='center', weight=350, hint='000%'),
		]),
	]
	out = []
	for (name, sfx), rect, other in zip(ROOMS, (left, right), others):
		t, rh = f'indoor.temperature.temperature{sfx}', f'indoor.humidity.humidity{sfx}'
		room = ringed(name.lower(), name, rect, t, rh, [('High', f'max({t}, today)'), ('Low', f'min({t}, today)')], when=f'{rh} > 0%')
		place = room['geometry']
		room['geometry'] = other['geometry'] = g(0, 0, 100, 100)
		out.append({'type': 'switch', 'name': f'{name.lower()}Place', 'geometry': place, 'items': [room, other]})
	return out


def pressure(rect):
	_, _, w, h = rect
	return slab('pressure', rect, [
		{'type': 'tape', 'geometry': (0, h - 48, w, 32)},
		num('environment.pressure.pressure', P - 1, B1 + 20, 46, 170, weight=350, hint='00.00', precision=2, unit='Hidden'),
		word('Pressure', w - P, B1 + 4, SMALL, 100, 'right'),
		{'type': 'trend-word', 'geometry': (w - P - 100, 46.75, 100, 20)},
	])


def air(rect):
	_, _, w, h = rect
	return slab('air', rect, [
		{'type': 'tick-ring', 'key': 'environment.airQuality.index', 'max': 150, 'ticks': 56, 'length': 8, 'color': 'live', 'bead': False, 'tail': 0.35,
		 'geometry': (16, 16, w - 32, h - 32)},
		num('environment.airQuality.index', w / 2, h / 2 + 14, 40, 80, align='center', weight=350, hint='00', unit='Hidden'),
		word('Air', w / 2, h - 21, SMALL, 40, 'center'),
	], radius=67)


def board():
	wall = {'type': 'slab-wall', 'name': 'wall', 'geometry': g(0, 0, 100, 100), 'view': 'flat', 'items': [
		outside((48, 28, 259.5, 458)), sky((335.5, 28, 489.5, 458)), clock((853, 28, 547, 242)),
		sun((853, 298, 317, 188)), wind((1198, 298, 202, 188)),
		outlook((48, 514, 547, 350)), week((623, 514, 202, 350)),
		*rooms((853, 514, 259.5, 188), (1140.5, 514, 259.5, 188)),
		pressure((853, 730, 385, 134)), air((1266, 730, 134, 134)),
	]}
	return {'theme': 'slab-day', 'night': {'theme': 'slab', 'dim': 0, 'sun': [9, 3]}, 'sky': False, 'items': [wall]}


def data():
	"""The household board's made-up June days, rooms and air."""
	import household
	d = household.data()
	d.name = 'slabs'
	return d


HEADER = """
A wall of thick frosted glass slabs, smoked at night and pale by day, lit only by what is drawn on them.

`view: angled` on the wall looks at it from one side (`turn:` sets how far); `quality:` trades the glass's sharpness for speed.
Needs OpenMeteo and the built-in Astronomy plugin; the rooms are Govee sensors named bedroom and terrarium.
"""
