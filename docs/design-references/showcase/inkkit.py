"""The `ink-*` presets, written as code so every size is one number and every tile reads the same.

`python docs/design-references/showcase/build.py` writes `src/LevityDash/resources/presets/ink-*.yaml` from this.

A preset is one whole tile, drawn at its natural size in cells (a cell is `U` points and `GAP` apart on a 12 column
board) and stored as shares, so it scales to whatever space an instance is given. Every text item is fitted to its
box and shares one of three size groups for the whole dashboard: `global.lead` (the clock and the outside
temperature), `global.room` (every other number) and `global.detail` (the small words and the small readings).

`tone: dark | light` picks the side of the tile: the fill, the ink and the muted word come from the theme tokens
`tile-dark`, `ink-dark`, `cap-dark`, `rule-dark` (or the `-light` ones), spliced in with `$tile-${tone}`.
"""
from pathlib import Path

import yaml

import inkthemes
from kit import ROOT, _Dumper, g

U, GAP = 108, 8
PAD = 18          # from a tile's edge to its content
CAP = 10.5        # the box of a small word and of a small reading
ROOM = 28         # the box of a number read across the room
LEAD = 52         # the box of the clock and the outside temperature
TOP, UNDER = 28, 69   # in a pill: the number, and the small word under it, centred as a pair
PRESETS = ROOT / 'src/LevityDash/resources/presets'

T = 'environment.temperature.temperature'
INK, CAPTION, RULE, TILE = '$ink-${tone}', '$cap-${tone}', '$rule-${tone}', '$tile-${tone}'
NONE = {'left': 0, 'right': 0, 'top': 0, 'bottom': 0}


def size(c, r):
	return c * U + (c - 1) * GAP, r * U + (r - 1) * GAP


class Tile:
	"""A tile at its natural size: items are placed in points from its corner and written as shares."""

	def __init__(self, c, r, shape='squircle'):
		self.c, self.r = c, r
		self.w, self.h = size(c, r)
		self.shape = shape
		self.items = []

	def at(self, x, y, w, h):
		return g(x / self.w * 100, y / self.h * 100, w / self.w * 100, h / self.h * 100)

	def add(self, item, rect):
		item = dict(item)
		item['geometry'] = self.at(*rect)
		self.items.append(item)
		return self

	@property
	def radius(self):
		if self.shape in ('pill', 'circle'):
			return '50%'
		return f'{round(0.26 * U / min(self.w, self.h) * 100, 2)}%'

	def template(self):
		fill = '$tile-dark' if getattr(self, 'fixed_dark', False) else TILE
		return {'type': 'group', 'border': {'enabled': True, 'radius': self.radius, 'weight': 0, 'fill': fill, 'corners': 'round' if self.shape in ('pill', 'circle') else 'squircle'},
		        'items': self.items}


# ------------------------------------------------------------------ the pieces

def word(s, align='CenterLeft', color=CAPTION, weight='Medium', **kw):
	"""A small word. The hint has no descender, so every small word on the board is one size."""
	return {'type': 'text', 'text': s, 'font': '$display', 'weight': weight, 'color': color, 'alignment': align, 'tracking': 0.01,
	        'format-hint': 'HEADING', 'matchingGroup': {'group': 'global.detail', 'matchAll': True}, **kw}


def digits(n):
	"""The format of a bare number with `n` decimals: always that many, a nought before the point, no unit."""
	return 'show_unit=False, precision=0' if not n else f'show_unit=False, precision={n}, digit_budget={n + 5}, leading_zero=True, trailing_zeros=precision, true_zero=False'


def reading(key, group='global.room', color=INK, align='CenterLeft', hint='000', precision=0, unit='Hidden', fmt=None, weight='Medium',
            tracking=-0.035, animate=True, **kw):
	"""One live number. `group` is the size it is read at."""
	label = {'color': color, 'font': '$display', 'weight': weight, 'alignment': align, 'margins': NONE, 'tracking': tracking,
	         'matchingGroup': {'group': group, 'matchAll': True}, **kw}
	display = {'unitPosition': unit, 'precision': precision, 'format-hint': hint, 'valueLabel': label}
	if fmt:
		display['format'] = fmt
	return {'type': 'realtime.text', 'key': key, 'title': False, 'alignment': align, 'margins': NONE, 'display': display}


