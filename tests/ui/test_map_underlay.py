import numpy as np
from types import SimpleNamespace

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath

from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.item import WeatherMap

SPOTS = [SimpleNamespace(left=-20.5 + 130.25 * i, top=-10.25 + 130.75 * j, size=130.25, key=(i, j)) for i in range(3) for j in range(3)]


def _tile(n):
	image = QImage(64, 64, QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(QColor(30 + 20 * n, 60 + 10 * n, 90 + 15 * n))
	p = QPainter(image)
	p.setPen(QColor(255, 255, 255))
	p.drawLine(0, 0, 63, 63)
	p.drawLine(0, 63, 63, 0)
	p.end()
	return image


def _fake():
	tiles = {s.key: _tile(i) for i, s in enumerate(SPOTS)}
	fake = SimpleNamespace(_UNDERLAY=True, _underlay=None, _baseImage=lambda base, spot: tiles.get(spot.key), tiles=tiles)
	vp = SimpleNamespace(tiles=lambda zoom: SPOTS)
	return fake, vp


def _render(ratio, direct, fake, vp, radius=0.0, rect=QRectF(0, 0, 360, 330), real=False):
	base = SimpleNamespace(name='dark', max_zoom=7)
	image = QImage(round(rect.width() * ratio), round(rect.height() * ratio), QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(QColor(0, 0, 0, 0))
	if real:   # a device that has the ratio itself, as the Quick board's pictures and the screenshot path do
		image.setDevicePixelRatio(ratio)
	painter = QPainter(image)
	if not real:
		painter.scale(ratio, ratio)
	painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
	clip = QPainterPath()
	if radius:
		clip.addRoundedRect(rect, radius, radius)
		painter.setClipPath(clip)
	else:
		painter.setClipRect(rect)
	if direct:
		for spot in vp.tiles(7):
			painter.drawImage(QRectF(spot.left, spot.top, spot.size, spot.size), fake._baseImage(base, spot))
		used = False
	else:
		used = WeatherMap._paintUnderlay(fake, painter, vp, base, rect)
	painter.end()
	return image, used


def _diff(a, b):
	x = np.frombuffer(a.constBits(), np.uint8).astype(int)
	y = np.frombuffer(b.constBits(), np.uint8).astype(int)
	return abs(x - y).max()


def test_the_underlay_draws_the_same_pixels_as_the_tiles(qapp):
	for ratio in (1.0, 2.0):
		for radius in (0.0, 14.0):
			fake, vp = _fake()
			want, _ = _render(ratio, True, fake, vp, radius)
			got, used = _render(ratio, False, fake, vp, radius)
			assert used
			assert _diff(want, got) <= 1, (ratio, radius)


def test_it_is_made_once_and_again_only_when_something_under_it_changes(qapp):
	fake, vp = _fake()
	_render(2.0, False, fake, vp)
	first = fake._underlay
	_render(2.0, False, fake, vp)
	assert fake._underlay is first                       # the loop's next frame reuses it
	fake.tiles[(0, 0)] = _tile(7)                        # a base tile arrived or was retinted
	_render(2.0, False, fake, vp)
	assert fake._underlay is not first
	again = fake._underlay
	_render(1.0, False, fake, vp)                        # another scale
	assert fake._underlay is not again


def test_off_or_not_on_whole_device_pixels_draws_the_old_way(qapp):
	fake, vp = _fake()
	fake._UNDERLAY = False
	assert _render(1.0, False, fake, vp)[1] is False
	fake._UNDERLAY = True
	assert _render(1.0, False, fake, vp, rect=QRectF(0.3, 0, 360, 330))[1] is False   # would be resampled


def test_a_device_with_its_own_pixel_ratio_and_an_offset_card(qapp):
	for ratio in (1.0, 2.0):
		for radius in (0.0, 14.0):
			fake, vp = _fake()
			rect = QRectF(24, 18, 300, 250)
			want, _ = _render(ratio, True, fake, vp, radius, rect=QRectF(24, 18, 300, 250), real=True)
			got, used = _render(ratio, False, fake, vp, radius, rect=rect, real=True)
			assert used
			assert _diff(want, got) <= 1, (ratio, radius)
