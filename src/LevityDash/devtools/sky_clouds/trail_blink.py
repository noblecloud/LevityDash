#!/usr/bin/env python
"""Dev-only: do the contrails blink? A simulated traffic day through the real `CloudSkyDriver`, with the picture of each trail frame
rasterised on the CPU instead of by the GPU, and a record of how much of every trail is on screen at each moment.

    python src/LevityDash/devtools/sky_clouds/trail_blink.py [--minutes 25] [--seed 1] [--quiet]

What is real: `SkySource._readAircraft` (slots, `seen`, `_pathSeen`), `_trailGroups`, the driver's bodies / heads / cells / runs / pacing
and `paintTrails`. What is simulated: the Aircraft plugin (`encodePath` of a fix every second, planes ranked into slots by distance, a
radius they leave through, a poll that comes back with no path, one with no planes at all), the clock (`Clock`, a warp: 25 minutes run in
seconds) and the engine (`FakeEngine`: a request is answered `latency` seconds later with the segments drawn as 3 px lines). After each
paint the picture is compared with where the trail truly is (`Trace.coverage`: the share of points along the last minutes of each
trail with a painted pixel within 2 px). A blink is a plane whose coverage was whole and then is not, for a moment or for good.
"""
import argparse
import math
import os
import sys
import types
from pathlib import Path

_ARGV = sys.argv[1:]
if __name__ == '__main__':
	sys.argv = sys.argv[:1]
	os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
	os.environ['LEVITYDASH_CONFIG_DEBUG'] = '1'
	os.environ.pop('LEVITYDASH_CONFIG_SEED', None)
	os.environ.setdefault('LEVITY_LOG_PLAIN', '1')
	sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import numpy as np  # noqa: E402
from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPen  # noqa: E402

from LevityDash.lib.plugins.builtin.Aircraft import encodePath  # noqa: E402

KNOTS = 0.000514444  # km/s per knot


class Clock:
	"""A warped `time` module: `monotonic()` is ours, everything else is the real one."""

	def __init__(self, start=10_000.0):
		import time as real
		self.t, self._real = start, real

	def monotonic(self):
		return self.t

	def __getattr__(self, name):
		return getattr(self._real, name)


class Plane:
	"""A flight along a straight track at constant speed, in nautical miles east/north of you."""

	def __init__(self, callsign, x0, y0, headingDeg, knots, enter, altitude=36000, kind='A320'):
		self.callsign, self.x0, self.y0, self.heading, self.knots, self.enter = callsign, x0, y0, headingDeg, knots, enter
		self.altitude, self.kind = altitude, kind
		self.fixes = []  # (time, bearing, distance), every poll while it is in the feed
		self.inRange = False

	def at(self, t):
		d = self.knots / 3600.0 * (t - self.enter)
		return self.x0 + d * math.sin(math.radians(self.heading)), self.y0 + d * math.cos(math.radians(self.heading))

	def polar(self, t):
		x, y = self.at(t)
		return math.degrees(math.atan2(x, y)) % 360.0, math.hypot(x, y)


class Plugin:
	"""The Aircraft plugin's output: ranks the planes inside `radius` nm into slots 1..N by distance and publishes `path` strings."""

	def __init__(self, planes, radius=30.0, window=1200.0, slots=10):
		self.planes, self.radius, self.window, self.slots = planes, radius, window, slots
		self.published = {}  # slot -> row, as the value sources would read it
		self.blank = set()  # slots whose path comes back empty at this poll

	def poll(self, t):
		rows = []
		for plane in self.planes:
			if t < plane.enter:
				continue
			bearing, distance = plane.polar(t)
			plane.inRange = distance <= self.radius
			if not plane.inRange:
				continue
			plane.fixes = [f for f in plane.fixes if t - f[0] <= self.window]
			plane.fixes.append((t, bearing, distance))
			rows.append((distance, plane, bearing))
		rows.sort(key=lambda r: r[0])
		self.published = {}
		for n, (distance, plane, bearing) in enumerate(rows[:self.slots], 1):
			path = encodePath(plane.fixes, t)
			self.published[n] = {'path': path, 'type': plane.kind, 'category': 'A3', 'altitude': plane.altitude, 'heading': round(plane.heading),
			                     'speed': round(plane.knots), 'callsign': plane.callsign}
		for n in list(self.blank):
			if n in self.published:
				self.published[n] = dict(self.published[n], path='')
		return self.published


