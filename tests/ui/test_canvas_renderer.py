"""The Canvas Painter tier is opt-in and optional; the default stays QPainter."""
import pytest

from LevityDash.lib.ui.frontends.PySide import canvas


def test_default_renderer_is_qpainter():
	assert not canvas.wanted('qpainter')
	assert not canvas.wanted('')


def test_canvas_needs_the_module(monkeypatch):
	monkeypatch.setattr(canvas, 'available', lambda: False)
	assert not canvas.wanted('canvas')


def test_canvas_when_available(monkeypatch):
	monkeypatch.setattr(canvas, 'available', lambda: True)
	assert canvas.wanted(' Canvas ')


def test_shim_clip_survives_restore():
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtCore import QRectF
	from PySide6.QtGui import QTransform
	from LevityDash.lib.ui.frontends.PySide.canvas.shim import CanvasPainterShim

	class FakeCanvas:
		def __init__(self):
			self.rects = []
			self.resets = 0

		def __getattr__(self, name):
			if name == 'resetClipping':
				return self._reset
			if name == 'setClipRect':
				return self.rects.append
			if name == 'getTransform':
				return QTransform
			return lambda *a, **k: None

		def _reset(self):
			self.resets += 1
			self.rects.append(None)

	canvas_ = FakeCanvas()
	shim = CanvasPainterShim(canvas_)
	shim.setClipRect(QRectF(0, 0, 10, 10))
	shim.save()
	shim.setClipRect(QRectF(2, 2, 3, 3))
	shim.restore()
	assert canvas_.rects[-1] == QRectF(0, 0, 10, 10)


class _Recorder:
	"""A stand-in `QCanvasPainter` that records `drawImage` and accepts everything else."""

	def __init__(self):
		self.drawn = []

	def addImage(self, image):
		return ('image', image.width(), image.height())

	def drawImage(self, *args):
		self.drawn.append(args[1:])

	def __getattr__(self, name):
		return lambda *a, **k: None


def _shim():
	pytest.importorskip('PySide6.QtCanvasPainter')
	from LevityDash.lib.ui.frontends.PySide.canvas.shim import CanvasPainterShim
	rec = _Recorder()
	return CanvasPainterShim(rec), rec


def test_shim_probe_is_not_truthy():
	shim, _ = _shim()
	assert getattr(shim, 'blurGlow', True) is False
	assert getattr(shim, 'notAPainterMethod', 'default') == 'default'


def test_shim_missing_painter_method_is_counted_not_raised():
	shim, _ = _shim()
	shim.drawTiledPixmap(0, 0, 1, 1, None)
	assert shim.report.missing['drawTiledPixmap'] == 1


def test_shim_draw_image_overloads():
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtCore import QPoint, QPointF, QRect, QRectF
	from PySide6.QtGui import QColor, QImage, QPixmap
	shim, rec = _shim()
	img = QImage(40, 20, QImage.Format.Format_ARGB32)
	img.fill(QColor('red'))
	shim.drawImage(5, 6, img)
	shim.drawImage(QPointF(5, 6), img)
	shim.drawImage(QPoint(5, 6), img)
	assert [d[0] for d in rec.drawn] == [QRectF(5, 6, 40, 20)] * 3
	rec.drawn.clear()
	shim.drawImage(QRectF(0, 0, 80, 40), img)
	shim.drawImage(QRect(0, 0, 80, 40), img, QRect(0, 0, 10, 10))
	shim.drawImage(1, 2, img, 4, 5, 10, 8)
	shim.drawImage(QPointF(1, 2), img, QRectF(4, 5, 10, 8))
	assert rec.drawn[0] == (QRectF(0, 0, 80, 40),)
	assert rec.drawn[1] == (QRectF(0, 0, 10, 10), QRectF(0, 0, 80, 40))
	assert rec.drawn[2] == (QRectF(4, 5, 10, 8), QRectF(1, 2, 10, 8))
	assert rec.drawn[3] == rec.drawn[2]
	assert not shim.report.missing


