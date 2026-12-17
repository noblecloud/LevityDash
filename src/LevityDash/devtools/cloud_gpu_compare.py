#!/usr/bin/env python
"""Dev-only: the cloud pass in an own GL context (`cloudgpu.py`) against the Canvas Painter brush (`canvas/shaders/clouds.frag.qsb`).

    QT_QPA_PLATFORM=xcb xvfb-run -a python cloud_gpu_compare.py [OUT.png] [--size 480x270] [--only NAME]

Both draw the same shader (`clouds.frag`) from the same four vec4 (`CloudSky._skyData`'s shape) over the same ground,
one through a `QCanvasPainterWidget` custom brush (the window's own path), one through `cloudgpu.render` /
`cloudgpu.renderTrails`. Prints the mean and 99th percentile absolute difference per channel (0..255), and for the own
context the draw and read-back milliseconds apart (llvmpipe, so the numbers say nothing about a real GPU). The `.qsb`
must be current with `clouds.frag` (`devtools/sky_clouds/build_shaders.py`). Needs no dashboard.
"""
import argparse
import math
import os
import sys
import time
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'xcb')
os.environ.setdefault('LEVITYDASH_CONFIG_DEBUG', '1')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import numpy as np
from PySide6.QtCanvasPainter import QCanvasCustomBrush, QCanvasPainter, QCanvasPainterWidget
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QVector4D
from PySide6.QtWidgets import QApplication

from LevityDash.lib.ui.frontends.PySide import cloudgpu
from LevityDash.lib.ui.frontends.PySide.canvas.cloudsky import SHADER, cloudTypes

VIEW = 5 * 10 * 1000 + 25 + 100  # span 5 km, tilt 25 degrees (`CloudSky._viewCode`)
CLOCK = 4.2e5


def sky(low, mid, high, code, sunEl, sunAz=0.6, wind=1.2, windSpeed=0.5, w=480, h=270, clear=0.15):
	"""`CloudSky._skyData` for these inputs (covers as the shader hears them, angles in degrees)."""
	lowType, midType, highType, storm = cloudTypes(low, mid, high, code)
	packed = lowType + 4 * midType + 8 * highType + 200
	return ((w, h, 1.3, VIEW), (sunAz, math.radians(sunEl), wind, windSpeed), (low, mid, high, storm), (packed, clear, clear * 0.6, CLOCK))


def scenarios(w, h):
	yield 'cumulus, midday', sky(.7, .0, .1, 1, 55, w=w, h=h)
	yield 'stratus overcast', sky(.95, .4, .2, 45, 30, w=w, h=h)
	yield 'storm, low sun', sky(.9, .5, .3, 95, 8, 1.8, w=w, h=h)
	yield 'cirrus and altostratus', sky(.0, .8, .9, 2, 40, w=w, h=h)
	yield 'cirrocumulus dusk', sky(.2, .1, .7, 3, 2, -1.0, w=w, h=h)
	yield 'clear night', sky(.1, .0, .0, 0, -30, w=w, h=h)


def trailSegments(w, h):
	"""Three straight segments with the packing `CloudSky._trailSegments` makes (ages in seconds, ends in pixels)."""
	pack = lambda p: min(4095, max(0, round(p[0] + 1024))) * 4096 + min(4095, max(0, round(p[1] + 1024)))
	rows = []
	for (a, b, ages, life) in (((w * .1, h * .8), (w * .45, h * .55), (4, 0), 600), ((w * .45, h * .55), (w * .8, h * .3), (60, 4), 600),
	                           ((w * .2, h * .2), (w * .7, h * .35), (300, 200), 900)):
		d1 = (w, h, ages[1] * 4096 + ages[0], VIEW + 10.5 * 10 * 100000)
		d2 = (0.6, math.radians(40), 1.2, life * 10000 + 3 * 1000 + 2 * 100 + 15)
		d3 = (.3, .1, .2, .0)
		d4 = (1 + 1000 * 2 + 10000 * 35 + 100, pack(a), pack(b), CLOCK)
		width = max(6.0, 24.0 + ages[0] * 0.2)
		rows.append(((d1, d2, d3, d4), width / 2.0, (a[0], a[1], b[0], b[1])))
	return rows


