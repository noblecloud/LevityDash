"""The shipped `Dials` template: nine round pictures, each drawn the way its reading behaves, on frosted glass over loud shapes.

The sun is the big one and carries the clock. The ninth place shows the UV index, and gives it up while an aircraft is near.
"""
from household import A, BH, BW, C, CAP, DEG, L, P, PAD, PCT, PR, RAIN, SMALL, T, W, glyph, inch, moment, num, row, spark, tile, word, NONE
from kit import *

FREEZE = '2026-06-21T09:20:00'
LEVITY = 'src/LevityDash/resources/example-config/templates/dashboards/Dials.levity'

M, GAP = 24, 18                         # wide, so the ground shows between the tiles
SW = (BW - 2 * M - 5 * GAP) / 6         # a small tile's width; the sun is two of them and a gap
SH = (BH - 2 * M - GAP) / 2
DIAL = SW - 2 * 14                      # the picture in a small tile
GLASS = {'enabled': True, 'radius': '22px', 'weight': 0, 'corners': 'squircle',
         'glass': {'style': 'frost', 'tint': '#120a2e', 'tint-amount': 0.58, 'blur': 0.1}}
# Bright from cold to hot, so the arc has a colour at every temperature.
HEAT = {'10°F': '#a78bff', '32°F': '#5aa0ff', '46°F': '#2fd0f0', '60°F': '#3fe08a', '73°F': '#f7d92e', '86°F': '#ff9a2b', '100°F': '#ff4438'}


def glass(name, rect, items, **kw):
	return {**tile(name, rect, items, **kw), 'border': GLASS}


def face(label, style, key, facts, caption=None, under=None, line=None, **props):
	"""What a small tile holds: the reading's name, its picture, the next 24 hours as a line, and more numbers."""
	top = 40
	items = [
		word(label, (PAD, PAD, SW - 2 * PAD, CAP + 3), '$text', 'SemiBold', align='Center', group='global.name'),
		{'preset': 'dial-card', 'geometry': ((SW - DIAL) / 2, top, DIAL, DIAL),
		 'props': {'style': style, 'key': key, **({'caption': caption} if caption else {}), **props}}]
	if under:
		items.append(num(under[0], (SW * 0.3, top + DIAL * 0.655, SW * 0.4, DIAL * 0.08), hint=under[1], group='global.under', align='Center', weight='Medium', tracking=0))
	if line:
		items.append(spark(line[0], (PAD, top + DIAL + 2, SW - 2 * PAD, 74), line[1], hours=24, past=False, weight=1.1, fill=0.22))
	for i, (name, fact, kw) in enumerate(facts):
		items += row(name, fact, SH - PAD - CAP - (len(facts) - 1 - i) * 26, SW, ink='$text', **kw)
	return items


