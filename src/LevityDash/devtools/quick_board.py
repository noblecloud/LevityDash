"""Dev: the whole board in one Qt Quick window (canvas/quickboard.py), against the QPainter board.

Boots a dashboard with a fixture scenario (like render_dashboard.py, but with a real window), swaps the window for the Quick
host, lets it settle, saves what the Quick window shows and, with --compare, the QPainter render of the same scene beside a
difference image. Under xvfb (llvmpipe) it proves the picture; the numbers that matter come from a GPU (lev).

  xvfb-run -a python src/LevityDash/devtools/quick_board.py OUT_DIR --levity X.levity --seed src/LevityDash/devtools/design-seed --scenario hot-clear-day [--compare] [--seconds 5]
"""
import argparse
import os

if os.environ.get("LEVITY_BENCH_NOBAKE"):   # the clock colon's orbit bake (330 frames a colon, a worker thread that starts 45 s in) shares the GIL with the GUI thread: off for a clean timing
	os.environ.setdefault("LEVITY_ORBIT_START_AFTER", "86400")
_ORBIT_MODE = os.environ.get("LEVITY_BENCH_ORBIT")   # wait: the colon's sets are baked at once and the phases start when they are made and lit (no bake, no re-light later); still: the same, and the nodules stand still
if _ORBIT_MODE in ("wait", "still"):
	os.environ["LEVITY_ORBIT_START_AFTER"] = "0"
	os.environ.setdefault("LEVITY_ORBIT_BAKE_DUTY", "0.95")
	os.environ.setdefault("LEVITY_ORBIT_DUTY", "0.95")
	os.environ["LEVITY_ORBIT_LIGHT_LOCK"] = "1"
	if _ORBIT_MODE == "still":
		os.environ["LEVITY_ORBIT_FREEZE"] = "1"
import sys
import time
from pathlib import Path

STARTED = time.perf_counter()   # the process start, for the 'how long until the first text' numbers

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _seed import seedEnvironment

if '--scenario' not in sys.argv[1:] and not os.environ.get('LEVITYDASH_FIXTURE'):
	sys.argv += ['--scenario', 'live-week']   # the real week (12-22 to 01-07): a half-empty board makes every number wrong; the clock is not frozen
seedEnvironment()
if sys.platform != 'darwin':
	os.environ.setdefault('QSG_RHI_BACKEND', 'opengl')   # xvfb + llvmpipe; macOS keeps Metal
os.environ['LEVITY_GLASS_QUICK'] = '0'
if '--app' in sys.argv[1:] or '--mode' in sys.argv[1:] and 'quick' in sys.argv[1:]:
	os.environ['LEVITY_QUICK_BOARD'] = '1'

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]


_MESSAGES: list = []


def _installMessageCapture() -> None:
	"""Keep every Qt warning that names Quick, QML, RHI, shaders, textures or Metal, so a run explains itself."""
	from PySide6.QtCore import qInstallMessageHandler
	keys = ('qml', 'quick', 'rhi', 'shader', 'texture', 'metal', 'opengl', 'qsg', 'scenegraph', 'effect', 'qsb', 'image')

	def handler(mode, context, message):
		low = message.lower()
		if any(k in low for k in keys) and len(_MESSAGES) < 400:
			_MESSAGES.append(f'{mode.name}: {message}')
		sys.stderr.write(message + '\n')
	qInstallMessageHandler(handler)


FRAMES: dict = {}
STAMPS: dict = {}   # when the last frame passed afterAnimating, beforeSynchronizing, afterSynchronizing (perf_counter)


def _boxes(cells) -> list:
	"""Cells (x, y, w, h, diff) joined into boxes of touching cells: [x, y, w, h, count, worst diff], largest first."""
	rest, out = [tuple(c) for c in cells], []
	while rest:
		group = [rest.pop()]
		grown = True
		while grown:
			grown = False
			for c in rest[:]:
				if any(abs(c[0] - g[0]) <= g[2] and abs(c[1] - g[1]) <= g[3] for g in group):
					group.append(c)
					rest.remove(c)
					grown = True
		x0, y0 = min(g[0] for g in group), min(g[1] for g in group)
		x1, y1 = max(g[0] + g[2] for g in group), max(g[1] + g[3] for g in group)
		out.append([x0, y0, x1 - x0, y1 - y0, len(group), max(g[4] for g in group)])
	return sorted(out, key=lambda b: -b[4])[:12]


def _cropStale(out, boxes, ratio, prefix='stale') -> None:
	"""stale-<n>.png: the shown tiles | the fresh paint | the difference (x8, as a white-on-black heatmap), for each box of stale cells, from the
	two whole pictures `verify` just dumped (`stale-held.png`, `stale-fresh.png`)."""
	from PySide6.QtGui import QImage, QPainter, QColor
	from PySide6.QtCore import QRect
	held, fresh = QImage(str(out / f'{prefix}-held.png')), QImage(str(out / f'{prefix}-fresh.png'))
	for n, (x, y, w, h, *_rest) in enumerate(boxes):
		r = QRect(int((x - 8) * ratio), int((y - 8) * ratio), int((w + 16) * ratio), int((h + 16) * ratio)).intersected(held.rect())
		a, b = held.copy(r).convertToFormat(QImage.Format.Format_ARGB32), fresh.copy(r).convertToFormat(QImage.Format.Format_ARGB32)
		diff = QImage(r.size(), QImage.Format.Format_ARGB32)
		for j in range(r.height()):
			for i in range(r.width()):
				ca, cb = a.pixelColor(i, j), b.pixelColor(i, j)
				d = min(255, 8 * max(abs(ca.red() - cb.red()), abs(ca.green() - cb.green()), abs(ca.blue() - cb.blue()), abs(ca.alpha() - cb.alpha())))
				diff.setPixelColor(i, j, QColor(d, d, d))
		sheet = QImage(r.width() * 3 + 8, r.height(), QImage.Format.Format_ARGB32)
		sheet.fill(QColor('#303030'))
		painter = QPainter(sheet)
		for k, image in enumerate((a, b, diff)):
			# (a checker under the first two so that a transparent hole shows)
			painter.fillRect(k * (r.width() + 4), 0, r.width(), r.height(), QColor('#707070'))
			painter.drawImage(k * (r.width() + 4), 0, image)
		painter.end()
		sheet.save(str(out / f'{prefix}-box{n}.png'))


def _changing(out, boxes, ratio) -> list:
	"""For each box: how many pixels differ between two fresh paints taken 0.4 s apart (`stale-fresh.png`, `stale2-fresh.png`), by more than 24."""
	from PySide6.QtGui import QImage
	from PySide6.QtCore import QRect
	a, b = QImage(str(out / 'stale-fresh.png')), QImage(str(out / 'stale2-fresh.png'))
	result = []
	for x, y, w, h, *_rest in boxes:
		r = QRect(int(x * ratio), int(y * ratio), int(w * ratio), int(h * ratio)).intersected(a.rect())
		count = 0
		for j in range(0, r.height(), 2):
			for i in range(0, r.width(), 2):
				ca, cb = a.pixelColor(r.x() + i, r.y() + j), b.pixelColor(r.x() + i, r.y() + j)
				if max(abs(ca.red() - cb.red()), abs(ca.green() - cb.green()), abs(ca.blue() - cb.blue()), abs(ca.alpha() - cb.alpha())) > 24:
					count += 1
		result.append({'box': [x, y, w, h], 'pixels_changed_by_itself': count})
	return result


