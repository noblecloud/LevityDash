#!/usr/bin/env python
"""Dev-only: what the widget-free cloud sky (`canvas/skydriver.py`) costs the GUI thread on a RASTER viewport.

    DISPLAY=:98 QT_QPA_PLATFORM=xcb QT_SCALE_FACTOR=2 python src/LevityDash/devtools/sky_paint_bench.py \
        --mode off|driver [--levity FILE] [--scenario hot-clear-day] [--size 1440x900] [--sky-fps 0.5] [--trail-fps 3] [--seconds 30] [--json out.json]

Boots a dashboard (default `docs/tasks/lambda-cross-section.levity`), shows a real window (xcb; under Xvfb with `QT_SCALE_FACTOR=2` it paints
at the device size of a Retina display), forces `[QtOptions] openGL` off (the design seed has it off), and measures the GUI thread over
`--seconds` of idle and over a graph scroll. `--mode off` has no sky; `--mode driver` puts the real `CloudSkyDriver` in the window with a stand-in
engine: no GPU and no service, pictures made by a timer at the cadence of the real thing (`--sky-fps`, `--trail-fps`, a diagonal contrail
box), so what is measured is everything the GUI thread does with a picture: the copy, the pixmap, the invalidation and the repaints it
causes. Per paint it reports mean/p95/max ms and the share of the window each covered (`frametiming.FrameLog`), per frame what the driver's
own handlers cost, and the loop's lateness. A render thread is not involved, so llvmpipe's slow GL does not blur the numbers.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]
for flag, value in (('LEVITY_FRAME_LOG', '/tmp/sky-bench-frames.jsonl'), ('LEVITY_FRAME_LOG_EVERY', '100000')):
	os.environ.setdefault(flag, value)
os.environ.setdefault('QT_QPA_PLATFORM', 'xcb')
os.environ.setdefault('LEVITY_RENDERER', 'qpainter')
os.environ.setdefault('LEVITY_CLOUD_GPU_HOST', 'thread')
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _seed import seedEnvironment  # noqa: E402

seedEnvironment(['--scenario', next((_ARGV[i + 1] for i, a in enumerate(_ARGV) if a == '--scenario' and i + 1 < len(_ARGV)), 'hot-clear-day')])


def _parse():
	p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	p.add_argument('--mode', choices=('off', 'driver'), default='driver')
	p.add_argument('--levity', default=str(Path(__file__).resolve().parents[3] / 'docs' / 'tasks' / 'lambda-cross-section.levity'))
	p.add_argument('--scenario', default='hot-clear-day')
	p.add_argument('--size', default='1440x900', help='window size in logical pixels')
	p.add_argument('--sky-fps', type=float, default=0.5)
	p.add_argument('--trail-fps', type=float, default=3.0)
	p.add_argument('--seconds', type=float, default=30.0)
	p.add_argument('--no-trails', action='store_true', help='no contrail frames')
	p.add_argument('--no-sky-frames', action='store_true', help='one cloud picture and no more')
	p.add_argument('--clouds-scale', type=float, help='[Sky] clouds-scale (the cloud picture is the window times this, capped at cloud-gpu-max)')
	p.add_argument('--glass-refresh', type=float, help='[Sky] glass-refresh: seconds between the sky pictures the glass cards look at')
	p.add_argument('--scroll', type=int, default=100)
	p.add_argument('--json')
	return p.parse_args(_ARGV)


args = _parse()
os.environ['LEVITY_CLOUDS'] = '1' if args.mode == 'driver' else '0'
os.environ['LEVITY_CLOUD_GPU'] = '1' if args.mode == 'driver' else '0'
os.environ['LEVITY_CLOUD_GPU_DELAY'] = '0'
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from LevityDash.devtools._boot import boot  # noqa: E402
from PySide6.QtCore import QObject, QRectF, QTimer, Signal  # noqa: E402
from PySide6.QtGui import QImage, QPainter, QColor, QLinearGradient  # noqa: E402


def stats(values):
	if not values:
		return {'n': 0}
	v = sorted(values)
	return {'n': len(v), 'mean_ms': round(sum(v) / len(v) * 1000, 2), 'p95_ms': round(v[max(int(len(v) * 0.95) - 1, 0)] * 1000, 2), 'max_ms': round(v[-1] * 1000, 2)}


class FakeEngine(QObject):
	"""The interface of `SkyThread` / `SkyServiceClient` with no GPU: answers a request with a made-up picture a few ms later."""
	started = Signal(object)
	sky = Signal(object, object)
	trails = Signal(object, object)
	failed = Signal(str)
	restored = Signal(object, object)
	disconnected = Signal(object)
	unreachable = Signal(object)
	ready = True
	dead = False
	skyBusy = False
	trailsBusy = False

	def __init__(self):
		super().__init__()
		self._base = {}

	def begin(self):
		pass

	def stop(self, wait=0):
		pass

	def setGroundOnCpu(self, on):
		pass

	def _cloudy(self, w, h):
		"""A picture that looks like a sky: blue to pale gradient with soft blobs, so a bilinear scale has something to do."""
		key = (w, h)
		image = self._base.get(key)
		if image is None:
			image = QImage(w, h, QImage.Format.Format_RGBA8888_Premultiplied)
			p = QPainter(image)
			g = QLinearGradient(0, 0, 0, h)
			g.setColorAt(0, QColor(40, 90, 190))
			g.setColorAt(1, QColor(190, 205, 225))
			p.fillRect(0, 0, w, h, g)
			p.setPen(Qt_NoPen())
			for i in range(40):
				p.setBrush(QColor(255, 255, 255, 40))
				p.drawEllipse(QRectF((i * 131) % w - 60, (i * 71) % h - 20, 160 + (i * 7) % 90, 70))
			p.end()
			self._base[key] = image
		return image

	def requestSky(self, pixels, data, ground, key, alpha):
		self.skyBusy = True
		image = self._cloudy(*pixels).copy()  # a new picture each time, as a finished frame is

		def done():
			self.skyBusy = False
			self.sky.emit(image, {'render': 5.0, 'readback': 2.0, 'record': 0.0})
		QTimer.singleShot(10, done)

	def requestTrails(self, size, scale, segments, box):
		self.trailsBusy = True
		w, h = max(1, round(box[2] * scale)), max(1, round(box[3] * scale))
		image = QImage(w, h, QImage.Format.Format_RGBA8888_Premultiplied)
		image.fill(0)
		p = QPainter(image)
		p.setRenderHint(QPainter.RenderHint.Antialiasing)
		from PySide6.QtGui import QPen
		p.setPen(QPen(QColor(255, 255, 255, 120), 6 * scale))
		for seg in segments:
			a, b = seg[5], seg[6]
			p.drawLine((a[0] - box[0]) * scale, (a[1] - box[1]) * scale, (b[0] - box[0]) * scale, (b[1] - box[1]) * scale)
		p.end()

		def done():
			self.trailsBusy = False
			self.trails.emit(image, {'render': 1.0, 'readback': 1.0, 'origin': (box[0], box[1])})
		QTimer.singleShot(5, done)


def Qt_NoPen():
	from PySide6.QtCore import Qt
	return Qt.PenStyle.NoPen


def pump(app, seconds):
	end = time.monotonic() + seconds
	turns = []
	while time.monotonic() < end:
		t0 = time.perf_counter()
		app.processEvents()
		turns.append(time.perf_counter() - t0)
		time.sleep(0.001)
	return turns


def main():
	w, _, h = args.size.partition('x')
	app, dashboard = boot(levity=args.levity, size=(int(w), int(h)), settle=4.0, windowed=True, seed=os.environ.get('LEVITYDASH_CONFIG_SEED'))
	window = app.main_window
	view = window.view
	window.show()
	pump(app, 2.0)
	out = {'mode': args.mode, 'window': args.size, 'dpr': view.devicePixelRatioF(), 'viewport': type(view.viewport()).__name__,
	       'viewport_px': [view.viewport().width(), view.viewport().height()], 'items': len(dashboard.scene.items())}
	sky = getattr(window, 'skyDriver', None) if args.mode == 'driver' else None
	if args.mode == 'driver':
		assert sky is not None and type(sky).__name__ == 'CloudSkyDriver', 'the driver was not made (is LEVITY_RENDERER=qpainter and the opengl viewport off?)'
		for t in (sky._begun, sky._timer, sky._soon, sky._inputsTimer, sky._airTimer, sky._trailTimer):
			t.stop()
		engine = FakeEngine()
		sky._gpuThread = engine
		sky._ready = True
		sky.o['clouds-fps'] = args.sky_fps
		sky.o['contrails'] = True
		if args.glass_refresh:
			sky.o['glass-refresh'] = args.glass_refresh
		if args.clouds_scale:
			sky.o['clouds-scale'] = args.clouds_scale
		sky._checked = 3  # the black-sky self-check has nothing to say about a made-up picture
		sky.frameSeconds = [0.0]

		def segments(w, h):
			# six long diagonal contrails across most of the window (what a busy day over a city looks like)
			for k in range(6):
				a, b = (w * (0.05 + 0.1 * k), h * 0.9), (w * (0.45 + 0.1 * k), h * 0.1)
				yield (None, None, None, None, 8.0, a, b)
		sky._trailSegments = segments
		costs = {'skyDone': [], 'trailsDone': [], 'renderFrame': [], 'makeTrails': []}

		def wrap(name, key):
			orig = getattr(sky, name)

			def timed(*a, **k):
				t0 = time.perf_counter()
				try:
					return orig(*a, **k)
				finally:
					costs[key].append(time.perf_counter() - t0)
			setattr(sky, name, timed)
		for n, k in (('_skyDone', 'skyDone'), ('_trailsDone', 'trailsDone'), ('renderFrame', 'renderFrame'), ('_makeTrails', 'makeTrails')):
			wrap(n, k)
		engine.sky.connect(sky._skyDone)
		engine.trails.connect(sky._trailsDone)
		skyTimer, trailTimer = QTimer(), QTimer()
		skyTimer.timeout.connect(lambda: sky.renderFrame())
		trailTimer.timeout.connect(lambda: sky._trailTick())
		if not args.no_sky_frames:
			skyTimer.start(round(1000 / args.sky_fps))
		if not args.no_trails:
			trailTimer.start(round(1000 / args.trail_fps))
		sky._fresh = True
		sky.renderFrame()
		pump(app, 1.0)
	log = view.frameLog
	assert log is not None, 'LEVITY_FRAME_LOG did not install a frame log'
	pump(app, 1.0)
	log._paints.clear(); log._share.clear(); log._gaps.clear(); log._lag.clear()
	vp = view.viewport()
	area = vp.width() * vp.height()
	rects = []
	from PySide6.QtCore import QEvent, QObject as QO

	class F(QO):
		def eventFilter(self, o, e):
			if e.type() == QEvent.Type.Paint:
				rects.append(sum(r.width() * r.height() for r in e.region()) / max(1, area))
			return False
	f = F()
	vp.installEventFilter(f)
	t0 = time.perf_counter()
	turns = pump(app, args.seconds)
	elapsed = time.perf_counter() - t0
	out['idle'] = {
		'seconds': round(elapsed, 1), 'paint': stats(log._paints), 'paints_per_s': round(len(log._paints) / elapsed, 2),
		'paint_busy_share': round(sum(log._paints) / elapsed, 4), 'mean_painted_share': round(sum(rects) / max(1, len(rects)), 3),
		'loop_turn': stats(turns), 'turns_over_60ms': len([t for t in turns if t > 0.06]), 'turns_over_300ms': len([t for t in turns if t > 0.3]),
		'busy_share': round(sum(turns) / elapsed, 4),
	}
	if sky is not None:
		out['idle']['handlers'] = {k: stats(v) for k, v in costs.items()}
		for v in costs.values():
			v.clear()
	# a graph scroll: the repaint a moving item causes, with the sky under it
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Graph import GraphPanel
	gs = [i for i in dashboard.scene.items() if isinstance(i, GraphPanel)]
	if gs and args.scroll:
		g = gs[0]
		g.setSelected(False)
		g.proxy.contentsWidth = lambda: 100000.0
		pump(app, 0.3)
		step = max(1.0, g.pixelsPerMinute * 15)
		log._paints.clear(); log._share.clear(); rects.clear()
		steps = []
		direction = 1
		for i in range(args.scroll):
			if i % 40 == 0:
				direction = -direction
			t0 = time.perf_counter()
			g.proxy.moveBy(direction * step, 0)
			app.processEvents()
			time.sleep(0.004)
			app.processEvents()
			steps.append(time.perf_counter() - t0 - 0.004)
		out['scroll'] = {'step': stats(steps), 'paint': stats(log._paints), 'mean_painted_share': round(sum(rects) / max(1, len(rects)), 3)}
	# one full repaint of the window
	times = []
	for i in range(8):
		t0 = time.perf_counter()
		vp.repaint()
		times.append(time.perf_counter() - t0)
	out['full_repaint'] = stats(times[1:])
	print(json.dumps(out, indent=1))
	if args.json:
		Path(args.json).write_text(json.dumps(out, indent=1))
	if os.environ.get('SKY_BENCH_GRAB'):
		view.grab().save(os.environ['SKY_BENCH_GRAB'])
	os._exit(0)


main()
