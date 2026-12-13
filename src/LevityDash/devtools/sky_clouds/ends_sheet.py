#!/usr/bin/env python
"""Dev-only: how the ends of a contrail look. Four cases at real size through the real render thread (the rhi engine the live display uses):

    python src/LevityDash/devtools/sky_clouds/ends_sheet.py OUT.png [--window 1280x800] [--scale 1.0]

* `path cut by the plugin's window`: a trail that would last 25 minutes whose published path is 20 minutes long (`path_window`): the old end
* `first seen`: an aircraft the display has only just noticed: the path begins two minutes back
* `end of life`: the trail runs out of life before the path does
* `aircraft gone`: the aircraft left the feed a minute ago; its trail is still in the sky (older code: not drawn at all)
* `seam`: the trail drawn whole, and as the display draws it: a cached body made now with the head picture of one tick (1.5 s) earlier

Each case is a 2x crop (480x120 px of the window) around the end in question, over a clear sky; the file is one column of the four. Run it on a checkout before and after a change.
"""
import argparse
import math
import os
import sys
import time
from pathlib import Path

_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]
os.environ['LEVITYDASH_CONFIG_DEBUG'] = '1'
os.environ.pop('LEVITYDASH_CONFIG_SEED', None)
os.environ.setdefault('LEVITY_LOG_PLAIN', '1')
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from LevityDash.lib import upperair  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas import skysource  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas.skysource import SkySource  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas.skythread import SkyThread  # noqa: E402
from LevityDash.devtools.cloud_gpu_probe import groundImage  # noqa: E402
from PySide6.QtCore import QEventLoop, QRectF, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage, QPainter  # noqa: E402

#: (title, path length in seconds, life in seconds, aircraft gone for this many seconds, which end to look at)
CASES = (
	('path cut by the plugin window (path 1200 s, life 1500 s)', 1200, 1500, 0, 'old'),
	('first seen (path 120 s, life 900 s)', 120, 900, 0, 'old'),
	('end of life (path 700 s, life 500 s)', 700, 500, 0, 'old'),
	('aircraft gone 60 s (path 400 s, life 900 s)', 400, 900, 60, 'new'),
)


def pathFor(source, length, width, height, row=0.0, speedPx=1.9):
	"""A straight trail across the window, newest end on the left, `length` seconds long, one point every 30 s (the plugin's decimation at 20 min)."""
	span = source.o['clouds-span']
	k = (span * 0.5) / max(1.0, source.o['contrail-reach'])
	_, up = source._view()
	points = []
	for age in range(int(length), -1, -30):
		x = -3.2 + speedPx * age / height * span  # km in the window, from px
		y = row
		xn, zn = x / (1.852 * k), y / up[2] / (1.852 * k)
		bearing = (source.facing + math.degrees(math.atan2(xn, zn))) % 360.0
		points.append(f'{age}:{bearing:.2f}:{math.hypot(xn, zn):.3f}')
	if not points[-1].startswith('0:'):
		points.append(points[-1].replace(points[-1].split(':')[0], '0', 1))
	return ';'.join(points)