def test_gradient_stops_are_cut_to_what_canvas_holds():
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtGui import QColor
	from LevityDash.lib.ui.frontends.PySide.canvas.shim import MAX_STOPS, reduceStops
	stops = [(i / 32, QColor.fromRgbF(i / 32, (i % 2) * 0.01, 1 - i / 32)) for i in range(33)]
	out = reduceStops(stops)
	assert len(out) == MAX_STOPS
	assert out[0] == stops[0] and out[-1] == stops[-1]
	assert [s[0] for s in out] == sorted(s[0] for s in out)
	assert reduceStops(stops[:5]) == stops[:5]


def _pixelsAbove(image, level=8):
	from PySide6.QtGui import qAlpha
	return sum(1 for y in range(image.height()) for x in range(image.width()) if qAlpha(image.pixel(x, y)) > level)


def test_effect_picture_follows_the_glyphs():
	"""A drop shadow on text is the text's own shape blurred, not a box, and it is kept until a region touches it."""
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtCore import QRectF
	from PySide6.QtGui import QColor, QFont, QTransform
	from PySide6.QtWidgets import QGraphicsDropShadowEffect, QGraphicsScene, QGraphicsSimpleTextItem
	from LevityDash.lib.ui.frontends.PySide.canvas.effects import EffectCache

	scene = QGraphicsScene()
	item = QGraphicsSimpleTextItem('l')
	item.setFont(QFont('Sans', 40))
	item.setBrush(QColor('white'))
	effect = QGraphicsDropShadowEffect()
	effect.setBlurRadius(6)
	effect.setOffset(0, 0)
	effect.setColor(QColor('black'))
	item.setGraphicsEffect(effect)
	scene.addItem(item)
	cache = EffectCache()
	picture = cache.picture(item, effect, QTransform())
	assert picture is not None
	box = item.boundingRect()
	# A shadow of a thin letter 'l' reaches past its box by the blur and is far thinner than the padded box.
	assert picture.image.width() > box.width() + 4
	assert _pixelsAbove(picture.image) < 0.6 * picture.image.width() * picture.image.height()
	assert cache.picture(item, effect, QTransform()) is picture
	assert cache.hits == 1
	cache.invalidate([QRectF(-1000, -1000, 5, 5)])
	assert cache.picture(item, effect, QTransform()) is picture and not picture.stale
	cache.invalidate([item.sceneBoundingRect()])
	assert picture.stale
	assert cache.picture(item, effect, QTransform()) is picture  # painted again, came out the same: the effect is not rerun
	assert not picture.stale


def test_effect_picture_progressive_blur_and_opacity():
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtGui import QBrush, QColor, QTransform
	from PySide6.QtWidgets import QGraphicsOpacityEffect, QGraphicsRectItem, QGraphicsScene
	from LevityDash.lib.ui.frontends.PySide.canvas.effects import EffectCache
	from LevityDash.lib.ui.progressiveblur import ProgressiveBlur, ProgressiveBlurEffect
	from PySide6.QtGui import qAlpha

	scene = QGraphicsScene()
	item = QGraphicsRectItem(0, 0, 80, 40)
	item.setBrush(QBrush(QColor('white')))
	scene.addItem(item)
	cache = EffectCache()
	opacity = QGraphicsOpacityEffect()
	opacity.setOpacity(0.5)
	item.setGraphicsEffect(opacity)
	picture = cache.picture(item, opacity, QTransform())
	assert abs(qAlpha(picture.image.pixel(40, 20)) - 128) <= 2
	blur = ProgressiveBlurEffect(ProgressiveBlur.decode({'edge': 'bottom', 'radius': 0.05}), owner=item)
	item.setGraphicsEffect(blur)
	assert cache.picture(item, blur, QTransform()) is not None


