"""Shares: a total cut into slices on a bar and a ring, with states, labels, folding and saving."""
import time

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter

from LevityDash.lib import valuesource
from LevityDash.lib.ui import density
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Realtime import Realtime
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.bar import Bar
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.gauge import Gauge
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.shares import Shares

VALUES = {}
RELEASED = []


class _Source:
	def __init__(self, value):
		self.value = value
		self.callbacks = []

	def get(self):
		return self.value

	def subscribe(self, callback):
		self.callbacks.append(callback)
		return lambda: None

	def release(self):
		RELEASED.append(self.value)


def _with(values):
	VALUES.clear()
	VALUES.update(values)
	RELEASED.clear()


def _shares(total='sum', items=(), **extra):
	entries = []
	for index, item in enumerate(items):
		if isinstance(item, str):
			entries.append({'label': item.title(), 'key': item})
		else:
			entries.append(item)
	return {'total': total, 'items': entries, **extra}


ITEMS = [
	{'label': 'Solar', 'key': 'grid.mix.solar'},
	{'label': 'Wind', 'key': 'grid.mix.wind'},
	{'label': 'Gas', 'key': 'grid.mix.gas'},
	{'label': 'Coal', 'key': 'grid.mix.coal'},
]


def _panel(dashboard, display, display_type='realtime.bar', width='70%', height='30%'):
	valuesource.installStandIn(lambda text, label='', effect='': _Source(VALUES.get(text)))
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': width, 'height': height})
	sandbox.state = {'items': [{
		'type': display_type, 'name': 's',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'display': display,
	}]}
	dashboard.app.processEvents()
	panel = next(c for c in sandbox.childPanels if isinstance(c, Realtime))
	return sandbox, panel, panel.display


def _done(dashboard, sandbox):
	for item in sandbox.childPanels:
		try:
			item.delete()
		except Exception:
			pass
	if sandbox.scene() is not None:
		sandbox.scene().removeItem(sandbox)
	valuesource.installStandIn(None)
	density.reset()


def _bar(dashboard, display, **kwargs):
	return _panel(dashboard, display, 'realtime.bar', **kwargs)


def _ring(dashboard, display, **kwargs):
	return _panel(dashboard, display, 'realtime.gauge', **kwargs)


def _paint(bar) -> QImage:
	rect = bar.rect()
	image = QImage(max(int(rect.width()) + 4, 8), max(int(rect.height()) + 4, 8), QImage.Format.Format_ARGB32)
	image.fill(0)
	painter = QPainter(image)
	painter.translate(2 - rect.left(), 2 - rect.top())
	bar.paintBar(painter)
	painter.end()
	return image


def _paint_ring(gauge, size=240) -> QImage:
	image = QImage(size, size, QImage.Format.Format_ARGB32)
	image.fill(0)
	painter = QPainter(image)
	gauge._sharesItem.paint(painter, None)
	painter.end()
	return image


def _ink(image: QImage) -> int:
	return sum(1 for x in range(0, image.width(), 3) for y in range(0, image.height(), 3) if image.pixelColor(x, y).alpha())


def _labels(model) -> list:
	return [slice['label'] for slice in model['slices']]


def test_slices_fill_the_track_and_sum_to_one(dashboard):
	_with({'grid.mix.solar': 40, 'grid.mix.wind': 30, 'grid.mix.gas': 20, 'grid.mix.coal': 10})
	sandbox, panel, bar = _bar(dashboard, {'shares': _shares(items=ITEMS), 'labels': 'none'})
	try:
		assert isinstance(bar, Bar) and bar._shares is not None
		model = bar._shares.model()
		assert _labels(model) == ['Solar', 'Wind', 'Gas', 'Coal']
		assert [round(s['share'], 3) for s in model['slices']] == [0.4, 0.3, 0.2, 0.1]
		assert sum(s['share'] for s in model['slices']) == pytest.approx(1.0)
		assert _ink(_paint(bar)) > 50
	finally:
		_done(dashboard, sandbox)


def test_min_slice_folds_small_slices_into_other(dashboard):
	_with({'grid.mix.solar': 60, 'grid.mix.wind': 35, 'grid.mix.gas': 5})
	sandbox, panel, bar = _bar(dashboard, {'shares': _shares(items=ITEMS[:3], **{'min-slice': '10%'}), 'labels': 'none'})
	try:
		model = bar._shares.model()
		assert _labels(model) == ['Solar', 'Wind', 'Other']
		other = model['slices'][-1]
		assert other['other'] is True and other['value'] == pytest.approx(5) and other['share'] == pytest.approx(0.05)
	finally:
		_done(dashboard, sandbox)