def small(key, **kw):
	"""A small reading, the size of a small word."""
	return reading(key, 'global.detail', align=kw.pop('align', 'CenterRight'), **kw)


def row(tile, y, label, key, hint='000', x=PAD, w=None, **kw):
	"""A small word at the left and its small reading at the right, on one line."""
	w = tile.w - x - PAD if w is None else w
	tile.add(word(label), (x, y, w * 0.62, CAP))
	tile.add(small(key, hint=hint, **kw), (x + w * 0.45, y, w * 0.55, CAP))


def marks(style, rect, tile, **kw):
	"""A drawing made of marks (the `marks` display). The colours come from the tile's tone."""
	item = {'type': 'marks', 'style': style, 'color': INK, 'accent': '$accent', 'track': RULE, 'weight': '1.3px', 'animate': True, **kw}
	return tile.add(item, rect)


def spark(key, rect, tile, kind='line'):
	"""A line (or bars) with no labels: the quantity over `hours`, the accent on now."""
	kw = {'rows': '$bars'} if kind == 'bars' else {}
	return marks(kind, rect, tile, key=key, hours='$hours', offset='$offset', **kw)


def prop(default, doc, kind=None, **kw):
	p = {'default': default, 'doc': doc}
	if kind:
		p['type'] = kind
	p.update(kw)
	return p


WINDOW = {'offset': prop(0, 'Hours the window starts from now: 0 shows the hours to come, minus the same number as `hours` the hours that have gone', 'number')}
BARS = {'bars': prop(None, 'How many bars; one an hour when left out')}
FORMAT = {'format': prop(None, 'How the number is written, when `precision` and `unit` are not enough (`show_unit=False, precision=1, trailing_zeros=precision`)', 'text')}
ROW_FORMAT = {'row_format': prop(None, 'The same, for the small readings', 'text')}
TONE = prop('dark', 'The side of the tile: dark (ink fill, paper drawing) or light (paper fill, ink drawing)', 'text')
ACCENT = prop('$accent-${tone}', 'The one coloured mark of the tile (now, or look here)', 'color')
LABEL = lambda s: prop(s, 'The small word at the top of the tile', 'text')


def write(name, doc, props, tile):
	text = (f'# {doc}.\n# Written by docs/design-references/showcase/inkkit.py; edit that and run build.py. Tile of {tile.c} by {tile.r} cells; the\n'
	        f'# size is only a shape: an instance takes whatever `geometry` it is given. Needs the `ink` theme (the tile-, ink-, cap- and rule- tokens).\n')
	body = {'doc': doc, 'props': {'tone': TONE, 'accent': ACCENT, **props}, 'template': tile.template()}
	(PRESETS / f'{name}.yaml').write_text(text + yaml.dump(body, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=150))
	return name


# ------------------------------------------------------------------ the tiles

def clock():
	t = Tile(4, 1, 'pill')
	t.add({'type': 'clock', 'items': [
		{'name': 'time', 'format': '$format', 'format-hint': '10:00', 'alignment': 'CenterLeft', 'font': '$display', 'weight': 'Medium', 'tracking': -0.05,
		 'color': INK, 'margins': NONE, 'geometry': g(0, 0, 70, 100), 'matchingGroup': {'group': 'global.lead', 'matchAll': True}},
		{'format': '%p', 'format-hint': 'AM', 'alignment': 'BottomLeft', 'font': '$display', 'weight': 'Medium', 'color': '$accent', 'margins': NONE,
		 'geometry': g(75, 60, 25, 30), 'align-to': {'to': 'time', 'x': 'ink-right', 'self-x': 'left', 'y': 'baseline', 'offset': {'x': '4%'}}}]},
	      (34, 28, 168, LEAD))
	t.add({'type': 'clock', 'items': [{'format': '%A %-d %B', 'alignment': 'CenterRight', 'color': CAPTION, 'weight': 'Medium', 'font': '$display',
	                                   'format-hint': 'HEADING', 'margins': NONE, 'geometry': g(0, 0, 100, 100),
	                                   'matchingGroup': {'group': 'global.detail', 'matchAll': True}}]}, (t.w - 34 - 200, 34, 200, CAP + 1))
	t.add(reading('$line', 'global.detail', align='CenterRight', hint='Partly Cloudy', weight='Medium', color=INK), (t.w - 34 - 200, 60, 200, CAP + 1))
	return write('ink-clock', 'The time, the date and one line of weather, in a long pill', {
		'format': prop('%-I:%M', 'How the time is written (strftime)', 'text'),
		'line': prop('environment.condition.condition', 'The key written under the date', 'key')}, t)


