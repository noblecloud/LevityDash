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
import random
import sys
import time


os.environ.setdefault('QT_WIDGETS_RHI', '1')

from PySide6.QtCanvasPainter import QCanvasCustomBrush, QCanvasOffscreenCanvas, QCanvasPainter, QCanvasPainterWidget
from PySide6.QtCore import QRectF, QSize, QTimer
from PySide6.QtGui import QVector4D
from PySide6.QtWidgets import QApplication

HERE = pathlib.Path(__file__).parent
SHADERS = HERE.parents[1] / 'lib' / 'ui' / 'frontends' / 'PySide' / 'canvas' / 'shaders'


def _airframes():
	"""lib/airframes.py by path: importing it through the package would build the app's config first."""
	import importlib.util
	spec = importlib.util.spec_from_file_location('airframes', HERE.parents[1] / 'lib' / 'airframes.py')
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)
	return module.airframe, module.persistence


airframe, persistence = _airframes()

#: Cloud types per layer, in the order the shader numbers them.
LOW = ('cumulus', 'stratocumulus', 'stratus', 'cumulonimbus')
MID = ('altocumulus', 'altostratus')
HIGH = ('cirrus', 'cirrostratus', 'cirrocumulus')


class CloudSky(QCanvasPainterWidget):

	def __init__(self, options):
		super().__init__()
		self.o = options
		self.brush = QCanvasCustomBrush()
		self.brush.setFragmentShader(str(SHADERS / 'clouds.frag.qsb'))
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
		clear = max(0.0, min(0.49, getattr(o, 'clear', 0.0)))
		self.brush.setData4(QVector4D(self._types(), clear, clear * 0.6, self.clock))

	def _types(self, mode=0):
		o = self.o
		return LOW.index(o.low_type) + 4 * MID.index(o.mid_type) + 8 * HIGH.index(o.high_type) + 100 * mode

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

	ALT = 10.6  # km, contrail height (matches the shader)

	def _view(self):
		tilt = math.radians(max(0.0, min(80.0, self.o.tilt)))
		fwd = (0.0, math.cos(tilt), math.sin(tilt))
		up = (0.0, -math.sin(tilt), math.cos(tilt))
		return fwd, up

	def project(self, x, z, w, h):
		"""World point at contrail height to widget pixels: the inverse of the shader's window camera."""
		_, up = self._view()
		p = (x, self.ALT, z)
		u = p[0] / self.o.span
		v = (p[1] * up[1] + p[2] * up[2]) / self.o.span
		return u * h + 0.5 * w, -v * h + 0.5 * h

	def flights(self):
		if not hasattr(self, '_flights'):
			fwd, _ = self._view()
			centre = (0.0, self.ALT * fwd[2] / fwd[1])
			reach = self.o.span * 1.2
			self._flights = [Flight(i + 1, self.o.flight_period, centre, reach) for i in range(self.o.flights)]
		return self._flights

	def paintContrails(self, painter):
		o = self.o
		if not o.flights or o.contrail_life == 0:
			return
		w, h = self.width(), self.height()
		drift = -0.03 * (0.3 + o.wind_speed)
		dx, dz = math.cos(math.radians(o.wind)) * drift, math.sin(math.radians(o.wind)) * drift
		pack = lambda p: (min(4095, max(0, round(p[0] + 1024)))) * 4096 + min(4095, max(0, round(p[1] + 1024)))
		painter.save()
		painter.setLineCap(QCanvasPainter.LineCap.Round)
		for f in self.flights():
			for head, d, flown, type_, alt in f.passes(self.clock, 4000):
				span_m, engines = airframe(type_)
				life = persistence(alt, o.humidity) if o.contrail_life < 0 else o.contrail_life
				if life <= 0 or flown - min(flown, life) > life:
					continue
				self.ALT = alt
				# Every point of the trail drifts with the wind for as long as it has existed; with a steady
				# wind the trail stays straight, so one segment from the head to the oldest living point.
				span = min(flown, life)
				tail = (head[0] - d[0] * Flight.SPEED * span + dx * span, head[1] - d[1] * Flight.SPEED * span + dz * span)
				a = self.project(*head, w, h)
				b = self.project(*tail, w, h)
				ageB = min(4095, round(span))
				self.brush.setData1(QVector4D(w, h, ageB, round(alt * 10) * 100000 + self._view_code()))
				self.brush.setData2(QVector4D(math.radians(o.sun_az), math.radians(o.sun_el), math.radians(o.wind),
					min(1500, round(life)) * 10000 + 3 * 1000 + 4 * 100 + min(90, round(o.wind_speed * 30))))
				self.brush.setData4(QVector4D(self._types(1) + 1000 * min(engines, 8) + 10000 * round(span_m), pack(a), pack(b), self.clock))
				widest = (span_m / 1000 * 0.4 + 0.00035 * ageB + 7.0 * (0.002 + 0.0011 * ageB ** 0.72 + 0.00012 * max(ageB - 40, 0))) / o.span * h
				painter.setLineWidth(max(6.0, widest * 2.0 + 4.0))
				painter.setStrokeStyle(self.brush)
				painter.beginPath()
				painter.moveTo(*a)
				painter.lineTo(*b)
				painter.stroke()
		painter.restore()
		self.ALT = 10.6
		self.setUniforms()

	def _view_code(self):
		return round(self.o.span * 10) * 1000 + max(0.0, min(80.0, self.o.tilt)) + 100

	def paint(self, painter):
		if self._canvas is None:
			return
		if self._image is None:
			self._image = painter.addImage(self._canvas)
		painter.drawImage(self._image, QRectF(0, 0, self.width(), self.height()))
		self.paintContrails(painter)
		if self.o.frames == 0:
			now = time.monotonic()
			self.clock += (now - getattr(self, '_last', now)) * self.o.speed
			self._last = now
			self.update()