def test_canvas_progressive_blur_prefers_the_gpu_and_falls_back(monkeypatch):
	"""The canvas tier asks the GPU blur first and keeps the CPU blend as its fallback."""
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtGui import QColor, QImage
	from LevityDash.lib.ui import progressiveblur as pb
	from LevityDash.lib.ui.frontends.PySide.canvas import effects

	image = QImage(40, 20, QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(QColor('white'))
	gpu = QImage(40, 20, QImage.Format.Format_ARGB32_Premultiplied)
	gpu.fill(QColor('red'))
	calls = []

	def use_gpu(*args):
		calls.append('gpu')
		return gpu

	def blend(*args):
		calls.append('cpu')
		return image

	monkeypatch.setattr(pb, '_gpu', use_gpu)
	monkeypatch.setattr(pb, 'blend', lambda *a: pytest.fail('CPU blend used though the GPU answered'))
	assert effects._progressiveBlur(image, pb.ProgressiveBlur(), 0) is gpu
	monkeypatch.setattr(pb, '_gpu', lambda *a: (calls.append('gpu-none'), None)[1])
	monkeypatch.setattr(pb, 'blend', blend)
	assert effects._progressiveBlur(image, pb.ProgressiveBlur(), 0) is image
	assert calls == ['gpu', 'gpu-none', 'cpu']


def test_progressive_picture_survives_a_cleared_effect_cache(monkeypatch):
	"""A full repaint clears `EffectCache`; the unchanged strip's picture is still on the effect and is not rebuilt."""
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtGui import QBrush, QColor, QTransform
	from PySide6.QtWidgets import QGraphicsRectItem, QGraphicsScene
	from LevityDash.lib.ui.frontends.PySide.canvas import effects
	from LevityDash.lib.ui.frontends.PySide.canvas.effects import EffectCache
	from LevityDash.lib.ui.progressiveblur import ProgressiveBlur, ProgressiveBlurEffect

	scene = QGraphicsScene()
	item = QGraphicsRectItem(0, 0, 80, 40)
	item.setBrush(QBrush(QColor('white')))
	scene.addItem(item)
	blur = ProgressiveBlurEffect(ProgressiveBlur(radius=0.05), owner=item)
	item.setGraphicsEffect(blur)
	monkeypatch.setattr(effects, '_progressiveBlur', lambda image, setting, pad: image.copy())
	cache = EffectCache()
	first = cache.picture(item, blur, QTransform())
	assert first is not None and cache.built == 1
	cache.clear()
	again = cache.picture(item, blur, QTransform())
	assert again is first and cache.built == 1   # painted and compared, not blurred again
	item.setBrush(QBrush(QColor('black')))
	cache.invalidate([item.sceneBoundingRect()])
	third = cache.picture(item, blur, QTransform())
	assert third is not first and cache.built == 2   # a changed source is still rebuilt


def test_clip_shapes_are_told_apart():
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtCore import QRectF
	from PySide6.QtGui import QPainterPath
	from LevityDash.lib.ui.frontends.PySide.canvas.effects import hasCurves, isRectPath
	rect, rounded, holed = QPainterPath(), QPainterPath(), QPainterPath()
	rect.addRect(QRectF(0, 0, 10, 10))
	rounded.addRoundedRect(QRectF(0, 0, 10, 10), 3, 3)
	holed.addRect(QRectF(0, 0, 10, 10))
	hole = QPainterPath()
	hole.addRect(QRectF(2, 2, 3, 3))
	holed = holed.subtracted(hole)
	assert isRectPath(rect) and not hasCurves(rect)
	assert not isRectPath(rounded) and hasCurves(rounded)
	assert not isRectPath(holed)


def test_clipped_item_is_painted_into_a_picture_with_the_exact_clip(qtbot=None):
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtCore import QRectF, Qt
	from PySide6.QtGui import QColor, QPainterPath, QTransform
	from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem, QGraphicsRectItem, QGraphicsScene
	from LevityDash.lib.ui.frontends.PySide.canvas.effects import EffectCache, clipsToCurve

	scene = QGraphicsScene(0, 0, 100, 100)
	clipper = QGraphicsPathItem()
	path = QPainterPath()
	path.addEllipse(QRectF(0, 0, 80, 80))
	clipper.setPath(path)
	clipper.setFlag(QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape)
	scene.addItem(clipper)
	child = QGraphicsRectItem(QRectF(0, 0, 80, 80), clipper)
	child.setBrush(QColor('red'))
	child.setPen(Qt.PenStyle.NoPen)
	assert clipsToCurve(clipper) and not clipsToCurve(child)
	picture = EffectCache().clipPicture(clipper, QTransform.fromScale(2, 2))
	assert picture is not None
	image = picture.image
	assert image.width() >= 160
	assert image.pixelColor(80, 80).alpha() == 255  # the middle
	assert image.pixelColor(2, 2).alpha() == 0  # the corner the circle cuts off


def test_leaf_clip_picture_is_kept_until_its_item_changes():
	"""A clip picture of an item with no children is not rebuilt for a region inside its area (a sibling changing); its
	own update() or a changed shape still rebuilds it."""
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtCore import QRectF
	from PySide6.QtGui import QColor, QPainterPath, QTransform
	from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem, QGraphicsScene
	from LevityDash.lib.ui.frontends.PySide.canvas.effects import EffectCache

	scene = QGraphicsScene(0, 0, 200, 200)
	card = QGraphicsPathItem()
	path = QPainterPath()
	path.addRoundedRect(QRectF(0, 0, 50, 30), 5, 5)
	card.setPath(path)
	card.setPen(QColor('black'))
	card.setBrush(QColor('white'))
	card.setFlag(QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape)
	scene.addItem(card)
	cache = EffectCache()
	first = cache.clipPicture(card, QTransform())
	assert first is not None and cache.built == 1
	cache.invalidate([QRectF(5, 5, 10, 10)])  # a changed label inside the card: not the card's own painting
	assert cache.clipPicture(card, QTransform()) is first and cache.built == 1
	card.update()
	second = cache.clipPicture(card, QTransform())
	assert second is not first and cache.built == 2
	bigger = QPainterPath()
	bigger.addRoundedRect(QRectF(0, 0, 80, 30), 5, 5)
	card.setPath(bigger)
	third = cache.clipPicture(card, QTransform())
	assert third is not second and cache.built == 3


def test_shim_pie_chord_arc_are_drawn_not_missing():
	from PySide6.QtCore import QRectF
	shim, _ = _shim()
	shim.drawPie(QRectF(0, 0, 40, 40), 30 * 16, 120 * 16)
	shim.drawPie(0, 0, 40, 40, 0, 90 * 16)
	shim.drawChord(QRectF(0, 0, 40, 40), 0, 180 * 16)
	shim.drawArc(QRectF(0, 0, 40, 40), 0, 180 * 16)
	assert not shim.report.missing


def test_shim_world_transform_leaves_out_the_device_pixel_ratio():
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtGui import QTransform
	from LevityDash.lib.ui.frontends.PySide.canvas.shim import CanvasPainterShim
	shim = CanvasPainterShim(_Recorder(), ratio=2.0)
	shim.setTransform(QTransform.fromScale(1.5, 1.5))
	assert shim.transform().m11() == 1.5  # callers multiply by devicePixelRatioF themselves
	assert shim._world.m11() == 3.0
	shim.resetTransform()
	assert shim.transform().isIdentity()


def test_conical_gradient_runs_the_other_way_round():
	"""Qt's runs counter-clockwise from degrees; Canvas Painter's clockwise from radians, so the angle and the stops turn over."""
	from math import radians
	import pytest
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtCore import QPointF
	from PySide6.QtGui import QBrush, QColor, QConicalGradient
	shim, _ = _shim()
	g = QConicalGradient(QPointF(5, 5), 30.0)
	g.setColorAt(0.0, QColor('red'))
	g.setColorAt(0.25, QColor('blue'))
	out = shim._paintBrush(QBrush(g))
	assert out.startAngle() == pytest.approx(-radians(30.0))
	assert sorted(round(s[0], 3) for s in [(st.position if hasattr(st, 'position') else st[0],) for st in out.stops()]) == [0.75, 1.0]

def test_item_picture_cache_blits_until_the_item_updates():
	"""`cacheItem` items (`cacheMode`): painted once into a picture, blitted until they call `update()`."""
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtCore import QRectF
	from PySide6.QtGui import QColor, QTransform
	from PySide6.QtWidgets import QGraphicsItem, QGraphicsRectItem
	from LevityDash.lib.ui.frontends.PySide.canvas.shim import ItemPictureCache

	class Cached(QGraphicsRectItem):
		def __init__(self):
			super().__init__(0, 0, 20, 10)
			self.paints = 0
			self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)

		def paint(self, painter, option, widget=None):
			self.paints += 1
			painter.fillRect(self.rect(), QColor('red') if self.paints == 1 else QColor('blue'))

	item = Cached()
	cache = ItemPictureCache()
	cache.begin()
	first = cache.picture(item, QTransform())
	assert first is not None and item.paints == 1
	assert first.image.pixelColor(5, 5).red() > 200
	cache.begin()
	again = cache.picture(item, QTransform())
	assert again is first and item.paints == 1 and cache.hits == 1
	item.update()
	cache.begin()
	rebuilt = cache.picture(item, QTransform())
	assert rebuilt is not first and item.paints == 2
	assert rebuilt.image.pixelColor(5, 5).blue() > 200
	# A geometry change through Qt's own setter (no Python update call) still invalidates it.
	item.setRect(0, 0, 30, 10)
	cache.begin()
	moved = cache.picture(item, QTransform())
	assert moved is not rebuilt and item.paints == 3


