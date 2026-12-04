"""Standalone volumetric cloud sky (spike, dev only): one Canvas Painter custom brush, no dashboard.

	python sky_clouds.py [--low 0.5 --low-type cumulus] [--mid 0 --mid-type altocumulus] [--high 0.2 --high-type cirrus]
	                     [--sun-az -25] [--sun-el 32] [--wind 70] [--speed 1] [--storm 0] [--scale 0.5]
	                     [--frames N --step-seconds 1 --out DIR]

Layers and types: low = cumulus | stratocumulus | stratus | cumulonimbus, mid = altocumulus | altostratus,
high = cirrus | cirrostratus | cirrocumulus. Cover per layer matches the forecast's cloud cover low/mid/high.

The sky draws into an offscreen canvas at --scale of the window (half resolution by default) and is
scaled up, the usual trick for volumetric clouds. Needs clouds.frag.qsb (see build_shaders.py) and
Qt Canvas Painter (PySide6 6.11+). With --frames it renders N frames of animation to DIR and quits.
"""
import argparse
import math
import os
import pathlib
import sys
import time

os.environ.setdefault('QT_WIDGETS_RHI', '1')

from PySide6.QtCanvasPainter import QCanvasCustomBrush, QCanvasOffscreenCanvas, QCanvasPainterWidget
from PySide6.QtCore import QRectF, QSize, QTimer
from PySide6.QtGui import QVector4D
from PySide6.QtWidgets import QApplication

HERE = pathlib.Path(__file__).parent

#: Cloud types per layer, in the order the shader numbers them.
LOW = ('cumulus', 'stratocumulus', 'stratus', 'cumulonimbus')
MID = ('altocumulus', 'altostratus')
HIGH = ('cirrus', 'cirrostratus', 'cirrocumulus')


class CloudSky(QCanvasPainterWidget):

	def __init__(self, options):
		super().__init__()
		self.o = options
		self.brush = QCanvasCustomBrush()
		self.brush.setFragmentShader(str(HERE / 'clouds.frag.qsb'))
		self.clock = 0.0
		self._canvas = None
		self._image = None
		self._pixels = QSize()
		self._fresh = True
		self.drawSeconds = []

	def _ensureCanvas(self, painter):
		ratio = self.devicePixelRatioF() * self.o.scale
		pixels = QSize(max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio)))
		if self._canvas is not None and pixels == self._pixels:
			return
		if self._canvas is not None:
			painter.destroyCanvas(self._canvas)
		self._canvas = painter.createCanvas(pixels, 1, QCanvasOffscreenCanvas.Flag.PreserveContents)
		self._image = None
		self._pixels = pixels
		self._fresh = True

	def setUniforms(self):
		o = self.o
		w, h = self._pixels.width(), self._pixels.height()
		self.brush.setData1(QVector4D(w, h, o.wisp, round(o.span * 10) * 1000 + max(0.0, min(80.0, o.tilt)) + 100))
		self.brush.setData2(QVector4D(math.radians(o.sun_az), math.radians(o.sun_el), math.radians(o.wind), o.wind_speed))
		self.brush.setData3(QVector4D(o.low, o.mid, o.high, o.storm))
		self.brush.setData4(QVector4D(LOW.index(o.low_type), MID.index(o.mid_type), HIGH.index(o.high_type), self.clock))

	def prePaint(self, painter):
		self._ensureCanvas(painter)
		self.setUniforms()
		started = time.perf_counter()
		# Temporal accumulation: the canvas keeps its contents, so each frame is blended over the last at
		# --accumulate opacity. The march jitter changes every frame, so the grain averages out into smooth,
		# fine edges (what bevy_atmos and Nubis do with reprojection). The first frame is drawn opaque.
		self.beginCanvasPainting(self._canvas)
		painter.resetTransform()
		painter.setGlobalAlpha(1.0 if self._fresh else self.o.accumulate)
		self._fresh = False
		painter.setFillStyle(self.brush)
		painter.fillRect(QRectF(0, 0, self._pixels.width(), self._pixels.height()))
		self.endCanvasPainting()
		self.drawSeconds.append(time.perf_counter() - started)

	def paint(self, painter):
		if self._canvas is None:
			return
		if self._image is None:
			self._image = painter.addImage(self._canvas)
		painter.drawImage(self._image, QRectF(0, 0, self.width(), self.height()))
		if self.o.frames == 0:
			now = time.monotonic()
			self.clock += (now - getattr(self, '_last', now)) * self.o.speed
			self._last = now
			self.update()


def options(argv=None):
	p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	p.add_argument('--low', type=float, default=0.6, help='low cloud cover 0..1')
	p.add_argument('--low-type', choices=LOW, default='cumulus')
	p.add_argument('--mid', type=float, default=0.0, help='mid cloud cover 0..1')
	p.add_argument('--mid-type', choices=MID, default='altocumulus')
	p.add_argument('--high', type=float, default=0.2, help='high cloud cover 0..1')
	p.add_argument('--high-type', choices=HIGH, default='cirrus')
	p.add_argument('--sun-az', type=float, default=-25.0, help='sun azimuth from the view direction, degrees')
	p.add_argument('--sun-el', type=float, default=32.0, help='sun elevation, degrees')
	p.add_argument('--wind', type=float, default=70.0, help='wind direction, degrees')
	p.add_argument('--wind-speed', type=float, default=1.0)
	p.add_argument('--speed', type=float, default=1.0, help='time multiplier')
	p.add_argument('--storm', type=float, default=0.0)
	p.add_argument('--span', type=float, default=5.0, help='km of sky across the screen height (smaller = bigger clouds)')
	p.add_argument('--tilt', type=float, default=30.0, help='view leaned from straight up, degrees (shows cloud sides)')
	p.add_argument('--accumulate', type=float, default=0.25, help='share of each new frame blended over the last (1 = no accumulation)')
	p.add_argument('--passes', type=int, default=10, help='--frames mode: accumulation passes per saved frame')
	p.add_argument('--wisp', type=float, default=1.3, help='wispiness of cloud edges 0..2')
	p.add_argument('--scale', type=float, default=0.5, help='render resolution as a share of the window')
	p.add_argument('--size', default='1280x800')
	p.add_argument('--frames', type=int, default=0)
	p.add_argument('--fps', type=float, default=12.0)
	p.add_argument('--step-seconds', type=float, default=1.0, help='simulated seconds per frame in --frames mode')
	p.add_argument('--out', default='frames')
	return p.parse_args(argv)


def main(argv=None):
	o = options(argv)
	app = QApplication(sys.argv[:1])
	sky = CloudSky(o)
	w, h = (int(v) for v in o.size.split('x'))
	sky.resize(w, h)
	sky.setWindowTitle('LevityDash clouds (spike)')
	sky.show()
	if o.frames:
		out = pathlib.Path(o.out)
		out.mkdir(parents=True, exist_ok=True)
		state = {'i': 0}

		def step():
			i = state['i']
			if i >= o.frames:
				print(f'mean record {1000 * sum(sky.drawSeconds) / max(1, len(sky.drawSeconds)):.2f} ms (CPU side only)')
				app.quit()
				return
			for k in range(o.passes):
				sky.clock = i * o.step_seconds + k * 1e-3
				sky.update()
				app.processEvents()
				sky.grabFramebuffer()
			img = sky.grabFramebuffer()
			img.save(str(out / f'{i:04d}.png'))
			state['i'] = i + 1
			QTimer.singleShot(0, step)

		QTimer.singleShot(300, step)
	return app.exec()


if __name__ == '__main__':
	sys.exit(main())
