#!/usr/bin/env python
"""Dev-only: does the cloud sky render on this machine's GPU, in which engine, how fast, and does the GUI thread stay free?

    python src/LevityDash/devtools/cloud_gpu_probe.py OUT_DIR [--backends rhi,gl] [--size 1280x800] [--gl-debug] [--timeout 170] [--host thread|service]

No dashboard, no plugins, no config of yours: every LevityDash directory is a throwaway temp folder
(`LEVITYDASH_CONFIG_DEBUG`, set before the first import) and nothing is written but `OUT_DIR`. It runs each backend of
`[Sky] cloud-gpu-backend` (`rhi`: Canvas Painter on a QRhi of its own; `gl`: `cloudgpu.py`'s own GL 4.1 context) in a render thread
(`canvas/skythread.py`, the same one the live display uses), one after the other, and renders three scenarios at `--size`:

* `clear`: 0% cover, the sun at 40 degrees, over a blue gradient ground;
* `cumulus`: 40% low cover at midday;
* `storm`: overcast, thunderstorm code;

then one set of contrail segments (`trails`). Per backend `OUT_DIR/<backend>-<scenario>.png`, and in `OUT_DIR/report.json`: the backend
and driver strings, set-up ms, the first frame's wall time (a driver compiles the shader there), the median render and read-back ms of
five steady frames, each picture's mean rgb and alpha and its share of near-black pixels, and whether the GUI thread was ever blocked
(a 16 ms QTimer's lateness: the longest, and how many times it was over 50 ms). `--gl-debug` also renders the `gl` backend's `cumulus`
frame through its `uDebug` uniform: `gl-debug-alpha`, `-rgb` (raw shader colour), `-nan` (red where the shader gave NaN/Inf), `-ground`
(the ground alone, the shader skipped): a black picture says in which of them the black appears.

`--host service` runs the same scenarios through the sky service (`canvas/skyservice.py`, `[Sky] cloud-gpu-host = service`): the probe starts a
service of its own in `OUT_DIR/service` (never yours), draws through a `SkyServiceClient`, reports the transport too (`transport` ms: the
copy out of the shared memory ring) and stops the service at the end; the service's log is `OUT_DIR/service.log`.

A backend that hangs is abandoned after 60 s per request and the whole probe ends within `--timeout` seconds whatever happens. Exit
status 0 when every backend drew all of its scenarios.
"""
import argparse
import json
import os
import bisect
import statistics
import sys
import threading
import time
from pathlib import Path

_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]  # the app's own option parser reads sys.argv at import and warns about ours
os.environ['LEVITYDASH_CONFIG_DEBUG'] = '1'  # every LevityDash directory is a temp dir: lev's own config is never read or written
os.environ.pop('LEVITYDASH_CONFIG_SEED', None)
os.environ.setdefault('LEVITY_LOG_PLAIN', '1')
os.environ.setdefault('LEVITY_CLOUD_GIL_TRACE', '1')  # which calls in the render thread freeze the GUI thread's Python (skythread._Trace)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

# `LevityDash` builds the QApplication and the (temp) config on import: the first import is the last thing set above.
from LevityDash.lib.ui.frontends.PySide import cloudgpu  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas.skysource import SkySource  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas.skythread import SkyThread  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas.skyclient import SkyServiceClient  # noqa: E402
from LevityDash.lib.ui.frontends.PySide.canvas import skywire  # noqa: E402
from PySide6.QtCore import QCoreApplication, QObject, QTimer  # noqa: E402
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter  # noqa: E402

REQUEST_TIMEOUT = 60.0
STEADY_FRAMES = 5
GL_DEBUG = (('alpha', 1), ('rgb', 2), ('nan', 3), ('ground', 4))