def _frameProbe(quick, totals=None) -> None:
	"""While a step moves: the gap between swaps, the GUI thread's blocked time per frame (beforeSynchronizing to afterSynchronizing),
	the render thread's time (beforeRendering to afterRendering) and what they add up to. Direct connections: the callbacks run on the
	render thread, so they cost a little GIL time; the numbers are for comparing, not for the absolute ms."""
	from PySide6.QtCore import Qt
	state = {'swap': None, 'sync': None, 'render': None}
	FRAMES.update(gaps=[], sync=[], render=[])
	STAMPS.update(anim=0.0, before=0.0, after=0.0)
	quick.afterAnimating.connect(lambda: STAMPS.__setitem__('anim', time.perf_counter()), Qt.ConnectionType.DirectConnection)
	D = Qt.ConnectionType.DirectConnection

	seg = {}
	FRAMES['long_gaps'] = []

	def swapped():
		now = time.perf_counter()
		moving = bool(MOVING())
		if state['swap'] is not None and moving and state.get('was') and state.get('epoch') == STEP['n'] and state.get('serial') == getattr(BOARD[0], '_slideSerial', None):   # the first swap of a step is not a gap (nor is the rest between two slides: nothing animates then, so Quick draws no frame): nothing swaps while the board is still
			gap = (now - state['swap']) * 1000
			FRAMES['gaps'].append(gap)
			if gap > 40 and len(FRAMES['long_gaps']) < 80:
				# where a long gap went: from the swap before to this frame's synchronisation (the GUI thread was not asking for one: idle, or busy with
				# its own work), the synchronisation, to the render thread's start, the render, and from its end to the swap (presenting: the GPU or the display)
				t = lambda k: seg.get(k, 0.0)
				FRAMES['long_gaps'].append({'gap': round(gap), 'to_sync': round((t('sync0') - state['swap']) * 1000), 'sync': round((t('sync1') - t('sync0')) * 1000),
					'to_render': round((t('r0') - t('sync1')) * 1000), 'render': round((t('r1') - t('r0')) * 1000), 'present': round((now - t('r1')) * 1000),
					'phase': _slidePhase(), 'into_step_ms': round((now - STEP.get('t0', now)) * 1000), 'slide_age_ms': _slideAge(), 'slide_serial': getattr(BOARD[0], '_slideSerial', None)})
		state['swap'], state['was'], state['epoch'], state['serial'] = now, moving, STEP['n'], getattr(BOARD[0], '_slideSerial', None)
	quick.frameSwapped.connect(swapped, D)
	quick.beforeSynchronizing.connect(lambda: (seg.__setitem__('sync0', time.perf_counter()), state.__setitem__('sync', time.perf_counter()), STAMPS.__setitem__('before', time.perf_counter())), D)
	quick.afterSynchronizing.connect(lambda: (seg.__setitem__('sync1', time.perf_counter()), STAMPS.__setitem__('after', time.perf_counter()), MOVING()) and state['sync'] and FRAMES['sync'].append((time.perf_counter() - state['sync']) * 1000), D)
	keys = ('tiles_uploaded', 'tile_bytes', 'faces_captured', 'face_bytes', 'tiles_painted')
	FRAMES['slow_render'] = []

	def before():
		state['render'] = seg['r0'] = time.perf_counter()
		if totals is not None:
			state['was_totals'] = {k: totals.get(k, 0) for k in keys}

	def after():
		seg['r1'] = time.perf_counter()
		if not (MOVING() and state['render']):
			return
		ms = (time.perf_counter() - state['render']) * 1000
		FRAMES['render'].append(ms)
		if ms > 40 and totals is not None and len(FRAMES['slow_render']) < 30:   # what was handed to the GPU since the frame before
			# (the totals are bumped on the GUI thread between frames; the render thread reads them, so they are close, not exact)
			FRAMES['slow_render'].append({'render_ms': round(ms), **{k: totals.get(k, 0) - state.get('prev', {}).get(k, 0) for k in keys}})
		state['prev'] = {k: totals.get(k, 0) for k in keys}
	quick.beforeRendering.connect(before, D)
	quick.afterRendering.connect(after, D)


EVENTS: dict = {'worst': [], 'by': {}}


def _eventTimes(app) -> None:
	"""What the GUI thread spends its time on while a step moves: an application-wide filter sees each event as it is dispatched, so the gap to the
	next one is (about) what the previous one took. Gaps over 30 ms are kept by event type and receiver, and the worst ones listed."""
	from PySide6.QtCore import QEvent, QObject
	state = {'t': None, 'what': None}

	class Spy(QObject):
		def eventFilter(self, obj, event):
			now = time.perf_counter()
			if state['t'] is not None and MOVING():
				dt = (now - state['t']) * 1000
				if dt > 30:
					key = state['what']
					if key.startswith('UpdateRequest') and state.get('ustart') and len(EVENTS.setdefault('parts', [])) < 14:
						u0 = state['ustart']
						a, b, c = STAMPS.get('anim', 0), STAMPS.get('before', 0), STAMPS.get('after', 0)
						if a >= u0 and b >= a and c >= b:   # one frame's stamps, in order: to the animation step, polish and the wait for the render thread, the synchronisation itself, the rest
							EVENTS['parts'].append({'total': round(dt), 'to_animating': round((a - u0) * 1000), 'polish_and_wait': round((b - a) * 1000), 'sync': round((c - b) * 1000), 'after': round((now - c) * 1000)})
					entry = EVENTS['by'].setdefault(key, [0, 0.0])
					entry[0] += 1
					entry[1] += dt
					EVENTS['worst'].append((round(dt), key))
			try:
				state['what'] = f'{QEvent.Type(event.type()).name}>{type(obj).__name__}'
			except Exception:  # noqa: BLE001
				state['what'] = f'{int(event.type())}>{type(obj).__name__}'
			state['t'] = now
			if state['what'].startswith('UpdateRequest'):
				state['ustart'] = now
			return False
	spy = Spy(app)
	app.installEventFilter(spy)
	app._eventSpy = spy


def _grabTo(board, path) -> None:
	"""A picture of the Quick window by its asynchronous grab (never waits for the render thread)."""
	board.grabAsync(lambda image, error: image.save(path) if image is not None else print('grab failed:', error, flush=True))


BOUNDS: dict = {'samples': 0, 'max_children_px': 0, 'max_item': '', 'renders': 0, 'rss_mb': [], 'cache_mb': []}


def _boundsWatch(board) -> 'QTimer':
	"""LEVITY_BENCH_BOUNDS=ms: every so often the biggest bounds any item reports for its children (in device pixels: a Quick board captures a
	card at that size), the look pictures made so far and held, and the memory. A shape effect that reports bounds far outside its card shows here."""
	from PySide6.QtCore import QTimer
	from LevityDash.lib.ui.frontends.PySide import lookpicture
	real = lookpicture._render

	def counted(job):
		BOUNDS['renders'] += 1
		return real(job)
	lookpicture._render = counted
	timer = QTimer()

	def look():
		scene = board.layer.view.scene() if hasattr(board, 'layer') else None
		scene = scene or board.view.scene()
		ratio = max(1.0, board.layer.view.devicePixelRatioF()) if hasattr(board, 'layer') else 1.0
		for item in scene.items():
			try:
				r = item.childrenBoundingRect()
			except RuntimeError:
				continue
			px = r.width() * ratio * r.height() * ratio
			if px > BOUNDS['max_children_px']:
				BOUNDS['max_children_px'], BOUNDS['max_item'] = round(px), type(item).__name__ + ':' + str(getattr(item, 'name', ''))
		import gc
		from LevityDash.lib.ui.frontends.PySide.shapeeffect import ShapeEffect
		BOUNDS['shape_effects'] = sum(1 for o in gc.get_objects() if type(o) is ShapeEffect)
		BOUNDS['samples'] += 1
		BOUNDS['rss_mb'].append(_rss_mb())
		BOUNDS['cache_mb'].append(round(lookpicture._cacheSize / 1048576, 1))
	timer.timeout.connect(look)
	timer.start(int(os.environ['LEVITY_BENCH_BOUNDS']))
	return timer


GRABS: dict = {'asked': 0, 'ok': 0, 'failed': 0, 'ms': []}


def _grabLoad(board, every_ms: int) -> 'QTimer':
	"""Many grabs in a row while cards slide (LEVITY_BENCH_GRABS=ms): counts the answers, the failures and how long each took."""
	from PySide6.QtCore import QTimer
	timer = QTimer()

	def fire():
		t0 = time.perf_counter()
		GRABS['asked'] += 1

		if os.environ.get('LEVITY_BENCH_GRAB_MODE') == 'scene':   # the screenshot port's cheap scale<=1 answer: items drawn on the GUI thread
			GRABS['ok'] += 1
			if os.environ.get('LEVITY_BENCH_GRAB_STRIPS') == '0':
				board.sceneImage(1.0)
				GRABS['ms'].append((time.perf_counter() - t0) * 1000)
				return
			def shot(image):
				GRABS['ms'].append((time.perf_counter() - t0) * 1000)   # (the time to the finished picture; the GUI thread was held for a strip at a time)
				if os.environ.get('LEVITY_BENCH_GRAB_SAVE') and GRABS['ok'] == 3 and image is not None:
					image.save(os.environ['LEVITY_BENCH_GRAB_SAVE'])
			board.sceneImageAsync(1.0, shot)
			return

		def done(image, error):
			if image is None:
				GRABS['failed'] += 1
				print('grab failed:', error, flush=True)
			else:
				GRABS['ok'] += 1
				GRABS['ms'].append((time.perf_counter() - t0) * 1000)
		board.grabAsync(done, factor=float(os.environ.get('LEVITY_BENCH_GRAB_FACTOR', '1')))
	timer.timeout.connect(fire)
	timer.start(every_ms)
	return timer


def _paintProbe(window, frames) -> None:
	"""The QPainter board's frames: each paint event of the view's viewport counts as one (what the screen gets), with the gap between them while a step moves."""
	from PySide6.QtCore import QEvent, QObject
	FRAMES.update(gaps=[], sync=[], render=[])
	state = {'swap': None, 'was': False}

	class Spy(QObject):
		def eventFilter(self, obj, event):
			if event.type() == QEvent.Type.Paint:
				now = time.perf_counter()
				frames[0] += 1
				moving = bool(MOVING())
				if state['swap'] is not None and moving and state['was'] and state.get('epoch') == STEP['n']:
					FRAMES['gaps'].append((now - state['swap']) * 1000)
				state['swap'], state['was'], state['epoch'] = now, moving, STEP['n']
			return False
	spy = Spy(window)
	window.view.viewport().installEventFilter(spy)
	window._paintSpy = spy


def _rss_mb() -> float:
	try:
		import psutil
		return round(psutil.Process().memory_info().rss / 1048576, 1)
	except Exception:  # noqa: BLE001
		import resource
		return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


def _spread(values) -> dict:
	import statistics
	if not values:
		return {}
	v = sorted(values)
	return {'n': len(v), 'median': round(statistics.median(v), 1), 'p95': round(v[int(len(v) * .95)], 1), 'max': round(v[-1], 1), 'over_25ms': sum(1 for x in v if x > 25), 'over_40ms': sum(1 for x in v if x > 40)}


