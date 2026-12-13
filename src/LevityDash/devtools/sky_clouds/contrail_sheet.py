#!/usr/bin/env python
"""Dev-only: a labelled sheet of contrails, every age along one trail, in several lights and over clear sky or cumulus.

    python src/LevityDash/devtools/sky_clouds/contrail_sheet.py OUT_DIR [--window 1280x800] [--scale 0.5] [--panels all]
                                                              [--type A320] [--humidity 0.9] [--bench N]

Renders through the real render thread (`canvas/skythread.py`, the rhi engine the live display uses; nothing of yours: every
LevityDash directory is a temp folder). Per panel one airliner lays a trail across the window, newest end at the left; the trail picture
(`SkyThread.requestTrails`, the same segments `SkySource._trailSegments` makes) is laid over a sky frame like the live display does, and
the ages along it (15 s, 1 min, 5 min, end of life) are marked. Writes `OUT_DIR/<panel>.png` (the window), `sheet.png` (all panels,
half size) and `crop-<panel>.png` (a 2x crop of the first minutes). `--bench N` renders N trails (one window frame, 6 is the live
worst case) and prints the median render ms.

Panels: sun-high, sun-front-low (forward scattering), sun-behind, golden (sun 4 degrees, in front); each over `clear` and `cumulus`.
"""
import argparse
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
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from LevityDash.lib.ui.frontends.PySide.canvas.skysource import SkySource  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas.skythread import SkyThread  # noqa: E402
from LevityDash.devtools.cloud_gpu_probe import groundImage  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEventLoop, QRectF, QTimer, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen  # noqa: E402

LIGHTS = {  # sun elevation, azimuth in the shader's frame (0 = ahead, up the screen; 180 = behind the viewer)
	'sun-high': (62.0, 0.0),
	'sun-front-low': (12.0, 0.0),
	'sun-behind': (35.0, 180.0),
	'golden': (4.0, 20.0),
}
BACKDROPS = {
	'clear': dict(low=0.0, mid=0.0, high=0.0, code=0),
	'cumulus': dict(low=0.45, mid=0.0, high=0.0, code=2),
}
MARKS = (15, 60, 300)


def plane(source, w, h, count=1, kind='A320', xStart=-3.4, xEnd=3.4, rows=(0.0,), step=12.0):
	"""`count` trails across the window (one per `rows` entry), newest end left, as `SkySource.planes`."""
	life = None
	planes = []
	source.air = None
	for n in range(count):
		row = rows[n % len(rows)]
		points = []
		span = source.o['clouds-span']
		k = (span * 0.5) / max(1.0, source.o['contrail-reach'])
		_, up = source._view()
		ages = [i * step for i in range(0, 49)]
		for age in reversed(ages):
			x = xStart + (xEnd - xStart) * age / ages[-1]
			y = row + 0.12 * math.sin(age / 90.0)
			xn, zn = x / (1.852 * k), y / up[2] / (1.852 * k)
			bearing = (source.facing + math.degrees(math.atan2(xn, zn))) % 360.0
			points.append(f'{age:.1f}:{bearing:.2f}:{math.hypot(xn, zn):.3f}')
		planes.append({'path': ';'.join(points), 'type': kind, 'category': '', 'altitude': 36000, 'heading': 90, 'speed': 1.0, 'seen': time.monotonic()})
	source.planes = planes
	source.o['contrails'] = True
	return list(source._trailSegments(w, h))


