"""The shipped `HouseholdSpotlight` template: the household tiles with one of them big and the rest small beside it.

Six subjects take turns in the big place, each with a full layout there and a simpler one while it waits. Rain takes the
big place by itself and keeps it until it has passed. The clock and the week stay put, and so does the band below.
"""
from household import *

LEVITY = 'src/LevityDash/resources/example-config/templates/dashboards/HouseholdSpotlight.levity'

SW, SH = span(18), 610                 # the whole spotlight
FW, FH = span(12), SH                  # the big tile
TW, TH = span(6), (SH - 3 * GAP) / 4   # a small one, when four of them wait
INNER = FW - 2 * PAD


def face(size, name, label, items, fill=None, ink='$muted'):
	w, h = (FW, FH) if size == 'big' else (TW, TH)
	card = tile(size, (0, 0, w, h), [title(label, w - 2 * PAD, ink), *items], fill=fill)
	del card['geometry']
	return card


def subject(name, label, big_, small_, fill=None, ink='$muted', **kw):
	return {'type': 'group', 'name': name, **kw, 'items': [face('big', name, label, big_, fill, ink), face('small', name, label, small_, fill, ink)]}


def cells(entries, y, x=PAD, w=INNER, ink='$muted', color='$text', n=None):
	"""Small readings side by side: a word over its number."""
	each = w / (n or len(entries))
	return [part for i, (label, key, kw) in enumerate(entries) for part in (
		word(label, (x + i * each, y, each - 6, CAP), ink), num(key, (x + i * each, y + 19, each - 6, SMALL), color, **kw))]


def glance(number, note, picture, ink='$muted'):
	"""What a tile says while it waits: one number, a word under it, and a small picture at the right."""
	return [number, word(note, (PAD, TH - PAD - CAP, TW * 0.5, CAP), ink), *([picture] if picture else [])]


PIC = (TW * 0.5, 40, TW * 0.5 - PAD, TH - 40 - PAD)
NUM = (PAD, 46, TW * 0.5 - PAD, BIG)


def forecast():
	graph = ahead((0, 0, FW, FH - 96))['items'][2]
	graph = {**graph, 'geometry': (PAD - 4, 40, INNER + 8, FH - 142)}
	at = lambda key, d: f'at({key}, {d}d)'
	return subject('forecast', 'Next 36 hours', [
		word('temperature, and rain in blue', (FW - PAD - 300, PAD, 300, CAP), align='CenterRight'), graph,
		*cells([('High today', 'environment.temperature.high', DEG), ('Low today', 'environment.temperature.low', DEG),
		        ('High tomorrow', at('environment.temperature.high', 1), DEG), ('Low tomorrow', at('environment.temperature.low', 1), DEG),
		        ('Rain tomorrow', at('environment.precipitation.daily', 1), {'hint': '0.00 in', 'precision': 2})], FH - 78)],
	               glance(big(T, NUM, **DEG), 'outside now', spark(T, PIC, '$warn', hours=36, past=False, weight=0.8, fill=0.14)))


def indoors():
	half = INNER / 2 + PAD / 2
	big_, small_ = [], []
	for i, (name, sfx) in enumerate(ROOMS):
		t, rh = f'indoor.temperature.temperature{sfx}', f'indoor.humidity.humidity{sfx}'
		x, w = PAD + i * half, INNER / 2 - PAD / 2
		big_ += [
			word(name, (x, 52, w, CAP), '$text', 'SemiBold'), big(t, (x, 76, 110, BIG), **DEG),
			word('last 24 hours', (x + 110, 94, w - 110, CAP), align='CenterRight'),
			spark(t, (x, 124, w, 180), '$warn', weight=0.8, fill=0.14),
			word('humidity', (x, 322, w, CAP)), num(rh, (x, 321, w, SMALL), align='CenterRight', **PCT),
			spark(rh, (x, 344, w, 96), '$series-6', weight=0.6, fill=0.12),
			*cells([('Lowest', f'min({t}, 24h)', DEG), ('Highest', f'max({t}, 24h)', DEG), ('An hour ago', f'at({t}, -1h)', DEG)], 470, x, w),
			*cells([('Dew point', f'indoor.temperature.dewpoint{sfx}', DEG), ('Battery', f'indoor.battery.battery{sfx}', PCT)], 532, x, w, n=3)]
		small_ += [big(t, (PAD + i * TW * 0.5, 46, 110, BIG), **DEG), word(name, (PAD + i * TW * 0.5, TH - PAD - CAP, TW * 0.5 - PAD, CAP))]
	return subject('indoors', 'Rooms', big_, small_, when=' or '.join(f'indoor.humidity.humidity{sfx} > 0%' for _, sfx in ROOMS))