SCENARIOS = {
	'clear': dict(low=0.0, mid=0.0, high=0.0, code=0, sun=40.0),
	'cumulus': dict(low=0.4, mid=0.1, high=0.1, code=2, sun=60.0),
	'storm': dict(low=0.95, mid=0.9, high=0.8, code=95, sun=20.0),
}
# `--sun-sweep`: the same 67% cover (every layer) at falling sun elevations, to see where the light takes the clouds
SUN_SWEEP = {f'cover67-sun{int(e):+d}': dict(low=0.67, mid=0.67, high=0.67, code=3, sun=e) for e in (30.0, 10.0, 3.0, 0.0, -2.0, -5.0)}


def groundImage(w: int, h: int) -> QImage:
	"""A blue sky gradient, lev's own ground colours (top 0.19 0.36 0.58) fading to a pale horizon."""
	image = QImage(w, h, QImage.Format.Format_RGBA8888_Premultiplied)
	image.fill(QColor(0, 0, 0))
	gradient = QLinearGradient(0, 0, 0, h)
	gradient.setColorAt(0.0, QColor(48, 92, 148))
	gradient.setColorAt(1.0, QColor(170, 205, 235))
	painter = QPainter(image)
	painter.fillRect(0, 0, w, h, gradient)
	painter.end()
	return image


def trailSegments(source, w, h):
	"""One airliner's contrail, as the live display would draw it."""
	source.planes = [{'path': '120:90:12;100:90:9;80:90:6;60:90:3;40:90:1', 'type': 'A320', 'category': '', 'altitude': 36000, 'heading': 90,
	                  'speed': 450, 'seen': time.monotonic()}]
	source.air = None
	source.o['contrails'] = True
	return list(source._trailSegments(w, h))


class Pulse:
	"""A plain Python thread that wakes every 2 ms. If a render call holds the GIL (a PySide call that does not release it), this thread
	cannot run and `maxGap` shows it, even though the Qt event loop of the GUI thread is a different thing from it."""

	def __init__(self):
		self.stamps = []
		self.running = True
		threading.Thread(target=self._run, daemon=True).start()

	def _run(self):
		while self.running:
			self.stamps.append(time.perf_counter())
			time.sleep(0.002)
			if len(self.stamps) > 200000:
				del self.stamps[:100000]

	def maxGap(self, since: float) -> float:
		"""The longest silence of the thread since `since` (a perf_counter), in ms."""
		i = bisect.bisect_left(self.stamps, since - 0.01)
		xs = self.stamps[i:]
		return round(max([b - a for a, b in zip(xs, xs[1:])] + [0.0]) * 1000, 1)