class _Value:
	def __init__(self, plugin, n, field):
		self.plugin, self.n, self.field = plugin, n, field

	def get(self):
		row = self.plugin.published.get(self.n)
		return None if row is None else row.get(self.field, '')


class FakeEngine:
	"""Answers a trail request `latency` seconds after it is asked, with the segments drawn as 3 px lines (alpha 255)."""
	latency = 0.12

	def __init__(self, clock, sky):
		self.clock, self.sky, self.trailsBusy, self.waiting, self.log = clock, sky, False, None, []

	def requestTrails(self, window, scale, segments, box, session=None):
		self.waiting = (self.clock.t + self.latency, list(segments), box, scale)
		self.trailsBusy = True
		self.log.append((self.clock.t, len(self.waiting[1])))
		return True

	def deliver(self):
		if self.waiting is None or self.clock.t < self.waiting[0]:
			return
		_, segments, box, scale = self.waiting
		self.waiting = None
		image = QImage(max(1, round(box[2] * scale)), max(1, round(box[3] * scale)), QImage.Format.Format_RGBA8888_Premultiplied)
		image.fill(0)
		painter = QPainter(image)
		painter.setRenderHint(QPainter.RenderHint.Antialiasing)
		painter.scale(scale, scale)
		painter.translate(-box[0], -box[1])
		painter.setPen(QPen(QColor(255, 255, 255, 255), 3.0))
		for segment in segments:
			a, b = segment[5], segment[6]
			painter.drawLine(a[0], a[1], b[0], b[1])
		painter.end()
		self.trailsBusy = False
		self.sky._trailsDone(image, {'render': 60.0, 'readback': 10.0, 'origin': (box[0], box[1])})


class Trace:
	"""Per plane, `(time, coverage)` samples; and what happened to each trail's slot."""

	def __init__(self):
		self.samples = {}  # callsign -> [(t, coverage or None)]

	def add(self, name, t, value):
		self.samples.setdefault(name, []).append((t, value))

	def blinks(self, whole=0.9, gone=0.5, settle=40.0):
		"""Per plane, the moments it dropped from `>= whole` to `< gone` and (maybe) came back: [(start, end or None, lowest)]."""
		out = {}
		for name, rows in self.samples.items():
			events, start, low, born = [], None, 1.0, None
			for t, value in rows:
				if value is None:
					continue
				if born is None and value >= whole:
					born = t
				if born is None or t - born < settle:
					continue
				if start is None and value < gone:
					start, low = t, value
				elif start is not None:
					low = min(low, value)
					if value >= whole:
						events.append((start, t, low))
						start = None
			if start is not None:
				events.append((start, None, low))
			out[name] = events
		return out


def traffic(seed=1):
	"""A busy minutes: tracks across the window at a variety of offsets, speeds and times, so slots reshuffle as they pass."""
	rng = np.random.default_rng(seed)
	planes = []
	t = 10_000.0
	for i in range(7):
		heading = float(rng.choice([80, 90, 100, 260, 270, 280, 15, 195]))
		knots = float(rng.choice([250, 320, 420, 450, 480]))
		off = float(rng.uniform(-14, 14))
		back = 32.0 - float(rng.uniform(0, 8))
		hx, hy = math.sin(math.radians(heading)), math.cos(math.radians(heading))
		x0, y0 = -hx * back + hy * off, -hy * back - hx * off
		planes.append(Plane(f'TST{100 + i}', x0, y0, heading, knots, t + float(rng.uniform(0, 420)) + i * 90, kind=str(rng.choice(['A320', 'B738', 'B77W', 'A388']))))
	return planes


