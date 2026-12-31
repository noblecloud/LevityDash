"""`type: image` with `pins:`: placement shares and bounds, fixed and slot pins, states, two sizes and the shared
pin renderer (task 54)."""
import time

import pytest
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib import valuesource
from LevityDash.lib.plugins.schema import units
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.image.item import Image as ImageItem
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.image.pins import (
	PinList, PinSet, PinSlots, mapGeo, parseBounds, parseLabelMode, parsePinDefaults, parsePins, parseSize,
	parseStyle,
)
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap import overlays
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.overlays import Layer, Point, parseLayer
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.pinpaint import paintPoint

RED = (220, 40, 30)


class _Source:
	def __init__(self, value=None):
		self.value = value
		self.callbacks = []
		self.released = False

	def get(self):
		return self.value

	def subscribe(self, callback):
		self.callbacks.append(callback)

		def unsubscribe():
			if callback in self.callbacks:
				self.callbacks.remove(callback)
		return unsubscribe

	def set(self, value):
		self.value = value
		for callback in list(self.callbacks):
			callback(value)

	def release(self):
		self.released = True
		self.callbacks.clear()


def _install(sources):
	def opener(text, label='', effect=''):
		return sources.get(text)
	valuesource.installStandIn(opener)


def _image(dashboard, width='50%', height='40%', **settings):
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': width, 'height': height})
	sandbox.state = {'items': [{
		'type': 'image', 'name': 'picture',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		**settings,
	}]}
	dashboard.app.processEvents()
	item = next(c for c in sandbox.childPanels if isinstance(c, ImageItem))
	return sandbox, item


def _grab(item, background=(255, 255, 255, 255)) -> QImage:
	rect = item.rect()
	image = QImage(max(1, int(rect.width())), max(1, int(rect.height())), QImage.Format.Format_ARGB32)
	image.fill(QColor(*background))
	painter = QPainter(image)
	item.paint(painter, None, None)
	painter.end()
	return image


def _wait(dashboard, condition, timeout=5.0, message=''):
	dashboard.wait_until(condition, timeout=timeout, message=message)


def _close(pixel, colour, tolerance=60):
	return all(abs(a - b) <= tolerance for a, b in zip(pixel, colour))


def _pixels(image, colour, tolerance=55):
	hits = []
	for y in range(image.height()):
		for x in range(image.width()):
			c = image.pixelColor(x, y)
			if _close((c.red(), c.green(), c.blue()), colour, tolerance) and c.alpha() > 100:
				hits.append((x, y))
	return hits


def _centroid(pixels):
	assert pixels, 'no pixels matched the pin colour'
	return sum(x for x, _ in pixels)/len(pixels), sum(y for _, y in pixels)/len(pixels)


def _region_diff(a: QImage, b: QImage, x0: int, y0: int, x1: int, y1: int) -> int:
	count = 0
	for y in range(max(0, y0), min(a.height(), b.height(), y1)):
		for x in range(max(0, x0), min(a.width(), b.width(), x1)):
			p, q = a.pixelColor(x, y), b.pixelColor(x, y)
			if abs(p.red() - q.red()) + abs(p.green() - q.green()) + abs(p.blue() - q.blue()) > 30:
				count += 1
	return count


# -- parsing, bounds and the Qt-free model --------------------------------------------------------------------

def test_pins_parse_fixed_pins_slots_and_both():
	pins = parsePins([
		{'x': 0.2, 'y': 0.4, 'label': 'Lounge', 'key': 'flat.temperature#lounge', 'style': 'value'},
		{'lat': 30, 'lon': 20, 'style': 'dot'},
	])
	assert isinstance(pins, PinList) and len(pins.pins) == 2
	assert pins.pins[0].style == 'value' and pins.pins[1].style == 'dot'
	assert isinstance(parsePins({'prefix': 'room'}), PinSlots)
	mixed = parsePins([{'x': 0.2, 'y': 0.2, 'style': 'dot'}, {'prefix': 'room', 'slots': 4}])
	assert isinstance(mixed, PinSet) and mixed.slots.prefix == 'room' and mixed.slots.slots == 4
	assert isinstance(parsePins({'prefix': 'room', 'fixed': [{'x': 0.1, 'y': 0.1}]}), PinSet)
	with pytest.raises(ValueError, match='x and y'):
		parsePins([{'label': 'Lounge'}])
	with pytest.raises(ValueError, match='setting'):
		parsePins([{'x': 0.1, 'y': 0.1, 'colour': 'red'}])
	assert parseStyle('value') == 'value' and parseStyle('alert') == 'alert'
	with pytest.raises(ValueError):
		parseStyle('triangle')


