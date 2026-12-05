"""Glass over a white grid (spike, dev only): the card glass on a drawing-board grid, so a bevel shows.

	python glass_grid.py [--out /tmp/glass-grid.png]

Three cards with the board's glass (depth 0.9, bend 1, dispersion 0.7) on a white grid: day glass (haze,
frost, no fringe), night glass (clear, fringe), and a shallow 0.35 bevel for comparison.
"""
import argparse
import os
import pathlib

os.environ.setdefault('QT_WIDGETS_RHI', '1')

from dataclasses import replace

from PySide6.QtCanvasPainter import QCanvasImagePattern, QCanvasCustomBrush, QCanvasOffscreenCanvas, QCanvasPainter, QCanvasPainterWidget
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QVector4D
from PySide6.QtWidgets import QApplication

HERE = pathlib.Path(__file__).parent
SHADERS = HERE.parents[0] / 'lib' / 'ui' / 'frontends' / 'PySide' / 'canvas' / 'shaders'

_glassFaces = None


def glassFaces():
	"""lib/ui/glass.py by path: importing it through the package would build the app's config first."""
	global _glassFaces
	if _glassFaces is None:
		import importlib.util
		spec = importlib.util.spec_from_file_location('glass', HERE.parents[0] / 'lib' / 'ui' / 'glass.py')
		module = importlib.util.module_from_spec(spec)
		import sys
		sys.modules['glass'] = module  # a dataclass looks its own module up by name
		spec.loader.exec_module(module)
		_glassFaces = module
	return _glassFaces

W, H = 1200, 700


class GridGlass(QCanvasPainterWidget):

	def __init__(self):
		super().__init__()
		self.resize(W, H)
		self.brush = QCanvasCustomBrush()
		self.brush.setFragmentShader(str(SHADERS / 'glass.frag.qsb'))
		self._canvas = None
		self._image = None

	def _grid(self, painter, w, h):
		def bar(x, y, width, height, colour):
			painter.setFillStyle(QColor(colour))
			painter.fillRect(QRectF(x, y, width, height))
		bar(0, 0, w, h, '#ffffff')
		for x in range(0, int(w), 30):
			bar(x, 0, 1, h, '#c9d2dc')
		for y in range(0, int(h), 30):
			bar(0, y, w, 1, '#c9d2dc')
		for x in range(0, int(w), 150):
			bar(x, 0, 2, h, '#e8503a')
		for y in range(0, int(h), 150):
			bar(0, y, w, 2, '#2f7fd0')

	def prePaint(self, painter):
		w, h = self.width(), self.height()
		if self._canvas is None:
			pixels = QSize(round(w), round(h))
			self._canvas = painter.createCanvas(pixels, 1, QCanvasOffscreenCanvas.Flag(0))
			self._image = painter.addImage(self._canvas)
		self.beginCanvasPainting(self._canvas)
		painter.resetTransform()
		self._grid(painter, w, h)
		self.endCanvasPainting()

	def paint(self, painter):
		w, h = self.width(), self.height()
		glassFaces = globals()['glassFaces']()
		painter.resetTransform()
		painter.drawImage(self._image, QRectF(0, 0, w, h))
		base = glassFaces.decode('liquid')
		cards = (
			('day, deep', 40, 120, 340, 420, 40, replace(base, depth=0.9, bend=1.0, dispersion=0.7, tint=(0.42, 0.47, 0.52), tintAmount=0.9, haze=0.6)),
			('night, deep', 430, 120, 340, 420, 40, replace(base, depth=0.9, bend=1.0, dispersion=0.7, tint=(0.16, 0.19, 0.23), tintAmount=0.25, haze=0.0, blur=0.0, shine=0.4)),
			('day, shallow', 820, 120, 340, 420, 40, replace(base, depth=0.35, bend=1.0, dispersion=0.7, tint=(0.42, 0.47, 0.52), tintAmount=0.9, haze=0.6)),
		)
		painter.save()
		painter.resetTransform()
		for name, x, y, cw, ch, radius, glass in cards:
			short = min(cw, ch)
			r, g, b = (max(0, min(255, round(c * 255))) for c in glass.tint)
			painter.setGlobalAlpha(1.0)
			painter.setFillStyle(QCanvasImagePattern(self._image, 0.0, 0.0, float(w), float(h)))
			self.brush.setData1(QVector4D(w, h, x, y))
			self.brush.setData2(QVector4D(cw, ch, radius, round(max(.25, glass.zoom) * 1000) * 8 + 4))
			self.brush.setData3(QVector4D(glass.depth * short, glass.bend * glass.depth * short, glass.dispersion, glass.saturate))
			self.brush.setData4(QVector4D(glass.blur * short * .5, glass.tintAmount, round(glass.haze * 100) * 100 + min(glass.shine, 99.0), r * 65536 + g * 256 + b))
			painter.setFillStyle(self.brush)
			painter.fillRect(QRectF(x, y, cw, ch))
		painter.restore()


def main():
	parser = argparse.ArgumentParser()
	parser.add_argument('--out', default='/tmp/glass-grid.png')
	options = parser.parse_args()
	app = QApplication([])
	widget = GridGlass()
	widget.show()

	def shot():
		image = widget.grab().toImage()
		image.save(options.out)
		print('wrote', options.out, image.width(), image.height())
		app.quit()

	QTimer.singleShot(1200, shot)
	app.exec()


if __name__ == '__main__':
	main()
