#!/usr/bin/env python
"""Dev-only spike: liquid glass cards sliding over a sky picture in one Qt Quick scene graph, with frame times logged.

    python src/LevityDash/devtools/glass_quick_spike.py [--api metal|opengl|vulkan|software] [--cards 1] [--seconds 20]
        [--size 1440x900] [--sky PATH] [--no-glass] [--out report.json] [--shot window.png]

It uses Borosilicate's `GlassEffect` (`devtools/glass_quick/`, a `ShaderEffect` over a `ShaderEffectSource` of the sky), so the whole
picture (sky, cards, text) is one RHI scene graph: Metal on macOS, no read-back and no widget compositing, which is what
`QRhiWidget` inside the QPainter board paid for. Not used by the board and not imported by it.

Run it once with `--no-glass` (the sky alone) and once with `--cards 1` / `--cards 4` to see what the glass adds. The report has the
graphics API Qt chose, the frame rate, the median / 95th percentile / longest gap between frames and how many gaps passed 25 and 50 ms.
Nothing else should be running on the machine (stop the board and the sky service first) or the numbers say how busy the GPU was.
"""
import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]  # keep the app's own option parser out of it if anything imports it
HERE = Path(__file__).resolve().parent / 'glass_quick'


def _sky(path: Path, width: int, height: int) -> None:
	"""A smooth, colourful sky-like picture with some structure for the glass to bend (no photo needed). numpy and Qt only."""
	import numpy as np
	from PySide6.QtGui import QImage
	y, x = np.mgrid[0:height, 0:width].astype(np.float32)
	u, v = x / width, y / height
	base = np.stack([0.25 + 0.35 * v, 0.35 + 0.30 * v, 0.62 + 0.25 * (1 - v)], -1)
	rng = np.random.default_rng(7)
	for _ in range(40):
		cx, cy, r = rng.random(), rng.random() * 0.8, 0.03 + rng.random() * 0.12
		blob = np.exp(-(((u - cx) ** 2) * (width / height) ** 2 + (v - cy) ** 2) / (2 * r * r))[..., None]
		base = base * (1 - 0.6 * blob) + np.array([0.95, 0.90, 0.88], np.float32) * 0.6 * blob
	dots = ((x % 48 < 8) & (y % 48 < 8))[..., None] * 0.35   # a grid of dots: bent where the glass bends
	pixels = np.ascontiguousarray((np.clip(base + dots, 0, 1) * 255).astype(np.uint8))
	QImage(pixels.data, width, height, width * 3, QImage.Format.Format_RGB888).copy().save(str(path))


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('--api', choices=['metal', 'opengl', 'vulkan', 'd3d11', 'software'], help='QSG_RHI_BACKEND / the software scene graph (default: Qt\'s choice)')
	p.add_argument('--cards', type=int, default=1)
	p.add_argument('--seconds', type=float, default=20.0)
	p.add_argument('--size', default='1440x900', help='logical pixels: the window is this big and the screen\'s device ratio doubles it on a Retina display (the board is 1440x900 here)')
	p.add_argument('--sky', help='a picture for the sky (default: a generated one)')
	p.add_argument('--no-glass', action='store_true')
	p.add_argument('--period', type=int, default=2400, help='ms for one slide across')
	p.add_argument('--out', help='write the report here as JSON')
	p.add_argument('--shot', help='save one picture of the window (halfway through) here')
	args = p.parse_args(_ARGV)
	if args.api == 'software':
		os.environ['QT_QUICK_BACKEND'] = 'software'
	elif args.api:
		os.environ['QSG_RHI_BACKEND'] = args.api
	from PySide6.QtCore import QTimer, QUrl
	from PySide6.QtGui import QGuiApplication
	from PySide6.QtQuick import QQuickView, QSGRendererInterface

	app = QGuiApplication(sys.argv)
	w, _, h = args.size.partition('x')
	w, h = int(w), int(h)
	tmp = tempfile.TemporaryDirectory()
	sky = Path(args.sky) if args.sky else Path(tmp.name) / 'sky.png'
	if not args.sky:
		_sky(sky, w, h)
	view = QQuickView()
	view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
	view.setSource(QUrl.fromLocalFile(str(HERE / 'spike.qml')))
	if view.status() != QQuickView.Status.Ready:
		print('QML errors:', [e.toString() for e in view.errors()])
		return 2
	root = view.rootObject()
	root.setProperty('skySource', QUrl.fromLocalFile(str(sky)).toString())
	root.setProperty('cards', args.cards)
	root.setProperty('glass', not args.no_glass)
	root.setProperty('period', args.period)
	view.resize(w, h)
	view.show()
	stamps = []
	view.frameSwapped.connect(lambda: stamps.append(time.perf_counter()))
	api = {QSGRendererInterface.GraphicsApi.Metal: 'metal', QSGRendererInterface.GraphicsApi.OpenGL: 'opengl', QSGRendererInterface.GraphicsApi.Vulkan: 'vulkan',
	       QSGRendererInterface.GraphicsApi.Direct3D11: 'd3d11', QSGRendererInterface.GraphicsApi.Software: 'software'}
	started = time.perf_counter()
	if args.shot:
		QTimer.singleShot(int(args.seconds * 500), lambda: view.grabWindow().save(args.shot))
	QTimer.singleShot(int(args.seconds * 1000), app.quit)
	app.exec()
	api_name = api.get(view.rendererInterface().graphicsApi(), str(view.rendererInterface().graphicsApi()))
	frames = [t for t in stamps if t - started > 2.0]  # the first seconds build the pipelines
	gaps = [(b - a) * 1000 for a, b in zip(frames, frames[1:])]
	longGaps = [(round(b - started, 1), round((b - a) * 1000)) for a, b in zip(frames, frames[1:]) if (b - a) * 1000 > 50]
	size = view.size()
	report = {'api': api_name, 'size': [w, h], 'window_logical': [size.width(), size.height()], 'device_ratio': view.devicePixelRatio(), 'window_device': [round(size.width() * view.devicePixelRatio()), round(size.height() * view.devicePixelRatio())], 'cards': 0 if args.no_glass else args.cards, 'seconds': args.seconds, 'frames': len(frames)}
	if gaps:
		gaps_sorted = sorted(gaps)
		report.update({'fps': round(len(gaps) / (sum(gaps) / 1000), 1), 'gap_ms_median': round(statistics.median(gaps), 1),
		               'gap_ms_p95': round(gaps_sorted[int(len(gaps_sorted) * 0.95) - 1], 1), 'gap_ms_max': round(gaps_sorted[-1], 1),
		               'over_25ms': sum(g > 25 for g in gaps), 'over_50ms': sum(g > 50 for g in gaps), 'long_gaps_at_s_and_ms': longGaps})
	print(json.dumps(report, indent=1))
	if args.out:
		Path(args.out).write_text(json.dumps(report, indent=1))
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