def test_bounds_map_lat_lon_to_the_picture_and_refuse_bad_ranges():
	bounds = parseBounds({'west': -10, 'east': 10, 'south': 40, 'north': 50})
	assert bounds == (-10, 40, 10, 50)
	assert parseBounds([-10, 40, 10, 50]) == bounds
	x, y = mapGeo(40.0, 0.0, bounds)
	assert x == pytest.approx(0.5) and y == pytest.approx((50.0 - 40.0)/10.0)
	x, y = mapGeo(50.0, 10.0, bounds)
	assert (x, y) == pytest.approx((1.0, 0.0))
	with pytest.raises(ValueError, match='west'):
		parseBounds([10, 40, -10, 50])
	with pytest.raises(ValueError, match='bounds'):
		parseBounds([1, 2, 3])


def test_defaults_and_sizes_read_shares_and_label_modes():
	defaults = parsePinDefaults({'size': '5%', 'label': 'on-near', 'color': {'scale': '$temperature', 'of': 'value'}})
	assert defaults.size == pytest.approx(0.05) and defaults.label == 'on-near'
	assert parseSize('2.5%') == pytest.approx(0.025)
	assert parseLabelMode(True) == 'always' and parseLabelMode(False) == 'off' and parseLabelMode('on-near') == 'on-near'
	with pytest.raises(ValueError):
		parsePinDefaults({'size': '5px'})
	with pytest.raises(ValueError, match='setting'):
		parsePinDefaults({'shadow': True})
	assert parsePinDefaults(None).stale_after == 900.0


def test_overlay_layers_accept_the_shared_pin_kinds_and_points_carry_values():
	layer = parseLayer({'kind': 'alert', 'source': 'replay:lightning'})
	assert layer.kind == 'alert'
	assert parseLayer({'kind': 'value'}).kind == 'value'
	with pytest.raises(ValueError, match='kind'):
		parseLayer({'kind': 'star'})
	point = overlays.KeySource._point({'lat': 1.0, 'lon': 2.0, 'time': 3.0, 'value': 21.5, 'kind': 'alert', 'text': '21.5°'})
	assert point.value == 21.5 and point.kind == 'alert' and point.text == '21.5°'


def test_separate_nudges_the_later_overlapping_box_away_and_leaves_far_ones():
	boxes = [(0, 0, 40, 20), (10, 4, 40, 20), (200, 200, 40, 20)]
	offsets = overlays.separate(boxes, gap=2.0)
	assert offsets[0] == (0.0, 0.0)
	assert offsets[1] != (0.0, 0.0)
	assert offsets[2] == (0.0, 0.0)
	# the nudged box no longer overlaps the first once shifted
	ax, ay = boxes[0][0] + offsets[0][0], boxes[0][1] + offsets[0][1]
	bx, by = boxes[1][0] + offsets[1][0], boxes[1][1] + offsets[1][1]
	assert bx >= ax + boxes[0][2] + 2 - 0.01 or by >= ay + boxes[0][3] + 2 - 0.01


# -- painting and placement ------------------------------------------------------------------------------------

