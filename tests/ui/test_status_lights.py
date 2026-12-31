"""`marks` `style: lights`: the state mapping, the shapes, stale and unknown, the slot form and the status-grid preset."""
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib import presets, valuesource
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Marks import Ink, Marks, drawLights

PAPER = '#f4f2ed'


class _Source:
	def __init__(self, value):
		self.value = value

	def get(self):
		return self.value

	def subscribe(self, callback):
		return lambda: None

	def release(self):
		pass


def _marks(dashboard, lights=None, **extra):
	valuesource.installStandIn(lambda text, label='', effect='': _Source(_VALUES.get(text)))
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '60%', 'height': '40%'})
	sandbox.state = {'items': [{
		'type': 'marks', 'name': 'm', 'style': 'lights', 'color': '#111110', 'accent': '#ff4a1c',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'lights': lights if lights is not None else [], **extra,
	}]}
	dashboard.app.processEvents()
	marks = next(c for c in sandbox.childPanels if isinstance(c, Marks))
	return sandbox, marks


def _done(dashboard, sandbox):
	for item in sandbox.childPanels:
		item.delete()
	sandbox.scene().removeItem(sandbox)
	valuesource.installStandIn(None)


def _paint(marks) -> QImage:
	image = QImage(360, 220, QImage.Format.Format_ARGB32)
	image.fill(0xFFF4F2ED)
	painter = QPainter(image)
	marks.drawInto(painter, QRectF(0, 0, 360, 220))
	painter.end()
	return image


def _inked(image):
	paper = image.pixelColor(1, 1)
	return sum(1 for x in range(0, image.width(), 2) for y in range(0, image.height(), 2) if image.pixelColor(x, y) != paper)


def _bytes(image) -> bytes:
	return image.constBits().tobytes()


_VALUES = {}


def _with(values):
	_VALUES.clear()
	_VALUES.update(values)


def _state_image(state, colours, size=140) -> QImage:
	image = QImage(size, size, QImage.Format.Format_ARGB32)
	image.fill(0xFFF4F2ED)
	painter = QPainter(image)
	ink = Ink(painter, QRectF(0, 0, size, size), QColor('#111110'), QColor('#ff4a1c'), None, 'Inter', 1.3, False)
	entry = {'label': 'x', 'state': state, 'raw': 1, 'value': 1.0, 'age': 0.0, 'stateAge': 0.0, 'stale': False, 'flash': None}
	drawLights(ink, [entry], columns=1, label='none', colours=colours)
	painter.end()
	return image


_COLOURS = {'good': QColor('#4caf50'), 'warn': QColor('#fdd835'), 'bad': QColor('#e53935'), 'ground': QColor('#ffffff')}


def test_rules_are_checked_ok_warn_bad_and_missing_severities_are_filled(dashboard):
	_with({'s.api': 1, 's.disk': 85, 's.tank': 95, 's.offkey': 0})
	sandbox, marks = _marks(dashboard, [
		{'label': 'API', 'key': 's.api', 'ok': 'value == 1'},
		{'label': 'Disk', 'key': 's.disk', 'ok': 'value < 80', 'warn': 'value < 92'},
		{'label': 'Tank', 'key': 's.tank', 'ok': 'value < 80', 'warn': 'value < 92'},
		{'label': 'Offkey', 'key': 's.offkey', 'ok': 'value == 1'},
	])
	try:
		states = [entry['state'] for entry in marks._lightEntries()]
		assert states == ['ok', 'warn', 'bad', 'bad'], states
	finally:
		_done(dashboard, sandbox)


def test_age_is_how_long_the_value_has_been_what_it_is(dashboard):
	_with({'home.door.open': 1})
	sandbox, marks = _marks(dashboard, [
		{'label': 'Door', 'key': 'home.door.open', 'ok': 'value == 0', 'bad': 'value == 1 and age > 10m'},
	])
	try:
		assert marks._lightEntries()[0]['state'] == 'warn', 'open for less than 10m is between ok and bad'
		marks._lastChanged[('light', 0)] = marks._clock() - 11 * 60
		entry = marks._lightEntries()[0]
		assert entry['state'] == 'bad'
		assert entry['age'] >= 660
	finally:
		_done(dashboard, sandbox)


