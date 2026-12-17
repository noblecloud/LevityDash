#!/usr/bin/env python
"""Dev-only: serialise what the Qt sky pipeline hands the GPU into plain JSON "jobs", plus the reference PNG the Qt path draws for each,
so another renderer (tools/skyrender, Rust/wgpu) can be checked against it.

    QT_QPA_PLATFORM=xcb QSG_RHI_BACKEND=opengl xvfb-run -a python src/LevityDash/devtools/sky_job_dump.py OUT_DIR [--size 640x400] [--only cumulus,...]

Writes `OUT_DIR/<name>.json`, `OUT_DIR/<name>.png` (the Qt render of exactly that job, opaque) and `OUT_DIR/index.json`.

Job (the contract the Rust side reads):
  name, pixels [w, h], data [16 floats] (`SkySource._skyData(w, h, 0)` flattened data1..data4, flags as the app sets them),
  light (the cache is on), flip (false: see below), contrails [{data [16], width, a [x, y], b [x, y]}] (the `SkySource._trailSegments`
  tuples (d1, d2, d3, d4, lineWidth, a, b) in draw order), reference (PNG next to the JSON).

The sky frame is mode 0 (full sky); the render goes through `skythread.RhiWorker.renderSky` (the engine the live display uses) with a fresh
session per job, so a cache job is baked once at age 0 and drawn at once. Contrails are drawn through `RhiWorker.renderTrails` (the same
code the live display strokes them with, picture scale 1, box = the whole window) and laid over the sky with a source-over `QPainter.drawImage`,
as `devtools/sky_clouds/contrail_sheet.py` does. They come from the real `TrailTrack` / `SkySource._trailGroups`, fed by fake aircraft through
`SkySource.planes` on a warped clock (the same way `trail_blink.py` drives it).
"""
import argparse
import json
import math
import os
import statistics
import sys
import time
from pathlib import Path

_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]
os.environ['LEVITYDASH_CONFIG_DEBUG'] = '1'
os.environ.pop('LEVITYDASH_CONFIG_SEED', None)
os.environ.setdefault('LEVITY_LOG_PLAIN', '1')
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from LevityDash.lib.ui.frontends.PySide.canvas import skysource  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas.skysource import SkySource  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas.skythread import SkyThread  # noqa: E402
from LevityDash.devtools.cloud_gpu_probe import groundImage  # noqa: E402
from LevityDash.lib.plugins.builtin.Aircraft import encodePath  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEventLoop, QRectF, QTimer  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402

SCENES = {  # as devtools/cloud_light_bench.py
	'cumulus': dict(low=0.4, mid=0.1, high=0.1, code=2, sun=60.0),
	'golden': dict(low=0.45, mid=0.0, high=0.0, code=2, sun=12.0),
	'broken': dict(low=0.7, mid=0.3, high=0.2, code=3, sun=35.0),
	'storm': dict(low=0.95, mid=0.9, high=0.8, code=95, sun=20.0),
}
CLOCK = 1234.5  # the shader's time (data4.w) of every sky job, plus the step's seconds for contrail jobs
KNOTS = 0.000514444


class Clock:
	"""A warped `time` module for `skysource`: `monotonic()` is ours, the rest is the real one."""

	def __init__(self, start=10_000.0):
		self.t, self._real = start, time

	def monotonic(self):
		return self.t

	def __getattr__(self, name):
		return getattr(self._real, name)


# Three fixed aircraft (true position in nm east/north of you at t = 40 s, true heading, knots, altitude ft, type), flying straight.
# Facing is 0 (north up the window), so the window spans about +-34 nm across and +-24 nm up.
PLANES = (
	('SJ101', (-6.0, -11.0), 90.0, 450.0, 36000, 'A320'),
	('SJ202', (8.0, -6.0), 38.0, 480.0, 38000, 'B738'),
	('SJ303', (14.0, 12.0), 285.0, 420.0, 34000, 'A359'),
)


def polar(x, y):
	return math.degrees(math.atan2(x, y)) % 360.0, math.hypot(x, y)


def flatten(d1, d2, d3, d4):
	return [float(v) for part in (d1, d2, d3, d4) for v in part]


def configure(source, scene, cache, realism, facing, sunAz):
	source.facing, source.sunAz = facing, sunAz
	source.inputs.update(scene)
	source.o['cloud-light-cache'] = cache
	source.o['cloud-realism'] = realism
	source.o['cloud-noise-tile'] = False


def contrailTimeline(source, w, h, clock, steps):
	"""Fly the three aircraft from t = -200 s to the last step on the warped clock, publishing a path every 5 s as the Aircraft plugin does
	and building the trail segments every second as the display does; returns {step seconds: [segment tuples]}."""
	source.o['contrails'] = True
	source.o['contrail-humidity'] = 0.98
	source.o['contrail-drift'] = 1.0
	source.air = None
	base = clock.t
	skysource.time = clock
	source._origin = base - 200.0
	last = max(steps)
	fixes = {call: [] for call, *_ in PLANES}
	rows, out = [], {}
	for t in range(-200, last + 1):
		clock.t = base + t
		for call, (x, y), heading, knots, alt, kind in PLANES:
			d = knots * KNOTS / 1.852 * (t - 40.0)  # nm flown since t = 40 s
			px, py = x + d * math.sin(math.radians(heading)), y + d * math.cos(math.radians(heading))
			fixes[call].append((clock.t, *polar(px, py)))
		if t % 5 == 0:
			rows = []
			for slot, (call, (x, y), heading, knots, alt, kind) in enumerate(PLANES, 1):
				d = knots * KNOTS / 1.852 * (t - 40.0)
				bearing, dist = polar(x + d * math.sin(math.radians(heading)), y + d * math.cos(math.radians(heading)))
				rows.append({'path': encodePath(fixes[call], clock.t), 'type': kind, 'category': '', 'altitude': alt, 'heading': heading, 'speed': knots,
				             'callsign': call, 'seen': clock.t, 'slot': slot, 'key': call, 'bearing': bearing, 'distance': dist})
			source.planes = rows
		segments = list(source._trailSegments(w, h))
		if t in steps:
			out[t] = segments
	return out


