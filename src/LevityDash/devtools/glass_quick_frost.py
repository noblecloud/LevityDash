"""Look sheet, growth sequence and frame times for frost on the Qt Quick glass (the `ice` property of glass_quick/GlassEffect.qml).

  python src/LevityDash/devtools/glass_quick_frost.py --out sheet.png                       # four cards, ice .25 to 1
  python src/LevityDash/devtools/glass_quick_frost.py --home --sky night --out sheet.png    # at the home board's card sizes
  python src/LevityDash/devtools/glass_quick_frost.py --grow DIR --frames 48                # one sheet per step, ice 0 to 1
  python src/LevityDash/devtools/glass_quick_frost.py --bench --home                        # frame times, no ice then frozen

Run as a plain script. `--bench` draws a frame at every refresh, so the run without ice is the baseline for the same window.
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
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _nofront import accessory, quiet  # noqa: E402


def skyPicture(kind: str, w: int, h: int, path: Path):
	"""The ground the cards sit on: a clouded day, or a starry night with a street lamp."""
	import numpy as np
	from PySide6.QtGui import QImage
	y, x = np.mgrid[0:h, 0:w].astype(np.float32)
	u, v = x / w, y / h
	if kind == 'day':
		img = np.stack([0.28 + 0.30 * v, 0.42 + 0.28 * v, 0.80 - 0.08 * v], -1)
		rng = np.random.default_rng(7)
		for _ in range(34):
			cx, cy, r = rng.random(), rng.random() * 0.9, 0.04 + rng.random() * 0.14
			b = np.exp(-(((u - cx) ** 2) * (w / h) ** 2 + (v - cy) ** 2) / (2 * r * r))[..., None]
			img = img * (1 - 0.65 * b) + np.array([0.95, 0.94, 0.93], np.float32) * 0.65 * b
	else:
		img = np.stack([0.04 + 0.05 * v, 0.06 + 0.08 * v, 0.16 + 0.20 * v], -1)
		rng = np.random.default_rng(5)
		for _ in range(500):
			img[int(rng.integers(0, h)), int(rng.integers(0, w))] += 0.4 + 0.6 * rng.random()
		img += (np.exp(-((x - w * 0.8) ** 2 + (y - h * 0.3) ** 2) / (2 * 60 ** 2)))[..., None] * np.array([1.0, 0.9, 0.7], np.float32) * 0.9
	px = np.ascontiguousarray((np.clip(img, 0, 1) * 255).astype(np.uint8))
	QImage(px.data, w, h, w * 3, QImage.Format.Format_RGB888).copy().save(str(path))


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('--api', choices=['metal', 'opengl', 'vulkan', 'd3d11'])
	p.add_argument('--size', default='1440x540', help='logical px')
	p.add_argument('--amounts', help='ice per card; with --bench one number is every card, and none given runs 0, 0.5 and 1 in turn')
	p.add_argument('--sky', choices=['day', 'night'], default='day')
	p.add_argument('--seed', type=float, default=3)
	p.add_argument('--rain', type=float, default=0.0, help='rain on the same cards')
	p.add_argument('--dew', type=float, default=0.0, help='morning dew beads on the cards, 0..1')
	p.add_argument('--dew-freeze', type=float, default=0.0, help='share of the dew beads that is frozen, 0..1')
	p.add_argument('--dew-sun', type=float, default=0.0, help='the sun on the dew and frost, 0..1')
	p.add_argument('--out')
	p.add_argument('--grow', help='a directory for a sequence growing from 0 to 1 (and DIR/frost.mp4 if ffmpeg is there)')
	p.add_argument('--frames', type=int, default=48)
	p.add_argument('--home', action='store_true', help='the card band of the home board (four cards) instead of cards as tall as the window')
	p.add_argument('--bench', action='store_true')
	p.add_argument('--bench-seconds', type=float, default=8.0)
	args = p.parse_args(_ARGV)
	if args.api:
		os.environ['QSG_RHI_BACKEND'] = args.api
	from PySide6.QtCore import QUrl
	from PySide6.QtGui import QGuiApplication
	from PySide6.QtQuick import QQuickView

	app = QGuiApplication(sys.argv)
	accessory()
	w, h = (int(v) for v in args.size.lower().split('x'))
	sky = Path(tempfile.mkdtemp()) / 'sky.png'
	skyPicture(args.sky, w, h, sky)
	view = QQuickView()
	view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
	view.setSource(QUrl.fromLocalFile(str(HERE / 'frost.qml')))
	if view.status() != QQuickView.Status.Ready:
		print('QML errors:', [e.toString() for e in view.errors()])
		return 2
	root = view.rootObject()
	amounts = [float(a) for a in (args.amounts or ('0.25,0.5,0.75,1' if not args.bench else '1')).split(',')]
	if args.bench and len(amounts) == 1:
		amounts = amounts * 4
	root.setProperty('skySource', QUrl.fromLocalFile(str(sky)).toString())
	root.setProperty('amounts', amounts)
	root.setProperty('seed', args.seed)
	root.setProperty('rain', args.rain)
	root.setProperty('dew', args.dew)
	root.setProperty('dewFreeze', args.dew_freeze)
	root.setProperty('dewSun', args.dew_sun)
	root.setProperty('iceSun', args.dew_sun)
	root.setProperty('skyColor', '#ffffff' if args.sky == 'day' else '#8ea4cc')
	root.setProperty('cardW', (w - 30 - 24 * len(amounts)) / len(amounts))
	root.setProperty('cardH', h - 110)
	if args.home:   # docs/design-references/showcase/home.levity: a band 77.28% x 29.5% of the board, four to a view
		cw, ch = w * 0.7728 / 4 - 12, h * 0.295
		root.setProperty('cardW', cw)
		root.setProperty('cardH', ch)
		root.setProperty('cardR', 28)
		root.setProperty('scale_', max(0.6, min(2.0, min(cw, ch) / 200)))
	root.setProperty('everyFrame', args.bench)
	quiet(view)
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
	if args.grow:
		out = Path(args.grow)
		out.mkdir(parents=True, exist_ok=True)
		for i in range(args.frames):
			root.setProperty('amounts', [i / max(1, args.frames - 1)] * 4)
			pump(0.05)
			view.grabWindow().save(str(out / f'f{i:04d}.png'))
		if shutil.which('ffmpeg'):
			subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-framerate', '12', '-i', str(out / 'f%04d.png'), '-pix_fmt', 'yuv420p', str(out / 'frost.mp4')])
			print('clip', out / 'frost.mp4')
	if args.bench:
		stamps = []
		view.frameSwapped.connect(lambda: stamps.append(time.perf_counter()))
		for run in ([amounts] if args.amounts else [[0.0] * 4, [0.5] * 4, [1.0] * 4]):
			root.setProperty('amounts', run)
			pump(1.0)
			stamps.clear()
			pump(args.bench_seconds)
			gaps = [(b - a) * 1000 for a, b in zip(stamps, stamps[1:])] or [0.0]
			print(json.dumps({'ice': run[0] if len(set(run)) == 1 else run, 'rain': args.rain, 'home': args.home, 'size': [w, h], 'ratio': view.devicePixelRatio(),
			                  'fps': round(1000 * len(gaps) / max(sum(gaps), 1e-6), 1), 'gap_mean_ms': round(statistics.mean(gaps), 1),
			                  'gap_p95_ms': round(sorted(gaps)[max(0, int(len(gaps) * .95) - 1)], 1), 'gap_max_ms': round(max(gaps), 1)}), flush=True)
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