def main():
	parser = argparse.ArgumentParser(description=__doc__.split('\n')[1])
	parser.add_argument('out')
	parser.add_argument('--window', default='1280x800')
	parser.add_argument('--scale', type=float, default=0.5, help='the trail picture size as a share of the window (the live display: 0.5)')
	parser.add_argument('--panels', default='all', help='comma list of light names (or all)')
	parser.add_argument('--type', default='A320')
	parser.add_argument('--humidity', type=float, default=0.9)
	parser.add_argument('--bench', type=int, default=0)
	parser.add_argument('--demo', default='', help='write a 1:1 window with three trails of different ages (young, mid, a spread one) to this PNG and stop')
	args = parser.parse_args(_ARGV)
	out = Path(args.out)
	out.mkdir(parents=True, exist_ok=True)
	w, h = (int(v) for v in args.window.lower().split('x'))
	sw, sh = w // 2, h // 2
	app = QCoreApplication.instance()
	thread = SkyThread('rhi')
	source = SkySource(None)
	source.facing = 180.0
	source.clock = 1234.5
	source.o['contrail-humidity'] = args.humidity
	loop = QEventLoop()
	box = {}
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
	print('engine:', box['info'].get('device'))
	ground = groundImage(sw, sh)
	if args.demo:
		el, az = LIGHTS['sun-high']
		source.inputs.update(BACKDROPS['clear'])
		source.inputs['sun'] = 55.0
		source.sunAz = source.facing + az - 180.0
		box.clear()
		thread.requestSky((sw, sh), source._skyData(sw, sh, 2), ground, f'ground-{sw}', 1.0, 0, 'demo')
		QTimer.singleShot(120000, loop.quit)
		loop.exec()
		image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
		p = QPainter(image)
		p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		p.drawImage(QRectF(0, 0, w, h), box['image'])
		# (humidity, row, step of the path's ages, x start, x end): a young trail, a persistent one, a spread band
		for humidity, row, step, x0, x1 in ((0.7, -1.4, 8.0, -2.2, 2.6), (0.85, -0.3, 12.0, -3.2, 3.2), (0.99, 0.9, 30.0, -3.6, 3.6)):
			source.o['contrail-humidity'] = humidity
			segments = plane(source, w, h, 1, args.type, xStart=x0, xEnd=x1, rows=(row,), step=step)
			box.clear()
			thread.requestTrails((w, h), args.scale, segments, (0.0, 0.0, float(w), float(h)), 'demo')
			QTimer.singleShot(120000, loop.quit)
			loop.exec()
			ox, oy = box['ttimings']['origin']
			t = box['trails']
			p.drawImage(QRectF(ox, oy, t.width() / args.scale, t.height() / args.scale), t)
		p.end()
		image.save(args.demo)
		print('wrote', args.demo)
		return 0
	names = list(LIGHTS) if args.panels == 'all' else args.panels.split(',')
	panels = []
	first = True
	for backdrop in BACKDROPS:
		for light in names:
			el, az = LIGHTS[light]
			label = f'{light} / {backdrop}'
			source.inputs.update(BACKDROPS[backdrop])
			source.inputs['sun'] = el
			source.sunAz = source.facing + az - 180.0
			box.clear()
			t1 = time.perf_counter()
			thread.requestSky((sw, sh), source._skyData(sw, sh, 2), ground, f'ground-{sw}', 1.0, 0, label)
			QTimer.singleShot(120000, loop.quit)
			loop.exec()
			sky = box['image']
			if first:
				print(f'first sky frame (shader compile included): {(time.perf_counter() - t1) * 1000:.0f} ms')
			segments = plane(source, w, h, 1, args.type)
			xs = [p for s in segments for p in (s[5][0], s[6][0])]
			ys = [p for s in segments for p in (s[5][1], s[6][1])]
			bx0, by0 = max(0.0, min(xs) - 40), max(0.0, min(ys) - 40)
			rect = (bx0, by0, min(w, max(xs) + 40) - bx0, min(h, max(ys) + 40) - by0)
			box.clear()
			t0 = time.perf_counter()
			thread.requestTrails((w, h), args.scale, segments, rect, label)
			QTimer.singleShot(120000, loop.quit)
			loop.exec()
			if 'trails' not in box:
				print('no trails for', label)
				return 1
			if first:
				print(f'first trail frame (shader compile included): {(time.perf_counter() - t0) * 1000:.0f} ms')
				first = False
			image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
			p = QPainter(image)
			p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
			p.drawImage(QRectF(0, 0, w, h), sky)
			ox, oy = box['ttimings']['origin']
			t = box['trails']
			p.drawImage(QRectF(ox, oy, t.width() / args.scale, t.height() / args.scale), t)
			# age marks along the trail
			LIFE = int(segments[0][1][3] // 10000)
			p.setPen(QPen(QColor(255, 255, 255, 200), 1))
			p.setFont(QFont('sans', 11))
			for d1, d2, d3, d4, lw, a, b in segments:
				ageA, ageB = divmod(int(d1[2]), 4096)
				for mark in MARKS + (LIFE,):
					if min(ageA, ageB) <= mark <= max(ageA, ageB) and ageA != ageB:
						f = (mark - ageB) / (ageA - ageB)  # position from the b end (age B) to a
						x, y = b[0] + (a[0] - b[0]) * f, b[1] + (a[1] - b[1]) * f
						p.drawLine(int(x), int(y) - 60, int(x), int(y) - 48)
						p.drawText(int(x) - 18, int(y) - 64, f'{mark}s' if mark in MARKS else 'end of life')
			p.setPen(QColor(255, 255, 255))
			p.setFont(QFont('sans', 14, QFont.Weight.Bold))
			p.drawText(14, 28, label)
			p.end()
			name = label.replace(' / ', '-')
			image.save(str(out / f'{name}.png'))
			panels.append((label, image, segments))
			print(f'{label}: {len(segments)} segments, render {box["ttimings"]["render"]:.0f} ms', flush=True)
	if args.bench:
		for count in (1, args.bench):
			segs = plane(source, w, h, count, args.type, rows=(-1.2, -0.6, 0.0, 0.6, 1.2, 1.7))
			xs = [p for s in segs for p in (s[5][0], s[6][0])]
			ys = [p for s in segs for p in (s[5][1], s[6][1])]
			rect = (0.0, 0.0, w, h)
			times = []
			for n in range(9):
				box.clear()
				thread.requestTrails((w, h), args.scale, segs, rect, 'bench')
				QTimer.singleShot(120000, loop.quit)
				loop.exec()
				times.append(box['ttimings']['render'])
			import numpy as np
			image = box['trails']
			alpha = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4].reshape(image.height(), image.width(), 4)[:, :, 3]
			print(f'bench: {count} trails, {len(segs)} segments, full window {w}x{h} at scale {args.scale}: median render {statistics.median(times[1:]):.1f} ms (min {min(times[1:]):.1f}); '
			      f'picture {image.width()}x{image.height()}, {int((alpha > 0).sum())} px with alpha > 0, {int((alpha > 8).sum())} above 8/255', flush=True)
	if args.bench:
		# The cached design (`skydriver`): the head of every trail each tick, a body now and then. Rendered one request at a time as the driver does.
		def timed(segs):
			xs = [p for s in segs for p in (s[5][0], s[6][0])]
			ys = [p for s in segs for p in (s[5][1], s[6][1])]
			pad = 14
			rect = (max(0.0, min(xs) - pad), max(0.0, min(ys) - pad), min(w, max(xs) + pad) - max(0.0, min(xs) - pad), min(h, max(ys) + pad) - max(0.0, min(ys) - pad))
			runs = []
			for n in range(7):
				box.clear()
				thread.requestTrails((w, h), args.scale, segs, rect, 'bench')
				QTimer.singleShot(120000, loop.quit)
				loop.exec()
				runs.append(box['ttimings']['render'])
			return statistics.median(runs[1:])
		plane(source, w, h, args.bench, args.type, rows=(-1.2, -0.6, 0.0, 0.6, 1.7, 1.2))
		groups = list(source._trailGroups(w, h))
		heads = [seg for g in groups for seg in g.segments[-2:]]
		headMs = timed(heads)
		bodyMs = [timed(g.segments[:-2]) for g in groups]
		cut = 25.0
		perSecond = headMs * 1.5 + sum(bodyMs) / cut
		print(f'cached: {len(groups)} trails; head picture ({len(heads)} segments) {headMs:.1f} ms x 1.5/s; bodies {", ".join(f"{m:.1f}" for m in bodyMs)} ms, each every {cut:.0f} s; '
		      f'= {perSecond:.1f} ms of engine time per second (uncached: whole list per tick, see the bench line above x 1.5/s)', flush=True)
	# the sheet: all panels at half size, in rows by backdrop
	cols = len(names)
	rows = len(panels) // cols
	tw, th = w // 2, h // 2
	sheet = QImage(cols * tw, rows * th, QImage.Format.Format_ARGB32_Premultiplied)
	sheet.fill(QColor(0, 0, 0))
	p = QPainter(sheet)
	p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
	for i, (label, image, segments) in enumerate(panels):
		p.drawImage(QRectF((i % cols) * tw, (i // cols) * th, tw, th), image)
	p.end()
	sheet.save(str(out / 'sheet.png'))
	# crops: a 2x look at the first minutes of each panel (the newest end, where the segments are young)
	for label, image, segments in panels:
		xs = [min(s[5][0], s[6][0]) for s in segments]
		x0 = int(min(xs)) - 20
		crop = image.copy(max(0, x0), int(h * 0.5) - 160, 480, 220).scaled(960, 440, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
		crop.save(str(out / f'crop-{label.replace(" / ", "-")}.png'))
	thread.stop()
	print('wrote', out)
	return 0


if __name__ == '__main__':
	status = main()
	sys.stdout.flush()
	os._exit(status or 0)