def makeDriver(clock):
	"""A `CloudSkyDriver` on a 1280x800 scene, with no engine of its own and no timers running."""
	from PySide6.QtWidgets import QApplication, QGraphicsScene, QGraphicsView
	from LevityDash.lib.ui.frontends.PySide.canvas import skydriver, skysource

	class Scene(QGraphicsScene):
		skyLayer = None
		skyOff = False

		def backdrop(self):
			return QBrush(QColor(20, 60, 160))

	QApplication.instance() or QApplication([])
	scene = Scene(0, 0, 1280, 800)
	view = QGraphicsView(scene)
	view.resize(1280, 800)
	view.show()
	QApplication.processEvents()
	saved = [(module, module.time) for module in (skydriver, skysource)]
	for module in (skydriver, skysource):
		module.time = clock
	sky = skydriver.CloudSkyDriver(view)
	sky._saved = saved
	sky._keep = (scene, view)  # (the view does not own its scene, and Python would free it)
	sky._begun.stop()
	sky._inputsTimer.stop()
	sky._trailTimer.stop()
	sky._origin = clock.t
	sky._trailTimer.timeout.disconnect()
	sky._trailTimer.start = lambda *a: None
	sky._ready, sky._picture = True, QImage(4, 4, QImage.Format.Format_RGBA8888_Premultiplied)
	sky.o.update({'contrails': True, 'contrail-humidity': 0.9, 'contrail-drift': 0.0, 'contrail-fps': 1.5, 'contrail-scale': 1.0})
	sky.air = None
	return sky, view


def restore(sky):
	"""Give the modules their real `time` back and close the window `makeDriver` made."""
	for module, original in sky._saved:
		module.time = original
	sky._inputsTimer.stop()
	sky._trailTimer.stop()
	sky._keep[1].close()


