"""`preset: sentence` and live `{key}`/`{expression}` text: first rule wins, a missing field skips, two sizes,
detail and the stale note."""
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest
from unitcorn.temperature import Fahrenheit

from LevityDash.lib import presets, text_template, valuesource
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.colors.color import Color
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Label import Label
from tests.conftest import FROZEN_TIME

FULL = {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'}


class _Source:
	def __init__(self, value):
		self.value = value
		self.callbacks = []

	def get(self):
		return self.value

	def subscribe(self, callback):
		self.callbacks.append(callback)
		return lambda: self.callbacks.remove(callback) if callback in self.callbacks else None

	def set(self, value):
		self.value = value
		for callback in tuple(self.callbacks):
			callback(value)

	def release(self):
		self.callbacks.clear()


VALUES = {}


def _standin(text, label='', effect=''):
	return VALUES.setdefault(text, _Source(None))


@pytest.fixture
def live(dashboard):
	VALUES.clear()
	valuesource.installStandIn(_standin)
	yield dashboard
	valuesource.installStandIn(None)


def _with(**values):
	VALUES.clear()
	VALUES.update({key: _Source(value) for key, value in values.items()})


def _sandbox(dashboard, items):
	panel = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '80%', 'height': '60%'})
	panel.state = {'items': items}
	dashboard.app.processEvents()
	return panel


def _done(dashboard, *panels):
	for panel in panels:
		for item in list(panel.childPanels):
			item.delete()
		if panel.scene() is not None:
			panel.scene().removeItem(panel)


def _sentence(dashboard, rules, *, short_below=140, hold=0, fade=0, **props):
	item = presets.expand([{'preset': 'sentence', 'geometry': FULL, 'props': {
		'rules': rules, 'short_below': short_below, 'hold': hold, 'fade': fade, **props}}])[0]
	panel = _sandbox(dashboard, [item])
	from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Switch import Switch
	switch = next(c for c in panel.childPanels if isinstance(c, Switch))
	return panel, switch


def _texts(panel):
	return [item for item in panel.childItems() if isinstance(item, Label)]


# -- interpolation in a text item ----------------------------------------------

def test_a_text_item_shows_a_live_field_and_follows_it(dashboard, live):
	VALUES['ev.charge.level'] = _Source(65.0)
	panel = _sandbox(dashboard, [{'type': 'text', 'name': 't', 'text': 'Battery {ev.charge.level:rounded}', 'geometry': FULL}])
	try:
		label = _texts(panel)[0]
		assert label.textBox.text == 'Battery 65'
		VALUES['ev.charge.level'].set(40.0)
		dashboard.app.processEvents()
		assert label.textBox.text == 'Battery 40'
	finally:
		_done(dashboard, panel)


def test_a_missing_field_hides_the_text_and_never_prints_none(dashboard, live):
	VALUES['ev.charge.level'] = _Source(None)
	panel = _sandbox(dashboard, [{'type': 'text', 'name': 't', 'text': 'Battery {ev.charge.level:rounded}', 'geometry': FULL}])
	try:
		label = _texts(panel)[0]
		assert not label.isVisible()
		assert label.textBox.text == ''
		assert 'None' not in label.textBox.text and '{' not in label.textBox.text
		VALUES['ev.charge.level'].set(55.0)
		dashboard.wait_until(lambda: label.isVisible(), message='the text comes back with a value')
		assert label.textBox.text == 'Battery 55'
	finally:
		_done(dashboard, panel)


def test_literal_words_with_a_value_like_brace_stay_plain(dashboard):
	panel = _sandbox(dashboard, [{'type': 'text', 'name': 't', 'text': 'a {single} word', 'geometry': FULL}])
	try:
		label = _texts(panel)[0]
		# A one-word field is not a key or expression: the words stay as written, not a template.
		assert label._template is None
		assert label.textBox.text == 'a {single} word'
	finally:
		_done(dashboard, panel)


# -- preset: sentence ----------------------------------------------------------

def test_the_first_true_rule_wins(dashboard, live):
	_with(**{'a.b': 0, 'c.d': 3, 'a.b > 0': False, 'c.d > 0': True})
	panel, switch = _sentence(dashboard, [
		{'when': 'a.b > 0', 'text': 'Wet'},
		{'when': 'c.d > 0', 'text': 'Windy'},
		{'text': 'Calm'},
	])
	try:
		dashboard.wait_until(lambda: switch.active is not None and switch.active.textBox.text == 'Windy', message='the second rule wins')
		VALUES['a.b'].set(2)
		VALUES['a.b > 0'].set(True)
		dashboard.wait_until(lambda: switch.active.textBox.text == 'Wet', message='the first rule takes over when it holds')
	finally:
		_done(dashboard, panel)


def test_a_missing_field_skips_the_clause_and_tries_the_next_rule(dashboard, live):
	VALUES['rain.now'] = _Source(None)
	panel, switch = _sentence(dashboard, [
		{'text': 'Raining, easing {rain.now:in}'},
		{'text': 'Dry now'},
	])
	try:
		switch = switch
		dashboard.wait_until(lambda: switch.active is not None and switch.active.textBox.text == 'Dry now', message='the clause with no value is skipped')
		VALUES['rain.now'].set(FROZEN_TIME.replace(microsecond=0))
		# A timestamp value, not a duration: `:in` on a past or present time is 'now' -- the field resolves, so rule 1 shows.
		dashboard.wait_until(lambda: switch.active.textBox.text == 'Raining, easing now', message='the clause returns with its value')
	finally:
		_done(dashboard, panel)


