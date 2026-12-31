"""`type: zone-plot`: the zone states, resampling, the ETA, comfort, states and rendering."""
from datetime import datetime, timedelta

import pytest
import yaml
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui.colors import comfort
from LevityDash.lib.ui.frontends.PySide.Modules import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import feed as polar_feed
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.series import Series
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.zoneplot import model
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.zoneplot.item import ZonePlot
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.zoneplot.model import (
	AxisError, Shape, axisZone, etaSeconds, formatEta, formatValue, parseAxis, parseShape, parseTrail,
	resampleTrail, velocity, zoneState,
)
from LevityDash.lib.utils.shared import now as localNow

PAPER = '#f4f2ed'


class _Feed:
	def __init__(self, series):
		self.series = series if isinstance(series, Series) else Series()
		self.closed = False

	def close(self):
		self.closed = True


def _series(offset_hours, values, unit='', now=None):
	now = now or localNow()
	times = [now + timedelta(hours=offset_hours + i) for i in range(len(values))]
	return Series(times, values, unit=unit, now=values[-1] if values else None)


def _plot(dashboard, xseries, yseries, **settings):
	"""Make a zone-plot item in a sandbox, with each key answered by a made-up series."""
	sources = {'a.x': xseries, 'a.y': yseries}
	polar_feed.installStandIn(lambda text, changed: _Feed(sources.get(text)))
	sandbox = Panel(parent=dashboard.scene.base, geometry={'x': '0%', 'y': '0%', 'width': '50%', 'height': '40%'})
	item_state = {
		'type': 'zone-plot',
		'geometry': {'x': '0%', 'y': '0%', 'width': '100%', 'height': '100%'},
		'x': {'key': 'a.x', 'range': [0, 10], 'zone': [2, 8], 'title': 'Temp'},
		'y': {'key': 'a.y', 'range': [0, 10], 'zone': [2, 8], 'title': 'pH'},
		**settings,
	}
	sandbox.state = {'items': [item_state]}
	dashboard.app.processEvents()
	item = next(c for c in sandbox.childPanels if isinstance(c, ZonePlot))
	return sandbox, item


def _done(dashboard, sandbox):
	for item in list(sandbox.childPanels):
		item.delete()
	sandbox.scene().removeItem(sandbox)
	polar_feed.installStandIn(None)


def _paint(item, width=None, height=None) -> QImage:
	rect = item.rect()
	width = int(width or max(1, rect.width()))
	height = int(height or max(1, rect.height()))
	image = QImage(width, height, QImage.Format.Format_ARGB32)
	image.fill(QColor(PAPER))
	painter = QPainter(image)
	painter.scale(width / max(1.0, rect.width()), height / max(1.0, rect.height()))
	item.paint(painter, None, None)
	painter.end()
	return image


def _bytes(image: QImage) -> bytes:
	return image.constBits().tobytes()


