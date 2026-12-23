"""Look sheet and clip for rain on the Qt Quick glass (the `rain` uniforms of glass_quick/shaders/glass.frag).

  python src/LevityDash/devtools/glass_quick_rain.py --out sheet.png                # four cards, dry to a downpour, one moment
  python src/LevityDash/devtools/glass_quick_rain.py --frames DIR --seconds 6 --fps 24   # a sequence (and DIR/rain.mp4 if ffmpeg is there)

Run as a plain script. `--bench` times the frames instead (fps with the rain running).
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
	p.add_argument('--amounts', default='0,0.25,0.6,1.0')
	p.add_argument('--quality', type=int, default=2)
	p.add_argument('--time', type=float, default=4.0, help='the moment of the still, in seconds of rain')
	p.add_argument('--sky', choices=['day', 'night'], default='day')
	p.add_argument('--out')
	p.add_argument('--frames')
	p.add_argument('--seconds', type=float, default=6.0)
	p.add_argument('--fps', type=int, default=24)
	p.add_argument('--start', type=float, default=0.0, help='the second of rain a sequence starts at')
	p.add_argument('--bench', action='store_true')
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
	amounts = [float(a) for a in args.amounts.split(',')]
	root.setProperty('skySource', QUrl.fromLocalFile(str(sky)).toString())
	root.setProperty('amounts', amounts)
	root.setProperty('quality', args.quality)
	root.setProperty('cardW', (w - 30 - 24 * len(amounts)) / len(amounts))
	root.setProperty('cardH', h - 110)
	root.setProperty('freeze', args.time if not (args.frames or args.bench) else 0.0)
	if args.bench:
		root.setProperty('freeze', -1.0)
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
		pump(8.0)
		gaps = [(b - a) * 1000 for a, b in zip(stamps, stamps[1:])]
		print(json.dumps({'amounts': amounts, 'quality': args.quality, 'size': [w, h], 'ratio': view.devicePixelRatio(), 'fps': round(len(gaps) / (sum(gaps) / 1000), 1) if gaps else 0,
		                  'gap_p95_ms': round(sorted(gaps)[int(len(gaps) * .95) - 1], 1) if gaps else None, 'gap_max_ms': round(max(gaps), 1) if gaps else None}))
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