def paintedAlpha(sky):
	"""The alpha channel of what `paintTrails` draws over the whole window, as a numpy array."""
	image = QImage(1280, 800, QImage.Format.Format_ARGB32_Premultiplied)
	image.fill(0)
	painter = QPainter(image)
	sky.paintTrails(painter, QRectF(0, 0, 1280, 800))
	painter.end()
	bits = image.constBits()
	return np.frombuffer(bits, dtype=np.uint8).reshape(800, image.bytesPerLine() // 4, 4)[:, :1280, 3].copy()


def coverage(sky, alpha, plane, t, ageFrom=15.0, ageTo=420.0):
	"""Share of the plane's true trail (ages `ageFrom`..`ageTo` seconds, inside the window) with a painted pixel within 2 px; None if none is in the window."""
	hits = total = 0
	ageTo = min(ageTo, t - plane.fixes[0][0]) if plane.fixes else ageFrom  # (what the feed has seen of it)
	for age in np.arange(ageFrom, ageTo, 1.0):
		when = t - age
		bearing, distance = plane.polar(when)
		x, y = sky._toWindow(bearing, distance, plane.altitude * 0.0003048, 1280, 800)
		if not (4 <= x < 1276 and 4 <= y < 796):
			continue
		total += 1
		ix, iy = int(round(x)), int(round(y))
		hits += bool(alpha[iy - 2:iy + 3, ix - 2:ix + 3].max() > 0)
	return None if total < 10 else hits / total


def coverageGone(sky, alpha, plane, t, ageTo=120.0):
	"""Like `coverage` for a plane the feed has dropped: the 15 to `ageTo` seconds of trail it laid before it left, measured from its last fix."""
	last = plane.fixes[-1][0]
	hits = total = 0
	for age in np.arange(15.0, min(ageTo, last - plane.fixes[0][0]), 1.0):
		bearing, distance = plane.polar(last - age)
		x, y = sky._toWindow(bearing, distance, plane.altitude * 0.0003048, 1280, 800)
		if not (4 <= x < 1276 and 4 <= y < 796):
			continue
		total += 1
		ix, iy = int(round(x)), int(round(y))
		hits += bool(alpha[iy - 2:iy + 3, ix - 2:ix + 3].max() > 0)
	return None if total < 10 else hits / total


def run(minutes=25.0, seed=1, step=0.1, measure=0.5, glitches=True, planes=None, radius=30.0, keyed=None, verbose=False, sky=None, clock=None):
	"""The simulation: returns `(Trace, sky)`. `glitches` adds a poll where a slot's path is empty and one with no planes at all."""
	clock = clock or Clock()
	own = sky is None
	if own:
		sky, view = makeDriver(clock)
	planes = planes if planes is not None else traffic(seed)
	plugin = Plugin(planes, radius=radius)
	for n in range(1, 11):
		for field in ('path', 'type', 'category', 'altitude', 'heading', 'speed', 'callsign'):
			sky._slots[(n, field)] = _Value(plugin, n, field)
	engine = FakeEngine(clock, sky)
	sky._engine = lambda: engine
	trace = Trace()
	trace.bodyLosses = trace.bodyChecks = 0
	original = sky._bodyOf

	def counted(group):
		had = group.key in sky._bodies or group.key in sky._newBodies
		found = original(group)
		trace.bodyChecks += had
		trace.bodyLosses += had and found[0] is None
		return found
	sky._bodyOf = counted
	start = clock.t
	nextPlugin = nextRead = nextTick = nextMeasure = start
	polls = 0
	from PySide6.QtWidgets import QApplication
	while clock.t - start < minutes * 60.0:
		clock.t += step
		t = clock.t
		if t >= nextPlugin:
			nextPlugin += 2.0
			plugin.poll(t)
			plugin.blank = set()
		if t >= nextRead:
			nextRead += 5.0
			polls += 1
			if glitches and polls % 23 == 0 and plugin.published:
				plugin.blank = {min(plugin.published)}
				plugin.published[min(plugin.published)] = dict(plugin.published[min(plugin.published)], path='')
			saved = None
			if glitches and polls % 47 == 0:
				saved, plugin.published = plugin.published, {}
			sky._readAircraft()
			if saved is not None:
				plugin.published = saved
		engine.deliver()
		if t >= nextTick:
			nextTick += 1.0 / 1.5
			sky._trailTick()
		if t >= nextMeasure:
			nextMeasure += measure
			QApplication.processEvents()
			alpha = paintedAlpha(sky)
			for plane in planes:
				present = plane.inRange
				if t < plane.enter:
					continue
				if present:
					trace.add(plane.callsign, t - start, coverage(sky, alpha, plane, t))
				elif plane.fixes and t - plane.fixes[-1][0] < 400.0:
					# gone from the feed: its trail is still in the sky (life is ~550 s here), only its newer 15 s are not drawn through any more
					trace.add(plane.callsign + ' (gone)', t - start, coverageGone(sky, alpha, plane, t))
	return trace, sky


def report(trace, out=sys.stdout):
	for name, rows in sorted(trace.samples.items()):
		values = [v for _, v in rows if v is not None]
		if values:
			print(f'  {name}: {len(values)} samples, coverage mean {sum(values) / len(values):.2f}, below 0.5 in {sum(v < 0.5 for v in values)}', file=out)
	blinks = trace.blinks()
	total = 0
	for name, events in sorted(blinks.items()):
		for start, end, low in events:
			total += 1
			print(f'  {name}: from {start:6.1f} s to {"never back" if end is None else f"{end:6.1f} s"} (lowest coverage {low:.2f})', file=out)
	print(f'cached bodies lost while their trail went on: {trace.bodyLosses} of {trace.bodyChecks} checks', file=out)
	print(f'{total} blink(s) in {len(blinks)} trails', file=out)
	return total


if __name__ == '__main__':
	parser = argparse.ArgumentParser()
	parser.add_argument('--minutes', type=float, default=25.0)
	parser.add_argument('--seed', type=int, default=1)
	parser.add_argument('--no-glitches', action='store_true')
	args = parser.parse_args(_ARGV)
	trace, sky = run(args.minutes, args.seed, glitches=not args.no_glitches)
	sys.exit(1 if report(trace) else 0)