def blowing():
	speed, gust, way = f'{W}.speed.speed', f'{W}.speed.gust', f'{W}.direction.direction'
	left = 250
	return subject('blowing', 'Wind', [
		big(speed, (PAD, 46, 84, BIG)), word('mph', (PAD, 88, 84, CAP)),
		num(way, (PAD + 110, 46 + BIG - SMALL, 80, SMALL), hint='WWW'), word('from', (PAD + 110, 88, 80, CAP)),
		*(part for i, (label, key) in enumerate((('Gusts', gust), ('Top today', f'max({gust}, today)'), ('Average, 24 hours', f'avg({speed}, 24h)'),
		                                         ('In 6 hours', f'at({speed}, 6h)'), ('Tomorrow', f'at({speed}, 24h)')))
		  for part in row(label, key, 146 + i * 34, left, x=PAD)),
		{'type': 'polar', 'name': 'bigRose', 'plot': 'rose', 'direction': way, 'speed': speed, 'window': '24h', 'legend': False, 'rings': 3,
		 'compass': 8, 'gradient': 'WindSpeedGradient', 'geometry': (PAD + left + 40, 40, INNER - left - 40, 370)},
		word('gusts, next 24 hours', (PAD, 430, INNER, CAP)),
		bars(gust, (PAD, 452, INNER, 112), '$accent', hours=24), word('now', (PAD, 576, 80, CAP)),
		word('in 24 hours', (PAD + INNER - 120, 576, 120, CAP), align='CenterRight')],
	               glance(big(speed, NUM), 'mph', spark(speed, PIC, '$accent', lo=0, weight=0.8, fill=0.14)), when=f'{speed} >= 0 mph')


def breathing():
	side = 250
	dial = air((0, 0, side + 2 * PAD, 310))['items'][1]
	dial = {**dial, 'geometry': (PAD, 50, side, side)}
	x, w = PAD + side + 50, INNER - side - 50
	return subject('breathing', 'Air quality', [
		dial, big(f'{A}.index', (PAD + side / 2 - 50, 50 + side / 2 - BIG / 2, 100, BIG), hint='000', align='Center'),
		*(part for i, (label, key, limit) in enumerate((('Fine dust', 'pm25', 35), ('Dust', 'pm10', 150), ('Ozone', 'ozone', 140))) for part in (
			*row(label, f'{A}.{key}', 78 + i * 62, w, hint='000', x=x), track(f'{A}.{key}', (x, 100 + i * 62, w, 10), 0, limit, '$good'))),
		word('micrograms a cubic metre', (x, 268, w, CAP)),
		word('index, last 24 hours', (PAD, 340, INNER, CAP)), spark(f'{A}.index', (PAD, 362, INNER, 144), '$good', weight=0.8, fill=0.14),
		*cells([('In 6 hours', f'at({A}.index, 6h)', {'hint': '000'}), ('Tomorrow', f'at({A}.index, 24h)', {'hint': '000'}),
		        ('Humidity', 'environment.humidity.humidity', PCT), ('Dew point', 'environment.temperature.dewpoint', DEG)], FH - 78)],
	               glance(big(f'{A}.index', NUM, hint='000'), 'index', spark(f'{A}.index', PIC, '$good', weight=0.8, fill=0.14)), when=f'{A}.index > 0')