def sunTile():
	w, h = 2 * SW + GAP, BH - 2 * M
	size, top = w - 40, 46
	inner = lambda y, height, x=0.2, wide=0.6: (20 + size * x, top + size * y, size * wide, size * height)
	clock = {'hint': '00:00', 'fmt': '%-I:%M'}
	facts = (('Sunrise', f'{L}.sunrise', clock), ('Sunset', f'{L}.sunset', clock), ('High', 'environment.temperature.high', DEG),
	         ('Low', 'environment.temperature.low', DEG), ('Cloud', f'{C}.cover', PCT), ('Rain tomorrow', inch('at(environment.precipitation.daily, 1d) * 1d'), RAIN))
	half = (w - 2 * PAD - 30) / 2
	return glass('sun', (M, M, w, h), [
		{'type': 'dial', 'style': 'sun', 'geometry': (20, top, size, size)},
		moment('%A', inner(.27, .06), align='Center', group='global.day', hint='Wednesday'),
		moment('%-I:%M', inner(.36, .24, .16, .68), align='Center', group=None, hint='00:00', tracking=-0.05),
		moment('%B %-d', inner(.65, .06), align='Center', group='global.day', hint='September 00'),
		glyph('environment.condition.icon', (PAD, 566, 70, 62), '$text'),
		{'type': 'realtime.text', 'key': 'environment.condition.condition', 'title': False, 'geometry': (PAD + 88, 582, w - 2 * PAD - 88, 28), 'margins': NONE,
		 'display': {'format-hint': 'Thunderstorm', 'valueLabel': {'font': '$display', 'weight': 'SemiBold', 'color': '$text', 'alignment': 'CenterLeft', 'margins': NONE}}},
		*(part for i, (name, key, kw) in enumerate(facts)
		  for part in row(name, key, 690 + i // 2 * 58, half, ink='$text', x=PAD + 0.01 + i % 2 * (half + 30), **kw))])


def board():
	at = lambda i, j: (M + (2 + i) * (SW + GAP), M + j * (SH + GAP), SW, SH)
	small = lambda i, j, name, *args, **kw: glass(name, at(i, j), face(*args, **kw))
	ahead = lambda key, h: f'at({key}, {h}h)'
	gust, humid, cover, sunny = f'{W}.speed.gust', 'environment.humidity.humidity', f'{C}.cover', f'{L}.irradiance.irradiance'
	hpa = {'hint': '00.00', 'precision': 2}
	last = glass('last', at(3, 1), [{'type': 'switch', 'name': 'lastOne', 'hold': '20s', 'fade': '0.4s', 'geometry': (0, 0, SW, SH), 'items': [
		{'type': 'group', 'name': name, 'when': when, 'items': [{**i, 'geometry': g(*(v / d * 100 for v, d in zip(i['geometry'], (SW, SH) * 2)))} for i in items]}
		for name, when, items in (
			('overhead', 'aircraft.active > 0', face('Aircraft', 'flight', 'aircraft.1.distance', [
				('Type', 'aircraft.1.type', {'hint': '0000'}), ('Heading', 'aircraft.1.heading', {'hint': '000'}),
				('Feet up', 'aircraft.1.altitude', {'hint': '00000'}), ('Knots', 'aircraft.1.speed', {'hint': '000'})], 'miles off')),
			('cloud', f'{cover} >= 0%', face('Cloud', 'ring', cover, [
				('In 6 hours', ahead(cover, 6), PCT), ('Tomorrow', ahead(cover, 24), PCT)], range=False, color='info', min=0, max=100, hint='100%', line=(cover, '$info'))))]}])
	return {'theme': {'extends': 'default', 'fonts': {'display': 'Inter'}, 'colors': {'sun': '#ffd02e', 'water': '#3aa8ff', 'warn': '#ff9a2b', 'info': '#46d5ff', 'bad': '#ff4d6a', 'good': '#35e06a'}},
	        'background': {'shapes': 3}, 'items': [
		sunTile(),
		small(0, 0, 'temperature', 'Temperature', 'ring', T, [('Feels like', 'environment.temperature.feelsLike', DEG), ('Tomorrow', ahead(T, 24), DEG)],
		      line=(T, '$warn'), scale=HEAT, hint='00°', unit_position='Inline'),
		small(1, 0, 'rain', 'Rain today', 'rain', inch(f'sum({PR}, sofar)'), [
			('Per hour, now', PR, RAIN), ('Last 24 hours', inch(f'sum({PR}, 24h)'), RAIN)], 'inches', hint='0.0', precision=1, max=2.5, line=(PR, '$water')),
		small(2, 0, 'wind', 'Wind', 'wind', f'{W}.speed.speed', [('Gusts', gust, {}), ('Top today', f'max({gust}, today)', {})], under=(f'{W}.direction.direction', 'WWW'), line=(f'{W}.speed.speed', '$info')),
		small(3, 0, 'humidity', 'Humidity', 'level', humid, [('Dew point', 'environment.temperature.dewpoint', DEG), ('Tomorrow', ahead(humid, 24), PCT)], line=(humid, '$water'), hint='100%'),
		small(0, 1, 'pressure', 'Pressure', 'swell', P, [('3 hours ago', ahead(P, -3), hpa), ('Tomorrow', ahead(P, 24), hpa)], hint='00.00', precision=2, line=(P, '$text')),
		small(1, 1, 'air', 'Air quality', 'specks', f'{A}.index', [('PM 2.5', f'{A}.pm25', {}), ('Ozone', f'{A}.ozone', {'hint': '000'})], number_top='43%', line=(f'{A}.index', '$good')),
		small(2, 1, 'sunshine', 'Sunshine', 'rays', sunny, [('Peak today', f'max({sunny}, today)', {'hint': '000'}), ('Now, tomorrow', ahead(sunny, 24), {'hint': '000'})],
		      'W/m²', hint='000', max=800, line=(sunny, '$sun'), number_top='38%', number_height='22%'),
		last,
	]}


def data():
	"""The household board's made-up June day."""
	import household
	return household.data()


HEADER = """
Nine dials on frosted glass, each drawn the way its reading behaves: rain falls in its ring, humidity is a tank, the
pressure scale swells where the needle would be. The big one is the whole day, midnight at the bottom.

The ground is `background: shapes`; any other whole number is another arrangement. The last place shows an aircraft while
one is near (the Aircraft plugin, off by default) and the UV index the rest of the time.
Needs OpenMeteo and the built-in Astronomy plugin.
"""
