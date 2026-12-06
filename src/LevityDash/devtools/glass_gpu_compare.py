#!/usr/bin/env python
"""Dev-only: the GPU liquid glass (`canvas/shaders/glass.frag`) against the CPU face (`lib/ui/glass.py`).

    QT_QPA_PLATFORM=xcb xvfb-run -a -s "-screen 0 1800x1100x24" python glass_gpu_compare.py [OUT.png] [--dpr 1]

Draws a test ground (a sky-ish gradient, a white grid, bright dots) into an offscreen canvas, as the cloud layer does
for its glass source, then one card at a time with the brush; reads the framebuffer back and compares it with
`glass.render` on the same ground, over the pixels the card covers fully. Prints the mean and 99th percentile
absolute difference per channel (0..255) for each case, and the time of each side. Needs no dashboard.
"""
import argparse
import dataclasses
import math
import os
import sys
import time
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'xcb')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import numpy as np
from PySide6.QtCanvasPainter import QCanvasCustomBrush, QCanvasImagePattern, QCanvasOffscreenCanvas, QCanvasPainterWidget
from PySide6.QtCore import QRectF, QSize
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from LevityDash.lib.ui import glass as G
from LevityDash.lib.ui.frontends.PySide.canvas.cloudsky import GLASS_SHADER, setGlassUniforms

W, H = 560, 360
CARD = (90, 60, 380, 240)  # x, y, w, h in logical px
RADIUS = 36.0


def makeGround(w: int, h: int, smooth: bool = False) -> np.ndarray:
	"""A sky-ish gradient with a white grid and a few bright dots, as 8-bit-exact floats (0..1)."""
	ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
	t = ys / h
	ground = np.stack([.18 + .55 * t + .08 * np.sin(xs / 70), .35 + .45 * t, .75 + .2 * t - .1 * np.cos(xs / 90)], -1)
	if smooth:
		return np.round(np.clip(ground, 0, 1) * 255).astype(np.float32) / 255
	ground[(ys % 24) < 2] = .96
	ground[(xs % 24) < 2] = .96
	for cx, cy, r in ((160, 120, 7), (300, 200, 10), (420, 110, 5), (240, 260, 8), (380, 250, 6), (120, 230, 4)):
		ground[(xs - cx) ** 2 + (ys - cy) ** 2 < r * r] = (1.0, .95, .6)
	return np.round(np.clip(ground, 0, 1) * 255).astype(np.float32) / 255


class Probe(QCanvasPainterWidget):
	def __init__(self, ground: np.ndarray):
		super().__init__()
		self.groundF = ground
		self.groundQ = QImage(np.ascontiguousarray((ground * 255).astype(np.uint8).reshape(ground.shape[0], ground.shape[1], 3)).data,
			ground.shape[1], ground.shape[0], ground.shape[1] * 3, QImage.Format.Format_RGB888).convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
		self.brush = QCanvasCustomBrush()
		self.brush.setFragmentShader(str(GLASS_SHADER))
		self.canvas = self.image = self.groundImage = None
		self.case = None
		self.paintSeconds = 0.0

	def prePaint(self, painter):
		if self.canvas is None:
			dpr = self.devicePixelRatioF()
			self.canvas = painter.createCanvas(QSize(round(W * dpr), round(H * dpr)), 1, QCanvasOffscreenCanvas.Flag(0))
			self.groundImage = painter.addImage(self.groundQ)
			self.image = painter.addImage(self.canvas)
		dpr = self.devicePixelRatioF()
		self.beginCanvasPainting(self.canvas)
		painter.resetTransform()
		painter.setGlobalAlpha(1.0)
		painter.drawImage(self.groundImage, QRectF(0, 0, W, H))
		self.endCanvasPainting()

	def flipped(self) -> bool:
		rhi = self.rhi()
		return bool(rhi.isYUpInFramebuffer()) if rhi is not None else False

	def paint(self, painter):
		painter.resetTransform()
		painter.setGlobalAlpha(1.0)
		painter.drawImage(self.groundImage, QRectF(0, 0, W, H))
		if self.case is None:
			return
		glass, squircle = self.case
		x, y, w, h = CARD
		started = time.perf_counter()
		painter.setFillStyle(QCanvasImagePattern(self.image, 0.0, 0.0, float(W), float(H)))
		setGlassUniforms(self.brush, W, -H if self.flipped() else H, x, y, w, h, RADIUS, 4.0 if squircle else 2.0, glass, self.devicePixelRatioF())
		painter.setFillStyle(self.brush)
		painter.fillRect(QRectF(x - 1, y - 1, w + 2, h + 2))
		self.paintSeconds = time.perf_counter() - started


def pump(app, seconds=0.0, until=None):
	end = time.monotonic() + seconds
	while time.monotonic() < end:
		app.processEvents()
		time.sleep(0.005)
		if until is not None and until():
			break


def grab(app, probe) -> np.ndarray:
	"""The framebuffer, float RGB 0..1, as device pixels."""
	probe.update()
	pump(app, 0.15)
	image = probe.grabFramebuffer().convertToFormat(QImage.Format.Format_RGBA8888)
	a = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)[:, :image.width(), :3]
	return a.astype(np.float32) / 255