def sunny():
	hour = {'hint': '00:00', 'fmt': '%-I:%M'}
	curve = {'type': 'mini-graph', 'timeframe': {'hours': 24, 'lookback': {'hours': 24}, 'offset': {'hours': -12}}, 'shadow': False,
	         'annotations': {'dayLabels': {'enabled': False}, 'hourLabels': {'enabled': False}, 'lines': {'enabled': False}},
	         'indicator': {'color': {'color': '$muted', 'alpha': 0.5}, 'weight': '1px'},
	         'figures': [{'figure': 'bigSun', 'margins': {'top': '6%', 'bottom': '6%'}, 'rule': {'at': 0, 'color': '$faint', 'opacity': 0.6, 'weight': 0.4},
	                      'astronomy.sun.altitude': {'series': 'sun-altitude', 'plot': {'type': 'plot', 'color': '$sun', 'weight': 1}}}]}
	small_ = {**curve, 'figures': [{**curve['figures'][0], 'figure': 'smallSun'}], 'geometry': PIC}
	irr = f'{L}.irradiance.irradiance'
	return subject('sunny', 'Daylight', [
		big('astronomy.sun.remaining', (PAD, 46, 220, BIG), hint='00h 00m', fmt='duration'), word('of light left', (PAD, 88, 220, CAP)),
		{**curve, 'geometry': (PAD, 116, INNER, 210)},
		word('sunlight, next 24 hours', (PAD, 350, INNER, CAP)), bars(irr, (PAD, 372, INNER, 134), '$sun', hours=24, hi=900),
		*cells([('Sunrise', f'{L}.sunrise', hour), ('Sunset', f'{L}.sunset', hour), ('Watts a sq metre', irr, {'hint': '000'}),
		        ('Best today', f'max({irr}, today)', {'hint': '000'})], FH - 78)],
	               glance(big('astronomy.sun.remaining', (PAD, 48, TW * 0.5 - PAD, BIG - 4), hint='00h 00m', fmt='duration', group=None), 'of light left', small_),
	               when='astronomy.sun.remaining > 0')


def overhead():
	cover = f'{C}.cover'
	left = INNER / 2 - PAD
	x = PAD + INNER / 2 + PAD
	return subject('overhead', 'Cloud and pressure', [
		big(cover, (PAD, 46, 120, BIG), **PCT), word('of the sky covered', (PAD, 88, left, CAP)),
		*(part for i, (name, key) in enumerate((('High', 'high'), ('Middle', 'mid'), ('Low', 'low'))) for part in (
			*row(name, f'{C}.{key}', 128 + i * 46, left, x=PAD, **PCT), track(f'{C}.{key}', (PAD, 148 + i * 46, left, 8), 0, 100, '$icon'))),
		word('cloud, next 24 hours', (PAD, 290, left, CAP)), spark(cover, (PAD, 312, left, 194), '$icon', past=False, lo=0, hi=1, weight=0.8, fill=0.2),
		big(P, (x, 46, 160, BIG), hint='00.00', precision=2), word('inches of mercury', (x, 88, left, CAP)),
		word('pressure, last 24 hours', (x, 128, left, CAP)), spark(P, (x, 150, left, 356), '$series-4', weight=0.8, fill=0.14),
		*cells([('Cloud in 6 hours', f'at({cover}, 6h)', PCT), ('Tomorrow', f'at({cover}, 24h)', PCT), ('Pressure yesterday', f'at({P}, -24h)', {'hint': '00.00', 'precision': 2}),
		        ('Tomorrow', f'at({P}, 24h)', {'hint': '00.00', 'precision': 2})], FH - 78)],
	               glance(big(cover, NUM, **PCT), 'cloud', spark(cover, PIC, '$icon', past=False, lo=0, hi=1, weight=0.8, fill=0.2)))


def raining():
	storm = inch(f'event({PR}, 6h)')
	return subject('raining', 'Rain', [
		big(storm, (PAD, 46, 120, BIG), INK, **RAIN), word('inches this storm', (PAD, 88, 220, CAP), INK),
		{'type': 'map', 'name': 'bigRadar', 'layer': 'radar', 'scheme': 'darksky', 'zoom': 7, 'borders': 1.6, 'legend': False, 'place': False, 'radius': '5%',
		 'geometry': (PAD + 250, 46, INNER - 250, 290)},
		*(part for i, (label, key) in enumerate((('An hour now', PR), ('In an hour', f'at({PR}, 1h)'), ('In 3 hours', f'at({PR}, 3h)'), ('In 6 hours', f'at({PR}, 6h)'),
		                                         ('Whole day', inch(f'sum({PR}, today)'))))
		  for part in row(label, key, 146 + i * 38, 220, INK, INK, x=PAD, **RAIN)),
		word('next 24 hours', (PAD, 366, INNER, CAP), INK), bars(PR, (PAD, 388, INNER, 176), INK, hours=24),
		word('now', (PAD, 576, 80, CAP), INK), word('in 24 hours', (PAD + INNER - 120, 576, 120, CAP), INK, align='CenterRight')],
	               glance(big(storm, NUM, INK, **RAIN), 'inches', bars(PR, PIC, INK, hours=12), INK), fill='$alert-rain', ink=INK, when=WET, sticky=WET)


