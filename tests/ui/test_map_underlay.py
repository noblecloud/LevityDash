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
	fake = SimpleNamespace(_UNDERLAY=True, __dict__={}, _baseImage=lambda base, spot: tiles.get(spot.key), tiles=tiles)
	fake._keptPicture = lambda *a: WeatherMap._keptPicture(fake, *a)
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


def _edge(a, b):
	"""(largest difference, pixels differing by more than 2): the antialiased edge of a clip at a fractional place may differ in a pixel or two."""
	x = np.frombuffer(a.constBits(), np.uint8).astype(int)
	y = np.frombuffer(b.constBits(), np.uint8).astype(int)
	d = abs(x - y)
	return d.max(), int((d.reshape(-1, 4).max(axis=1) > 2).sum())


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
	first = fake.__dict__['_kept']['base']
	_render(2.0, False, fake, vp)
	assert fake.__dict__['_kept']['base'] is first                       # the loop's next frame reuses it
	fake.tiles[(0, 0)] = _tile(7)                        # a base tile arrived or was retinted
	_render(2.0, False, fake, vp)
	assert fake.__dict__['_kept']['base'] is not first
	again = fake.__dict__['_kept']['base']
	_render(1.0, False, fake, vp)                        # another scale
	assert fake.__dict__['_kept']['base'] is not again


def test_off_draws_the_old_way(qapp):
	fake, vp = _fake()
	fake._UNDERLAY = False
	assert _render(1.0, False, fake, vp)[1] is False


def test_a_fractional_place_gives_the_same_pixels(qapp):
	for ratio in (1.0, 2.0):
		for rect in (QRectF(0.3, 0.6, 360.4, 330.25), QRectF(24.5, 18.25, 299.7, 250.1)):
			fake, vp = _fake()
			want, _ = _render(ratio, True, fake, vp, 14.0, rect=rect, real=True)
			got, used = _render(ratio, False, fake, vp, 14.0, rect=rect, real=True)
			assert used
			most, count = _edge(want, got)
			assert most <= 16 and count <= 4, (ratio, rect, most, count)


def test_a_device_with_its_own_pixel_ratio_and_an_offset_card(qapp):
	for ratio in (1.0, 2.0):
		for radius in (0.0, 14.0):
			fake, vp = _fake()
			rect = QRectF(24, 18, 300, 250)
			want, _ = _render(ratio, True, fake, vp, radius, rect=QRectF(24, 18, 300, 250), real=True)
			got, used = _render(ratio, False, fake, vp, radius, rect=rect, real=True)
			assert used
			assert _diff(want, got) <= 1, (ratio, radius)


def test_the_place_names_with_the_cleared_areas_give_the_same_pixels(qapp):
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap import data
	name = next(k[:-len('-labels')] for k in data.BASEMAPS if k.endswith('-labels'))
	base = SimpleNamespace(name=name, max_zoom=7)
	spots = SPOTS
	tiles = {s.key: _tile(i) for i, s in enumerate(SPOTS)}
	clear = [QRectF(30, 20, 90, 40), QRectF(250.5, 270, 100, 50)]

	def make(on):
		fake = SimpleNamespace(_UNDERLAY=on, __dict__={}, _labelImage=lambda labels, spot: tiles.get(spot.key), _keepClear=lambda rect, b: clear)
		fake._keptPicture = lambda *a: WeatherMap._keptPicture(fake, *a)
		return fake
	vp = SimpleNamespace(tiles=lambda zoom: spots)
	rect = QRectF(10.3, 8.6, 340.4, 300.25)
	results = []
	for on in (False, True):
		image = QImage(round(rect.width() + 20), round(rect.height() + 20), QImage.Format.Format_ARGB32_Premultiplied)
		image.setDevicePixelRatio(2.0)
		image.fill(0)
		painter = QPainter(image)
		painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
		WeatherMap._paintLabels(make(on), painter, vp, base, rect)
		painter.end()
		results.append(image)
	most, count = _edge(*results)
	assert most <= 16 and count <= 8, (most, count)