def outside():
	t = Tile(2, 2)
	t.add(word('$label'), (PAD, 16, t.w - 2 * PAD, CAP))
	t.add(reading('$key', 'global.lead', hint='000°', unit='Inline'), (PAD, 34, t.w - 2 * PAD, LEAD))
	row(t, 96, '$row_label', '$row_key', '000°', unit='Inline')
	marks('rules', (PAD, 118, t.w - 2 * PAD, t.h - 118 - 16), t, key='$key', hours='$hours', lo='$lo', hi='$hi')
	return write('ink-outside', 'The reading of the moment, large, with a line for each of the next hours below it', {
		'key': prop(T, 'The reading', 'key'), 'label': LABEL('Outside'),
		'row_label': prop('Feels like', 'The word of the small line', 'text'),
		'row_key': prop('environment.temperature.feelsLike', 'The small reading', 'key'),
		'hours': prop(24, 'How many hours the lines show, one line each', 'number', min=6, max=48),
		'lo': prop(None, 'The value the shortest line stands for; the lowest of the hours when left out'),
		'hi': prop(None, 'The value the longest line stands for; the highest of the hours when left out')}, t)


def rain():
	t = Tile(2, 2)
	t.add(word('$label'), (PAD, 16, t.w - 2 * PAD, CAP))
	t.add(reading('$key', hint='0.00', precision=2, fmt='$format'), (PAD, 34, t.w - 2 * PAD, ROOM))
	row(t, 74, '$row_label', '$row_key', '0.00', precision=2, fmt='$format')
	marks('dots', (PAD, 100, t.w - 2 * PAD, t.h - 100 - 16), t, key='$series', hours='$hours', rows=9, max='$max')
	return write('ink-rain', 'A number and the next hours as columns of dots that rise with the amount', {
		'key': prop("max(" + ", ".join(f"at(environment.precipitation.precipitation, {h}h)" for h in range(1, 13)) + ")",
		            'The number: any key or expression; the heaviest of the next 12 hours, in inches an hour', 'key'),
		'series': prop('environment.precipitation.precipitation', 'The key the dots are drawn from', 'key'),
		'label': LABEL('Heaviest rain, 12 h'), 'format': prop(digits(2), 'How both numbers are written', 'text'),
		'row_label': prop('Now, inches an hour', 'The word of the small line', 'text'),
		'row_key': prop('environment.precipitation.precipitation', 'The small reading', 'key'),
		'hours': prop(12, 'How many hours, one column each', 'number', min=4, max=24),
		'max': prop(0.2, 'The amount that fills a column', 'number')}, t)


def daylight():
	t = Tile(4, 1, 'pill')
	t.add(reading('$key', hint='00h 00m', fmt='duration'), (34, TOP, 170, ROOM))
	t.add(word('$caption'), (34, UNDER, 170, CAP))
	hx, hw = 236, t.w - 236 - 34
	marks('hairs', (hx, 16, hw, t.h - 16 - 36), t, sunrise='$sunrise', sunset='$sunset', labels=False)
	t.add(small('$sunrise', hint='00:00', fmt='%-I:%M', align='CenterLeft'), (hx, t.h - 32, 60, CAP))
	t.add(small('$sunset', hint='00:00', fmt='%-I:%M'), (hx + hw - 60, t.h - 32, 60, CAP))
	return write('ink-daylight', 'The hours of light left, and the day as a dotted arc with the sun riding it', {
		'key': prop('astronomy.sun.remaining', 'The number, in minutes of light left', 'key'),
		'caption': prop('daylight left', 'The word under the number', 'text'),
		'sunrise': prop('environment.light.sunrise', 'When the sun comes up', 'key'),
		'sunset': prop('environment.light.sunset', 'When it goes down', 'key')}, t)