def test_a_pin_pixel_position_scales_with_the_box_and_moves_with_x(dashboard):
	sandboxes = []
	try:
		for width in ('60%', '30%'):
			sandbox, item = _image(
				dashboard, width=width, height='60%', source='missing-picture.svg',
				pins=[{'x': 0.25, 'y': 0.5, 'style': 'dot'}],
				**{'pin-defaults': {'size': '10%', 'color': '#dc281e', 'label': 'off'}},
			)
			sandboxes.append((sandbox, item))
			cx, cy = _centroid(_pixels(_grab(item), RED))
			rect = item.marginRect
			expected_x = rect.left() + rect.width()*0.25
			expected_y = rect.top() + rect.height()*0.5
			assert cx == pytest.approx(expected_x, abs=4)
			assert cy == pytest.approx(expected_y, abs=4)
		wide, narrow = [item for _, item in sandboxes]
		# the same share of a box twice as wide sits twice as far inside the left edge (same origin here)
		assert wide.marginRect.width() == pytest.approx(narrow.marginRect.width()*2, rel=0.02)
		cx_wide = _centroid(_pixels(_grab(wide), RED))[0] - wide.marginRect.left()
		cx_narrow = _centroid(_pixels(_grab(narrow), RED))[0] - narrow.marginRect.left()
		assert cx_wide == pytest.approx(cx_narrow*2, rel=0.03)
	finally:
		for sandbox, _ in sandboxes:
			sandbox.delete()


def test_a_lat_lon_pin_uses_the_images_bounds_and_needs_them(dashboard, caplog):
	sources = {'flat.temperature#pocket': _Source(units.unitDict['c'](21.4))}
	_install(sources)
	sandbox = None
	try:
		with caplog.at_level('WARNING'):
			sandbox, item = _image(
				dashboard, source='missing-picture.svg',
				pins=[{'lat': 45.0, 'lon': 10.0, 'style': 'dot'}],
				bounds=[0, 40, 20, 50],
			)
			assert len(item._pins) == 1
			assert item._pins[0].point.x == pytest.approx(0.5)
			assert item._pins[0].point.y == pytest.approx(0.5)
			sandbox.delete()
			sandbox = None
			sandbox, item = _image(dashboard, source='missing-picture.svg', pins=[{'lat': 45.0, 'lon': 10.0}])
			assert item._pins == []
			assert any('no bounds' in r.getMessage() for r in caplog.records)
	finally:
		if sandbox is not None:
			sandbox.delete()
		valuesource.installStandIn(None)


def test_fixed_and_slot_pins_share_one_picture_with_a_hollow_pin_and_an_alert(dashboard):
	sources = {
		'flat.temperature#lounge': _Source(units.unitDict['c'](21.4)),
		'flat.moisture#plant': _Source(None),
		'room.count': _Source(1),
		'room.1.x': _Source(0.68),
		'room.1.y': _Source(0.78),
		'room.1.label': _Source('Kitchen'),
		'room.1.value': _Source(units.unitDict['c'](22.6)),
	}
	_install(sources)
	sandbox = None
	try:
		sandbox, item = _image(
			dashboard, source='missing-picture.svg',
			pins=[
				{'x': 0.2, 'y': 0.2, 'label': 'Lounge', 'key': 'flat.temperature#lounge', 'style': 'value'},
				{'x': 0.4, 'y': 0.2, 'label': 'Plant', 'key': 'flat.moisture#plant', 'style': 'value'},
				{'x': 0.4, 'y': 0.8, 'label': 'Hall', 'key': 'flat.temperature#lounge', 'style': 'alert'},
				{'prefix': 'room', 'slots': 3},
			],
			**{'pin-defaults': {'size': '6%', 'color': '#dc281e', 'label': 'always', 'units': 'off', 'precision': 1, 'style': 'value'}},
		)
		_wait(dashboard, lambda: len(item._pins) == 4, message='three fixed pins and one slot pin')
		by_label = {pin.point.label: pin for pin in item._pins}
		assert set(by_label) == {'Lounge', 'Plant', 'Hall', 'Kitchen'}
		lounge, plant, hall, kitchen = by_label['Lounge'], by_label['Plant'], by_label['Hall'], by_label['Kitchen']
		assert lounge.style == 'value'
		assert item._pinTextFor(lounge, lounge.raw) == '21.4'
		assert plant.raw is None and item._pinTextFor(plant, plant.raw) is None  # never a zero
		assert hall.style == 'alert'
		assert kitchen.slot == 1 and kitchen.point.x == pytest.approx(0.68) and kitchen.point.y == pytest.approx(0.78)
		assert item._pinTextFor(kitchen, kitchen.raw) == '22.6'
		image = _grab(item)
		# the value pin is a solid red dot; the no-reading pin is hollow, so its centre is not red
		rect = item.marginRect
		lx = rect.left() + rect.width()*0.2
		ly = rect.top() + rect.height()*0.2
		px = rect.left() + rect.width()*0.4
		py = rect.top() + rect.height()*0.2
		lounge_pixel = image.pixelColor(int(lx), int(ly))
		assert _close((lounge_pixel.red(), lounge_pixel.green(), lounge_pixel.blue()), RED, 70)
		plant_centre = image.pixelColor(int(px), int(py))
		assert not _close((plant_centre.red(), plant_centre.green(), plant_centre.blue()), RED, 30)
		# hollow ring still draws red around the centre
		near_plant = _pixels(image, RED)
		assert any(abs(x - px) <= 30 and abs(y - py) <= 30 for x, y in near_plant)
		# the count hides slots above it
		sources['room.count'].set(0)
		_wait(dashboard, lambda: not kitchen.shown)
		sources['room.count'].set(1)
		_wait(dashboard, lambda: kitchen.shown)
	finally:
		if sandbox is not None:
			sandbox.delete()
		valuesource.installStandIn(None)