def cases():
	base = dataclasses.replace(G.decode('liquid'), haze=0.0)
	yield 'round d.35 haze0 disp.6', dataclasses.replace(base), False
	yield 'squircle d.35 haze0 disp.6', dataclasses.replace(base), True
	yield 'round d.15', dataclasses.replace(base, depth=.15), False
	yield 'squircle d.15', dataclasses.replace(base, depth=.15), True
	yield 'round d.35 haze.6', dataclasses.replace(base, haze=.6), False
	yield 'squircle d.35 haze.6', dataclasses.replace(base, haze=.6), True
	yield 'round disp0', dataclasses.replace(base, dispersion=0.0), False
	yield 'round disp.7', dataclasses.replace(base, dispersion=.7), False
	yield 'squircle disp.7 haze.6', dataclasses.replace(base, dispersion=.7, haze=.6), True
	for name, light in (('light right-down', (.8, .6)), ('light up', (0.0, -1.0)), ('light left', (-1.0, .0)), ('light down-left', (-.6, .8))):
		yield f'round {name}', dataclasses.replace(base, light=light), False
	yield 'squircle d.15 haze.6 disp.7 light right', dataclasses.replace(base, depth=.15, haze=.6, dispersion=.7, light=(1.0, -.3)), True
	yield 'dawn light colour, haze.6', dataclasses.replace(base, haze=.6, color=(1.0, 2 / 3, 7 / 15)), True
	yield 'regular (tint #282828 .62 blur .076)', dataclasses.replace(base, tint=(.157, .157, .157), tintAmount=.62, blur=.076), True


def compare(gpu: np.ndarray, cpu: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
	"""Per-channel mean and 99th percentile of |gpu - cpu| (0..255) where the card covers fully."""
	mask = cpu[..., 3] >= .999
	d = np.abs(gpu - cpu[..., :3])[mask] * 255
	return d.mean(0), np.percentile(d, 99, axis=0)


def main() -> int:
	p = argparse.ArgumentParser()
	p.add_argument('out', nargs='?', default='/mnt/project-files/levitydash/glass/gpu-vs-cpu.png')
	p.add_argument('--only', help='run the cases whose name contains this')
	p.add_argument('--smooth', action='store_true', help='no grid or dots: only the gradient')
	p.add_argument('--dpr', type=float, default=1.0, help='device pixel ratio (QT_SCALE_FACTOR)')
	args = p.parse_args()
	if args.dpr != 1.0:
		os.environ['QT_SCALE_FACTOR'] = str(args.dpr)
	app = QApplication.instance() or QApplication(sys.argv)
	dpr = args.dpr
	ground = makeGround(round(W * dpr), round(H * dpr), args.smooth)
	probe = Probe(ground)
	probe.resize(W, H)
	probe.show()
	pump(app, 1.0)
	x, y, w, h = (round(v * dpr) for v in CARD)
	rows = []
	print(f'{"case":44s} {"mean R G B":>20s} {"p99 R G B":>20s} {"cpu ms":>8s} {"gpu ms":>8s}')
	for name, glass, squircle in cases():
		if args.only and args.only not in name:
			continue
		probe.case = (glass, squircle)
		grab(app, probe)  # a first frame builds pipelines; time the second
		gpu = grab(app, probe)
		started = time.perf_counter()
		G._GEOMETRY.clear()
		cpu = G.render(ground, x, y, w, h, RADIUS * dpr, glass, squircle)
		cpuMs = (time.perf_counter() - started) * 1000
		# A GPU draw: grabFramebuffer renders a frame and reads it back, so this is the draw plus a stall; the ground-only frame is subtracted.
		probe.update()
		probe.grabFramebuffer()
		started = time.perf_counter()
		for _ in range(5):
			probe.grabFramebuffer()
		withCard = (time.perf_counter() - started) / 5
		probe.case, held = None, probe.case
		probe.grabFramebuffer()
		started = time.perf_counter()
		for _ in range(5):
			probe.grabFramebuffer()
		without = (time.perf_counter() - started) / 5
		probe.case = held
		gpuMs = max(0.0, (withCard - without) * 1000)
		gpuCard = gpu[y:y + h, x:x + w]
		mean, p99 = compare(gpuCard, cpu)
		if os.environ.get('GLASS_DEBUG'):
			cy, cx = h // 2, w // 2
			print('   centre gpu', (gpu[y + cy, x + cx] * 255).round(), 'cpu', (cpu[cy, cx, :3] * 255).round(), 'ground', (ground[y + cy, x + cx] * 255).round())
		print(f'{name:44s} {mean[0]:6.2f} {mean[1]:6.2f} {mean[2]:6.2f}  {p99[0]:6.1f} {p99[1]:6.1f} {p99[2]:6.1f}  {cpuMs:8.0f} {gpuMs:8.1f}')
		face = np.where(cpu[..., 3:] >= .5, cpu[..., :3], ground[y:y + h, x:x + w])
		diff = np.clip(np.abs(gpuCard - cpu[..., :3]) * 6, 0, 1) * (cpu[..., 3:] >= .999)
		rows.append(np.concatenate([ground[y:y + h, x:x + w] * 0 + face, gpuCard, diff], axis=1))
	if rows:
		sheet = np.concatenate(rows, axis=0)
		image = QImage(np.ascontiguousarray((np.clip(sheet, 0, 1) * 255 + .5).astype(np.uint8)).data, sheet.shape[1], sheet.shape[0], sheet.shape[1] * 3, QImage.Format.Format_RGB888)
		out = Path(args.out)
		image.copy().save(str(out))
		print('saved', out, '(columns: CPU, GPU, difference x6)')
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
