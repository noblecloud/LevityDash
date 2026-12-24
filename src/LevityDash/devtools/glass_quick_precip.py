"""Look sheet, clip and frame times for falling rain and snow behind the Qt Quick glass (glass_quick/Precipitation.qml).

  python src/LevityDash/devtools/glass_quick_precip.py --amount 0.6 --wind 0.3 --sky overcast --out rain.png
  python src/LevityDash/devtools/glass_quick_precip.py --amount 1 --snow 1 --sky night --frames DIR --seconds 4 --fps 30   # and DIR/precip.mp4
  python src/LevityDash/devtools/glass_quick_precip.py --bench                    # frame times: none, drizzle, steady rain, storm, heavy snow

Run as a plain script. `--bench` draws a frame at every refresh, falling or not, so none is the baseline for the same window.
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]
HERE = Path(__file__).resolve().parent / 'glass_quick'

#: the sky's light and how much of it is night, per --sky
LIGHT = {'day': ('#fff8ee', 0.0), 'overcast': ('#dbe4f6', 0.0), 'night': ('#c2d2ff', 1.0)}


def skyPicture(kind: str, w: int, h: int, path: Path) -> None:
	import numpy as np
	from PySide6.QtGui import QImage

	y, x = np.mgrid[0:h, 0:w].astype(np.float32)
	u, v = x / w, y / h
	rng = np.random.default_rng(7)

	def clouds(img, count, colour, strength):
		for _ in range(count):
			cx, cy, r = rng.random(), rng.random() * 0.75, 0.04 + rng.random() * 0.13
			b = np.exp(-(((u - cx) ** 2) * (w / h) ** 2 + (v - cy) ** 2) / (2 * r * r))[..., None]
			img = img * (1 - strength * b) + np.array(colour, np.float32) * strength * b
		return img

	if kind == 'day':
		img = np.stack([0.30 + 0.34 * v, 0.50 + 0.28 * v, 0.84 - 0.04 * v], -1)
		img = clouds(img, 30, (0.96, 0.95, 0.94), 0.7)
	elif kind == 'overcast':
		img = np.stack([0.46 + 0.14 * v, 0.50 + 0.14 * v, 0.56 + 0.13 * v], -1)
		img = clouds(img, 24, (0.76, 0.78, 0.80), 0.55)
		img = clouds(img, 18, (0.36, 0.40, 0.46), 0.45)
	else:
		img = np.stack([0.03 + 0.07 * v, 0.05 + 0.08 * v, 0.12 + 0.15 * v], -1)
		img = clouds(img, 14, (0.14, 0.16, 0.22), 0.55)
		img += (np.exp(-((x - w * 0.82) ** 2 + (y - h * 0.22) ** 2) / (2 * (h * 0.07) ** 2)))[..., None] * np.array([0.6, 0.6, 0.55], np.float32)
	img = img + rng.random((h, w, 1)) / 255   # no banding
	px = np.ascontiguousarray((np.clip(img, 0, 1) * 255).astype(np.uint8))
	QImage(px.data, w, h, w * 3, QImage.Format.Format_RGB888).copy().save(str(path))


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('--api', choices=['metal', 'opengl', 'vulkan', 'd3d11'])
	p.add_argument('--size', default='1440x900', help='logical px')
	p.add_argument('--amount', type=float, default=0.6)
	p.add_argument('--snow', type=float, default=0.0)
	p.add_argument('--wind', type=float, default=0.25)
	p.add_argument('--variance', type=float, default=0.35, help='how much the wind rises, drops and shifts: 0 steady .. 1 wild')
	p.add_argument('--shutter', type=float, help='motion blur on the snow in a blizzard, seconds')
	p.add_argument('--dof', type=float, default=1.0, help='depth of field on the snow: 0 all sharp, 1 slight, 2 plain to see')
	p.add_argument('--heft', type=float, default=0.5, help='what kind of rain: 0 drizzle, 0.5 steady, 1 storm drops')
	p.add_argument('--dry', type=float, default=0.35, help='0 wet snow, fat clumps .. 1 dry snow, smaller and looser')
	p.add_argument('--sky', choices=list(LIGHT), default='overcast')
	p.add_argument('--quality', type=int, default=1)
	p.add_argument('--ice', type=float, default=0.0, help='frost on the cards, 0..1')
	p.add_argument('--rain', type=float, default=0.0, help='drops on the cards, 0..1')
	p.add_argument('--no-keep', action='store_true', help='cards redraw their pane every frame instead of keeping it (what `keep` saves)')
	p.add_argument('--time', type=float, default=7.3, help='the moment of the still, in seconds')
	p.add_argument('--out')
	p.add_argument('--frames')
	p.add_argument('--seconds', type=float, default=4.0)
	p.add_argument('--fps', type=int, default=30)
	p.add_argument('--bench', action='store_true')
	p.add_argument('--bench-seconds', type=float, default=8.0)
	args = p.parse_args(_ARGV)
	if args.api:
		os.environ['QSG_RHI_BACKEND'] = args.api
	from PySide6.QtCore import QUrl
	from PySide6.QtGui import QColor, QGuiApplication
	from PySide6.QtQuick import QQuickView

	app = QGuiApplication(sys.argv)
	w, h = (int(v) for v in args.size.lower().split('x'))
	sky = Path(tempfile.mkdtemp()) / 'sky.png'
	skyPicture(args.sky, w, h, sky)
	view = QQuickView()
	view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
	view.setSource(QUrl.fromLocalFile(str(HERE / 'precip_sheet.qml')))
	if view.status() != QQuickView.Status.Ready:
		print('QML errors:', [e.toString() for e in view.errors()])
		return 2
	root = view.rootObject()
	colour, night = LIGHT[args.sky]
	for name, value in (('skySource', QUrl.fromLocalFile(str(sky)).toString()), ('skyColor', QColor(colour)), ('night', night),
	                    ('amount', args.amount), ('snow', args.snow), ('wind', args.wind), ('dry', args.dry), ('heft', args.heft), ('dof', args.dof), ('variance', args.variance), ('quality', args.quality),
	                    ('ice', args.ice), ('rain', args.rain), ('keep', not args.no_keep),
	                    ('freeze', -1.0 if args.bench else args.time), ('everyFrame', args.bench)):
		root.setProperty(name, value)
	if args.shutter is not None:
		root.setProperty('shutter', args.shutter)
	view.resize(w, h)
	view.show()

	def pump(seconds):
		t = time.time()
		while time.time() - t < seconds:
			app.processEvents()

	pump(1.5)
	if args.out:
		view.grabWindow().save(args.out)
		print('saved', args.out)
	if args.frames:
		out = Path(args.frames)
		out.mkdir(parents=True, exist_ok=True)
		for i in range(int(args.seconds * args.fps)):
			root.setProperty('freeze', args.time + i / args.fps)
			pump(0.02)
			view.grabWindow().save(str(out / f'f{i:04d}.png'))
		if shutil.which('ffmpeg'):
			subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-framerate', str(args.fps), '-i', str(out / 'f%04d.png'), '-pix_fmt', 'yuv420p', str(out / 'precip.mp4')])
			print('clip', out / 'precip.mp4')
	if args.bench:
		stamps = []
		view.frameSwapped.connect(lambda: stamps.append(time.perf_counter()))
		for label, amount, snow, heft, wind in (('none', 0.0, 0.0, 0.5, 0.25), ('drizzle', 0.35, 0.0, 0.0, 0.25), ('steady rain', 0.6, 0.0, 0.5, 0.25), ('storm', 1.0, 0.0, 1.0, 0.25),
		                                        ('heavy snow', 1.0, 1.0, 0.5, 0.25), ('blizzard', 1.0, 1.0, 0.5, 1.0)):
			root.setProperty('amount', amount)
			root.setProperty('snow', snow)
			root.setProperty('heft', heft)
			root.setProperty('wind', wind)
			pump(1.0)
			stamps.clear()
			pump(args.bench_seconds)
			gaps = [(b - a) * 1000 for a, b in zip(stamps, stamps[1:])] or [0.0]
			print(json.dumps({'run': label, 'quality': args.quality, 'size': [w, h], 'ratio': view.devicePixelRatio(),
			                  'fps': round(1000 * len(gaps) / max(sum(gaps), 1e-6), 1), 'gap_mean_ms': round(statistics.mean(gaps), 1),
			                  'gap_p95_ms': round(sorted(gaps)[max(0, int(len(gaps) * .95) - 1)], 1)}), flush=True)
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