STARTUP: dict = {}
BOARD = [None]   # the Quick board of the run, for the phases' counters


def _threadCpu() -> dict:
	"""{thread name: cpu seconds} of this process (psutil gives the ids, `threading` the names the app gave them)."""
	import threading
	try:
		import psutil
		names = {t.native_id: t.name for t in threading.enumerate()}
		out = {}
		for t in psutil.Process().threads():
			name = names.get(t.id, f'native-{t.id}')
			out[name] = out.get(name, 0.0) + t.user_time + t.system_time
		return out
	except Exception:  # noqa: BLE001
		return {}


def _textCounts(scene) -> tuple:
	"""(texts that could show something, texts that show a real value now) over the scene's visible Text items."""
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
	total = filled = 0
	for item in scene.items():
		if isinstance(item, Text) and item.isVisible():
			total += 1
			if (item.text or '') not in Text._PLACEHOLDERS:
				filled += 1
	return total, filled


def _durations(scene) -> list:
	"""The texts that read like '4h 53m' (the daylight left, a duration): for comparing the two boards' answers."""
	import re
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
	return sorted(str(i.text) for i in scene.items() if isinstance(i, Text) and re.fullmatch(r'\d+h\s*\d+m|\d+m', str(i.text or '').strip()))


def _waitLoaded(app, scene, limit: float) -> dict:
	"""Pump until the board has text and the number of filled texts has not grown for 5 s (or `limit` seconds): when the first text and the full board
	were there, as seconds since the process started. Nothing is timed before this."""
	from LevityDash.devtools._boot import pump
	first = None
	best, since = 0, time.perf_counter()
	begun = time.perf_counter()
	while time.perf_counter() - begun < limit:
		pump(app, 1.0)
		total, filled = _textCounts(scene)
		if first is None and filled:
			first = time.perf_counter() - STARTED
		if filled > best:
			best, since = filled, time.perf_counter()
		elif time.perf_counter() - since >= 5.0 and best:
			break
	return {'first_text_s': round(first, 1) if first is not None else None, 'full_board_s': round(since - STARTED, 1), 'texts': total, 'filled': best, 'waited_s': round(time.perf_counter() - begun, 1)}


def _orbitBlits() -> int:
	try:
		from LevityDash.lib.ui.frontends.PySide import texteffect
		return texteffect.ORBIT_STATS['blits']
	except Exception:  # noqa: BLE001
		return 0


STEP = {'on': False, 'n': 0}   # which band step is on: a gap between two swaps counts only when both fall in the same step (the rest between steps is not a gap)
MOVING = lambda: False   # true while a band step is on (set by the band bench): frames are counted over that time only


def _slidePhase() -> str:
	"""Where Quick's step is: its pictures moving, held after landing (waiting for the cards to be captured again), or no step of its own."""
	board = BOARD[0]
	slide = getattr(board, '_slide', None) if board is not None else None
	if slide is None:
		return 'none'
	return 'moving' if slide.get('moving') else 'hold'


def _slideAge():
	"""Milliseconds since Quick's current (or last) step began, to set beside `into_step_ms` (the band's own step)."""
	board = BOARD[0]
	t0 = getattr(board, '_slideT0', None)
	return round((time.monotonic() - t0) * 1000) if t0 else None


def _phase(app, seconds, frames, label):
	"""CPU (process and GUI thread), GUI-timer lateness and frames over ``seconds``."""
	import statistics
	from PySide6.QtCore import QTimer, Qt
	from LevityDash.devtools._boot import pump
	late, last = [], [time.perf_counter()]
	timer = QTimer()
	timer.setTimerType(Qt.TimerType.PreciseTimer)

	moved = [0, 0.0, 0]   # frames and seconds while a step moved, frames seen at the last tick

	def tick():
		now = time.perf_counter()
		on = bool(MOVING())
		if on and not STEP['on']:
			STEP['n'] += 1
			STEP['t0'] = now
		STEP['on'] = on
		late.append((now - last[0] - 0.004) * 1000)
		if frames is not None:
			if MOVING():
				moved[0] += frames[0] - moved[2]
				moved[1] += now - last[0]
			moved[2] = frames[0]
		last[0] = now
	timer.timeout.connect(tick)
	timer.start(4)
	# a thread beside the GUI thread: when a tick is a quarter second late (50 ms while a step moves) it records where the GUI thread is (what the stall is made of)
	import sys, threading, traceback
	stalls, stop = [], threading.Event()
	main_id = threading.main_thread().ident

	try:
		import psutil
		me = psutil.Process()
	except Exception:  # noqa: BLE001
		psutil = me = None

	def mainCpu():
		"""The GUI thread's own CPU seconds (user + system), read from beside it: a long gap with the CPU rising is work, with it flat the thread is waiting."""
		if me is None:
			return None
		try:
			threads = me.threads()
			native = threading.main_thread().native_id
			pick = next((t for t in threads if t.id == native), threads[0] if sys.platform == 'darwin' and threads else None)
			return (pick.user_time + pick.system_time) if pick else None
		except Exception:  # noqa: BLE001
			return None

	def threadTimes():
		if me is None:
			return {}
		try:
			return {t.id: t.user_time + t.system_time for t in me.threads()}
		except Exception:  # noqa: BLE001
			return {}

	def where(frame):
		return ' < '.join(f'{f.filename.split("PySide/")[-1].split("LevityDash/")[-1].split("/")[-1]}:{f.lineno} {f.name}' for f in reversed(traceback.extract_stack(frame)[-7:])) if frame else '?'

	def watch():
		"""Wakes every 5 ms; when the GUI thread's own tick is 35 ms late (moving) it samples the GUI thread's Python stack every 5 ms until the tick
		returns, and reads its CPU time at both ends. Each stall keeps its length, how much of it the thread spent on the CPU (busy) and
		the stacks it was seen in (a bare `pump` is a native callback or waiting for the next event)."""
		limit = 0.035
		while not stop.wait(0.005):
			if time.perf_counter() - last[0] <= (limit if MOVING() else 0.25) or len(stalls) >= 40:
				continue
			begun, beat, cpu0_ = time.perf_counter(), last[0], mainCpu()
			seen, others, wd_late, before = {}, {}, 0.0, threadTimes()
			names = {t.ident: t.name for t in threading.enumerate()}
			while last[0] == beat and not stop.is_set():
				t_ = time.perf_counter()
				frames_ = sys._current_frames()
				key = where(frames_.get(main_id))
				seen[key] = seen.get(key, 0) + 1
				for ident, fr in frames_.items():
					if ident in (main_id, threading.get_ident()):
						continue
					inner = traceback.extract_stack(fr)[-1]
					if any(w in inner.filename for w in ('threading.py', 'selectors.py', 'queue.py', 'thread.py')) and inner.name in ('wait', 'select', 'get', '_wait_for_tstate_lock', 'join', '_worker'):
						continue   # parked, not running Python
					k2 = f'{names.get(ident, ident)}: ' + where(fr)
					others[k2] = others.get(k2, 0) + 1
				time.sleep(0.005)
				wd_late = max(wd_late, (time.perf_counter() - t_ - 0.005) * 1000)   # this thread's own sleep returning late = the GIL (or the CPU) went elsewhere
			now_ = time.perf_counter()
			cpu1_ = mainCpu()
			after = threadTimes()
			spent = sorted(((round((after[k] - before.get(k, 0)) * 1000), k) for k in after), reverse=True)[:4]
			stalls.append({'at_s': round(begun - wall0, 1), 'late_ms': round((now_ - beat) * 1000), 'moving': bool(MOVING()),
				'busy_ms': round((cpu1_ - cpu0_) * 1000) if cpu0_ is not None and cpu1_ is not None else None,
				'stacks': sorted(seen.items(), key=lambda kv: -kv[1])[:4], 'other_threads': sorted(others.items(), key=lambda kv: -kv[1])[:4],
				'watchdog_late_ms': round(wd_late), 'cpu_by_thread_ms': spent})
	threading.Thread(target=watch, daemon=True).start()
	if frames is not None:
		frames[0] = 0
	cpu0, wall0, gui0 = time.process_time(), time.perf_counter(), time.thread_time()
	threads0, blits0 = _threadCpu(), _orbitBlits()
	totals0 = dict(BOARD[0].totals) if BOARD[0] is not None else {}
	rss0 = _rss_mb()
	per_second = []
	if frames is None:
		pump(app, seconds)
	else:
		for _ in range(int(seconds)):
			f0 = frames[0]
			pump(app, 1.0)
			per_second.append(frames[0] - f0)
	cpu, wall, gui = time.process_time() - cpu0, time.perf_counter() - wall0, time.thread_time() - gui0
	timer.stop()
	stop.set()
	late.sort()
	out = {
		'phase': label, 'seconds': round(wall, 1), 'cpu_pct': round(cpu / wall * 100, 1), 'gui_thread_cpu_pct': round(gui / wall * 100, 1),
		'late_ms_median': round(statistics.median(late), 1), 'late_ms_p95': round(late[int(len(late) * .95)], 1), 'late_ms_max': round(late[-1], 1),
		'late_over_50ms': sum(1 for v in late if v > 50), 'ticks': len(late),
	}
	if frames is not None:
		out['quick_fps_mean'] = round(sum(per_second) / max(1, len(per_second)), 1)
		out['quick_fps_per_second'] = per_second
		out['moving_seconds'] = round(moved[1], 1)
		out['moving_fps'] = round(moved[0] / moved[1], 1) if moved[1] > 0.5 else None
	out['rss_mb_start'], out['rss_mb_end'] = rss0, _rss_mb()
	threads1 = _threadCpu()
	spent = {k: round((v - threads0.get(k, 0.0)) / wall * 100, 1) for k, v in threads1.items()}
	out['threads_cpu_pct'] = dict(sorted(((k, v) for k, v in spent.items() if v >= 0.3), key=lambda kv: -kv[1])[:10])
	blits = _orbitBlits() - blits0
	out['orbit_blits'] = blits
	if BOARD[0] is not None:
		delta = {k: BOARD[0].totals.get(k, 0) - totals0.get(k, 0) for k in ('tiles_painted', 'tiles_uploaded', 'faces_captured', 'sync_calls')}
		out['board_delta'] = {k: round(v, 1) for k, v in delta.items()}
		if blits:
			out['per_orbit_blit'] = {k: round(v / blits, 2) for k, v in delta.items()}
	if FRAMES and label == 'slide':
		out['frame_gap_ms'], out['gui_sync_ms'], out['render_ms'] = _spread(FRAMES['gaps']), _spread(FRAMES['sync']), _spread(FRAMES['render'])
		longs = FRAMES.get('long_gaps') or []
		if longs:
			out['long_gaps_mean_ms'] = {k: round(sum(g[k] for g in longs) / len(longs)) for k in longs[0] if k != 'phase'}
			out['long_gaps_by_phase'] = {ph: sum(1 for g in longs if g['phase'] == ph) for ph in ('moving', 'hold', 'none')}   # which part of a >40 ms gap is big, on average
			out['long_gaps'] = longs[:40]
		out['slow_render_frames'] = FRAMES.get('slow_render', [])
		for key in FRAMES:
			FRAMES[key].clear()
	if EVENTS['by'] and label == 'slide':
		out['slow_events'] = sorted(({'what': k, 'n': v[0], 'ms': round(v[1])} for k, v in EVENTS['by'].items()), key=lambda e: -e['ms'])[:10]
		out['slowest_events'] = sorted(EVENTS['worst'], reverse=True)[:10]
		out['update_request_parts'] = EVENTS.get('parts', [])
	if stalls:
		out['stalls'] = stalls
	return out