def main():
	parser = argparse.ArgumentParser(description=__doc__.split('\n')[1])
	parser.add_argument('out')
	parser.add_argument('--size', default='640x400')
	parser.add_argument('--only', default='', help='comma list of job names (default all)')
	args = parser.parse_args(_ARGV)
	out = Path(args.out)
	out.mkdir(parents=True, exist_ok=True)
	w, h = (int(v) for v in args.size.lower().split('x'))
	QCoreApplication.instance()
	thread = SkyThread('rhi')
	loop, box = QEventLoop(), {}
	thread.started.connect(lambda info: (box.update(info=info), loop.quit()))
	thread.failed.connect(lambda reason: (box.update(error=reason), loop.quit()))
	thread.sky.connect(lambda image, timings: (box.update(image=image, timings=timings), loop.quit()))
	thread.trails.connect(lambda image, timings: (box.update(trails=image, ttimings=timings), loop.quit()))
	QTimer.singleShot(120000, loop.quit)
	thread.begin()
	loop.exec()
	if 'info' not in box:
		print('engine failed:', box.get('error', 'timeout'))
		return 1
	print('engine:', box['info'].get('device'), flush=True)
	ground = groundImage(w, h)
	wanted = set(filter(None, args.only.split(',')))
	index = []

	def wait():
		QTimer.singleShot(120000, loop.quit)
		loop.exec()

	def renderSky(data, session):
		box.clear()
		t0 = time.perf_counter()
		if not thread.requestSky((w, h), data, ground, f'ground-{w}', 1.0, 0, session):
			raise RuntimeError('engine busy')
		wait()
		if 'image' not in box:
			raise RuntimeError(f'{session}: no frame')
		return box['image'], (time.perf_counter() - t0) * 1000, box['timings']

	def opaque(image):
		flat = QImage(image.width(), image.height(), QImage.Format.Format_RGB32)
		flat.fill(0)
		p = QPainter(flat)
		p.drawImage(0, 0, image)
		p.end()
		return flat

	def write(name, data, light, contrails, image, ms, note):
		if wanted and name not in wanted:
			return
		opaque(image).save(str(out / f'{name}.png'))
		job = {'name': name, 'pixels': [w, h], 'data': flatten(*data), 'light': light, 'flip': False,
		       'contrails': [{'data': flatten(*s[:4]), 'width': float(s[4]), 'a': [float(v) for v in s[5]], 'b': [float(v) for v in s[6]]} for s in contrails],
		       'reference': f'{name}.png'}
		(out / f'{name}.json').write_text(json.dumps(job, indent=1))
		index.append({'name': name, 'qt_render_ms': round(ms, 1), 'note': note})
		print(f'{name:28s} {ms:8.0f} ms  segments {len(contrails)}', flush=True)

	source = SkySource(None)
	# -- weather scenes: facing 180, sun straight ahead (the bench's set-up) -------------------------------------------------
	for scene, inputs in SCENES.items():
		for cache in (False, True):
			name = f'{scene}-{"cache" if cache else "off"}'
			if wanted and name not in wanted:
				continue
			configure(source, inputs, cache, 0.6 if cache else 0.0, 180.0, 180.0)
			source.clock = CLOCK
			data = source._skyData(w, h, 0)
			image, ms, t = renderSky(data, name)
			write(name, data, cache, [], image, t['render'], f'wall {ms:.0f} ms incl. thread hop; light bake {t.get("light", 0):.0f} ms')
			thread.dropSession(name)
	# -- contrails: north up, sun ahead and high, a little cumulus, cache on, realism 0.6 -------------------------------------
	steps = (0, 20, 40)
	clock = Clock()
	real = skysource.time
	try:
		inputs = dict(low=0.25, mid=0.0, high=0.1, code=2, sun=40.0)
		configure(source, inputs, True, 0.6, 0.0, 0.0)
		timeline = contrailTimeline(source, w, h, clock, steps)
	finally:
		skysource.time = real
	for step in steps:
		name = f'contrails-t{step:02d}'
		if wanted and name not in wanted:
			continue
		configure(source, inputs, True, 0.6, 0.0, 0.0)
		source.clock = CLOCK + step
		data = source._skyData(w, h, 0)
		sky, ms, t = renderSky(data, name)
		segments = timeline[step]
		box.clear()
		thread.requestTrails((w, h), 1.0, segments, (0.0, 0.0, float(w), float(h)), name)
		wait()
		image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
		image.fill(0)
		p = QPainter(image)
		p.drawImage(0, 0, sky)
		if 'trails' in box:
			ox, oy = box['ttimings']['origin']
			p.drawImage(QRectF(ox, oy, box['trails'].width(), box['trails'].height()), box['trails'])
		p.end()
		write(name, data, True, segments, image, t['render'] + box.get('ttimings', {}).get('render', 0.0), 'sky + trail picture, summed Qt render ms')
		thread.dropSession(name)
	(out / 'index.json').write_text(json.dumps(index, indent=1))
	thread.stop()
	return 0


if __name__ == '__main__':
	status = main()
	sys.stdout.flush()
	os._exit(status or 0)