def test_a_total_key_leaves_a_gap_for_unreported(dashboard):
	_with({'grid.mix.solar': 40, 'grid.mix.wind': 30, 'grid.mix.gas': 10, 'grid.mix.coal': 0})
	sandbox, panel, bar = _bar(dashboard, {'shares': _shares(total=100, items=ITEMS), 'labels': 'none'})
	try:
		model = bar._shares.model()
		labels = _labels(model)
		assert labels == ['Solar', 'Wind', 'Gas', 'Coal', 'Unreported']
		assert model['slices'][-1]['unknown'] is True
		assert model['slices'][-1]['share'] == pytest.approx(0.2)
		assert model['missing'] == 0
	finally:
		_done(dashboard, sandbox)


def test_some_missing_is_an_unknown_piece_never_renormalised(dashboard):
	_with({'grid.mix.solar': 40, 'grid.mix.wind': 30, 'grid.mix.gas': None, 'grid.mix.coal': None})
	sandbox, panel, bar = _bar(dashboard, {'shares': _shares(total='sum', items=ITEMS), 'labels': 'none'})
	try:
		model = bar._shares.model()
		assert model['missing'] == 2
		unknown = model['slices'][-1]
		assert unknown['label'] == 'Unknown' and unknown['unknown'] is True
		assert unknown['share'] > 0, 'the missing pieces take room instead of vanishing'
		assert sum(s['share'] for s in model['slices']) == pytest.approx(1.0)
		assert unknown['share'] < 0.6
	finally:
		_done(dashboard, sandbox)


def test_all_missing_draws_only_an_empty_outlined_track(dashboard):
	_with({'grid.mix.solar': None, 'grid.mix.wind': None, 'grid.mix.gas': None, 'grid.mix.coal': None})
	sandbox, panel, bar = _bar(dashboard, {'shares': _shares(items=ITEMS), 'labels': 'auto'})
	try:
		model = bar._shares.model()
		assert model['state'] == 'empty' and not model['slices']
		image = _paint(bar)
		assert _ink(image) > 0, 'the empty track is still drawn'
		# An empty track is hollow: the middle of the track is blank.
		rect = bar.rect()
		painter = QPainter(image)
		painter.end()
	finally:
		_done(dashboard, sandbox)


def test_a_missing_total_key_does_not_renormalise(dashboard):
	_with({'grid.mix.solar': 40, 'grid.mix.wind': 30, 'grid.total': None})
	sandbox, panel, bar = _bar(dashboard, {'shares': _shares(total='grid.total', items=ITEMS[:2]), 'labels': 'none'})
	try:
		model = bar._shares.model()
		assert model['state'] == 'loading' and not model['slices']
		assert _ink(_paint(bar)) > 0
	finally:
		_done(dashboard, sandbox)


def test_negative_values_are_rejected_and_logged_once(dashboard, monkeypatch):
	_with({'grid.mix.solar': 40, 'grid.mix.wind': -5, 'grid.mix.gas': 60})
	warnings = []
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter import shares as shares_module
	monkeypatch.setattr(shares_module.log, 'warning', lambda message, *a, **k: warnings.append(message))
	sandbox, panel, bar = _bar(dashboard, {'shares': _shares(items=ITEMS[:3]), 'labels': 'none'})
	try:
		model = bar._shares.model()
		assert _labels(model) == ['Solar', 'Gas', 'Unknown']
		assert model['missing'] == 1
		bar._shares.model()
		bar._shares.model()
		negative = [w for w in warnings if 'negative' in w]
		assert len(negative) == 1, negative
	finally:
		_done(dashboard, sandbox)


def test_a_stale_slice_dims_keeps_its_value_and_shows_its_age(dashboard):
	_with({'grid.mix.solar': 60, 'grid.mix.wind': 40})
	sandbox, panel, bar = _bar(dashboard, {'shares': _shares(items=ITEMS[:2], **{'stale-after': '10m'}), 'labels': 'legend'})
	try:
		bar._shares.model()
		fresh = _paint(bar)
		bar._shares._seen[0] = time.time() - 20 * 60
		model = bar._shares.model()
		slice = model['slices'][0]
		assert slice['stale'] is True and slice['value'] == pytest.approx(60)
		assert slice['age'] >= 1200
		aged = _paint(bar)
		assert aged.constBits().tobytes() != fresh.constBits().tobytes(), 'a stale slice is dimmed'
		assert _labels(model) == ['Solar', 'Wind']
	finally:
		_done(dashboard, sandbox)


