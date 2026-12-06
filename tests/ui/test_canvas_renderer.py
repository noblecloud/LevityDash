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