def bench(args, app, window, dashboard, w, h) -> int:
	"""Two phases on the same board: idle, then a card sliding back and forth (so frames are needed), each with CPU, GUI-timer
	lateness and, for Quick, frames per second; then a description of the Quick window (backend, picture sizes, uploads) and
	every Qt warning that mentions Quick, QML, shaders or textures."""
	import json
	from PySide6.QtCore import QTimer, Qt
	from LevityDash.devtools._boot import pump, shutdown
	try:
		from LevityDash.lib.ui.frontends.PySide.canvas.quickboard import _Log
	except Exception:  # noqa: BLE001
		_Log = None
	mark = (lambda text: _Log.write('bench ' + text)) if _Log is not None else (lambda text: None)
	mark('start')
	screen = app.primaryScreen().availableGeometry()   # both modes get the same size and place, whole on the screen
	if w > screen.width() or h > screen.height():
		print(f'size {w}x{h} does not fit the screen ({screen.width()}x{screen.height()}): both modes use ', end='')
		w, h = min(w, screen.width()), min(h, screen.height())
		print(f'{w}x{h}', flush=True)
	board = None
	frames = None
	if args.mode == 'quick':
		board = window.quickBoard
		assert board is not None, 'the app did not start the Quick board'
		board.quick.setGeometry(0, 0, w, h)
		window.hide()
		if os.environ.get('LEVITY_BENCH_RESHOW'):
			# a slow GUI thread and a main window that is shown again at another size, as the boot of a harness does
			window.resize(w - 200, h - 100)
			window.show()
			time.sleep(float(os.environ['LEVITY_BENCH_RESHOW']))
			pump(app, 1.0)
			print('RESHOW main visible', window.isVisible(), 'quick', board.quick.width(), board.quick.height(), 'main', window.width(), window.height(), flush=True)
		frames = [0]
		board.quick.frameSwapped.connect(lambda: frames.__setitem__(0, frames[0] + 1))
		_frameProbe(board.quick, board.totals)
	else:
		window.setGeometry(0, 0, w, h)
		frames = [0]
		_paintProbe(window, frames)
	counts = None
	if os.environ.get('LEVITY_UPDATE_PROBE'):
		sys.path.insert(0, '/tmp')
		import updprobe
		counts = updprobe.install()
	pump(app, 6.0)   # settle: first paint, caches, the sky
	STARTUP.update(_waitLoaded(app, window.view.scene(), float(os.environ.get('LEVITY_BENCH_LOAD_WAIT', '240'))))
	STARTUP['durations_at_start'] = _durations(window.view.scene())
	print('STARTUP', STARTUP, flush=True)
	if os.environ.get('LEVITY_VALUE_TEST') and board is not None:
		# a temperature that changes (the hitch lev showed at every value change): the GUI thread's gaps and what it was doing, for each reading in turn
		from unitcorn.temperature import Fahrenheit
		from LevityDash.devtools.gui_gaps import Gaps
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
		items = [i for i in window.view.scene().items() if isinstance(i, Text) and '\u00b0' in (i.text or '')][:6]
		print('VALUE TEST items', len(items), flush=True)
		if os.environ.get('LEVITY_VALUE_ANIM'):   # the board's own change animation (lev's home uses odometer on every text)
			from LevityDash.lib.ui.value_change import parse
			for item in items:
				item.setChangeAnimation(parse(os.environ['LEVITY_VALUE_ANIM']))
		gaps = Gaps()
		for degrees in os.environ['LEVITY_VALUE_TEST'].split(','):
			gaps.begin()
			prof = None
			if os.environ.get('LEVITY_VALUE_PROFILE'):
				import cProfile
				prof = cProfile.Profile()
				prof.enable()
			for item in items:
				item._valueAccessor = lambda degrees=degrees: Fahrenheit(float(degrees))
				item._textAccessor = lambda degrees=degrees: degrees + '\u00b0'
				item.updateTransform(reason='test')
			pump(app, 3.0)
			if prof is not None:
				import pstats
				prof.disable()
				pstats.Stats(prof).sort_stats(os.environ.get('LEVITY_VALUE_SORT', 'tottime')).print_stats(*([os.environ['LEVITY_VALUE_FILTER']] if os.environ.get('LEVITY_VALUE_FILTER') else []), 25)
			print('VALUE', degrees, 'worst gui gaps ms', gaps.worst(), flush=True)
			pump(app, 2.0)
			board._sync()
			bad = [b for b in board.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]
			print('VALUE', degrees, 'stale cells', len(bad), _boxes(bad)[:4], board._namesAt([(b[0], b[1], 16, 16, 255) for b in _boxes(bad)[:4]]) if bad else '', flush=True)
			if bad:
				outdir = Path(args.out)
				os.environ['LEVITY_VERIFY_DUMP'] = str(outdir / f'value{degrees}')
				board.verify()
				os.environ.pop('LEVITY_VERIFY_DUMP', None)
				_cropStale(outdir, _boxes(bad)[:3], max(1.0, board.view.devicePixelRatioF()), prefix=f'value{degrees}')
			seen = gaps.report()
			if seen:
				print(seen, flush=True)
		gaps.close()
	if os.environ.get('LEVITY_MINUTE_TEST') and board is not None:
		# the clock's melt at the minute change: tiles against a fresh paint at 2, 8 and 25 s after it (cells wrong that stay wrong are a lost update)
		import datetime
		wait = 61 - datetime.datetime.now().second
		print('MINUTE TEST waits', wait, 's', flush=True)
		pump(app, wait)
		for after in (2, 6, 17):
			pump(app, after if after == 2 else after - (2 if after == 6 else 6))
			board._sync()
			bad = [b for b in board.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]
			print('MINUTE TEST +%ds stale cells' % after, len(bad), bad[:6], flush=True)
	if os.environ.get('LEVITY_CHURN_TEST') and board is not None:
		# many short-lived items, as a change animation makes them: each is painted, moved and removed, and its wrapper freed (its `id` can then be taken by the next)
		import random
		from PySide6.QtGui import QColor, QPainterPath
		from PySide6.QtWidgets import QGraphicsPathItem
		random.seed(4)
		path = QPainterPath()
		path.addRoundedRect(0, 0, 90, 30, 6, 6)
		scene_ = window.view.scene()
		for n in range(int(os.environ['LEVITY_CHURN_TEST'])):
			item = QGraphicsPathItem(path)
			item.setBrush(QColor(255, 60, 60))
			x, y = random.randint(200, 1100), random.randint(330, 700)
			item.setPos(x, y)
			scene_.addItem(item)
			pump(app, 0.07)
			item.setPos(x + 70, y + 20)
			pump(app, 0.07)
			scene_.removeItem(item)
			del item
		pump(app, 2.0)
		board._sync()
		bad = [b for b in board.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]
		board._heal()
		pump(app, 1.0)
		board._sync()
		print('CHURN TEST healed so far', board.totals.get('healed', 0), 'stale after', len([b for b in board.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]), flush=True)
		print('CHURN TEST stale cells', len(bad), _boxes(bad)[:4], flush=True)
	if os.environ.get('LEVITY_REMOVE_TEST') and board is not None:
		# an item that was painted and is then removed (a value change's outgoing picture): Qt reports nothing for it, the tiles must not keep it
		from PySide6.QtGui import QColor, QPainterPath
		from PySide6.QtWidgets import QGraphicsPathItem
		path = QPainterPath()
		path.addRoundedRect(0, 0, 120, 40, 8, 8)
		item = QGraphicsPathItem(path)
		item.setBrush(QColor('red'))
		item.setPos(300, 420)
		window.view.scene().addItem(item)
		pump(app, 1.5)
		window.view.scene().removeItem(item)
		pump(app, 2.0)
		board._sync()
		bad = [b for b in board.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]
		print('REMOVE TEST stale cells', len(bad), bad[:6], flush=True)
	if os.environ.get('LEVITY_OVERLAY_TEST') and board is not None:
		# an overlay picture (like a melting clock's frames) that appears over a captured card and leaves again within a second: the tiles must
		# not keep it. Prints how many cells are wrong after it has gone.
		from PySide6.QtGui import QPixmap, QColor
		from PySide6.QtWidgets import QGraphicsPixmapItem
		effect = next(iter(board._effects.values()))
		box = effect.target.sceneBoundingRect()
		pix = QPixmap(60, 30)
		pix.fill(QColor('red'))
		item = QGraphicsPixmapItem(pix)
		item.setPos(box.center())
		window.view.scene().addItem(item)
		pump(app, 0.35)
		item.moveBy(10, 0)
		pump(app, 0.2)
		window.view.scene().removeItem(item)
		pump(app, 3.0)
		board._sync()
		bad = [b for b in board.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]
		print('OVERLAY TEST stale cells', len(bad), bad[:6], flush=True)
	radar = os.environ.get('LEVITY_BENCH_RADAR')   # pin: the radar card stays in the row (as if it rained); drop: it is taken out of the board
	if radar:
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.item import WeatherMap
		for it in [i for i in window.view.scene().items() if isinstance(i, WeatherMap)]:
			if radar == 'pin':
				it.hideWhenClear = False
				parent = it
				while parent is not None and not hasattr(parent, 'condition'):
					parent = parent.parentItem()
				if parent is not None:
					parent.condition.block(it, False)   # the band hears of it and takes the card back into the ring
					print('RADAR pinned: card', type(parent).__name__, 'holds', parent.condition.holds, flush=True)
				it.setVisible(True)
			elif radar == 'drop':
				it.setVisible(False)
		pump(app, 3.0)
	BOARD[0] = board
	if _ORBIT_MODE in ('wait', 'still'):   # the colon's sets first, then the numbers: no bake or re-light runs while a phase is timed
		from LevityDash.lib.ui.frontends.PySide import texteffect
		began = time.perf_counter()
		while time.perf_counter() - began < float(os.environ.get('LEVITY_BENCH_ORBIT_WAIT', '600')):
			pump(app, 2.0)
			state = texteffect.orbitState()
			if state['ready']:
				break
		print('ORBIT', texteffect.orbitState(), f'after {time.perf_counter() - began:.0f} s', flush=True)
		from LevityDash.lib.ui.frontends.PySide import memlog
		print('ORBIT sizes (MB per set, numpy+QImage+QPixmap)', [memlog.deepBytes(m) / 1048576 for m in texteffect.ORBIT_SETS if m is not None], flush=True)
		pump(app, 3.0)
	if os.environ.get('LEVITY_BENCH_PIXCACHE'):   # kilobytes: is the pixmap cache (default 200 MB) what the C++ side holds?
		from PySide6.QtGui import QPixmapCache
		QPixmapCache.setCacheLimit(int(os.environ['LEVITY_BENCH_PIXCACHE']))
		QPixmapCache.clear()
	if os.environ.get('LEVITY_BENCH_MENUS'):   # how many QMenus and QActions the board holds, and which items own the menus
		from collections import Counter
		from PySide6.QtGui import QAction
		from PySide6.QtWidgets import QApplication as _QA, QMenu
		menus = [w for w in _QA.allWidgets() if isinstance(w, QMenu)]
		owners = Counter(f'{type(m).__name__}:{type(m.parent()).__name__}:{m.title()[:14]}' for m in menus)
		items = next((m for m in menus if type(m).__name__ == 'InsertMenu' and m.title() == 'Items'), None)
		if items is not None:
			before = len(items.actions())
			items.aboutToShow.emit()
			print('ITEMS menu opened: actions', before, '->', len(items.actions()), 'first', [a.text() for a in items.actions()[:5]], flush=True)
		print('MENUS', len(menus), 'actions', len({a for m in menus for a in m.actions()}), dict(owners.most_common(14)), flush=True)
	if board is not None:
		board.totals.update({k: 0 for k in board.totals})
	report = {'startup': STARTUP, 'mode': args.mode, 'qt_platform': os.environ.get('QT_QPA_PLATFORM', ''), 'rhi_backend_env': os.environ.get('QSG_RHI_BACKEND', '(unset)')}
	if os.environ.get('LEVITY_PROFILE') == 'idle':
		import cProfile, pstats
		prof = cProfile.Profile()
		prof.enable()
		mark('phase idle start')
		report['idle'] = _phase(app, args.seconds, frames, 'idle')
		mark('phase idle done')
		prof.disable()
		pstats.Stats(prof).sort_stats('tottime').print_stats(14)
		pstats.Stats(prof).print_callers("QGraphicsScene' objects.*items")
	else:
		mark('phase idle start')
		report['idle'] = _phase(app, args.seconds, frames, 'idle')
		mark('phase idle done')
	STARTUP['durations_after_idle'] = _durations(window.view.scene())
	if board is not None and os.environ.get('LEVITY_BENCH_PICTURE'):   # a picture of the Quick window after the idle phase
		_grabTo(board, os.environ['LEVITY_BENCH_PICTURE'])
		for n in range(int(os.environ.get('LEVITY_BENCH_PICTURES', '1')) - 1):   # more pictures, a second apart: what moves by itself
			pump(app, float(os.environ.get('LEVITY_BENCH_PICTURE_GAP', '1')))
			_grabTo(board, os.environ['LEVITY_BENCH_PICTURE'].replace('.png', f'-{n + 2}.png'))
		pump(app, 2.0)
	if board is not None:
		report['idle']['uploads'] = dict(board.totals)
		report['idle']['by_card'] = dict(board.__dict__.get('perCard', {}))
		if board.__dict__.get('whyCounts'):
			print('WHY idle', flush=True)
			for (chain, name, rect), n in board.whyCounts.most_common(25):
				print(f'  {n:4d}  {chain:40s} {name:32s} {rect}', flush=True)
		board.__dict__['perCard'] = {}
		board.totals.update({k: 0 for k in board.totals})
	# a card slides left and right (60 Hz) like a band step or a drag
	scene = window.view.scene()
	if os.environ.get('LEVITY_BENCH_BAND'):
		# the real thing: the home band steps (its own animation, or the Quick board's), one step as soon as the last has landed
		bands = [i for i in scene.items() if type(i).__name__ == 'Band']
		if bands:
			band = bands[0]
			band._dwellTimer.stop()
			globals()['MOVING'] = lambda: bool(band._stepping)
			done = [0]
			started = [0.0, 0.0]
			dwell = float(os.environ.get('LEVITY_BENCH_DWELL', '0'))   # seconds between steps (the real band waits ~its dwell; 0 = back to back)
			due = [time.monotonic() + dwell]
			if dwell:
				band._dwellTimer.remainingTime = lambda: max(0, int((due[0] - time.monotonic()) * 1000))
			def stepper():
				if time.monotonic() < due[0]:
					return
				if not band._stepping and band._wanted():
					due[0] = time.monotonic() + dwell + band._transition
					started[0] += 1
					band._advance()
					if os.environ.get('LEVITY_BENCH_ROWS') and started[0] == 2:
						def dump():
							for r in board.cardRows.rows:
								print('[rows] lens', round(r['cx']), round(r['cy']), round(r['cw']), 'clip', round(r['clipx']), round(r['clipw']), 'sd', r.get('sdx'), r.get('sdur'), r.get('copacity'), flush=True)
							for r in board.faceRows.rows:
								print('[rows] face', r['id'], round(r['fx']), round(r['fy']), round(r['fw']), 'clip', round(r['clipx']), round(r['clipw']), 'sd', r.get('sdx'), r.get('sdur'), r.get('fopacity'), flush=True)
						QTimer.singleShot(150, dump)
					if os.environ.get('LEVITY_BENCH_SHOTS') and started[0] in (2, 4):   # mid-slide frames, always (a slide lasts ~0.9 s): next to the json, or LEVITY_BENCH_SHOTS=dir
						folder = os.environ['LEVITY_BENCH_SHOTS']
						for ms in [int(v) for v in os.environ.get("LEVITY_BENCH_SHOT_MS", "0,250,450,650,900,1500").split(",")]:
							QTimer.singleShot(ms, lambda ms=ms, n=started[0]: _grabTo(board, f"{folder}/slide{n}-{ms:04d}-at{int((time.monotonic() - board.__dict__.get('_slideT0', 0)) * 1000):04d}.png"))
			if os.environ.get('LEVITY_BENCH_EVENTS', '1') != '0':
				_eventTimes(app)
			grabs = _grabLoad(board, int(os.environ['LEVITY_BENCH_GRABS'])) if os.environ.get('LEVITY_BENCH_GRABS') and board is not None else None
			watch = _boundsWatch(board) if os.environ.get('LEVITY_BENCH_BOUNDS') and board is not None else None
			kick = QTimer()
			kick.timeout.connect(stepper)
			kick.start(200)
			mark('phase slide start')
			clock = time.perf_counter()
			prof = None
			if os.environ.get('LEVITY_PROFILE') == 'slide':
				import cProfile
				prof = cProfile.Profile()
				prof.enable()
			report['slide'] = _phase(app, args.seconds, frames, 'slide')
			if prof is not None:
				import pstats
				prof.disable()
				pstats.Stats(prof).sort_stats('tottime').print_stats(22)
				pstats.Stats(prof).sort_stats('cumulative').print_stats(30)
				pstats.Stats(prof).print_callers('texteffect.*make')
			kick.stop()
			if grabs is not None:
				grabs.stop()
				report['grabs'] = {**{k: v for k, v in GRABS.items() if k != 'ms'}, **_spread(GRABS['ms'])}
			if watch is not None:
				watch.stop()
				report['bounds'] = dict(BOUNDS)
			if board is not None:   # the tiles after the last step: what changed while the pictures moved must have caught up
				pump(app, 2.0)
				report['rss_mb_after'] = _rss_mb()
				board._sync()
				bad = [b for b in board.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]
				report['stale_first'] = len(bad)
				if bad:   # a clock that melts or a number that rolls is a different picture at each look, and a busy machine runs the tiles a frame behind: look again after a pause
					first = [list(b) for b in bad[:12]]
					report['stale_first_cells'] = first
					waited = 0.0
					while bad and waited < 20.0:   # a melt or a roll is over in seconds; a lost update stays: the cells that are still wrong after 20 s were never repainted
						pump(app, 1.5)
						waited += 1.5
						board._sync()
						bad = [b for b in board.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]
					report['stale_settled_after_s'] = waited
				if os.environ.get('LEVITY_BENCH_CORRUPT'):   # proves the stale report and its crops: one tile is painted over
					from PySide6.QtGui import QPainter as _P, QColor as _C
					tile = next(iter(board._tiles.values()))
					_p = _P(tile[1])
					_p.fillRect(60, 60, 120, 40, _C('red'))
					_p.end()
				if os.environ.get('LEVITY_BENCH_CORRUPT'):
					bad = [b for b in board.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]
					board._heal()   # the board's own safety net must paint the corrupted cells again
					pump(app, 1.0)
					board._sync()
					report['healed_cells'] = board.totals.get('healed', 0)
					report['stale_after_heal'] = len([b for b in board.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40])
				report['stale_after_slides'] = len(bad)
				if bad:   # what a person would see: the tiles as shown, the fresh paint they are compared with, and where they differ (the largest boxes)
					try:
						outdir = Path(args.out)
						os.environ['LEVITY_VERIFY_DUMP'] = str(outdir / 'stale')
						board.verify()
						_cropStale(outdir, _boxes(bad)[:4], max(1.0, board.view.devicePixelRatioF()))
						# does the fresh paint itself keep changing? A second one 0.4 s later: where the two differ, the comparison is between two moments
						# of something that animates, and nothing is stale
						pump(app, 0.4)
						os.environ['LEVITY_VERIFY_DUMP'] = str(outdir / 'stale2')
						board.verify()
						report['stale_animating'] = _changing(outdir, _boxes(bad)[:4], max(1.0, board.view.devicePixelRatioF()))
					except Exception as error:  # noqa: BLE001
						report['stale_crops'] = repr(error)
					finally:
						os.environ.pop('LEVITY_VERIFY_DUMP', None)
				if bad:   # where, and which items sit there: every cell, as boxes of cells that touch (the list alone said only the first 12)
					report['stale_boxes'] = _boxes(bad)
					report['stale_cells'] = [list(b) for b in bad[:12]]
					try:
						report['stale_items'] = board._namesAt([(b[0], b[1], 16, 16, 255) for b in report['stale_boxes']])
					except Exception as error:  # noqa: BLE001
						report['stale_items'] = repr(error)
			report['slide']['slides'] = {'steps_started': int(started[0]), 'seconds': round(time.perf_counter() - clock, 2), 'transition_s': band._transition, 'quick_slides': board.totals.get('slides') if board is not None else None, 'band': band.name if hasattr(band, 'name') else ''}
			if board is not None:
				report['slide']['uploads'] = dict(board.totals)
				report['slide']['by_card'] = dict(board.__dict__.get('perCard', {}))
				report['quick'] = board.describe()
			print('BENCH', json.dumps(report), flush=True)
			try:
				from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Band import Band
				report['slide_fallbacks'] = dict(Band.slideFallbacks)
			except Exception:  # noqa: BLE001
				pass
			if args.out_json:
				Path(args.out_json).write_text(json.dumps(report, indent=1))
			shutdown(dashboard)
			os._exit(0)
	borders = [b for b in list(getattr(scene, '_glassBorders', ()) or ()) if b.scene() is scene]
	if borders:
		panel = borders[0].parentItem()
		base = panel.pos()
		clock = time.perf_counter()
		mover = QTimer()
		mover.setTimerType(Qt.TimerType.PreciseTimer)
		steps = [0]

		def step():
			steps[0] += 1
			panel.setPos(base.x() + 60 * (1 + __import__('math').sin((time.perf_counter() - clock) * 2.6)) / 2, base.y())
		mover.timeout.connect(step)
		mover.start(16)
		if os.environ.get('LEVITY_PROFILE') == 'slide':
			import cProfile, pstats
			prof = cProfile.Profile()
			prof.enable()
			mark('phase slide start')
			report['slide'] = _phase(app, args.seconds, frames, 'slide')
			mark('phase slide done')
			prof.disable()
			pstats.Stats(prof).sort_stats('tottime').print_stats(18)
		else:
			mark('phase slide start')
			report['slide'] = _phase(app, args.seconds, frames, 'slide')
			mark('phase slide done')
		mover.stop()
		panel.setPos(base)
		took = time.perf_counter() - clock
		report['slide']['slides'] = {'steps': steps[0], 'seconds': round(took, 2), 'steps_per_s': round(steps[0] / took, 1), 'wanted_per_s': 62.5, 'travel_px': 60, 'card': type(panel).__name__ + ':' + str(getattr(panel, 'name', '') or '')[:20]}
		if board is not None:
			report['slide']['uploads'] = dict(board.totals)
			report['slide']['by_card'] = dict(board.__dict__.get('perCard', {}))
	if board is not None:
		report['quick'] = board.describe()
	report['qt_messages'] = sorted(set(_MESSAGES))[:40]
	if counts is not None:
		for k, v in counts.most_common(15):
			print('UPDATE', v, k)
	print('BENCH', json.dumps(report), flush=True)
	if args.out_json:
		Path(args.out_json).write_text(json.dumps(report, indent=1))
	mark('report written, shutting down')
	shutdown(dashboard)
	mark('shutdown returned')
	sys.stdout.flush()
	sys.stderr.flush()
	os._exit(0)   # plugin threads keep a finished run alive; this is a bench, not the app