def test_item_picture_cache_leaves_fast_updates_to_the_direct_path():
	"""An item that updates every record is painted directly after a few builds, not rebuilt every frame."""
	pytest.importorskip('PySide6.QtCanvasPainter')
	from PySide6.QtGui import QTransform
	from PySide6.QtWidgets import QGraphicsItem, QGraphicsRectItem
	from LevityDash.lib.ui.frontends.PySide.canvas.shim import ItemPictureCache

	class Busy(QGraphicsRectItem):
		def __init__(self):
			super().__init__(0, 0, 10, 10)
			self.paints = 0
			self.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)

		def paint(self, painter, option, widget=None):
			self.paints += 1
			painter.fillRect(self.rect(), painter.pen().color())

	item = Busy()
	cache = ItemPictureCache()
	results = []
	for _ in range(6):
		item.update()
		cache.begin()
		results.append(cache.picture(item, QTransform()))
	assert results[0] is not None and results[-1] is None
	assert item.paints <= cache.FAST_UPDATES + 1


def test_the_canvas_log_says_what_a_record_cost(tmp_path):
	"""`LEVITY_CANVAS_LOG`: the canvas tier's own frame log - the view's never sees a paint in this mode."""
	pytest.importorskip('PySide6.QtCanvasPainter')
	import json
	from typing import Any
	from LevityDash.lib.ui.frontends.PySide.canvas.layer import CanvasSceneLayer

	class Stub:
		_logPath = str(tmp_path / 'canvas.jsonl')
		_logAt = 0.0        # long past, so the first record writes at once
		_logFrames = []
		_logCounters = {}
		_logLossy = {}
		_logMissing = {}
		_logPresented = 1
		_presented = 3
		pictureStats = []

		class effects:
			byKind = {'Needle[]/SoftShadow': [2, 0.004]}
			why = {}

		class report:
			lossy = {'setClipPath -> clip to bounding rect': 4, 'gradient with 33 stops cut to 16': 2}
			missing = {}

		def _counters(self):
			return {'effects_built': 3, 'effects_stale': 5}

	stub: Any = Stub()   # the writer only reads the attributes above
	CanvasSceneLayer._log(stub, 100.0, 7, 0.010)
	line = json.loads((tmp_path / 'canvas.jsonl').read_text().splitlines()[-1])
	assert line['frames'] == 1
	assert line['presented'] == 2   # `frames` counts records (regions); presented counts frames shown
	assert line['record_ms']['mean'] == pytest.approx(10.0, abs=0.1)
	assert line['items'] == 7
	assert line['full'] == 0
	assert line['effects_top']['Needle[]/SoftShadow']['n'] == 2   # which items' effect pictures cost the time
	assert line['effects_built'] == 3   # the shim's and the effect cache's counters ride along, as changes
	assert line['effects_stale'] == 5
	assert line['lossy_top'] == {'setClipPath -> clip to bounding rect': 4, 'gradient with 33 stops cut to 16': 2}