ELSEWHERE = {'rainSoon', 'radar', 'windDay', 'sunlight'}      # the spotlight has these


def always():
	"""Two cards with no condition, so the band is full on the quietest day."""
	inner, H = CW - 2 * PAD, 'environment.humidity.humidity'
	at = lambda key: f'at({key}, 1d)'
	yield slot('humidCard', 'Humidity', [
		big(H, (PAD, 42, 110, BIG), **PCT), word('last 24 hours', (PAD + 100, 60, inner - 100, CAP), align='CenterRight'),
		spark(H, (PAD, 88, inner, 100), '$series-6', weight=0.7, fill=0.14),
		*columns([('Dew point', 'environment.temperature.dewpoint', DEG), ('In 6 hours', f'at({H}, 6h)', PCT), ('Tomorrow', f'at({H}, 24h)', PCT)], 206)])
	yield slot('tomorrowCard', 'Tomorrow', [
		big(at('environment.temperature.high'), (PAD, 42, 110, BIG), **DEG), word('high', (PAD, 84, 110, CAP)),
		big(at('environment.temperature.low'), (PAD + inner / 2, 42, 110, BIG), '$muted', **DEG), word('low', (PAD + inner / 2, 84, 110, CAP)),
		spark(T, (PAD, 110, inner, 78), '$warn', hours=48, past=False, weight=0.7, fill=0.14),
		*columns([('Rain, inches', at('environment.precipitation.daily'), RAIN), ('Wind', f'at({W}.speed.speed, 24h)', {}), ('Cloud', f'at({C}.cover, 24h)', PCT)], 206)])


def board():
	(ya, ha), (yb, hb), (yc, hc) = ROWS['a'], ROWS['b'], ROWS['c']
	at = lambda col, n, r: (M + col * COL, ROWS[r][0], span(n), ROWS[r][1])
	items = [
		now(at(0, 6, 'a')), week(at(0, 6, 'b')),
		{'type': 'spotlight', 'name': 'spotlight', 'side': 'right', 'share': f'{FW / SW * 100:.3f}%', 'gap': f'{GAP / SW * 100:.3f}%', 'slots': 4,
		 'cycle': '15s', 'geometry': g((M + 6 * COL) / BW * 100, ya / BH * 100, SW / BW * 100, SH / BH * 100),
		 'items': [raining(), forecast(), indoors(), blowing(), breathing(), sunny(), overhead()]},
		{'type': 'band', 'name': 'cards', 'mode': 'step', 'visible': 4, 'gap': f'{GAP / (BW - 2 * M) * 100:.3f}%', 'dwell': '14s', 'transition': '900ms',
		 'direction': 'right', 'step': 1, 'sticky-slot': 'first', 'geometry': g(M / BW * 100, yc / BH * 100, (BW - 2 * M) / BW * 100, hc / BH * 100),
		 'items': [*(card for card in cards() if card['name'] not in ELSEWHERE), *always()]},
	]
	return {'theme': 'household', 'night': {'theme': 'household-night', 'dim': 0, 'sun': [2, -6]}, 'background': '$background',
	        'items': [{'type': 'group', 'name': 'board', 'shared': {'display': {'valueLabel': {'change-animation': 'roll'}}}, 'items': items}]}




HEADER = """
The household tiles with a spotlight: one subject big and in full, the others small and simple beside it, taking turns.

Rain takes the big place in full colour while it matters. The clock and the week stay put, and a band turns below.
Needs OpenMeteo and the built-in Astronomy plugin; the rooms are Govee sensors named bedroom and terrarium.
"""