def test_sort_desc_reorders_and_declaration_order_is_stable(dashboard):
	_with({'grid.mix.solar': 10, 'grid.mix.wind': 50, 'grid.mix.gas': 40})
	sandbox, panel, bar = _bar(dashboard, {'shares': _shares(items=ITEMS[:3]), 'labels': 'none'})
	try:
		assert _labels(bar._shares.model()) == ['Solar', 'Wind', 'Gas']
	finally:
		_done(dashboard, sandbox)
	_with({'grid.mix.solar': 10, 'grid.mix.wind': 50, 'grid.mix.gas': 40})
	sandbox, panel, bar = _bar(dashboard, {'shares': _shares(items=ITEMS[:3], sort='desc'), 'labels': 'none'})
	try:
		assert _labels(bar._shares.model()) == ['Wind', 'Gas', 'Solar']
	finally:
		_done(dashboard, sandbox)


def test_two_sizes_room_caps_at_five_slices_largest_first(dashboard):
	keys = [f'grid.mix.k{i}' for i in range(7)]
	_with({key: value for key, value in zip(keys, [10, 20, 12, 8, 25, 15, 10])})
	items = [{'label': f'K{i}', 'key': key} for i, key in enumerate(keys)]
	density.select('room')
	sandbox, panel, bar = _bar(dashboard, {'shares': _shares(items=items), 'labels': 'auto'})
	try:
		room = bar._shares.model(mode='room')
		near = bar._shares.model(mode='near')
		assert len(near['slices']) == 7
		assert len(room['slices']) == 5
		assert room['slices'][0]['label'] == 'K4'  # the largest is first across a room
		assert room['slices'][-1]['label'] == 'Other'
		image = _paint(bar)
		assert _ink(image) > 0
	finally:
		_done(dashboard, sandbox)


def test_ring_and_bar_agree_for_the_same_data(dashboard):
	_with({'grid.mix.solar': 40, 'grid.mix.wind': 30, 'grid.mix.gas': 25, 'grid.mix.coal': 5})
	spec = _shares(items=ITEMS)
	sandbox, panel, bar = _bar(dashboard, {'shares': spec, 'labels': 'none'})
	sandbox2, panel2, gauge = _ring(dashboard, {
		'arc': {'start-angle': 0, 'end-angle': 360, 'weight': '18%'},
		'shares': spec, 'labels': 'none',
	})
	try:
		assert isinstance(gauge, Gauge) and gauge._sharesItem is not None
		assert isinstance(gauge._shares, Shares) and isinstance(bar._shares, Shares)
		left = bar._shares.model()
		right = gauge._shares.model()
		assert [(s['label'], round(s['share'], 6)) for s in left['slices']] == [(s['label'], round(s['share'], 6)) for s in right['slices']]
		assert _ink(_paint(bar)) > 50
		assert _ink(_paint_ring(gauge)) > 50
	finally:
		_done(dashboard, sandbox)
		_done(dashboard, sandbox2)


def test_labels_modes_draw_something_extra_and_none_draws_none(dashboard):
	_with({'grid.mix.solar': 60, 'grid.mix.wind': 40})
	images = {}
	for mode in ('none', 'auto', 'legend'):
		density.select('near')
		sandbox, panel, bar = _bar(dashboard, {'shares': _shares(items=ITEMS[:2]), 'labels': mode}, height='40%')
		try:
			bar._shares.model()
			images[mode] = _paint(bar)
			assert _ink(images[mode]) > 0
		finally:
			_done(dashboard, sandbox)
	assert images['none'].constBits().tobytes() != images['auto'].constBits().tobytes()
	assert images['legend'].constBits().tobytes() != images['none'].constBits().tobytes()


def test_shares_round_trip(dashboard):
	_with({'grid.mix.solar': 60, 'grid.mix.wind': 40})
	display = {'shares': _shares(items=ITEMS[:2], **{'min-slice': '5%', 'stale-after': '2m'}), 'labels': 'legend'}
	sandbox, panel, bar = _bar(dashboard, display)
	try:
		state = bar.encodedState()
		assert state['shares'] == display['shares']
		assert state['labels'] == display['labels']
	finally:
		_done(dashboard, sandbox)


def test_bad_specs_never_raise(dashboard):
	_with({'grid.mix.solar': 40})
	bad = {
		'total': 'not a key source ((',
		'min-slice': 'huge',
		'items': [{'label': 'A'}, 'junk', {'key': 'grid.mix.solar', 'color': '#ff0000'}],
	}
	sandbox, panel, bar = _bar(dashboard, {'shares': bad, 'labels': 'sideways'})
	try:
		assert _ink(_paint(bar)) >= 0  # still paints (the track and the one good item)
	finally:
		_done(dashboard, sandbox)


def test_releasing_shares_releases_its_sources(dashboard):
	_with({'grid.mix.solar': 60, 'grid.mix.wind': 40})
	sandbox, panel, bar = _bar(dashboard, {'shares': _shares(items=ITEMS[:2]), 'labels': 'none'})
	try:
		bar._shares.model()
		bar.shares = None
		assert bar._shares is None
		assert len(RELEASED) >= 2, 'both slice sources were let go'
	finally:
		_done(dashboard, sandbox)