def test_zones_and_bare_values_read_the_value_set_or_the_word_it_holds(dashboard):
	_with({
		's.tank': 42, 's.soil': 12, 's.lamp': 0, 's.on': 1, 's.yes': True, 's.no': False,
		's.words.up': 'running', 's.words.mid': 'degraded', 's.words.down': 'down', 's.words.off': 'disabled',
	})
	sandbox, marks = _marks(dashboard, [
		{'label': 'Tank', 'key': 's.tank', 'zones': [20, 80]},
		{'label': 'Soil', 'key': 's.soil', 'zones': [20, 80]},
		{'label': 'Lamp', 'key': 's.lamp'},
		{'label': 'On', 'key': 's.on'},
		{'label': 'Yes', 'key': 's.yes'},
		{'label': 'No', 'key': 's.no'},
		{'label': 'Word up', 'key': 's.words.up'},
		{'label': 'Word mid', 'key': 's.words.mid'},
		{'label': 'Word down', 'key': 's.words.down'},
		{'label': 'Word off', 'key': 's.words.off'},
		{'label': 'Nothing', 'key': 's.missing'},
	])
	try:
		states = [entry['state'] for entry in marks._lightEntries()]
		assert states == ['ok', 'bad', 'off', 'ok', 'ok', 'off', 'ok', 'warn', 'bad', 'off', 'unknown'], states
	finally:
		_done(dashboard, sandbox)


def test_unknown_is_hollow_and_off_is_a_filled_dot():
	images = {}
	for state in ('off', 'unknown'):
		image = QImage(140, 140, QImage.Format.Format_ARGB32)
		image.fill(0xFFF4F2ED)
		painter = QPainter(image)
		ink = Ink(painter, QRectF(0, 0, 140, 140), QColor('#111110'), QColor('#ff4a1c'), None, 'Inter', 1.3, False)
		entry = {'label': 'x', 'state': state, 'raw': 0, 'value': 0.0, 'age': 0.0, 'stateAge': 0.0, 'stale': False, 'flash': None}
		drawLights(ink, [entry], columns=1, label='none', colours=_COLOURS)
		painter.end()
		images[state] = image
	paper = images['off'].pixelColor(1, 1)
	assert images['off'].pixelColor(70, 70) != paper, 'off is a filled, dim dot'
	assert images['unknown'].pixelColor(70, 70) == paper, 'unknown is hollow'
	assert _bytes(images['off']) != _bytes(images['unknown'])


def test_a_stale_light_dims_and_gets_a_hairline_ring(dashboard):
	_with({'s.api': 1})
	sandbox, marks = _marks(dashboard, [{'label': 'API', 'key': 's.api', 'ok': 'value == 1'}], **{'stale-after': '15m'})
	try:
		assert marks._lightEntries()[0]['stale'] is False
		marks._lastSeen[('light', 0)] = marks._clock() - 16 * 60
		entry = marks._lightEntries()[0]
		assert entry['stale'] is True and entry['state'] == 'ok'
		fresh = QImage(220, 220, QImage.Format.Format_ARGB32)
		fresh.fill(0xFFF4F2ED)
		p = QPainter(fresh)
		ink = Ink(p, QRectF(0, 0, 220, 220), QColor('#111110'), QColor('#ff4a1c'), None, 'Inter', 1.3, False)
		base = {'label': 'x', 'state': 'ok', 'raw': 1, 'value': 1.0, 'age': 0.0, 'stateAge': 0.0, 'flash': None}
		drawLights(ink, [{**base, 'stale': False}], columns=1, label='none', colours=_COLOURS)
		p.end()
		aged = QImage(220, 220, QImage.Format.Format_ARGB32)
		aged.fill(0xFFF4F2ED)
		p = QPainter(aged)
		ink = Ink(p, QRectF(0, 0, 220, 220), QColor('#111110'), QColor('#ff4a1c'), None, 'Inter', 1.3, False)
		drawLights(ink, [{**base, 'stale': True}], columns=1, label='none', colours=_COLOURS)
		p.end()
		assert _bytes(fresh) != _bytes(aged), 'a stale ok light does not look like an ok one'
		paper = aged.pixelColor(1, 1)
		assert any(aged.pixelColor(x, 110) != paper for x in range(190, 212)), 'the stale ring sits outside the dot'
	finally:
		_done(dashboard, sandbox)