def test_labels_and_units_follow_the_density_and_text_can_animate(dashboard):
	sources = {'flat.temperature#lounge': _Source(units.unitDict['c'](21.4))}
	_install(sources)
	sandbox = None
	try:
		sandbox, item = _image(
			dashboard, source='missing-picture.svg',
			pins=[{'x': 0.3, 'y': 0.4, 'label': 'Lounge', 'key': 'flat.temperature#lounge', 'style': 'value'}],
			**{'pin-defaults': {'size': '5%', 'color': '#dc281e', 'label': 'on-near', 'units': 'on-near', 'precision': 1,
			                    'change-animation': 'fade 1s'}},
		)
		_wait(dashboard, lambda: len(item._pins) == 1 and item._pins[0].raw is not None)
		pin = item._pins[0]
		item._densityName = lambda: 'room'
		assert item._pinShowLabels() is False and item._pinShowUnits() is False
		assert item._pinTextFor(pin, pin.raw) == '21.4'
		rect = item.marginRect
		base = max(3.0, min(rect.width(), rect.height())*0.05/2)
		px = rect.left() + rect.width()*0.3
		py = rect.top() + rect.height()*0.4
		label_box = (int(px - base*2.2), int(py + base*2.2), int(px + base*2.2), int(py + base*4.8))
		room_image = _grab(item)
		item._densityName = lambda: 'near'
		assert item._pinShowLabels() is True and item._pinShowUnits() is True
		assert item._pinTextFor(pin, pin.raw) == '21.4°'
		near_image = _grab(item)
		assert _region_diff(room_image, near_image, *label_box) > 20  # the label appears beneath the pin up close
		# a new reading starts the fade on the old text
		sources['flat.temperature#lounge'].set(units.unitDict['c'](23.8))
		_wait(dashboard, lambda: pin.prev_text == '21.4°')
		assert pin.change_at is not None and pin.change_dur == pytest.approx(1.0)
		grab = _grab(item)
		assert grab.width() > 0
	finally:
		if sandbox is not None:
			sandbox.delete()
		valuesource.installStandIn(None)


def test_a_stale_pin_dims_with_an_age_while_the_others_stay_normal(dashboard):
	sources = {
		'flat.temperature#one': _Source(units.unitDict['c'](21.4)),
		'flat.temperature#two': _Source(units.unitDict['c'](23.8)),
	}
	_install(sources)
	sandbox = None
	try:
		sandbox, item = _image(
			dashboard, source='missing-picture.svg',
			pins=[
				{'x': 0.25, 'y': 0.5, 'label': 'One', 'key': 'flat.temperature#one', 'style': 'value'},
				{'x': 0.75, 'y': 0.5, 'label': 'Two', 'key': 'flat.temperature#two', 'style': 'value'},
			],
			**{'pin-defaults': {'size': '8%', 'color': '#dc281e', 'label': 'off', 'units': 'off', 'precision': 1, 'stale-after': '160ms'}},
		)
		_wait(dashboard, lambda: len(item._pins) == 2 and all(p.raw is not None for p in item._pins))
		time.sleep(0.08)
		sources['flat.temperature#two'].set(units.unitDict['c'](24.5))  # Two keeps fresh
		one, two = item._pins
		_wait(dashboard, lambda: one.stale, timeout=5, message='One goes stale')
		assert not two.stale
		image = _grab(item)
		rect = item.marginRect
		p1 = image.pixelColor(int(rect.left() + rect.width()*0.25), int(rect.top() + rect.height()*0.5))
		p2 = image.pixelColor(int(rect.left() + rect.width()*0.75), int(rect.top() + rect.height()*0.5))
		# the stale one is dimmed towards the white ground; the fresh one keeps its red
		assert _close((p2.red(), p2.green(), p2.blue()), RED, 70)
		assert abs(p1.red() - p2.red()) + abs(p1.green() - p2.green()) + abs(p1.blue() - p2.blue()) > 30
	finally:
		if sandbox is not None:
			sandbox.delete()
		valuesource.installStandIn(None)