class Probe(QObject):
	def __init__(self, app, args):
		super().__init__()
		self.app = app
		self.args = args
		self.out = Path(args.out)
		self.out.mkdir(parents=True, exist_ok=True)
		w, h = (int(v) for v in args.size.lower().split('x'))
		self.w, self.h = w, h
		self.ground = groundImage(w, h)
		self.source = SkySource(None)
		self.source.facing = 180.0
		self.source.sunAz = 180.0
		self.source.clock = 1234.5
		self.report = {'size': [w, h], 'backends': {}, 'platform': sys.platform, 'host': args.host}
		self.backends = [b for b in args.backends.split(',') if b]
		self.late = []
		self.stalls = []  # (ms late, what the probe was waiting for) for every tick over 50 ms
		self._last = time.perf_counter()
		self.monitor = QTimer(self)
		self.monitor.setInterval(16)
		self.monitor.timeout.connect(self._tick)
		self.watch = QTimer(self)
		self.watch.setSingleShot(True)
		self.watch.timeout.connect(self._watchdog)
		self.step = None
		self.deadline = QTimer(self)
		self.deadline.setSingleShot(True)
		self.deadline.timeout.connect(self._stuck)
		self.thread = None
		self.pulse = Pulse()

	# -- the GUI-thread monitor ----------------------------------------------------------------------------------

	def _tick(self):
		now = time.perf_counter()
		late = max(0.0, (now - self._last) * 1000 - 16.0)
		self.late.append(late)
		if late > 50.0:
			self.stalls.append((round(late), getattr(self, 'waitingFor', 'start')))
		self._last = now

	# -- the run --------------------------------------------------------------------------------------------------

	def start(self):
		self.watch.start(int(self.args.timeout * 1000))
		self.monitor.start()
		self._nextBackend()

	def _nextBackend(self):
		if not self.backends:
			self._finish()
			return
		name = self.backends.pop(0)
		cloudgpu.shutdown()
		cloudgpu.reset()
		self.name = name
		self.entry = {'backend': name, 'frames': {}, 'ok': False}
		self.report['backends'][name] = self.entry
		self.late.clear()
		self.stalls.clear()
		self._last = time.perf_counter()
		if getattr(self.args, 'sun_sweep', False):
			SCENARIOS.clear()
			SCENARIOS.update(SUN_SWEEP)
			self.queue = [('scenario', key) for key in SCENARIOS]
		else:
			self.queue = [('scenario', key) for key in SCENARIOS] + [('steady', 'clear'), ('trails', 'trails')]
		if name == 'gl' and self.args.gl_debug:
			self.queue += [('debug', mode) for mode in GL_DEBUG]
		self.thread = SkyServiceClient(name, spawn=False) if self.args.host == 'service' else SkyThread(name)
		self.thread.started.connect(self._up)
		self.thread.failed.connect(self._failed)
		self.thread.sky.connect(self._sky)
		self.thread.trails.connect(self._trails)
		self.began = time.perf_counter()
		print(f'[{name}] starting the render thread', flush=True)
		self.thread.begin()
		self._arm('the engine to start')

	def _arm(self, what):
		self.waitingFor = what
		self.deadline.start(int(REQUEST_TIMEOUT * 1000))

	def _stuck(self):
		print(f'[{self.name}] HANG: no answer in {REQUEST_TIMEOUT:.0f} s waiting for {self.waitingFor}; abandoning this backend', flush=True)
		self.entry['error'] = f'hung waiting for {self.waitingFor}'
		self._endBackend(abandon=True)

	def _failed(self, reason):
		self.deadline.stop()
		print(f'[{self.name}] FAILED: {reason}', flush=True)
		self.entry['error'] = reason
		self._endBackend()

	def _up(self, info):
		self.entry['info'] = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in info.items()}
		self.entry['setup-ms'] = round((time.perf_counter() - self.began) * 1000, 1)
		print(f'[{self.name}] up in {self.entry["setup-ms"]:.0f} ms: {self.entry["info"]}', flush=True)
		self._next()

	def _next(self):
		self.deadline.stop()
		if not self.queue:
			self.entry['ok'] = 'error' not in self.entry
			self._endBackend()
			return
		self.step = self.queue.pop(0)
		kind, key = self.step
		pixels = (self.w, self.h)
		self.requested = time.perf_counter()
		if kind == 'trails':
			segments = trailSegments(self.source, self.w, self.h)
			self.entry['trail-segments'] = len(segments)
			xs = [p for s in segments for p in (s[5][0], s[6][0])] or [0.0]
			ys = [p for s in segments for p in (s[5][1], s[6][1])] or [0.0]
			box = (max(0.0, min(xs) - 12), max(0.0, min(ys) - 12), min(self.w, max(xs) + 12) - max(0.0, min(xs) - 12), min(self.h, max(ys) + 12) - max(0.0, min(ys) - 12))
			self._arm('the trails')
			if not segments or not self.thread.requestTrails(pixels, 0.5, segments, box):
				self.entry['error'] = 'no trail segments to draw' if not segments else 'trail request refused'
				self._next()
			return
		scenario = SCENARIOS['cumulus' if kind == 'debug' else key]
		self.source.inputs.update(scenario)
		data = self.source._skyData(*pixels, 2)
		debug = key[1] if kind == 'debug' else 0
		alpha = 0.3 if kind == 'steady' else 1.0
		self._arm(f'the {kind} frame {key}')
		self.thread.requestSky(pixels, data, self.ground, f'ground-{self.w}', alpha, debug)

	def _sky(self, image, timings):
		kind, key = self.step
		wall = (time.perf_counter() - self.requested) * 1000
		if kind == 'steady':
			steady = self.entry.setdefault('steady', {'render': [], 'readback': [], 'wall': []})
			steady['render'].append(timings.get('render', 0.0))
			steady['readback'].append(timings.get('readback', 0.0))
			steady['wall'].append(wall)
			if len(steady['render']) < STEADY_FRAMES:
				self.queue.insert(0, ('steady', key))
			else:
				for k in ('render', 'readback', 'wall'):
					steady[f'{k}-median-ms'] = round(statistics.median(steady.pop(k)), 1)
				print(f'[{self.name}] steady: render {steady["render-median-ms"]} ms, readback {steady["readback-median-ms"]} ms, request to picture {steady["wall-median-ms"]} ms', flush=True)
			self._next()
			return
		name = f'{self.name}-{key}' if kind == 'scenario' else f'{self.name}-debug-{key[0]}-cumulus'
		stats = cloudgpu.pictureStats(image)
		record = {'transport-ms': round(timings.get('transport', 0.0), 2), 'wall-ms': round(wall, 1), 'render-ms': round(timings.get('render', 0.0), 1), 'readback-ms': round(timings.get('readback', 0.0), 1),
		          'python-thread-max-gap-ms': self.pulse.maxGap(self.requested), 'rgb': [round(stats[c], 3) for c in 'rgb'], 'alpha': round(stats['a'], 3), 'luma': round(stats['luma'], 3), 'near-black': round(stats['dark'], 3),
		          'png': f'{name}.png'}
		image.convertToFormat(QImage.Format.Format_RGBA8888).save(str(self.out / f'{name}.png'), 'PNG')
		self.entry['frames'][key if kind == 'scenario' else f'debug-{key[0]}'] = record
		if kind == 'scenario' and 'first-frame-ms' not in self.entry:
			self.entry['first-frame-ms'] = record['wall-ms']
			print(f'[{self.name}] first frame (shader compile included): {record["wall-ms"]:.0f} ms', flush=True)
		print(f'[{self.name}] {name}: {cloudgpu.describe(stats)}; render {record["render-ms"]} ms, readback {record["readback-ms"]} ms; a Python thread was held up at most {record["python-thread-max-gap-ms"]} ms meanwhile', flush=True)
		self._next()

	def _trails(self, image, timings):
		stats = cloudgpu.pictureStats(image)
		wall = (time.perf_counter() - self.requested) * 1000
		image.convertToFormat(QImage.Format.Format_RGBA8888).save(str(self.out / f'{self.name}-trails.png'), 'PNG')
		self.entry['frames']['trails'] = {'wall-ms': round(wall, 1), 'render-ms': round(timings.get('render', 0.0), 1), 'readback-ms': round(timings.get('readback', 0.0), 1),
		                                  'size': [image.width(), image.height()], 'alpha': round(stats['a'], 4), 'png': f'{self.name}-trails.png'}
		print(f'[{self.name}] trails: {image.width()}x{image.height()}, mean alpha {stats["a"]:.3f}, render {timings.get("render", 0):.0f} ms', flush=True)
		self._next()

	def _endBackend(self, abandon=False):
		self.deadline.stop()
		late = sorted(self.late)
		self.entry['gui'] = {'timer-ms': 16, 'ticks': len(late), 'max-late-ms': round(late[-1], 1) if late else None,
		                     'over-50ms': sum(1 for v in late if v > 50.0), 'blocked': any(v > 50.0 for v in late), 'stalls': list(self.stalls)}
		print(f'[{self.name}] GUI thread: max lateness {self.entry["gui"]["max-late-ms"]} ms, {self.entry["gui"]["over-50ms"]} ticks over 50 ms {self.stalls}', flush=True)
		if self.thread is not None:
			self.thread.stop(0 if abandon else 3000)
			self.thread = None
		QTimer.singleShot(0, self._nextBackend)

	def _watchdog(self):
		print(f'WATCHDOG: {self.args.timeout:.0f} s are up; writing what there is and leaving', flush=True)
		self.report['watchdog'] = True
		if self.thread is not None:
			self.entry.setdefault('error', f'watchdog while waiting for {getattr(self, "waitingFor", "?")}')
		self._finish(hard=True)

	def _finish(self, hard=False):
		self.monitor.stop()
		self.report['ok'] = bool(self.report['backends']) and all(b.get('ok') for b in self.report['backends'].values()) and not hard
		(self.out / 'report.json').write_text(json.dumps(self.report, indent='\t'))
		print('\nSummary')
		for name, entry in self.report['backends'].items():
			info = entry.get('info', {})
			driver = info.get('device') or info.get('renderer') or '?'
			print(f'  {name}: {"ok" if entry.get("ok") else "FAILED " + str(entry.get("error", "?"))}; engine {info.get("rhi", info.get("version", "?"))}; driver {driver}; '
			      f'set-up {entry.get("setup-ms", "-")} ms; first frame {entry.get("first-frame-ms", "-")} ms; steady {entry.get("steady", {}).get("render-median-ms", "-")}/'
			      f'{entry.get("steady", {}).get("readback-median-ms", "-")} ms render/readback; GUI max late {entry.get("gui", {}).get("max-late-ms", "-")} ms')
			for key, frame in entry.get('frames', {}).items():
				if 'rgb' in frame:
					print(f'      {key}: rgb {frame["rgb"]} alpha {frame["alpha"]} near-black {frame["near-black"] * 100:.0f}%')
		print(f'report: {self.out / "report.json"}', flush=True)
		sys.stdout.flush()
		code = 0 if self.report['ok'] else 1
		if hard or any('hung' in str(b.get('error', '')) for b in self.report['backends'].values()):
			os._exit(code)  # a thread stuck in a driver cannot be joined
		self.app.exit(code)


