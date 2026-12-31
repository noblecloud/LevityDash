"""Real Oklab gradient interpolation: the adaptive stops Qt is handed, and what QPainter draws from them.

Qt 6.11/6.12 has no interpolation colour space on ``QGradient`` (only sRGB, premultiplied), so the facade in
``colors/okgradient.py`` keeps the authored stops and bakes extra stops only where the Oklab curve bends away from
Qt's straight chord. These tests pin the result to a float64 Oklab reference, check the renderer end to end, and
check the Canvas shim gets no more than its 16 stops from the same bake.
"""
import math

import pytest
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QRadialGradient

from LevityDash.lib.ui.colors import okgradient
from LevityDash.lib.ui.colors.gradient import Gradient, setStops
from LevityDash.lib.ui.colors.okgradient import OkConicalGradient, OkGradient, OkLinearGradient, OkRadialGradient, bake_stops
from LevityDash.lib.ui.colors.oklch import (
	adaptive_stops, delta_e_ok, interpolate_stops, mix_oklab, oklab_stops, srgb_to_oklab,
)


def _pairs(stops):
	out = []
	for p, c in stops:
		if isinstance(c, QColor):
			c = (c.redF(), c.greenF(), c.blueF(), c.alphaF())
		out.append((float(p), tuple(c)))
	return out


def _baked(stops, space='oklab', limit=None):
	return adaptive_stops(_pairs(stops), space, limit=limit)


def _reference(stops, t):
	"""Float64 reference: straight Oklab mix between the authored stops, alpha linear."""
	stops = sorted(_pairs(stops))
	if t <= stops[0][0]:
		return stops[0][1]
	if t >= stops[-1][0]:
		return stops[-1][1]
	for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
		if p0 <= t <= p1:
			f = (t - p0) / ((p1 - p0) or 1.0)
			rgb = mix_oklab(c0[:3], c1[:3], f)
			return (*rgb, c0[3] + (c1[3] - c0[3]) * f)
	return stops[-1][1]


def _render(gradient, width=257, height=1, ratio=1):
	img = QImage(width * ratio, height * ratio, QImage.Format.Format_ARGB32)
	img.setDevicePixelRatio(ratio)
	img.fill(Qt.transparent)
	painter = QPainter(img)
	painter.fillRect(QRectF(0, 0, width, height), gradient)
	painter.end()
	return img


CASES = {
	'black-white': [(0, QColor('black')), (1, QColor('white'))],
	'red-green': [(0, QColor('red')), (1, QColor('lime'))],
	'blue-yellow': [(0, QColor('blue')), (1, QColor('yellow'))],
	'red-blue': [(0, QColor('red')), (1, QColor('blue'))],
	'alpha': [(0, QColor(0, 0, 0, 0)), (1, QColor('white'))],
	'red-alpha': [(0, QColor(255, 0, 0, 0)), (1, QColor(255, 0, 0, 255))],
}


@pytest.mark.parametrize('name', CASES)
def test_golden_baked_stops_match_oklab_reference(name):
	stops = CASES[name]
	baked = _baked(stops)
	for i in range(101):
		t = i / 100
		ref = _reference(stops, t)
		got = interpolate_stops(baked, t)
		if ref[3] <= 1e-6 and got[3] <= 1e-6:
			continue
		assert delta_e_ok(ref[:3], got[:3]) < 0.01, f'{name} at t={t}: {got} vs {ref}'
		assert got[3] == pytest.approx(ref[3], abs=1e-6)
	# Ends are the authored colours, not approximations.
	assert baked[0] == (0.0, _pairs(stops)[0][1])
	assert baked[-1] == (1.0, _pairs(stops)[-1][1])


@pytest.mark.parametrize('name', CASES)
def test_golden_qpainter_output_follows_the_baked_stops(name):
	"""What Qt actually paints agrees with the baked-stop model (Qt's premultiplied sRGB chord), to 8-bit rounding."""
	stops = CASES[name]
	baked = _baked(stops)
	gradient = OkLinearGradient(0, 0, 513, 0, space='oklab')
	gradient.setStops(stops)
	img = _render(gradient, 513, 1)
	model = [(p, QColor.fromRgbF(*c)) for p, c in baked]
	worst = 0
	for x in range(513):
		t = (x + 0.5) / 513
		got = img.pixelColor(x, 0)
		exp = interpolate_stops(_pairs(model), t)
		if exp[3] <= 1e-6:
			continue
		# Sample away from the last device pixel where Qt clamps to the end stop.
		if x in (0, 512):
			continue
		worst = max(worst, *(abs(a - round(b * 255)) for a, b in zip(got.getRgb()[:3], exp[:3])))
	assert worst <= 4, f'{name}: Qt render differs from the baked-stop model by {worst}/255'