def test_a_whole_slot_source_outage_dims_every_slot_pin_together(dashboard):
	sources = {
		'room.count': _Source(1),
		'room.1.x': _Source(0.3), 'room.1.y': _Source(0.4), 'room.1.label': _Source('Kitchen'),
		'room.1.value': _Source(units.unitDict['c'](22.6)),
	}
	_install(sources)
	sandbox = None
	try:
		sandbox, item = _image(
			dashboard, source='missing-picture.svg', pins=[{'prefix': 'room', 'slots': 2}],
			**{'pin-defaults': {'size': '5%', 'color': '#dc281e', 'label': 'off', 'units': 'off', 'style': 'value'}},
		)
		_wait(dashboard, lambda: len(item._pins) == 1 and item._pins[0].raw is not None)
		pin = item._pins[0]
		assert not pin.outage and item._pinStaleState(pin, time.time())[0] is False
		sources['room.count'].set(None)
		_wait(dashboard, lambda: pin.outage)
		stale, age = item._pinStaleState(pin, time.time())
		assert stale and age is not None and age >= 0
		image = _grab(item)
		rect = item.marginRect
		px = image.pixelColor(int(rect.left() + rect.width()*0.3), int(rect.top() + rect.height()*0.4))
		assert not _close((px.red(), px.green(), px.blue()), RED, 25)  # dimmed
		sources['room.count'].set(1)
		_wait(dashboard, lambda: not pin.outage)
		assert item._pinStaleState(pin, time.time())[0] is False
	finally:
		if sandbox is not None:
			sandbox.delete()
		valuesource.installStandIn(None)


def test_a_pin_colour_follows_its_value_through_a_scale_and_a_missing_one_falls_back(dashboard):
	sources = {
		'flat.temperature#cold': _Source(units.unitDict['c'](-5.0)),
		'flat.temperature#hot': _Source(units.unitDict['c'](35.0)),
	}
	_install(sources)
	sandbox = None
	try:
		sandbox, item = _image(
			dashboard, source='missing-picture.svg',
			pins=[
				{'x': 0.2, 'y': 0.3, 'label': 'Cold', 'key': 'flat.temperature#cold', 'style': 'value'},
				{'x': 0.7, 'y': 0.3, 'label': 'Hot', 'key': 'flat.temperature#hot', 'style': 'value'},
				{'x': 0.5, 'y': 0.8, 'label': 'Gone', 'key': 'flat.temperature#gone', 'style': 'value'},
			],
			**{'pin-defaults': {'size': '5%', 'color': {'scale': '$temperature', 'of': 'value'}, 'label': 'off', 'units': 'off'}},
		)
		_wait(dashboard, lambda: len(item._pins) == 3)
		cold, hot, gone = item._pins
		assert cold.raw is not None and hot.raw is not None and gone.raw is None
		cold_colour = item._pinColor(cold).QColor
		hot_colour = item._pinColor(hot).QColor
		gone_colour = item._pinColor(gone).QColor
		assert cold_colour.name() != hot_colour.name()
		assert gone_colour.name() != cold_colour.name() and gone_colour.name() != hot_colour.name()
	finally:
		if sandbox is not None:
			sandbox.delete()
		valuesource.installStandIn(None)