class Flight:
	"""A made-up aircraft crossing the view at cruise height, again every `period` seconds on a new heading.

	The real ones will come from the Aircraft plugin (`aircraft.N.path`: age, bearing, distance); this
	stands in with the same shape of data: where the aircraft was, how long ago.
	"""
	SPEED = 0.23  # km/s, a jet at cruise

	#: Made-up traffic: (type, cruise km), weighted towards what crosses the US East Coast.
	TRAFFIC = [('B738', 11.3), ('A20N', 10.7), ('E75L', 10.4), ('B789', 12.0), ('A321', 11.0), ('B77W', 10.1),
		('A388', 11.6), ('B744', 10.9), ('CRJ9', 9.8), ('C17', 8.8), ('B738', 7.0), ('A333', 11.9)]

	def __init__(self, seed, period, centre, reach):
		self.seed, self.period, self.centre, self.reach = seed, period, centre, reach

	def passes(self, clock, life):
		"""(head xz, unit heading, seconds since the trail started) for each pass whose trail is still alive."""
		rng = random.Random
		phase = rng(self.seed).uniform(0, self.period)
		k = math.floor((clock - phase) / self.period)
		out = []
		while True:
			start = phase + k * self.period
			if clock - start > life + self.period:
				break
			if start <= clock:
				r = rng(self.seed * 1000 + k)
				heading = r.uniform(0, 2 * math.pi)
				d = (math.cos(heading), math.sin(heading))
				# Pass close to the centre of the view, entering from well outside it.
				off = r.uniform(-0.7, 0.7) * self.reach
				mid = (self.centre[0] - d[1] * off, self.centre[1] + d[0] * off)
				enter = (mid[0] - d[0] * self.reach * 3.0, mid[1] - d[1] * self.reach * 3.0)
				flown = clock - start
				head = (enter[0] + d[0] * self.SPEED * flown, enter[1] + d[1] * self.SPEED * flown)
				type_, alt = r.choice(self.TRAFFIC)
				alt += r.uniform(-0.3, 0.3)
				out.append((head, d, flown, type_, alt))
			k -= 1
		return out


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
	p.add_argument('--clear', type=float, default=0.15, help='radius around the camera kept clear, share of screen height')
	p.add_argument('--span', type=float, default=5.0, help='km of sky across the screen height (smaller = bigger clouds)')
	p.add_argument('--tilt', type=float, default=30.0, help='view leaned from straight up, degrees (shows cloud sides)')
	p.add_argument('--accumulate', type=float, default=0.25, help='share of each new frame blended over the last (1 = no accumulation)')
	p.add_argument('--passes', type=int, default=10, help='--frames mode: accumulation passes per saved frame')
	p.add_argument('--wisp', type=float, default=1.3, help='wispiness of cloud edges 0..2')
	p.add_argument('--flights', type=int, default=0, help='made-up aircraft leaving contrails (0 = none)')
	p.add_argument('--flight-period', type=float, default=90.0, help='seconds between passes of each aircraft')
	p.add_argument('--contrail-life', type=float, default=-1, help='seconds a contrail lasts; -1 = from altitude and --humidity')
	p.add_argument('--humidity', type=float, default=0.25, help='upper-air humidity 0..1 (ice saturation): longer contrails')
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
			# GL readback comes bottom-up: flip it, or the saved sky is upside down (the app draws through Canvas
			# Painter and is not affected).
			img = img.mirrored(False, True)
			img.save(str(out / f'{i:04d}.png'))
			state['i'] = i + 1
			QTimer.singleShot(0, step)

		QTimer.singleShot(300, step)
	return app.exec()


if __name__ == '__main__':
	sys.exit(main())