def test_black_white_midpoint_is_99_not_srgb_128():
	"""The Oklab midpoint of black and white is sRGB 99; an sRGB mix would be 128."""
	gradient = OkLinearGradient(0, 0, 257, 0)
	gradient.setStops(CASES['black-white'])
	img = _render(gradient, 257, 1)
	mid = img.pixelColor(128, 0)
	assert mid.red() == mid.green() == mid.blue()
	assert 97 <= mid.red() <= 101, mid.getRgb()
	assert abs(mid.red() - 128) > 20


def test_red_to_green_midpoint_is_not_muddy_dark():
	"""sRGB red→green passes through (128,128,0); Oklab stays lighter and coloured."""
	gradient = OkLinearGradient(0, 0, 257, 0)
	gradient.setStops(CASES['red-green'])
	mid = _render(gradient, 257, 1).pixelColor(128, 0)
	r, g = mid.redF(), mid.greenF()
	assert r > 0.7 and g > 0.5, mid.getRgb()
	L = srgb_to_oklab((r, g, mid.blueF()))[0]
	end_L = [srgb_to_oklab(c) for c in ((1, 0, 0), (0, 1, 0))]
	assert min(x[0] for x in end_L) - 0.02 <= L <= max(x[0] for x in end_L) + 0.02


def test_blue_to_yellow_midpoint_stays_colourful():
	"""Oklab blue→yellow is a light blue-grey, not the dead grey an sRGB mix gives."""
	gradient = OkLinearGradient(0, 0, 257, 0)
	gradient.setStops(CASES['blue-yellow'])
	mid = _render(gradient, 257, 1).pixelColor(128, 0)
	L, a, b = srgb_to_oklab((mid.redF(), mid.greenF(), mid.blueF()))
	assert math.hypot(a, b) > 0.05, f'midpoint {mid.getRgb()} has collapsed to grey'
	assert L >= min(srgb_to_oklab((0, 0, 1))[0], srgb_to_oklab((1, 1, 0))[0]) - 0.02


def test_alpha_mixes_straight_without_a_dark_fringe():
	# Transparent red to opaque red: every sample is pure red, alpha rising linearly; no dark seam.
	gradient = OkLinearGradient(0, 0, 257, 0)
	gradient.setStops(CASES['red-alpha'])
	img = _render(gradient, 257, 1)
	for x in (32, 64, 128, 192, 224):
		c = img.pixelColor(x, 0)
		t = (x + 0.5) / 257
		assert c.red() >= 253 and c.green() <= 2 and c.blue() <= 2, c.getRgb()
		assert c.alpha() == pytest.approx(round(t * 255), abs=3)
	# Transparent black to opaque white follows the straight Oklab mix (alpha linear), not Qt's premultiplied shortcut.
	baked = _baked(CASES['alpha'])
	for t in (0.25, 0.5, 0.75):
		ref = _reference(CASES['alpha'], t)
		got = interpolate_stops(baked, t)
		assert delta_e_ok(ref[:3], got[:3]) < 0.01
		assert got[3] == pytest.approx(t, abs=1e-6)


def test_srgb_space_is_qt_own_mix_exactly():
	stops = CASES['red-green']
	ok = OkLinearGradient(0, 0, 257, 0, space='srgb')
	ok.setStops(stops)
	assert ok.interpolationColorSpace == 'srgb'
	assert ok.bakedStops() == [(float(p), QColor(c)) for p, c in stops]
	plain = QLinearGradient(0, 0, 257, 0)
	for p, c in stops:
		plain.setColorAt(p, c)
	a, b = _render(ok, 257, 1), _render(plain, 257, 1)
	for x in range(257):
		assert a.pixelColor(x, 0) == b.pixelColor(x, 0)
	assert ok.setInterpolationColorSpace('oklab') is ok
	assert ok.bakedStopCount > 2 and ok.interpolationColorSpace == 'oklab'
	with pytest.raises(ValueError):
		ok.setInterpolationColorSpace('display-p3')