def _centre(image: QImage):
	pixel = image.pixelColor(image.width() // 2, image.height() // 2)
	return pixel.red(), pixel.green(), pixel.blue()


def _red_dominant(image: QImage) -> int:
	return sum(
		1 for x in range(0, image.width(), 3) for y in range(0, image.height(), 3)
		if (c := image.pixelColor(x, y)).red() > 150 and c.green() < 100 and c.blue() < 100
	)


# -- the maths ---------------------------------------------------------------------------------

def test_a_straight_line_drift_gives_its_eta_exactly():
	t0 = 1000.0
	# x moves 1 unit a minute, 10 to 16; y sits in the middle of the zone.
	points = [(t0 + i * 60, 10 + i, 5.0) for i in range(6)]
	vx, vy = velocity(points, t0 + 5 * 60)
	assert vx == pytest.approx(1 / 60, rel=1e-6)
	assert vy == pytest.approx(0.0, abs=1e-9)
	shape = Shape('rect')
	# at x=14, the zone's high edge (15) is one minute away
	eta = etaSeconds(14.0, 5.0, vx, vy, shape, (0, 15), (0, 10))
	assert eta == pytest.approx(60.0, abs=1.0)
	# an ellipse's edge is crossed later
	ellipse = etaSeconds(0.0, 0.0, 1.0, 0.0, Shape('ellipse'), (-10, 10), (-10, 10))
	assert ellipse == pytest.approx(10.0, abs=1e-6)


def test_eta_is_none_when_still_outside_or_not_moving_out():
	shape = Shape('rect')
	zone = (0, 10)
	assert etaSeconds(5.0, 5.0, 0.0, 0.0, shape, zone, zone) is None
	assert etaSeconds(-2.0, 5.0, -1.0, 0.0, shape, zone, zone) is None
	assert etaSeconds(5.0, 5.0, 10.0, 0.0, shape, zone, zone) == pytest.approx(0.5)


def test_zone_states_and_shapes():
	rect = Shape('rect')
	zone = (0, 10)
	assert zoneState(5, 5, rect, zone, zone) == 'inside'
	assert zoneState(9.5, 5, rect, zone, zone) == 'near'   # within 15% of the 10-wide zone
	assert zoneState(10.5, 5, rect, zone, zone) == 'outside'
	ellipse = Shape('ellipse')
	assert zoneState(0, 0, ellipse, (-10, 10), (-10, 10)) == 'inside'
	assert zoneState(9.5, 0, ellipse, (-10, 10), (-10, 10)) == 'near'
	assert zoneState(10.5, 0, ellipse, (-10, 10), (-10, 10)) == 'outside'
	triangle = Shape('custom', ((0, 0), (10, 0), (5, 10)))
	assert zoneState(5, 3, triangle, None, None) == 'inside'
	assert zoneState(12, 3, triangle, None, None) == 'outside'
	assert etaSeconds(5.0, 9.0, 0.0, 1.0, triangle, None, None) == pytest.approx(1.0)


def test_trail_resamples_onto_the_slower_keys_grid():
	base = datetime.now().astimezone()
	x_times = [base + timedelta(minutes=m) for m in range(0, 61, 10)]
	x_values = [m / 10 for m in range(0, 61, 10)]
	y_times = [base + timedelta(minutes=m) for m in range(0, 61, 30)]
	y_values = [100.0, 200.0, 300.0]
	x = Series(x_times, x_values, now=x_values[-1])
	y = Series(y_times, y_values, now=y_values[-1])
	now = model.seconds(base + timedelta(minutes=60))
	trail = resampleTrail(x, y, now, hours=2)
	assert [round(t - model.seconds(base), 0) for t, _, _ in trail] == [0, 1800, 3600]
	assert [round(xv, 1) for _, xv, _ in trail] == [0.0, 3.0, 6.0]
	assert [yv for _, _, yv in trail] == [100.0, 200.0, 300.0]
	assert resampleTrail(Series(), y, now, hours=2) == []


def test_comfort_zone_follows_the_setting_and_the_axis_unit(monkeypatch):
	monkeypatch.setattr(comfort, 'configured', lambda **_: (16.0, 26.0))
	axis = parseAxis('x', {'key': 'tank.temperature', 'zone': 'comfort', 'title': 'Temp'})
	assert axisZone(axis, 'c') == (16.0, 26.0)
	low, high = axisZone(axis, 'f')
	assert (low, high) == (pytest.approx(60.8, abs=0.01), pytest.approx(78.8, abs=0.01))
	plain = parseAxis('x', {'key': 'tank.ph', 'zone': [6.8, 7.4]})
	assert axisZone(plain, '') == (6.8, 7.4)
	expressions = parseAxis('x', {'key': 'a.b', 'zone': ['tank.ph - 1', 'tank.ph + 1']})
	assert axisZone(expressions, '', {('a.b', 0): 2.0, ('a.b', 1): 8.0}) == (2.0, 8.0)


def test_settings_are_checked_and_text_is_short():
	with pytest.raises(AxisError):
		parseAxis('x', {'range': [0, 1]})
	with pytest.raises(AxisError):
		parseAxis('x', {'key': 'a.b', 'zone': [8, 2]})
	with pytest.raises(AxisError):
		parseShape('custom')
	with pytest.raises(AxisError):
		parseTrail({'hours': 0})
	assert parseTrail(False).enabled is False
	assert parseTrail({'hours': 6, 'fade': False}).fade is False
	assert formatValue(72.6, 26) == '72.6'
	assert formatValue(7.0, 1.2) == '7'
	assert formatEta(2400) == 'about 40 min'
	assert formatEta(30) == 'under a min'


# -- the item ----------------------------------------------------------------------------------

def test_the_item_walks_through_good_near_and_bad(dashboard):
	now = localNow()
	x_time = [now + timedelta(minutes=m) for m in range(-50, 1, 10)]
	y_series = Series(x_time, [5.0] * 6, now=5.0)
	images = {}
	for label, value in (('inside', 5.0), ('near', 7.5), ('outside', 9.0)):
		sandbox, item = _plot(dashboard, Series(x_time, [value] * 6, now=value), y_series, detail='room')
		try:
			snap = item.snapshot()
			assert snap.state == label, (label, snap.state)
			assert snap.missing == ()
			images[label] = _bytes(_paint(item, width=180, height=180))
		finally:
			_done(dashboard, sandbox)
	assert len(set(images.values())) == 3, 'inside, near and outside are drawn differently'


def test_a_rising_trend_leaves_the_zone_with_an_eta(dashboard):
	now = localNow()
	# hourly points for 4 hours, x rising 1 per hour from 10 to 14; zone [0, 15]
	times = [now - timedelta(hours=4 - i) for i in range(5)]
	x = Series(times, [10, 11, 12, 13, 14], now=14.0)
	y = Series(times, [5.0] * 5, now=5.0)
	sandbox, item = _plot(dashboard, x, y, x={'key': 'a.x', 'range': [0, 20], 'zone': [0, 15], 'title': 'Temp'},
	                      y={'key': 'a.y', 'range': [0, 10], 'zone': [0, 10], 'title': 'pH'}, heading=True)
	try:
		snap = item.snapshot()
		assert snap.state == 'near'
		assert snap.eta is not None
		assert snap.eta / 60 == pytest.approx(60.0, abs=1.0)
		assert item.snapshot().missing == ()
	finally:
		_done(dashboard, sandbox)


def test_zone_follows_comfort_on_the_item(monkeypatch, dashboard):
	monkeypatch.setattr(comfort, 'configured', lambda **_: (16.0, 26.0))
	now = localNow()
	times = [now - timedelta(minutes=m) for m in range(60, -1, -10)]
	x = Series(times, [75.0] * len(times), unit='f', now=75.0)
	y = Series(times, [7.0] * len(times), unit='', now=7.0)
	sandbox, item = _plot(dashboard, x, y, x={'key': 'a.x', 'zone': 'comfort', 'title': 'Temp'},
	                      y={'key': 'a.y', 'zone': [6.8, 7.4], 'title': 'pH'})
	try:
		low, high = item.snapshot().xZone
		assert low == pytest.approx(60.8, abs=0.01) and high == pytest.approx(78.8, abs=0.01)
		assert item.snapshot().state == 'inside'
	finally:
		_done(dashboard, sandbox)


def test_one_key_missing_draws_a_line_and_says_no_ph(dashboard):
	now = localNow()
	times = [now - timedelta(minutes=m) for m in range(30, -1, -10)]
	x = Series(times, [4.0] * len(times), now=4.0)
	sandbox, item = _plot(dashboard, x, Series())
	try:
		snap = item.snapshot()
		assert snap.missing == ('y',)
		assert snap.yValue is None and snap.xValue == 4.0
		assert snap.trail == []
		image = _paint(item, 200, 200)
		assert _red_dominant(image) == 0, 'a missing reading is never drawn as a bad red dot'
	finally:
		_done(dashboard, sandbox)


def test_both_keys_missing_draws_only_the_zone_outline(dashboard):
	sandbox, item = _plot(dashboard, Series(), Series())
	try:
		snap = item.snapshot()
		assert snap.missing == ('x', 'y')
		assert snap.xValue is None and snap.yValue is None
		image = _paint(item, 200, 200)
		# the zone outline is still ink, and no state colour dot is drawn
		assert _red_dominant(image) == 0
		paper = image.pixelColor(1, 1)
		inked = sum(1 for x in range(0, 200, 2) for y in range(0, 200, 2) if image.pixelColor(x, y) != paper)
		assert inked > 10
	finally:
		_done(dashboard, sandbox)


def test_a_stale_plot_hollows_the_dot_and_freezes_the_trail(dashboard):
	now = localNow()
	# one-minute samples ending 20 minutes ago: stale after 15m
	times = [now - timedelta(minutes=20 + i) for i in range(6)]
	values_x = [5.0] * len(times)
	x = Series(times, values_x, now=5.0)
	y = Series(times, [5.0] * len(times), now=5.0)
	sandbox, item = _plot(dashboard, x, y, **{'stale-after': '15m'})
	try:
		snap = item.snapshot()
		assert snap.stale is True
		assert snap.staleAge >= 1200
		assert snap.trail[-1][0] < model.seconds(now) - 1000, 'the trail stops at the last sample'
		stale_image = _paint(item, 200, 200)
		assert snap.eta is None
	finally:
		_done(dashboard, sandbox)
	fresh_now = localNow()
	times = [fresh_now - timedelta(minutes=i) for i in range(6)]
	sandbox, item = _plot(dashboard, Series(times, [5.0] * 6, now=5.0), Series(times, [5.0] * 6, now=5.0))
	try:
		assert item.snapshot().stale is False
		assert _bytes(stale_image) != _bytes(_paint(item, 200, 200)), 'a stale dot looks different'
	finally:
		_done(dashboard, sandbox)


def test_both_sizes_draw_differently_and_rooms_have_no_text(dashboard):
	now = localNow()
	times = [now - timedelta(minutes=m) for m in range(20, -1, -5)]
	x = Series(times, [5.0] * len(times), now=5.0)
	y = Series(times, [5.0] * len(times), now=5.0)
	sandbox, item = _plot(dashboard, x, y, detail='room')
	try:
		assert item._upClose() is False
		room = _paint(item, 220, 220)
	finally:
		_done(dashboard, sandbox)
	sandbox, item = _plot(dashboard, x, y, detail='close')
	try:
		assert item._upClose() is True
		close = _paint(item, 220, 220)
	finally:
		_done(dashboard, sandbox)
	assert _bytes(room) != _bytes(close)


def test_the_item_publishes_its_eta_as_a_key(dashboard):
	now = localNow()
	times = [now - timedelta(minutes=m) for m in range(45, -1, -15)]
	x = Series(times, [1.0, 2.0, 3.0, 4.0], now=4.0)
	y = Series(times, [5.0] * 4, now=5.0)
	# zone [0, 7]: x rises 1 per 15 min, so 3 more steps is 45 min
	sandbox, item = _plot(dashboard, x, y, x={'key': 'a.x', 'range': [0, 10], 'zone': [0, 7], 'title': 'Temp'},
	                      y={'key': 'a.y', 'range': [0, 10], 'zone': [2, 8], 'title': 'pH'})
	try:
		snap = item.snapshot()
		assert snap.eta is not None
		from LevityDash import LevityDashboard
		from LevityDash.lib.plugins.categories import CategoryItem
		container = LevityDashboard.get_container(CategoryItem('zone-plot.eta'))
		assert container
		value = container.value.now.value
		assert value == pytest.approx(snap.eta / 60, abs=0.1)
	finally:
		_done(dashboard, sandbox)


def test_the_zone_walk_scenario_goes_inside_near_out_and_back():
	from pathlib import Path
	root = Path(__file__).resolve().parents[2]
	scenario = yaml.safe_load((root / 'docs' / 'design-references' / 'scenarios' / 'zone-walk.yaml').read_text())
	temps = scenario['keys']['tank.temperature']['series']
	ph = scenario['keys']['tank.ph']['series']
	assert len(temps) == 24 and len(ph) == 24
	zone_x = model.comfortRange(*comfort.configured(), 'f')
	zone_y = (6.8, 7.4)
	shape = Shape('ellipse')
	states = {hour: zoneState(temps[hour], ph[hour], shape, zone_x, zone_y) for hour in (3, 6, 13, 21)}
	assert states[3] == 'inside'
	assert states[6] == 'near'
	assert states[13] == 'outside'
	assert states[21] == 'inside'


def test_change_animation_starts_on_a_value_change(dashboard):
	now = localNow()
	times = [now - timedelta(minutes=m) for m in range(20, -1, -5)]
	x = Series(times, [5.0] * len(times), now=5.0)
	y = Series(times, [5.0] * len(times), now=5.0)
	sandbox, item = _plot(dashboard, x, y, detail='close', **{'change-animation': 'slide'})
	try:
		assert item._changeSpec is not None and item._changeSpec.style == 'slide'
		assert item._anim is None, 'the first value does not animate'
		item._feeds['x'].series = Series(times, [6.0] * len(times), now=6.0)
		item._feedChanged()
		assert item._anim is not None and item._anim['lines'][0].startswith('Temp 5')
		image = _paint(item, 220, 220)
		assert _bytes(image) != _bytes(QImage(220, 220, QImage.Format.Format_ARGB32))
	finally:
		_done(dashboard, sandbox)