def main(argv=None) -> int:
	parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
	parser.add_argument('out')
	parser.add_argument('--backends', default='rhi,gl')
	parser.add_argument('--size', default='1280x800')
	parser.add_argument('--sun-sweep', action='store_true', help='render 67%% cover at sun elevations 30 down to -5 instead of the usual scenarios')
	parser.add_argument('--gl-debug', action='store_true', help='also render the gl backend through its uDebug views')
	parser.add_argument('--host', default='thread', choices=('thread', 'service'), help='where the engine runs: a render thread of this process, or the sky service (a process of its own)')
	parser.add_argument('--timeout', type=float, default=170.0, help='seconds before the probe gives up whatever is running')
	args = parser.parse_args(_ARGV if argv is None else argv)
	app = QCoreApplication.instance()
	service = None
	if args.host == 'service':
		import subprocess
		folder = Path(args.out).resolve() / 'service'
		folder.mkdir(parents=True, exist_ok=True)
		os.environ['LEVITY_SKY_SERVICE_DIR'] = str(folder if len(str(folder / 'sky.sock')) < 100 else __import__('tempfile').mkdtemp(prefix='skyprobe'))
		env = dict(os.environ)
		env.pop('LEVITYDASH_CONFIG_DEBUG', None)
		env['LEVITY_CLOUD_GPU_LOG'] = '1'
		Path(args.out).mkdir(parents=True, exist_ok=True)
		service = subprocess.Popen(skywire.serviceCommand('rhi'), stdout=open(Path(args.out) / 'service.log', 'wb'), stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env)
		print(f'started a sky service of its own (pid {service.pid}) in {os.environ["LEVITY_SKY_SERVICE_DIR"]}', flush=True)
	probe = Probe(app, args)
	QTimer.singleShot(0, probe.start)
	try:
		code = app.exec()
	finally:
		if service is not None:
			service.terminate()
			try:
				service.wait(10)
			except Exception:  # noqa: BLE001
				service.kill()
	return code


if __name__ == '__main__':
	status = main()
	sys.stdout.flush()
	os._exit(status or 0)