def test_facade_keeps_authored_stops_and_bakes_from_one_cache():
	okgradient._baked.cache_clear()
	g = OkLinearGradient(0, 0, 1, 0)
	g.setStops(CASES['black-white'])
	assert g.stopCount == 2
	assert g.authoredStops == [(0.0, QColor('black')), (1.0, QColor('white'))]
	assert g.bakedStopCount == 10
	# QGradient.stops() is what Qt paints; authored stops are what the caller set.
	assert len(g.stops()) == 10
	first = g.bakedStops()
	again = bake_stops(CASES['black-white'], 'oklab')
	assert [c for _, c in first] == [c for _, c in again]
	assert any(c is again[0][1] for _, c in first)  # cached QColor, not rebuilt
	info = okgradient._baked.cache_info()
	assert info.hits and info.misses == 1
	# setColorAt records and rebakes too, and keeps the last colour at a repeated position.
	g2 = OkLinearGradient(0, 0, 1, 0)
	g2.setColorAt(0, QColor('black'))
	g2.setColorAt(0.5, QColor('red'))
	g2.setColorAt(1, QColor('white'))
	assert g2.stopCount == 3
	g2.setColorAt(1, QColor('blue'))
	assert g2.authoredStops[-1][1] == QColor('blue')


def test_adaptive_spends_no_stops_on_flat_segments():
	near = _baked([(0, QColor.fromRgbF(0.5, 0.5, 0.5, 1)), (0.5, QColor.fromRgbF(0.505, 0.5, 0.5, 1)), (1, QColor.fromRgbF(0.5, 0.5, 0.5, 1))])
	assert len(near) == 3  # two authored pairs, neither bends past tolerance
	# The dense reference is still there as the yardstick.
	assert len(oklab_stops(_pairs(CASES['black-white']), steps=16)) == 17
	assert len(_baked(CASES['black-white'])) < 17


def test_radial_conical_and_spread_are_qt_shaped():
	radial = OkRadialGradient(QPointF(0, 0), 50, space='oklab')
	radial.setStops(CASES['red-blue'])
	assert isinstance(radial, OkGradient) and isinstance(radial, QRadialGradient)
	assert radial.bakedStopCount == len(_baked(CASES['red-blue']))
	assert radial.radius() == 50
	radial.setSpread(radial.Spread.RepeatSpread)
	assert radial.spread() == radial.Spread.RepeatSpread
	radial.setInterpolationColorSpace('srgb')
	assert len(radial.stops()) == 2

	conical = OkConicalGradient(QPointF(10, 10), 45, space='oklab')
	conical.setStops(CASES['red-green'])
	assert conical.angle() == 45
	assert conical.bakedStopCount == len(_baked(CASES['red-green']))
	# The Gradient → conical path goes through the facade too.
	g = Gradient(None, (0, 'red'), (1, 'green'))
	qc = g.toQConicalGradient(0, 360, 0, 1)
	assert isinstance(qc, OkConicalGradient)
	assert qc.interpolationColorSpace == 'oklab'
	assert qc.stopCount <= 3


def test_hidpi_ratio_two_is_the_same_ramp():
	gradient = OkLinearGradient(0, 0, 256, 0)
	gradient.setStops(CASES['red-blue'])
	one = _render(gradient, 256, 1, ratio=1)
	two = _render(gradient, 256, 1, ratio=2)
	assert two.devicePixelRatio() == 2
	for x in range(256):
		a, b = one.pixelColor(x, 0), two.pixelColor(x * 2, 0)
		assert max(abs(i - j) for i, j in zip(a.getRgb()[:3], b.getRgb()[:3])) <= 2, (x, a.getRgb(), b.getRgb())


class _FakeCanvas:
	def __getattr__(self, name):
		return lambda *args, **kwargs: None


class _CapturedGradient:
	made = []

	def __init__(self, *args, **kwargs):
		self.stops = []
		_CapturedGradient.made.append(self)

	def setColorAt(self, position, color):
		self.stops.append((float(position), QColor(color)))

	def __getattr__(self, name):
		return lambda *args, **kwargs: None


def _canvas_stops(monkeypatch, gradient):
	pytest.importorskip('PySide6.QtCanvasPainter')
	from LevityDash.lib.ui.frontends.PySide.canvas import shim as shim_module

	_CapturedGradient.made = []
	monkeypatch.setattr(shim_module, 'QCanvasLinearGradient', _CapturedGradient)
	shim = shim_module.CanvasPainterShim(_FakeCanvas())
	shim._paintBrush(QBrush(gradient))
	assert _CapturedGradient.made
	return _CapturedGradient.made[-1].stops


def test_canvas_path_agrees_with_qpainter_and_fits_in_16_stops(monkeypatch):
	gradient = OkLinearGradient(0, 0, 257, 0)
	gradient.setStops(CASES['red-green'])
	captured = _canvas_stops(monkeypatch, gradient)
	assert len(captured) <= shim_limit()
	expected = [(float(p), QColor.fromRgbF(*c)) for p, c in _baked(CASES['red-green'], limit=16)]
	assert captured == expected
	# What the shim hands Canvas and what QPainter draws from the same gradient are the same ramp.
	img = _render(gradient, 257, 1)
	for x in (16, 64, 128, 192, 240):
		t = (x + 0.5) / 257
		canvas = interpolate_stops(_pairs(captured), t)
		qp = img.pixelColor(x, 0)
		assert max(abs(a - round(b * 255)) for a, b in zip(qp.getRgb()[:3], canvas[:3])) <= 4