def main() -> int:
	if os.environ.get('LEVITY_WHO_UPDATES'):
		# which code calls update() on items of these types (comma list), counted by the two frames above the call: the cause of a card being captured again
		import traceback
		from collections import Counter
		from PySide6.QtWidgets import QGraphicsItem
		names, callers = set(os.environ['LEVITY_WHO_UPDATES'].split(',')), Counter()
		original = QGraphicsItem.update

		def update(self, *args):
			if type(self).__name__ in names:
				frames = traceback.extract_stack(limit=4)[:-1]
				callers[(type(self).__name__, ' < '.join(f'{Path(f.filename).name}:{f.lineno}' for f in reversed(frames)))] += 1
			return original(self, *args)
		QGraphicsItem.update = update
		import threading

		def dump():
			while True:
				time.sleep(10)
				print('WHO UPDATES\n' + '\n'.join(f'  {n:5d} {k[0]:14s} {k[1]}' for k, n in callers.most_common(20)), flush=True)
		threading.Thread(target=dump, daemon=True).start()
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('out')
	p.add_argument('--levity')
	p.add_argument('--seed')
	p.add_argument('--scenario', default='live-week', help='fixture scenario (default live-week: the real week, covers 12-22 to 01-07)')
	p.add_argument('--size', default='1440x900')
	p.add_argument('--seconds', type=float, default=4.0)
	p.add_argument('--out-json')
	p.add_argument('--compare', action='store_true')
	p.add_argument('--mode', choices=['quick', 'qpainter'], help='benchmark: run the same board for --seconds in the Quick host or in the plain QPainter window and print CPU and GUI-lateness numbers (implies --app for quick)')
	p.add_argument('--app', action='store_true', help='use the app\'s own LEVITY_QUICK_BOARD=1 path (window.quickBoard) instead of building the board here; also self-tests input forwarding')
	args = p.parse_args(_ARGV)
	if args.mode == 'quick':
		args.app = True

	if args.mode == 'quick' and not os.environ.get('LEVITY_QUICK_BOARD_LOG'):
		# a log that reaches the disk as the run goes, so a run that hangs still says how far it got (read at import time)
		os.environ['LEVITY_QUICK_BOARD_LOG'] = (args.out_json or str(Path(args.out) / 'quick')) + '.log'
		print('quick-board log:', os.environ['LEVITY_QUICK_BOARD_LOG'], flush=True)
	from PySide6.QtCore import Qt   # noqa: F401 (bench uses it too)
	from LevityDash.devtools._boot import boot, pump, render_image, shutdown
	w, h = (int(v) for v in args.size.lower().split('x'))
	_installMessageCapture()
	app, dashboard = boot(seed=args.seed, levity=args.levity, size=(w, h), windowed=True, settle=4.0)
	if args.mode and os.environ.get('LEVITY_BENCH_STRICT', '1') != '0':
		def strict(kind, value, trace):   # an exception in a slot (a sync that raises paints nothing): a bench of a broken board must stop, not time it
			import traceback
			traceback.print_exception(kind, value, trace)
			print('BENCH FAILED: an exception reached the top of the event loop (LEVITY_BENCH_STRICT=0 allows it)', flush=True)
			os._exit(3)
		sys.excepthook = strict
	window = app.main_window
	from LevityDash.lib.ui.frontends.PySide import memlog
	_memKeep = memlog.install(window)
	STARTUP['boot_s'] = round(time.perf_counter() - STARTED, 1)   # the process start to a dashboard built, plugins started and 4 s settled
	STARTUP['texts_after_boot'] = _textCounts(window.view.scene())
	from LevityDash.lib.ui.frontends.PySide.canvas import quickboard
	out = Path(args.out)
	out.mkdir(parents=True, exist_ok=True)
	scene = window.view.scene()
	if args.mode:
		return bench(args, app, window, dashboard, w, h)
	if args.compare:
		image = render_image(scene, scene.sceneRect())
		image.save(str(out / 'qpainter.png'))
	if args.app:
		board = window.quickBoard
		assert board is not None, 'the app did not start the Quick board'
		board.quick.resize(w, h)
	else:
		board = quickboard.QuickBoard(window, window.view)
		window.quickGlass = board
		board.bind()
	pump(app, args.seconds)
	if os.environ.get('LEVITY_RESIZE_TO'):
		# the window grows after start-up, as lev's does (946x591 -> 1440x790)
		nw, nh = (int(v) for v in os.environ['LEVITY_RESIZE_TO'].lower().split('x'))
		window.resize(nw, nh)   # what lev does: the main window is resized and the Quick window follows
		window.show()
		pump(app, 1.0)
		print('after window.resize: window', window.width(), window.height(), 'view', window.view.viewport().width(), window.view.viewport().height(), 'quick', board.quick.width(), board.quick.height(), flush=True)
		board.quick.resize(nw, nh)
		pump(app, args.seconds)
		print('RESIZED quick', board.quick.width(), board.quick.height(), 'view', window.view.viewport().width(), window.view.viewport().height(), 'window', window.width(), window.height(), 'visibility', board.quick.visibility(), 'screen', board.quick.screen().availableGeometry().getRect(), flush=True)
	if os.environ.get('LEVITY_TEXT_DIAG'):
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
		for it, rec in board._text.items():
			t = str(it.text)
			if any(k in t for k in os.environ['LEVITY_TEXT_DIAG'].split(',')):
				par = it.parentItem()
				print('DIAG', repr(t), type(it).__name__, 'op', it.opacity(), 'eff', it.effectiveOpacity(), 'brush', it.brush().color().getRgb(), 'fill', it.path().fillRule(), 'parent', type(par).__name__, par.opacity() if par else None, flush=True)
	if args.app:
		from PySide6.QtCore import QEvent, QObject, QPointF, Qt
		from PySide6.QtGui import QMouseEvent
		from PySide6.QtWidgets import QApplication
		seen = []

		class Spy(QObject):
			def eventFilter(self, obj, event):
				if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove, QEvent.Type.MouseButtonRelease):
					seen.append(event.type().name)
				return False
		spy = Spy()
		window.view.viewport().installEventFilter(spy)
		pos = QPointF(300, 700)
		for kind, buttons in ((QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton), (QEvent.Type.MouseMove, Qt.MouseButton.LeftButton), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton)):
			QApplication.sendEvent(board.quick, QMouseEvent(kind, pos, board.quick.mapToGlobal(pos.toPoint()), Qt.MouseButton.LeftButton, buttons, Qt.KeyboardModifier.NoModifier))
			pump(app, 0.2)
		print('input forwarded to the view:', seen)
	if os.environ.get('LEVITY_INPUT_TEST') and board is not None:
		# what someone at the board does: drag the drawer handle, swipe the band with the trackpad, hover for a tooltip
		from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
		from PySide6.QtGui import QMouseEvent, QWheelEvent
		from PySide6.QtWidgets import QApplication, QToolTip
		quick = board.quick

		def toQuick(scenePoint):
			return QPointF(window.view.mapFromScene(scenePoint))

		def mouse(kind, pos, down=True):
			QApplication.sendEvent(quick, QMouseEvent(kind, pos, quick.mapToGlobal(pos.toPoint()), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton if down else Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
		handles = [i for i in scene.items() if type(i).__name__ == 'DrawerHandle']
		for handle in handles:
			start = toQuick(handle.sceneBoundingRect().center())
			before = handle.pos()
			mouse(QEvent.Type.MouseButtonPress, start)
			for k in range(1, 9):
				mouse(QEvent.Type.MouseMove, start - QPointF(0, 30 * k))
				pump(app, 0.03)
			mouse(QEvent.Type.MouseButtonRelease, start - QPointF(0, 240), False)
			pump(app, 0.6)
			print('INPUT drawer handle moved', (handle.pos() - before).toTuple(), 'drawer visible', [type(i).__name__ for i in scene.items() if type(i).__name__ == 'PanelDrawer' and i.isVisible()], flush=True)
		bands = [i for i in scene.items() if type(i).__name__ == 'Band']
		for band in bands[:1]:
			band._dwellTimer.stop()
			centre = toQuick(band.sceneBoundingRect().center())
			before = band._position
			for phase, dx in ((Qt.ScrollPhase.ScrollBegin, 0), *[(Qt.ScrollPhase.ScrollUpdate, -40)] * 6, (Qt.ScrollPhase.ScrollEnd, 0)):
				QApplication.sendEvent(quick, QWheelEvent(centre, quick.mapToGlobal(centre.toPoint()), QPoint(dx, 0), QPoint(dx * 2, 0), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, phase, False))
				pump(app, 0.03)
			pump(app, 2.0)
			print('INPUT band swipe: position', before, '->', band._position, 'stepping', band._stepping, flush=True)
		tips = [i for i in scene.items() if i.isVisible() and i.toolTip() and i.sceneBoundingRect().width() > 20]
		print('INPUT items with a tooltip:', len(tips), [(type(i).__name__, i.toolTip()[:30]) for i in tips[:3]], flush=True)
		for item in tips[:1]:
			pos = toQuick(item.sceneBoundingRect().center())
			QApplication.sendEvent(quick, QMouseEvent(QEvent.Type.MouseMove, pos, quick.mapToGlobal(pos.toPoint()), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
			pump(app, 1.5)
			print('INPUT tooltip showing:', QToolTip.isVisible(), repr(QToolTip.text())[:40], flush=True)
	if os.environ.get('LEVITY_LAVA_TEST') and board is not None:
		# readings for every label with `lava-ice`, one after the other: 98,99,60,31,-3 (°F), each on show for LEVITY_LAVA_HOLD seconds (default 4), a picture of each
		from unitcorn.temperature import Fahrenheit
		from LevityDash.devtools.gui_gaps import Gaps
		gaps = Gaps(window=board.quick)
		for degrees in os.environ['LEVITY_LAVA_TEST'].split(','):
			gaps.begin()   # after the picture of the number before, which takes half a second to write
			for item in board.thermal.scan():
				sign = item.__dict__.setdefault('_testSign', '°' if '°' in (item.text or '') else '')
				item._valueAccessor = lambda degrees=degrees: Fahrenheit(float(degrees))
				item._textAccessor = lambda degrees=degrees, sign=sign: degrees + sign
				item.updateTransform(reason='test')
			pump(app, float(os.environ.get('LEVITY_LAVA_HOLD', '4')))
			worst, seen = gaps.worst(), gaps.report()
			gaps.rest()
			board.quick.grabWindow().save(str(out / f'lava-{degrees}.png'))
			print('LAVA', degrees, 'up', len(board.thermal.showing), 'of', len(board.thermal.scan()), 'rows', [(r['look'], r['shown'], r['tx'], r['ty'], r['tw']) for r in board.thermal.rows.rows], 'bakes left', len(board.thermal.bakery.asked) if board.thermal.bakery else 0, 'worst gui gaps ms', worst, flush=True)
			if seen:
				print(seen, flush=True)
		gaps.close()
	if os.environ.get('LEVITY_THEME_TEST') and board is not None:
		# a theme change reloads the dashboard (new items, new scene content): the tiles must follow, with no cell left from the old look
		import numpy as np
		def mean():
			image = board.quick.grabWindow().convertToFormat(__import__('PySide6.QtGui', fromlist=['QImage']).QImage.Format.Format_RGB888)
			return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 3].mean()
		print('THEME before', round(mean(), 1), flush=True)
		for name in os.environ['LEVITY_THEME_TEST'].split(','):
			ok = scene.base.setTheme(name)
			if not ok:   # the file is outside saves/dashboards or cannot be written here: the menu then picks for this run only
				from LevityDash.lib.ui.colors import theme as _theme
				_theme.set_override(name)
				scene.base.reload()
			pump(app, 4.0)
			board._sync()
			bad = [b for b in board.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]
			board.quick.grabWindow().save(f'/tmp/theme-{name}.png')
			print('THEME', name, 'set', ok, 'mean', round(mean(), 1), 'stale cells', len(bad), bad[:4], 'cards', len(board.cardRows.rows), 'tiles', len(board._tiles), flush=True)
	if os.environ.get('LEVITY_RELOAD_STRESS') and board is not None:
		# the panels built and torn down again and again while the board draws: a stale item shows up as a crash in `scene.render`
		for n in range(int(os.environ['LEVITY_RELOAD_STRESS'])):
			scene.base.reload()
			pump(app, float(os.environ.get('LEVITY_RELOAD_PUMP', '0.6')))
			if n % 5 == 0:
				print('RELOAD', n, flush=True)
		print('RELOADS done', flush=True)
	if os.environ.get('LEVITY_MOVE_TEST'):
		# items that move: each of a few texts is shifted, and the retained tiles must show the old place empty again
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
		movers = [it for it in scene.items() if isinstance(it, Text) and it.isVisible() and it.parentItem() is not None and it.sceneBoundingRect().width() > 60 and type(it).__name__ in ('Text', 'ValueLabelTextBox')][:6]
		for it in movers:
			it.setPos(it.pos().x() + 37, it.pos().y() + 11)
		pump(app, 1.5)
		board._sync()
		bad = [b for b in board.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]
		print('moved_marks', board.totals.get('moved_marks'), 'ms_remember', round(board.totals.get('ms_remember', 0)), flush=True)
		print('MOVE', len(movers), 'moved;', len(bad), 'cells stale', bad[:12], flush=True)
		for it in movers:
			print('   MOVER', type(it).__name__, repr(str(it.text))[:20], [round(v) for v in it.sceneBoundingRect().getRect()], 'eff', it.graphicsEffect(), 'cache', it.cacheMode(), 'tracked', id(it) in board.__dict__.get('_bounds', {}), flush=True)
		for cell in bad[:4]:
			pt = window.view.mapToScene(int(cell[0] + 8), int(cell[1] + 8))
			print('   STALE', cell[:4], [type(i).__name__ + ':' + str(getattr(i, 'text', '') or getattr(i, 'name', ''))[:20] for i in scene.items(pt)[:6]], flush=True)
	if os.environ.get('LEVITY_VERIFY_LOOP'):
		# flush what is pending, then compare at once (no event pumping in between): a difference is a place the board did not repaint
		end = time.monotonic() + float(os.environ['LEVITY_VERIFY_LOOP'])
		n = 0
		from PySide6.QtWidgets import QApplication as _QA
		while time.monotonic() < end:
			if os.environ.get('LEVITY_VERIFY_CHURN') and n % 2 == 0:
				# values that change, as live data does: every text with a change animation takes other digits
				import random
				from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
				changed = 0
				for it in list(scene.items()):
					if isinstance(it, Text) and it.isVisible() and it._effectiveChange() is not None:
						t = it.text
						if isinstance(t, str) and any(c.isdigit() for c in t):
							try:
								it.text = ''.join(str(random.randint(0, 9)) if c.isdigit() else c for c in t)
								changed += 1
							except Exception as e:   # noqa: BLE001
								print('churn failed', type(e).__name__, e)
								break
				print('CHURN', changed, flush=True)
			pump(app, 1.0)
			board._sync()
			bad = [b for b in board.verify() if b[0] > 0 and b[1] > 0 and b[4] > 40]
			n += 1
			print('LOOP', n, len(bad), bad[:12], flush=True)
			if bad and os.environ.get('LEVITY_VERIFY_ITEMS'):
				from PySide6.QtCore import QPointF as _P
				for cell in bad[:6]:
					pt = window.view.mapToScene(int(cell[0] + 8), int(cell[1] + 8))
					names = [type(i).__name__ + ':' + str(getattr(i, 'key', '') or getattr(i, 'text', '') or getattr(i, 'name', ''))[:24] + ('+fx' if i.graphicsEffect() is not None else '') for i in scene.items(pt)[:5]]
					print('   STALE', cell[:4], names, flush=True)
			if bad and os.environ.get('LEVITY_VERIFY_DUMP'):
				pass
	if os.environ.get('LEVITY_VERIFY'):
		bad = board.verify()
		print('VERIFY', len(bad), 'cells differ from a fresh paint:', bad[:30], flush=True)
		for area in ((440, 20, 110, 90), (700, 20, 120, 60), (60, 100, 200, 80)):
			from PySide6.QtCore import QRect
			board._markView(QRect(*area))
			board.update()
			pump(app, 1.0)
		bad = board.verify()
		print('VERIFY2 after small blocks', len(bad), [b for b in bad if b[1] > 0][:40], flush=True)
		if os.environ.get('LEVITY_VERIFY') == 'slide':
			pass
	if os.environ.get('LEVITY_DIAG_FACES'):
		for row in sorted(board.cards(), key=lambda r: r['cx']):
			panel = row['_border'].parentItem()
			print('CARD', type(panel).__name__, 'rect', [round(v) for v in (row['cx'], row['cy'], row['cw'], row['ch'])], 'panel bound', [round(v) for v in panel.boundingRect().getRect()], 'with children', [round(v) for v in panel.childrenBoundingRect().getRect()])
			def walk(item, depth=0):
				for c in item.childItems():
					r = c.mapRectToItem(panel, c.boundingRect().united(c.childrenBoundingRect()))
					if r.width() > panel.boundingRect().width() * 1.15 or r.x() < -20:
						print('   WIDE', '  ' * depth, type(c).__name__, getattr(c, 'name', ''), [round(v) for v in r.getRect()], 'visible', c.isVisible(), 'op', c.opacity())
						if depth < 3:
							walk(c, depth + 1)
			walk(panel)
	if os.environ.get('LEVITY_SHIFT_LAST'):
		# the last glass card pushed out of its band by this many px: lens and content must be cut at the band's edge
		rows = sorted(board.cards(), key=lambda r: r['cx'])
		print('CARDS', len(rows), len(getattr(scene, '_glassBorders', ()) or ()), len(board.cardRows.rows), flush=True)
		panel = rows[-1]['_border'].parentItem()
		panel.setPos(panel.pos().x() + float(os.environ['LEVITY_SHIFT_LAST']), panel.pos().y())
		pump(app, 2.0)
	if os.environ.get('LEVITY_FACE_REPORT'):
		for c in sorted(board.cards(), key=lambda r: r['cx']):
			print('CARDROW', [round(c[k]) for k in ('cx', 'cy', 'cw', 'ch', 'clipx', 'clipy', 'clipw', 'cliph')], flush=True)
		for f in sorted(board.faceList(), key=lambda r: r['fx']):
			print('FACEROW', f['id'][-5:], [round(f[k]) for k in ('fx', 'fy', 'fw', 'fh', 'clipx', 'clipy', 'clipw', 'cliph')], 'op', f['fopacity'], flush=True)
	if os.environ.get('LEVITY_FREEZE_BAND'):
		for it in list(scene.items()):
			if type(it).__name__ == 'Band':
				for name in ('_dwellTimer', '_preTimer', '_frameTimer', '_swipeTimer'):
					getattr(it, name).stop()
		pump(app, 3.0)
		board._sync()
		pump(app, 1.0)
	if os.environ.get('LEVITY_RECAPTURE'):
		shot0 = board.quick.grabWindow()
		shot0.save(str(out / 'before-recapture.png'))
		for e in board._effects.values():
			e.dirty = True
		board._allDirty = True
		board.update()
		pump(app, 3.0)
	if os.environ.get('LEVITY_REF_PNG'):
		# the same board by the old route: the scene painted whole, cards and all (the capture effects off, so cards paint their content)
		for e in list(board._effects.values()):
			e.target.setGraphicsEffect(None)
		pump(app, 0.5)
		from PySide6.QtGui import QImage as _QI, QPainter as _QP
		vp = window.view.viewport().rect()
		ratio = max(1.0, window.view.devicePixelRatioF())
		ref = _QI(round(vp.width() * ratio), round(vp.height() * ratio), _QI.Format.Format_ARGB32_Premultiplied)
		ref.setDevicePixelRatio(ratio)
		ref.fill(0)
		pp = _QP(ref)
		window.view.render(pp) if False else scene.render(pp)
		pp.end()
		ref.save(os.environ['LEVITY_REF_PNG'])
	shot = board.quick.grabWindow()
	shot.save(str(out / 'quick.png'))
	print('quick window', shot.width(), 'x', shot.height(), 'tiles', len(board._tiles), 'faces', len(board._faces), 'cards', len(board.cardRows.rows))
	shutdown(dashboard)
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