def main():
	parser = argparse.ArgumentParser(description=__doc__.split('\n')[1])
	parser.add_argument('out')
	parser.add_argument('--window', default='1280x800')
	parser.add_argument('--scale', type=float, default=1.0)
	args = parser.parse_args(_ARGV)
	w, h = (int(v) for v in args.window.lower().split('x'))
	thread = SkyThread('rhi')
	source = SkySource(None)
	source.facing = 180.0
	source.clock = 1234.5
	source.o.update({'contrails': True, 'contrail-drift': 0.0})
	source.air = None
	source.inputs.update(dict(low=0.0, mid=0.0, high=0.0, code=0, sun=55.0))
	source.sunAz = source.facing - 180.0
	loop = QEventLoop()
	box = {}
	thread.started.connect(lambda info: (box.update(info=info), loop.quit()))
	thread.failed.connect(lambda reason: (box.update(error=reason), loop.quit()))
	thread.sky.connect(lambda image, timings: (box.update(image=image), loop.quit()))
	thread.trails.connect(lambda image, timings: (box.update(trails=image, origin=timings['origin']), loop.quit()))
	QTimer.singleShot(120000, loop.quit)
	thread.begin()
	loop.exec()
	if 'info' not in box:
		print('engine failed:', box.get('error', 'timeout'))
		return 1
	sw, sh = w // 2, h // 2
	box.clear()
	thread.requestSky((sw, sh), source._skyData(sw, sh, 2), groundImage(sw, sh), f'ground-{sw}', 1.0, 0, 'ends')
	QTimer.singleShot(120000, loop.quit)
	loop.exec()
	sky = box['image']
	crops = []
	real = time.monotonic
	for title, length, life, gone, which in CASES:
		upperair.look = lambda air, altitude, jitter, life=life: upperair.Look(life, 0.3, 1.0)
		skysource.upperair.look = upperair.look
		now = real()
		source.planes = [{'path': pathFor(source, length, w, h, speedPx=min(1.9, 900.0 / length)), 'type': 'A320', 'category': '', 'altitude': 36000, 'heading': 90, 'speed': 450, 'seen': now, 'slot': 1, 'callsign': 'END1'}]
		source._tracks = {}
		list(source._trailGroups(w, h))  # (the display notices the aircraft)
		if gone:
			time.monotonic = lambda g=gone: real() + g
			source.planes = []
		segments = list(source._trailSegments(w, h))
		time.monotonic = real
		if not segments:
			crops.append((title + ' (nothing drawn)', None))
			continue
		box.clear()
		thread.requestTrails((w, h), args.scale, segments, (0.0, 0.0, float(w), float(h)), 'ends')
		QTimer.singleShot(120000, loop.quit)
		loop.exec()
		image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
		p = QPainter(image)
		p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		p.drawImage(QRectF(0, 0, w, h), sky)
		t = box['trails']
		p.drawImage(QRectF(box['origin'][0], box['origin'][1], t.width() / args.scale, t.height() / args.scale), t)
		p.end()
		end = segments[0][6] if which == 'old' else segments[-1][5]
		cx, cy = int(end[0]), int(end[1])
		x0 = max(0, min(w - 480, cx - (336 if which == 'old' else 144)))
		crops.append((title, image.copy(x0, max(0, cy - 60), 480, 120).scaled(960, 240)))
	# The seam between a cached body and the head picture, the head one tick late.
	def render(segments):
		box.clear()
		thread.requestTrails((w, h), args.scale, segments, (0.0, 0.0, float(w), float(h)), 'ends')
		QTimer.singleShot(120000, loop.quit)
		loop.exec()
		return box['trails'], box['origin']

	upperair.look = lambda air, altitude, jitter: upperair.Look(900, 0.3, 1.0)
	skysource.upperair.look = upperair.look
	source._tracks = {}
	now = real()
	source.planes = [{'path': pathFor(source, 400, w, h, speedPx=2.2), 'type': 'A320', 'category': '', 'altitude': 36000, 'heading': 90, 'speed': 450, 'seen': now, 'slot': 1, 'callsign': 'END1'}]
	earlier = list(source._trailGroups(w, h))[0]
	time.monotonic = lambda: real() + 1.5
	later = list(source._trailGroups(w, h))[0]
	time.monotonic = real
	cut = later.indexOf(later.cut) if getattr(later, 'cut', None) is not None else len(later.segments) - 1
	cutThen = earlier.indexOf(later.cut) if getattr(later, 'cut', None) is not None else len(earlier.segments) - 1
	if cut and cutThen is not None:
		whole, whereWhole = render(later.segments)
		body, whereBody = render(later.segments[:cut])
		head, whereHead = render(earlier.segments[cutThen:])
		for label, parts in (('seam: the trail drawn whole', ((whole, whereWhole),)),
		                     ('seam: cached body now + head picture one tick (1.5 s) late', ((body, whereBody), (head, whereHead)))):
			image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
			p = QPainter(image)
			p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
			p.drawImage(QRectF(0, 0, w, h), sky)
			for t, origin in parts:
				p.drawImage(QRectF(origin[0], origin[1], t.width() / args.scale, t.height() / args.scale), t)
			p.end()
			end = later.segments[cut][6]
			x0 = max(0, min(w - 480, int(end[0]) - 240))
			crops.append((label, image.copy(x0, max(0, int(end[1]) - 60), 480, 120).scaled(960, 240)))
	sheet = QImage(960, len(crops) * 264, QImage.Format.Format_ARGB32_Premultiplied)
	sheet.fill(QColor(0, 0, 0))
	p = QPainter(sheet)
	p.setFont(QFont('sans', 12))
	for i, (title, crop) in enumerate(crops):
		if crop is not None:
			p.drawImage(0, i * 264 + 24, crop)
		p.setPen(QColor(255, 255, 255))
		p.drawText(8, i * 264 + 17, title)
	p.end()
	sheet.save(args.out)
	print('wrote', args.out)
	thread.stop()
	return 0


if __name__ == '__main__':
	status = main()
	sys.stdout.flush()
	os._exit(status or 0)