def hero(name='ink-hero', doc='A number with two small lines under it and its next hours as one line', c=2, r=2):
	t = Tile(c, r)
	t.add(word('$label'), (PAD, 16, t.w - 2 * PAD, CAP))
	t.add(reading('$key', hint='$hint', precision='$precision', unit='$unit', fmt='$format'), (PAD, 34, t.w - 2 * PAD, ROOM))
	row(t, 76, '$row_label', '$row_key', '000°', unit='$row_unit', fmt='$row_format')
	row(t, 94, '$row2_label', '$row2_key', '000°', unit='$row_unit', fmt='$row_format')
	spark('$spark', (PAD, 122, t.w - 2 * PAD, t.h - 122 - 18), t, kind='$kind')
	return write(name, doc, {
		'key': prop('environment.temperature.feelsLike', 'The number', 'key'), 'label': LABEL('Feels like'),
		'hint': prop('000°', 'The widest the number gets, so it fits its box', 'text'),
		'precision': prop(0, 'Decimals of the number', 'number', min=0),
		'unit': prop('Inline', 'Where the unit goes: Inline or Hidden', 'text'),
		'row_label': prop('Dew point', 'The word of the first small line', 'text'),
		'row_key': prop('environment.temperature.dewpoint', 'The first small reading', 'key'),
		'row2_label': prop('Humidity', 'The word of the second small line', 'text'),
		'row2_key': prop('environment.humidity.humidity', 'The second small reading', 'key'),
		'row_unit': prop('Inline', 'Where the unit of the small readings goes', 'text'),
		'spark': prop(T, 'The key the line is drawn from', 'key'),
		'kind': prop('line', 'line or bars', 'text'),
		'hours': prop(24, 'How many hours the line shows', 'number', min=3, max=168),
		**WINDOW, **FORMAT, **ROW_FORMAT}, t)


def ring():
	t = Tile(2, 2)
	t.add(word('$label'), (PAD, 16, t.w - 2 * PAD, CAP))
	d = 112
	cx, cy = (t.w - d) / 2, 34
	marks('ring', (cx, cy, d, d), t, key='$key', lo='$lo', hi='$hi')
	t.add(reading('$key', align='Center', hint='$hint', precision='$precision', unit='$unit', fmt='$format'), (cx + d * 0.2, cy + d / 2 - ROOM / 2, d * 0.6, ROOM))
	row(t, 162, '$row_label', '$row_key', '000', fmt='$row_format')
	row(t, 180, '$row2_label', '$row2_key', '000', fmt='$row_format')
	return write('ink-ring', 'A ring of sixty ticks that light up to the reading, the reading inside it, two small lines under', {
		'key': prop('environment.airQuality.index', 'The reading the ring lights up to', 'key'), 'label': LABEL('Air quality'),
		'lo': prop(0, 'The value at the start of the ring', 'number'), 'hi': prop(100, 'The value at the end of the ring', 'number'),
		'hint': prop('000', 'The widest the number gets', 'text'), 'precision': prop(0, 'Decimals of the number', 'number', min=0),
		'unit': prop('Hidden', 'Where the unit goes: Inline or Hidden', 'text'), **FORMAT, **ROW_FORMAT,
		'row_label': prop('Fine dust', 'The word of the first small line', 'text'),
		'row_key': prop('environment.airQuality.pm25', 'The first small reading', 'key'),
		'row2_label': prop('Ozone', 'The word of the second small line', 'text'),
		'row2_key': prop('environment.airQuality.ozone', 'The second small reading', 'key')}, t)


def humidity():
	t = Tile(2, 2)
	t.add(word('$label'), (PAD, 16, t.w - 2 * PAD, CAP))
	t.add(reading('$key', hint='000%', unit='Inline'), (PAD, 34, t.w - 2 * PAD, ROOM))
	row(t, 74, '$row_label', '$row_key', '000°', unit='Inline')
	marks('waves', (0, 96, t.w, t.h - 96), t, key='$key', rows=9)
	return write('ink-humidity', 'A number over nine wavy lines; the one at the reading is the accent', {
		'key': prop('environment.humidity.humidity', 'The reading, 0 to 100', 'key'), 'label': LABEL('Humidity'),
		'row_label': prop('Dew point', 'The word of the small line', 'text'),
		'row_key': prop('environment.temperature.dewpoint', 'The small reading', 'key')}, t)