def test_two_pins_at_one_spot_nudge_one_away_with_a_leader_to_its_true_place(dashboard):
	sources = {'flat.temperature#one': _Source(units.unitDict['c'](21.4)), 'flat.temperature#two': _Source(units.unitDict['c'](23.8))}
	_install(sources)
	sandbox = None
	try:
		sandbox, item = _image(
			dashboard, source='missing-picture.svg',
			pins=[
				{'x': 0.5, 'y': 0.5, 'label': 'One', 'key': 'flat.temperature#one', 'style': 'value'},
				{'x': 0.5, 'y': 0.5, 'label': 'Two', 'key': 'flat.temperature#two', 'style': 'value'},
			],
			**{'pin-defaults': {'size': '6%', 'color': '#dc281e', 'label': 'always', 'units': 'off', 'precision': 1, 'style': 'value'}},
		)
		_wait(dashboard, lambda: len(item._pins) == 2 and all(p.raw is not None for p in item._pins))
		first, second = item._pins
		_grab(item)
		assert first.point.anchor is None  # the first stays put
		assert second.point.anchor is not None  # the later one was moved and points back
		rect = item.marginRect
		assert second.point.anchor == pytest.approx((rect.left() + rect.width()*0.5, rect.top() + rect.height()*0.5), abs=2)
	finally:
		if sandbox is not None:
			sandbox.delete()
		valuesource.installStandIn(None)


# -- one shared renderer for map and picture -------------------------------------------------------------------

def _paint(kind_layer: str, point_kind=None) -> QImage:
	image = QImage(240, 120, QImage.Format.Format_ARGB32)
	image.fill(QColor(255, 255, 255, 255))
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	layer = Layer(kind=kind_layer, shape='dot', color='#dc281e', flash=0.0, fade=1e9, floor=1.0, label=True, label_size=1.05)
	point = Point(0.0, 0.0, 0.0, label='Hall', value='71%', kind=point_kind)
	paintPoint(painter, layer, point, 1.0, 90.0, 60.0, 12.0, 0.0, (), bounds=QRectF(0, 0, 240, 120))
	painter.end()
	return image


def test_the_map_and_the_picture_draw_a_kind_alert_pin_the_same_way():
	# map: the layer says `kind: alert`; picture: the pin says `style: alert` and sets Point.kind. One renderer.
	map_image = _paint('alert')
	picture_image = _paint('dot', point_kind='alert')
	assert map_image == picture_image
	assert map_image != _paint('value')
	# the hollow value pin (no reading) is distinct: no `value`, never a zero
	empty = QImage(240, 120, QImage.Format.Format_ARGB32)
	empty.fill(QColor(255, 255, 255, 255))
	painter = QPainter(empty)
	layer = Layer(kind='value', shape='dot', color='#dc281e', flash=0.0, fade=1e9, floor=1.0)
	paintPoint(painter, layer, Point(0.0, 0.0, 0.0, label='Plant'), 1.0, 60.0, 60.0, 12.0, 0.0, ())
	painter.end()
	assert empty != QImage(240, 120, QImage.Format.Format_ARGB32)
	centre = empty.pixelColor(60, 60)
	assert not _close((centre.red(), centre.green(), centre.blue()), RED, 30)


def test_pins_are_still_drawn_when_the_picture_fails(dashboard):
	sandbox = None
	try:
		sandbox, item = _image(
			dashboard, source='missing-picture.svg',
			pins=[{'x': 0.4, 'y': 0.6, 'style': 'dot'}],
			**{'pin-defaults': {'size': '12%', 'color': '#dc281e', 'label': 'off'}},
		)
		_wait(dashboard, lambda: item._failedFor is not None)
		assert item._picture is None and item._error is None
		image = _grab(item, background=(0, 0, 0, 255))
		hits = _pixels(image, RED)
		assert hits, 'the pin was not drawn on the plain card'
		cx, cy = _centroid(hits)
		rect = item.marginRect
		assert cx == pytest.approx(rect.left() + rect.width()*0.4, abs=4)
		assert cy == pytest.approx(rect.top() + rect.height()*0.6, abs=4)
	finally:
		if sandbox is not None:
			sandbox.delete()