def test_two_sizes_use_the_short_words_under_the_height_threshold(dashboard, live):
	rules = [{'text': 'Wet and windy outside today', 'short': 'Wet'}]
	short_panel, short_switch = _sentence(dashboard, rules, short_below=10000)
	tall_panel, tall_switch = _sentence(dashboard, rules, short_below=0)
	try:
		dashboard.wait_until(lambda: short_switch.active is not None and tall_switch.active is not None, message='both switches pick')
		assert short_switch.active.textBox.text == 'Wet'
		assert tall_switch.active.textBox.text == 'Wet and windy outside today'
	finally:
		_done(dashboard, short_panel, tall_panel)


def test_detail_is_a_muted_second_line_and_does_not_replace_the_clause(dashboard, live):
	reading = Fahrenheit(61.5)
	reading.precision = 1
	_with(**{'a.b': reading, 'c.d': 70})
	panel, switch = _sentence(dashboard, [
		{'text': 'Warmer than usual {a.b:unit}', 'detail': '{c.d:rounded} typical'},
	])
	try:
		dashboard.wait_until(lambda: switch.active is not None, message='the clause shows')
		label = switch.active
		dashboard.wait_until(lambda: label._detailBox is not None and label._detailBox.text == '70 typical', message='the detail line fills')
		assert label.textBox.text == 'Warmer than usual 61.5°'  # the muted line stays below
		assert label.textBox._boxFractions == (0.0, 0.0, 1.0, 0.66)
		assert label._detailBox._boxFractions == (0.0, 0.70, 1.0, 1.0)
		assert label._detailBox.fill_brush.color().name() == Color.role('muted').QColor.name()
	finally:
		_done(dashboard, panel)


def test_a_missing_detail_field_hides_only_the_detail_line(dashboard, live):
	_with(**{'a.b': 1, 'c.d': None})
	panel, switch = _sentence(dashboard, [
		{'text': 'Dry now', 'detail': '{c.d:unit} typical'},
	])
	try:
		dashboard.wait_until(lambda: switch.active is not None, message='the clause shows')
		label = switch.active
		assert label.textBox.text == 'Dry now'
		assert label._detailBox is not None and not label._detailBox.isVisible()
	finally:
		_done(dashboard, panel)


def test_a_stale_reading_adds_a_muted_as_of_note(dashboard, live, frozen_time, monkeypatch):
	_with(**{'a.b': 10})
	old = FROZEN_TIME.replace(microsecond=0) - timedelta(hours=2)
	monkeypatch.setattr('LevityDash.lib.ui.live_text.readingTime', lambda key: old)
	panel, switch = _sentence(dashboard, [
		{'text': 'Dry now', 'detail': '{a.b:rounded} typical'},
	], stale_after='1h')
	try:
		dashboard.wait_until(lambda: switch.active is not None, message='the clause shows')
		label = switch.active
		stamp = text_template.format_time(old, now=FROZEN_TIME, zone=ZoneInfo('America/New_York'))
		dashboard.wait_until(lambda: label._detailBox is not None and f'(as of {stamp})' in label._detailBox.text,
			message='the stale note is appended')
		assert label._detailBox.text == f'10 typical · (as of {stamp})'
	finally:
		_done(dashboard, panel)


def test_no_matching_rule_shows_nothing(dashboard, live):
	_with(**{'a.b': 0})
	panel, switch = _sentence(dashboard, [{'when': 'a.b > 0', 'text': 'Wet'}])
	try:
		dashboard.app.processEvents()
		assert switch.active is None
	finally:
		_done(dashboard, panel)


def test_a_long_line_wraps_to_two_lines_then_elides_the_last_one(dashboard):
	text = 'Dry until four in the afternoon, then rain for a while before clearing'
	panel = _sandbox(dashboard, [
		{'type': 'text', 'name': 'wrap', 'text': text, 'wrap': 2, 'margins': '0px', 'font': 'Nunito', 'weight': 'Regular',
		 'geometry': {'x': '0px', 'y': '0px', 'width': '620px', 'height': '90px'}},
		{'type': 'text', 'name': 'elide', 'text': text, 'wrap': 2, 'margins': '0px', 'font': 'Nunito', 'weight': 'Regular',
		 'geometry': {'x': '0px', 'y': '120px', 'width': '110px', 'height': '90px'}},
	])
	try:
		labels = {label.stateName: label for label in _texts(panel)}
		wrapped, elided = labels['wrap'].textBox, labels['elide'].textBox
		dashboard.refresh_all()
		dashboard.wait_until(lambda: wrapped._wrapUsed == 2, message='the wide box wraps to two lines')
		assert not wrapped._wrapElided
		assert wrapped.path().boundingRect().height() > wrapped.font().pixelSize()
		dashboard.wait_until(lambda: elided._wrapElided, message='the narrow box elides the last line')
	finally:
		_done(dashboard, panel)


def test_a_missing_field_skips_the_short_form_as_well(dashboard, live):
	_with()
	panel, switch = _sentence(dashboard, [
		{'text': 'Door open for {door.open_for:in}', 'short': 'Door open'},
		{'text': 'Door closed for now', 'short': 'Door closed'},
	], short_below=10000)
	try:
		dashboard.wait_until(lambda: switch.active is not None and switch.active.textBox.text == 'Door closed',
			message='the short clause with no value is skipped')
		VALUES['door.open_for'].set(600)
		dashboard.wait_until(lambda: switch.active.textBox.text == 'Door open', message='the short clause returns with its value')
	finally:
		_done(dashboard, panel)