def strip(name, c, r, kind, doc):
	t = Tile(c, r, 'pill')
	t.add(reading('$key', hint='$hint', precision='$precision', unit='$unit', fmt='$format'), (34, TOP, t.w * (0.3 if c > 2 else 0.4), ROOM))
	t.add(word('$caption'), (34, UNDER, t.w * (0.38 if c > 2 else 0.5) - 44, CAP))
	gx = t.w * (0.38 if c > 2 else 0.5)
	spark('$spark', (gx, 24, t.w - gx - 38, t.h - 48), t, kind=kind)
	return write(name, doc, {
		'key': prop(T, 'The number', 'key'), 'caption': prop('outside', 'The small word under the number', 'text'),
		'hint': prop('000°', 'The widest the number gets', 'text'), 'precision': prop(0, 'Decimals of the number', 'number', min=0),
		'unit': prop('Inline', 'Where the unit goes: Inline or Hidden', 'text'),
		'spark': prop(T, 'The key the drawing is made from', 'key'),
		'hours': prop(24, 'How many hours it shows', 'number', min=3, max=168),
		**WINDOW, **FORMAT, **(BARS if kind == 'bars' else {})}, t)


def room():
	t = Tile(2, 1, 'pill')
	t.add(reading('$key', hint='000°', precision=1, unit='Inline'), (28, TOP, 76, ROOM))
	t.add(word('$label'), (28, UNDER, 58, CAP))
	t.add(small('$row_key', hint='000%', unit='Inline', align='CenterLeft'), (28 + 60, UNDER, 34, CAP))
	marks('ticks', (130, 26, t.w - 130 - 26, t.h - 50), t, key='$key', lo='$lo', hi='$hi', band='$band')
	return write('ink-room', 'A room: its temperature, its humidity and a scale of ticks with the comfortable ones taller', {
		'key': prop('indoor.temperature.temperature#bedroom', 'The room temperature', 'key'), 'label': LABEL('bedroom'),
		'row_key': prop('indoor.humidity.humidity#bedroom', 'The humidity next to the name', 'key'),
		'lo': prop(60, 'The coldest tick', 'number'), 'hi': prop(86, 'The warmest tick', 'number'),
		'band': prop([68, 76], 'The comfortable ticks, from and to', None)}, t)


def week():
	t = Tile(8, 2)
	t.add(word('$label'), (PAD + 4, 16, 200, CAP))
	top, h = 34, t.h - 34 - 10
	marks('ranges', (PAD + 4, top, t.w - 2 * PAD - 8, h), t, key='$high', low='$low', high='$high', rain='$rain', days='$days')
	return write('ink-week', 'The week: each day a hairline from its low to its high, the day today in the accent, rain as dots under it', {
		'label': LABEL('This week'),
		'high': prop('environment.temperature.high', 'The key of each day high (read a day ahead for each column)', 'key'),
		'low': prop('environment.temperature.low', 'The key of each day low', 'key'),
		'rain': prop('environment.precipitation.daily', 'The key of each day rain', 'key'),
		'days': prop(7, 'How many days', 'number', min=3, max=7)}, t)


def dial():
	t = Tile(1, 1, 'circle')
	marks('$style', (6, 6, t.w - 12, t.h - 12), t, key='$key', lo='$lo', hi='$hi')
	t.add(reading('$key', align='Center', hint='$hint', precision='$precision', unit='$unit', fmt='$format'), (t.w * 0.22, t.h * 0.5 - ROOM / 2 - 7, t.w * 0.56, ROOM))
	t.add(word('$caption', align='Center'), (t.w * 0.2, t.h * 0.5 + 15, t.w * 0.6, CAP))
	return write('ink-dial', 'A small round tile: sixty ticks that light up to the reading, the reading in the middle, a word under it', {
		'key': prop('indoor.battery.battery#bedroom', 'The reading the ring lights up to', 'key'),
		'style': prop('ring', 'ring lights up to the reading; compass points at it (a bearing in degrees)', 'text'), 'caption': prop('bedroom', 'The word under the number', 'text'),
		'lo': prop(0, 'The value at the start of the ring', 'number'), 'hi': prop(100, 'The value at the end of the ring', 'number'),
		'hint': prop('000%', 'The widest the number gets', 'text'), 'precision': prop(0, 'Decimals of the number', 'number', min=0),
		'unit': prop('Inline', 'Where the unit goes: Inline or Hidden', 'text'), **FORMAT}, t)


