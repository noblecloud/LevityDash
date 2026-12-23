"""Look sheet and clip for rain on the Qt Quick glass (the `rain` uniforms of glass_quick/shaders/glass.frag).

  python src/LevityDash/devtools/glass_quick_rain.py --out sheet.png                # four cards, dry to a downpour, one moment
  python src/LevityDash/devtools/glass_quick_rain.py --frames DIR --seconds 6 --fps 24   # a sequence (and DIR/rain.mp4 if ffmpeg is there)

  python src/LevityDash/devtools/glass_quick_rain.py --bench --home                 # frame times, dry then light then heavy, at the home board's card sizes

Run as a plain script. `--bench` draws a frame at every refresh, dry or not, so dry is the baseline for the same window.
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]
HERE = Path(__file__).resolve().parent / 'glass_quick'


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('--api', choices=['metal', 'opengl', 'vulkan', 'd3d11'])
	p.add_argument('--size', default='1440x540', help='logical px')
	p.add_argument('--amounts', help='rain per card; with --bench one number is every card, and none given runs 0, 0.35 and 1 in turn')
	p.add_argument('--quality', type=int, default=2)
	p.add_argument('--time', type=float, default=4.0, help='the moment of the still, in seconds of rain')
	p.add_argument('--sky', choices=['day', 'night'], default='day')
	p.add_argument('--out')
	p.add_argument('--frames')
	p.add_argument('--seconds', type=float, default=6.0)
	p.add_argument('--fps', type=int, default=24)
	p.add_argument('--start', type=float, default=0.0, help='the second of rain a sequence starts at')
	p.add_argument('--bench', action='store_true')
	p.add_argument('--home', action='store_true', help='the card band of the home board (four cards) instead of cards as tall as the window')
	p.add_argument('--rate', type=float, default=10.0, help='how often the resting drops are baked, per second')
	p.add_argument('--detail', type=float, default=1.5, help='texture px per logical px for the resting drops')
	p.add_argument('--bench-seconds', type=float, default=8.0)
	args = p.parse_args(_ARGV)
	if args.api:
		os.environ['QSG_RHI_BACKEND'] = args.api
	from PySide6.QtCore import QUrl
	from PySide6.QtGui import QGuiApplication
	from PySide6.QtQuick import QQuickView
	sys.path.insert(0, str(Path(__file__).parent))
	import tempfile
	import numpy as np
	from PySide6.QtGui import QImage

	app = QGuiApplication(sys.argv)
	w, h = (int(v) for v in args.size.lower().split('x'))
	tmp = tempfile.mkdtemp()
	sky = Path(tmp) / 'sky.png'
	y, x = np.mgrid[0:h, 0:w].astype(np.float32)
	u, v = x / w, y / h
	if args.sky == 'day':
		img = np.stack([0.28 + 0.30 * v, 0.42 + 0.28 * v, 0.80 - 0.08 * v], -1)
		rng = np.random.default_rng(7)
		for _ in range(34):
			cx, cy, r = rng.random(), rng.random() * 0.9, 0.04 + rng.random() * 0.14
			b = np.exp(-(((u - cx) ** 2) * (w / h) ** 2 + (v - cy) ** 2) / (2 * r * r))[..., None]
			img = img * (1 - 0.65 * b) + np.array([0.95, 0.94, 0.93], np.float32) * 0.65 * b
		img += (((x % 90 < 4) | (y % 90 < 4))[..., None]) * 0.12   # a window-frame-like grid, to show the inversion
	else:
		img = np.stack([0.04 + 0.05 * v, 0.06 + 0.08 * v, 0.16 + 0.20 * v], -1)
		rng = np.random.default_rng(5)
		for _ in range(500):
			img[int(rng.integers(0, h)), int(rng.integers(0, w))] += 0.4 + 0.6 * rng.random()
		img += (np.exp(-((x - w * 0.8) ** 2 + (y - h * 0.3) ** 2) / (2 * 60 ** 2)))[..., None] * np.array([1.0, 0.9, 0.7], np.float32) * 0.9   # a street lamp
	px = np.ascontiguousarray((np.clip(img, 0, 1) * 255).astype(np.uint8))
	QImage(px.data, w, h, w * 3, QImage.Format.Format_RGB888).copy().save(str(sky))
	view = QQuickView()
	view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
	view.setSource(QUrl.fromLocalFile(str(HERE / 'rain.qml')))
	if view.status() != QQuickView.Status.Ready:
		print('QML errors:', [e.toString() for e in view.errors()])
		return 2
	root = view.rootObject()
	amounts = [float(a) for a in (args.amounts or ('0,0.25,0.6,1.0' if not args.bench else '1')).split(',')]
	if args.home or args.bench:
		amounts = amounts * 4 if len(amounts) == 1 else amounts
	root.setProperty('skySource', QUrl.fromLocalFile(str(sky)).toString())
	root.setProperty('amounts', amounts)
	root.setProperty('quality', args.quality)
	root.setProperty('cardW', (w - 30 - 24 * len(amounts)) / len(amounts))
	root.setProperty('cardH', h - 110)
	if args.home:   # docs/design-references/showcase/home.levity: a band 77.28% x 29.5% of the board, four to a view
		cw, ch = w * 0.7728 / 4 - 12, h * 0.295
		root.setProperty('cardW', cw)
		root.setProperty('cardH', ch)
		root.setProperty('cardR', 28)
		root.setProperty('scale_', max(0.6, min(2.0, min(cw, ch) / 200)))   # as canvas/glassquick.py sets it
	root.setProperty('rate', args.rate)
	root.setProperty('detail', args.detail)
	root.setProperty('freeze', args.time if not (args.frames or args.bench) else 0.0)
	if args.bench:
		root.setProperty('freeze', -1.0)
		root.setProperty('everyFrame', True)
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
			root.setProperty('freeze', args.start + i / args.fps)
			pump(0.03)
			view.grabWindow().save(str(out / f'f{i:04d}.png'))
		if shutil.which('ffmpeg'):
			subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-framerate', str(args.fps), '-i', str(out / 'f%04d.png'), '-pix_fmt', 'yuv420p', str(out / 'rain.mp4')])
			print('clip', out / 'rain.mp4')
	if args.bench:
		stamps = []
		view.frameSwapped.connect(lambda: stamps.append(time.perf_counter()))
		for run in ([amounts] if args.amounts else [[0.0] * 4, [0.35] * 4, [1.0] * 4]):
			root.setProperty('amounts', run)
			pump(1.0)
			stamps.clear()
			pump(args.bench_seconds)
			gaps = [(b - a) * 1000 for a, b in zip(stamps, stamps[1:])] or [0.0]
			print(json.dumps({'rain': run[0] if len(set(run)) == 1 else run, 'quality': args.quality, 'home': args.home, 'size': [w, h], 'ratio': view.devicePixelRatio(),
			                  'fps': round(1000 * len(gaps) / max(sum(gaps), 1e-6), 1), 'gap_mean_ms': round(statistics.mean(gaps), 1),
			                  'gap_p95_ms': round(sorted(gaps)[max(0, int(len(gaps) * .95) - 1)], 1), 'gap_max_ms': round(max(gaps), 1)}), flush=True)
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