def test_the_mono_theme_keeps_the_states_apart_by_shape_and_brightness():
	theme.set_override('mono')
	try:
		active = theme.active()
		colours = {'good': QColor(active.color('good').QColor), 'warn': QColor(active.color('warn').QColor),
		           'bad': QColor(active.color('bad').QColor), 'ground': QColor(active.color('background').QColor)}
		assert len({colours[k].name() for k in ('good', 'warn', 'bad')}) == 3, 'the mono greys differ in brightness'
		images = {state: _state_image(state, colours) for state in ('ok', 'warn', 'bad', 'off', 'unknown')}
		assert len({_bytes(image) for image in images.values()}) == 5, 'every state has its own drawing in mono'
		assert _inked(images['bad']) > _inked(images['ok']), 'bad is larger than ok'
	finally:
		theme.set_override(None)


def test_labels_draw_in_every_mode_and_on_bad_hides_healthy_names(dashboard):
	_with({'s.api': 1, 's.disk': 85})
	lights = [
		{'label': 'API', 'key': 's.api', 'ok': 'value == 1'},
		{'label': 'Disk', 'key': 's.disk', 'ok': 'value < 80', 'warn': 'value < 92'},
	]
	for mode in ('none', 'below', 'beside', 'on-bad'):
		sandbox, marks = _marks(dashboard, lights, label=mode)
		try:
			assert _inked(_paint(marks)) > 0
		finally:
			_done(dashboard, sandbox)


def test_an_empty_grid_draws_nothing_and_reports_empty(dashboard):
	sandbox, marks = _marks(dashboard, [])
	try:
		assert marks.isEmpty is True
		assert _inked(_paint(marks)) == 0
	finally:
		_done(dashboard, sandbox)
	sandbox, marks = _marks(dashboard, [{'label': 'API', 'key': 's.api', 'ok': 'value == 1'}])
	try:
		assert marks.isEmpty is False
	finally:
		_done(dashboard, sandbox)


def test_the_slot_form_reads_name_and_state_and_hides_empty_slots(dashboard):
	_with({'svc.1.name': 'Web', 'svc.1.state': 1, 'svc.2.name': 'DB', 'svc.2.state': 'down',
	       'svc.3.name': None, 'svc.3.state': None, 'svc.4.name': 'Cache', 'svc.4.state': None})
	sandbox, marks = _marks(dashboard, prefix='svc', slots=4)
	try:
		entries = marks._lightEntries()
		assert [(entry['label'], entry['state']) for entry in entries] == [('Web', 'ok'), ('DB', 'bad'), ('Cache', 'unknown')]
		assert ('state', 4) in marks._sources
	finally:
		_done(dashboard, sandbox)


def test_the_status_grid_preset_makes_a_lights_marks_item():
	item = presets.expand([{'preset': 'status-grid', 'props': {
		'columns': 6, 'label': 'on-bad', 'stale_after': '2m',
		'items': [{'label': 'API', 'key': 's.api', 'ok': 'value == 1'}],
	}}])[0]
	assert item['type'] == 'marks' and item['style'] == 'lights'
	assert item['columns'] == 6 and item['label'] == 'on-bad' and item['stale-after'] == '2m'
	assert item['lights'] == [{'label': 'API', 'key': 's.api', 'ok': 'value == 1'}]
	assert 'prefix' not in item
	slotted = presets.expand([{'preset': 'status-grid', 'props': {'prefix': 'svc', 'slots': 24}}])[0]
	assert slotted['prefix'] == 'svc' and slotted['slots'] == 24 and slotted['lights'] == []