def moon():
	t = Tile(1, 1, 'circle')
	t.fixed_dark = True
	marks('moon', (t.w * 0.24, t.h * 0.12, t.w * 0.52, t.h * 0.52), t, color='$ink-dark', track='$rule-dark')
	t.add(word('$caption', align='Center', color='$cap-dark'), (t.w * 0.16, t.h - 33, t.w * 0.68, CAP))
	return write('ink-moon', 'The moon as it is tonight, drawn in dots, in a round tile that is always ink', {
		'caption': prop('the moon', 'The word under the moon', 'text')}, t)


def state():
	t = Tile(1, 1, 'circle')
	t.add({'type': 'text', 'text': '$value', 'font': '$display', 'weight': 'Medium', 'tracking': -0.035, 'color': INK, 'alignment': 'Center',
	       'format-hint': '000', 'matchingGroup': {'group': 'global.room', 'matchAll': True}}, (t.w * 0.2, t.h * 0.5 - ROOM / 2 - 7, t.w * 0.6, ROOM))
	t.add(word('$caption', align='Center'), (t.w * 0.2, t.h * 0.5 + 15, t.w * 0.6, CAP))
	t.add({'type': 'text', 'text': '●', 'color': '$accent', 'font': '$display', 'alignment': 'Center', 'when': '$on', 'format-hint': '●', 'margins': NONE},
	      (t.w * 0.46, t.h * 0.12, t.w * 0.08, t.w * 0.08))
	return write('ink-state', 'A round tile for a word that is not a number: Open, Tue, Done. The accent dot shows while `on` holds', {
		'value': prop('Open', 'The word in the middle', 'text'), 'caption': prop('garage', 'The word under it', 'text'),
		'on': prop(True, 'A condition (or true or false): while it holds, the accent dot shows', None)}, t)


def note():
	t = Tile(2, 2)
	t.add(word('$label'), (PAD, 16, t.w - 2 * PAD, CAP))
	t.add({'type': 'text', 'text': '$headline', 'font': '$display', 'weight': 'Medium', 'tracking': -0.035, 'color': INK, 'alignment': 'CenterLeft',
	       'format-hint': '00:00 am', 'matchingGroup': {'group': 'global.room', 'matchAll': True}}, (PAD, 34, t.w - 2 * PAD, ROOM))
	t.add(word('$caption'), (PAD, 70, t.w - 2 * PAD, CAP))
	for i in range(4):
		y = 100 + i * 25
		t.add({'type': 'text', 'text': f'$item{i + 1}', 'font': '$display', 'weight': 'Medium', 'color': INK, 'alignment': 'CenterLeft', 'format-hint': 'HEADING',
		       'matchingGroup': {'group': 'global.list', 'matchAll': True}}, (PAD + 18, y, t.w - 2 * PAD - 18, CAP))
		t.add({'type': 'text', 'text': '○', 'color': CAPTION, 'font': '$display', 'alignment': 'Center', 'format-hint': '○'}, (PAD, y, 12, CAP))
	return write('ink-note', 'A line of text for something nobody publishes a key for: a headline, a word under it and up to four items', {
		'label': LABEL('Today'), 'headline': prop('11:00', 'The large text', 'text'), 'caption': prop('Dentist · in 2 h', 'The word under it', 'text'),
		**{f'item{i}': prop('', f'Item {i} of the list', 'text') for i in range(1, 5)}}, t)


def build():
	PRESETS.mkdir(parents=True, exist_ok=True)
	inkthemes.build()
	return [clock(), outside(), rain(), daylight(),
	        hero(), hero('ink-hero-wide', 'A number with two small lines, in a wide tile', 4, 2),
	        ring(), humidity(), room(), week(), dial(), moon(), state(), note(),
	        strip('ink-pill', 2, 1, 'line', 'A number, a small word and a line of its hours, in a pill'),
	        strip('ink-strip', 4, 1, 'line', 'A number, a small word and a line of its hours, in a long pill'),
	        strip('ink-bars', 4, 1, 'bars', 'A number, a small word and its hours as bars, in a long pill')]