class Probe(QCanvasPainterWidget):
	"""Draws the ground, then either one brush fill (clouds) or the brush's strokes (trails), into the widget."""

	def __init__(self, ground: QImage):
		super().__init__()
		self.ground = ground
		self.groundId = None
		self.brush = QCanvasCustomBrush()
		self.brush.setFragmentShader(str(SHADER))
		self.data = None
		self.trails = None

	def paint(self, painter):
		w, h = self.width(), self.height()
		if self.groundId is None:
			self.groundId = painter.addImage(self.ground)
		painter.resetTransform()
		painter.setGlobalAlpha(1.0)
		painter.drawImage(self.groundId, QRectF(0, 0, w, h))
		if self.data is not None:
			for slot, row in zip((self.brush.setData1, self.brush.setData2, self.brush.setData3, self.brush.setData4), self.data):
				slot(QVector4D(*row))
			painter.setFillStyle(self.brush)
			painter.fillRect(QRectF(0, 0, w, h))
		for data, half, (x0, y0, x1, y1) in self.trails or ():
			for slot, row in zip((self.brush.setData1, self.brush.setData2, self.brush.setData3, self.brush.setData4), data):
				slot(QVector4D(*row))
			painter.setLineCap(QCanvasPainter.LineCap.Butt)
			painter.setLineWidth(half * 2)
			painter.setStrokeStyle(self.brush)
			painter.beginPath()
			painter.moveTo(x0, y0)
			painter.lineTo(x1, y1)
			painter.stroke()


def pump(app, seconds):
	end = time.monotonic() + seconds
	while time.monotonic() < end:
		app.processEvents()
		time.sleep(0.005)


def grab(app, probe) -> np.ndarray:
	probe.update()
	pump(app, 0.2)
	image = probe.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888)
	return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)[:, :image.width(), :3].astype(np.float32)


def rgb(image: QImage) -> np.ndarray:
	image = image.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
	return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)[:, :image.width()].astype(np.float32)


def stats(a: np.ndarray, b: np.ndarray) -> str:
	d = np.abs(a - b)
	return f'mean {d.mean():5.2f}  p99 {np.percentile(d, 99):6.1f}  max {d.max():5.0f}  (of 255)'


def makeGround(w, h) -> QImage:
	ys = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
	top, bottom = np.array([20, 40, 90], np.float32), np.array([140, 180, 230], np.float32)
	pixels = np.broadcast_to(top + (bottom - top) * ys, (h, w, 3))
	rgba = np.concatenate([pixels, np.full((h, w, 1), 255, np.float32)], -1).round().astype(np.uint8)
	return QImage(np.ascontiguousarray(rgba).data, w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()


def main() -> int:
	p = argparse.ArgumentParser()
	p.add_argument('out', nargs='?', default=None, help='save a sheet: brush | own context | difference x4, one row per case')
	p.add_argument('--size', default='480x270')
	p.add_argument('--only')
	args = p.parse_args()
	w, h = (int(v) for v in args.size.split('x'))
	app = QApplication.instance() or QApplication(sys.argv)
	cloudgpu.enable()
	if not cloudgpu.available():
		print('own GL 4.1 context unavailable')
		return 1
	ground = makeGround(w, h)
	groundRgb = rgb(ground)[..., :3]
	probe = Probe(ground)
	probe.setFixedSize(w, h)
	probe.show()
	pump(app, 1.0)
	rows = []
	for name, data in scenarios(w, h):
		if args.only and args.only not in name:
			continue
		probe.data, probe.trails = data, None
		grab(app, probe)
		brush = grab(app, probe)
		own = cloudgpu.render(w, h, data, ground, ('ground', name))
		if own is None:
			print(f'{name}: own context failed')
			return 1
		own = cloudgpu.render(w, h, data, ground, ('ground', name))
		times = dict(cloudgpu.lastTimings)
		print(f'{"clouds: " + name:36s} {stats(brush, rgb(own)[..., :3])}  draw {times["render"]:.0f} ms  readback {times["readback"]:.1f} ms')
		rows.append((brush, rgb(own)[..., :3]))
	if not args.only or 'trail' in args.only:
		segments = trailSegments(w, h)
		probe.data, probe.trails = None, segments
		grab(app, probe)
		brush = grab(app, probe)
		image = cloudgpu.renderTrails(w, h, 1.0, segments)
		image = cloudgpu.renderTrails(w, h, 1.0, segments)
		times = dict(cloudgpu.lastTimings)
		trails = rgb(image)
		own = trails[..., :3] + groundRgb * (1.0 - trails[..., 3:] / 255.0)  # premultiplied over the ground
		print(f'{"trails (3 segments)":36s} {stats(brush, own)}  draw {times["trails-render"]:.0f} ms  readback {times["trails-readback"]:.1f} ms')
		rows.append((brush, own))
	if args.out and rows:
		sheet = np.concatenate([np.concatenate([a, b, np.clip(np.abs(a - b) * 4, 0, 255)], 1) for a, b in rows], 0)
		QImage(np.ascontiguousarray(np.clip(sheet, 0, 255).round().astype(np.uint8)).data, sheet.shape[1], sheet.shape[0], sheet.shape[1] * 3,
			QImage.Format.Format_RGB888).copy().save(args.out)
		print('saved', args.out)
	return 0


if __name__ == '__main__':
	sys.exit(main())