def shim_limit():
	from LevityDash.lib.ui.frontends.PySide.canvas.shim import MAX_STOPS
	return MAX_STOPS


def test_a_100_stop_weather_gradient_keeps_its_curve_on_canvas(monkeypatch):
	"""100 authored stops along a curved Oklab path: QPainter keeps them, Canvas spends its 16 where the curve bends."""
	controls = [
		(0.0, (0.05, 0.10, 0.40, 1.0)),
		(0.35, (0.10, 0.40, 0.90, 1.0)),
		(0.70, (0.90, 0.80, 0.20, 1.0)),
		(1.0, (0.95, 0.95, 0.90, 1.0)),
	]
	stops = []
	for i in range(100):
		t = i / 99
		for (p0, a), (p1, b) in zip(controls, controls[1:]):
			if t <= p1:
				f = (t - p0) / (p1 - p0)
				break
		stops.append((t, QColor.fromRgbF(*mix_oklab(a[:3], b[:3], f), 1.0)))
	gradient = OkLinearGradient(0, 0, 513, 0)
	gradient.setStops(stops)
	assert gradient.bakedStopCount >= 100
	captured = _canvas_stops(monkeypatch, gradient)
	assert len(captured) <= 16
	reference_stops = [(p, (c.redF(), c.greenF(), c.blueF(), c.alphaF())) for p, c in stops]
	# Canvas cuts 100 authored stops to 16, but the 16 follow the Oklab curve within the golden tolerance.
	for i in range(101):
		t = i / 100
		got = interpolate_stops(_pairs(captured), t)
		ref = _reference(reference_stops, t)
		assert delta_e_ok(ref[:3], got[:3]) < 0.01, f'Canvas ramp at {t}: {got} vs {ref}'


def test_comfort_temperature_gradient_is_a_smooth_full_colour_png(tmp_path, monkeypatch):
	"""The comfort-range temperature gradient renders as a smooth Oklab ramp and survives a full-colour PNG round trip."""
	monkeypatch.setattr(Gradient, '_withComfort', classmethod(lambda cls, g: g))  # raw preset, independent of test config
	gradient = Gradient.decode('TemperatureGradient')
	items = gradient.as_list
	low, high = float(items[0].value), float(items[-1].value)
	authored = [((float(s.value) - low) / (high - low), s.color.QColor) for s in items]
	line = OkLinearGradient(0, 0, 600, 0, space=gradient.space)
	line.setStops(authored)
	assert line.bakedStopCount < 16  # 11 authored stops; the old 16-per-pair bake made 161
	img = _render(line, 600, 32)
	cols = [img.pixelColor(x, 16).getRgb() for x in range(600)]
	assert all(a == 255 for *_, a in cols)
	assert len(set(cols)) >= 200, 'gradient flattened into few colours'
	# No large jumps between neighbours: a banded ramp would show steps far above one channel unit.
	assert max(max(abs(a - b) for a, b in zip(cols[i][:3], cols[i + 1][:3])) for i in range(599)) <= 4
	# And it agrees with the baked-stop model to 8-bit rounding.
	model = _pairs(line.bakedStops())
	worst = 0
	for x in range(0, 600, 7):
		exp = interpolate_stops(model, (x + 0.5) / 600)
		got = img.pixelColor(x, 16)
		worst = max(worst, max(abs(a - round(b * 255)) for a, b in zip(got.getRgb()[:3], exp[:3])))
	assert worst <= 3
	png = tmp_path / 'comfort.png'
	assert img.save(str(png), 'PNG')
	loaded = QImage(str(png))
	assert not loaded.isNull() and loaded.size() == img.size()
	assert loaded.pixelColor(300, 16) == img.pixelColor(300, 16)
	assert loaded.pixelColor(20, 16) == img.pixelColor(20, 16)


def test_backdrop_linear_gradient_goes_through_the_facade():
	from LevityDash.lib.ui.colors.backdrop import linearGradient

	gradient = linearGradient(QRectF(0, 0, 100, 50), 180, ((0.0, QColor('black')), (1.0, QColor('white'))), 'oklab')
	assert isinstance(gradient, OkLinearGradient)
	assert gradient.interpolationColorSpace == 'oklab'
	assert gradient.stopCount == 2 and gradient.bakedStopCount == 10
