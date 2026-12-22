#!/usr/bin/env python
"""Dev-only: the whole display at lev's size (1440x900 points, trail picture at device ratio 2 = 2880x1800) with a realistic sky of flights, through the real
render thread (rhi engine, the shader the wgpu engine runs too). Renders the old trails (`--old`: no kinds, size 1) and the new ones.

    xvfb-run -a env QT_QPA_PLATFORM=xcb QSG_RHI_BACKEND=opengl python lev_contrails.py OUT_DIR [--humidity 0.5] [--sun 38] [--cloud 0.0]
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

from LevityDash.lib.ui.frontends.PySide.canvas.skysource import SkySource  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas.skythread import SkyThread  # noqa: E402
from LevityDash.devtools.cloud_gpu_probe import groundImage  # noqa: E402
from PySide6.QtCore import QEventLoop, QRectF, QTimer  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402

W, H, RATIO = 1440, 900, 2.0
# (callsign, type, altitude ft, heading, speed kt, cross-track offset nm, along-track nm of the aircraft now)
FLIGHTS = (
	('AAL212', 'B738', 36000, 62, 450, -14, 22), ('DAL88', 'A321', 38000, 250, 470, 9, -18), ('UAL1550', 'B77W', 35000, 118, 490, 20, 8),
	('SWA3301', 'B737', 33000, 12, 440, -26, 5), ('JBU45', 'A320', 37000, 300, 455, -3, -28), ('FDX902', 'B763', 34000, 205, 430, 15, 30),
	('N512CJ', 'C25B', 41000, 85, 410, -8, -6), ('BAW2', 'A388', 39000, 330, 500, 3, 14), ('ENY4421', 'E145', 31000, 160, 380, 26, -10),
	('ASA77', 'B739', 36000, 40, 460, 28, -22),
)


def planes(source, now):
	rows = []
	for slot, (call, kind, alt, heading, knots, cross, along) in enumerate(FLIGHTS):
		hr = math.radians(heading)
		fx, fy = math.sin(hr), math.cos(hr)  # east, north per nm along the heading
		px, py = -fy * cross, fx * cross  # perpendicular offset
		points = []
		for age in range(0, 1200, 30):
			d = along - knots / 60.0 * age / 60.0 * 60.0 / 60.0 * 1.0  # nm back along the track
			d = along - knots * age / 3600.0
			x, y = px + fx * d, py + fy * d
			points.append(f'{age}:{math.degrees(math.atan2(x, y)) % 360.0:.2f}:{math.hypot(x, y):.3f}')
		rows.append({'path': ';'.join(points), 'type': kind, 'category': '', 'altitude': alt, 'heading': heading, 'speed': knots, 'seen': now,
		             'slot': slot, 'key': call})
	return rows


def main():
	ap = argparse.ArgumentParser()
	ap.add_argument('out')
	ap.add_argument('--humidity', type=float, default=0.5)
	ap.add_argument('--sun', type=float, default=38.0)
	ap.add_argument('--cloud', type=float, default=0.0)
	ap.add_argument('--night', action='store_true', help='dark navy ground')
	ap.add_argument('--advance', type=float, default=240.0, help='seconds of the display clock to let pass (trails have a history)')
	ap.add_argument('--only', default='old,new')
	args = ap.parse_args(_ARGV)
	out = Path(args.out)
	out.mkdir(parents=True, exist_ok=True)
	thread = SkyThread('rhi')
	loop = QEventLoop()
	box = {}
	thread.started.connect(lambda info: (box.update(info=info), loop.quit()))
	thread.failed.connect(lambda r: (box.update(error=r), loop.quit()))
	thread.sky.connect(lambda image, t: (box.update(image=image), loop.quit()))
	thread.trails.connect(lambda image, t: (box.update(trails=image, ttimings=t), loop.quit()))
	QTimer.singleShot(120000, loop.quit)
	thread.begin()
	loop.exec()
	if 'info' not in box:
		print('engine failed', box.get('error'))
		return 1
	sw, sh = 1280, 800
	ground = groundImage(sw, sh)
	if args.night:
		from PySide6.QtGui import QImage, QColor
		ground = QImage(sw, sh, QImage.Format.Format_RGBA8888_Premultiplied)
		ground.fill(QColor(20, 24, 56))
	for mode in args.only.split(','):
		source = SkySource(None)
		source.facing = 180.0
		source.clock = 1234.5
		source.air = None
		source.o['contrails'] = True
		source.o['contrail-humidity'] = args.humidity
		if mode == 'old':
			source.o['contrail-variety'] = 0.0
			source.o['contrail-size'] = 1.0
		source.inputs.update(dict(low=args.cloud, mid=0.0, high=0.0, code=2 if args.cloud else 0, sun=args.sun))
		source.sunAz = source.facing + 20.0 - 180.0
		box.clear()
		thread.requestSky((sw, sh), source._skyData(sw, sh, 2), ground, f'g{sw}', 1.0, 0, mode)
		QTimer.singleShot(120000, loop.quit)
		loop.exec()
		sky = box['image']
		real = time.monotonic
		base = real()
		offset = [0.0]
		time.monotonic = lambda: base + offset[0] + (real() - base)
		for step in range(int(args.advance // 20) + 1):
			source.planes = planes(source, time.monotonic())
			list(source._trailGroups(W, H))
			offset[0] += 20.0
		offset[0] -= 20.0
		source.planes = planes(source, time.monotonic())
		segs = list(source._trailSegments(W, H))
		time.monotonic = real
		box.pop('trails', None)
		thread.requestTrails((W, H), RATIO, segs, (0.0, 0.0, float(W), float(H)), mode)
		QTimer.singleShot(240000, loop.quit)
		loop.exec()
		image = QImage(int(W * RATIO), int(H * RATIO), QImage.Format.Format_ARGB32_Premultiplied)
		p = QPainter(image)
		p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		p.drawImage(QRectF(0, 0, image.width(), image.height()), sky)
		t = box['trails']
		p.drawImage(QRectF(0, 0, t.width(), t.height()), t)
		p.end()
		image.save(str(out / f'{mode}.png'))
		print(mode, len(segs), 'segments', flush=True)
	thread.stop()
	return 0


if __name__ == '__main__':
	sys.exit(main())
