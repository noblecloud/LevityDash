#!/usr/bin/env python
"""Dev-only: render every conformance board with each frontend and report how they differ.

    python src/LevityDash/devtools/conformance.py OUT_DIR [--frontends qpainter,canvas,skia] [--only PREFIX]
        [--jobs N] [--scale 1|2] [--max-mean 2.0] [--manifest FILE]

The boards (`docs/design-references/conformance/*.levity`) are the master test for comparing frontends;
`conformance/manifest.yaml` says which scenario, size, frozen clock and settle time each one needs. QPainter is the
reference. Each GPU frontend (`canvas`, `skia`) is one subprocess per board: it boots the real windowed app with
`LEVITY_RENDERER=<frontend>` under X (re-run under `xvfb-run -a` when there is no `$DISPLAY`), and takes both pictures
from the *same scene state*:

1. the clock is pinned (`_boot.freeze_time`), the Fixture publishes once, switches and animations are run to their end
   and the beam pulse driver is stopped, so nothing moves after settling;
2. the GPU layer is asked for full frames until it has drawn, `grabFramebuffer()` is taken, and straight after (no events
   pumped in between) `QGraphicsScene.render()` makes the reference; one more reference is taken after a pause and the
   difference between the two is reported as `noise` (what the harness itself cannot hold still: it is not a frontend
   difference, and a board with noise above 0.05 is marked unstable).

Writes `<board>-<frontend>.png`, `<board>-qpainter.png`, `<board>-<frontend>-side.png` (reference left, frontend right),
`<board>-<frontend>-diff.png` (amplified absolute difference, 4x, hot ramp), `<board>-<frontend>.json` and `report.md`
(worst first). Exits non-zero when a board's mean difference exceeds `--max-mean`, or a board failed to render.
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent
CONFORMANCE = REPO / 'docs' / 'design-references' / 'conformance'
GPU = ('canvas', 'skia')
QUICK = ('quick', 'quick-moved', 'quick-melt')   # the Qt Quick board: plain, and after text changes, a window resize and moved items
AMPLIFY = 4
NOISY = 0.05

sys.path.insert(0, str(HERE))


def platformFor(frontend):
	"""The Qt platform plugin a frontend is drawn on. A Mac has no xcb or X: every frontend uses cocoa there, so both sides of a comparison
	share fonts and text rendering. Elsewhere the GPU frontends and Quick need X and QPainter draws offscreen."""
	if sys.platform == 'darwin':
		return 'cocoa'
	return 'xcb' if (frontend in GPU or frontend in QUICK) else 'offscreen'


def parseSize(text):
	w, _, h = str(text).lower().partition('x')
	return int(w), int(h)


def loadManifest(path):
	import yaml
	data = yaml.safe_load(Path(path).read_text())
	defaults = data.get('defaults') or {}
	boards = {}
	for name, entry in (data.get('boards') or {}).items():
		boards[name] = {**defaults, **(entry or {})}
	return boards


def scenarioPath(manifestDir, scenario):
	"""A scenario name stays a name (a shipped one); a path is made absolute from the manifest's folder."""
	if scenario.endswith(('.yaml', '.yml')) or '/' in scenario:
		return str((Path(manifestDir) / scenario).resolve())
	return scenario


# --------------------------------------------------------------------------------------------- the child (one board)

def arrays(*images):
	import numpy as np
	from PySide6.QtGui import QImage
	out = []
	for i in images:
		i = i.convertToFormat(QImage.Format.Format_RGB32)
		out.append(np.frombuffer(i.constBits(), np.uint8).reshape(i.height(), i.bytesPerLine() // 4, 4)[..., [2, 1, 0]].astype(np.int16))
	h = min(a.shape[0] for a in out)
	w = min(a.shape[1] for a in out)
	return [a[:h, :w] for a in out]


def metrics(a, b):
	import numpy as np
	d = np.abs(a - b)
	peak = d.max(axis=2)
	return {
		'mean': float(d.mean()),
		'p99': float(np.percentile(d.mean(axis=2), 99)),
		'over16': float((peak > 16).mean() * 100),
	}


def heat(a, b):
	import numpy as np
	from PySide6.QtGui import QImage
	v = np.clip(np.abs(a - b).max(axis=2) * AMPLIFY / 255.0, 0, 1)
	rgb = np.zeros(v.shape + (4,), np.uint8)
	rgb[..., 0] = np.clip(v * 3, 0, 1) * 255
	rgb[..., 1] = np.clip(v * 3 - 1, 0, 1) * 255
	rgb[..., 2] = np.clip(v * 3 - 2, 0, 1) * 255
	rgb[..., 3] = 255
	rgb = np.ascontiguousarray(rgb)
	return QImage(rgb.data, v.shape[1], v.shape[0], v.shape[1] * 4, QImage.Format.Format_RGBA8888).copy()


def gooBox(qb, scene):
	"""The window rect (device pixels) a goo text covers, with its children, or None."""
	from PySide6.QtCore import QRect
	ratio = max(1.0, qb.view.devicePixelRatioF())
	boxes = [i.sceneBoundingRect().united(i.mapRectToScene(i.childrenBoundingRect())) for i in qb.extraTargets()]
	if not boxes:
		return None
	r = boxes[0]
	for b in boxes[1:]:
		r = r.united(b)
	v = qb.view.mapFromScene(r).boundingRect()
	return QRect(round(v.x() * ratio), round(v.y() * ratio), round(v.width() * ratio), round(v.height() * ratio))


def meanDiff(a, b):
	import numpy as np
	def arr(img):
		img = img.convertToFormat(img.Format.Format_RGB32)
		return np.frombuffer(img.constBits(), np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4)[:, :img.width(), :3].astype(np.int16)
	x, y = arr(a), arr(b)
	h, w = min(x.shape[0], y.shape[0]), min(x.shape[1], y.shape[1])
	return np.abs(x[:h, :w] - y[:h, :w]).mean()


def meltNow(app, scene, pump, result):
	"""A goo clock mid-melt: change every goo text and take the picture while the transition is still running."""
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
	n = 0
	for it in [i for i in scene.items() if isinstance(i, Text) and getattr(i, '_gooInk', False)]:
		clock = getattr(it, 'parent', None)
		was = it.text
		if hasattr(clock, 'setTime') and hasattr(clock, 'offsetSeconds'):
			clock._offset = (clock._offset or 0) + 4 * 3600 + 17 * 60   # the next 'minute change' lands on another time
			clock.setTime()
		else:
			continue
		n += 1
		result.setdefault('meltDebug', []).append([was, it.text, type(it).__name__])
	pump(app, 0.35)
	result['perturbed'] = f'{n} goo texts changed, picture taken 0.35 s into the melt'


def perturb(app, dashboard, scene, window, pump, settleAnimations, result):
	"""What a live display does between two pictures: values change, the window is resized and goes back, items move."""
	import random
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
	rnd = random.Random(7)
	texts = [i for i in scene.items() if isinstance(i, Text) and i.isVisible()]
	changed = moved = 0
	for it in texts[::3]:
		t = getattr(it, 'text', None)
		if isinstance(t, str) and any(c.isdigit() for c in t):
			try:
				it.text = ''.join(str(rnd.randint(0, 9)) if c.isdigit() else c for c in t)
				changed += 1
			except Exception:   # noqa: BLE001
				pass
	pump(app, 0.5)
	w, h = window.width(), window.height()
	window.resize(w + 160, h + 90)
	pump(app, 1.5)
	window.resize(w, h)
	pump(app, 2.0)
	for it in [i for i in scene.items() if isinstance(i, Text) and i.isVisible() and i.parentItem() is not None][1::4][:12]:
		try:
			it.setPos(it.pos().x() + 9, it.pos().y() + 5)
			moved += 1
		except TypeError:   # an item with its own setPos (a gauge's tick text)
			continue
	pump(app, 1.0)
	settleAnimations(dashboard)
	pump(app, 1.0)
	result['perturbed'] = f'{changed} texts changed, window {w}x{h} -> {w + 160}x{h + 90} -> back, {moved} items moved'


def child(args):
	"""Render one board with one frontend; write PNGs and `<board>-<frontend>.json`."""
	frontend = args.frontend
	quick = frontend in QUICK
	gpu = frontend in GPU
	if quick:
		os.environ['LEVITY_QUICK_BOARD'] = '1'
		os.environ['LEVITY_GLASS_QUICK'] = '0'
	else:
		os.environ['LEVITY_RENDERER'] = frontend
	os.environ['QT_QPA_PLATFORM'] = platformFor(frontend)
	if sys.platform == 'darwin':
		os.environ['LEVITY_NO_FRONT'] = '1'   # a test beside the live board never takes the front
	if args.scale != 1:
		os.environ['QT_SCALE_FACTOR'] = str(args.scale)
	from _seed import seedEnvironment
	seedEnvironment(['--scenario', args.scenario])
	sys.argv = sys.argv[:1]  # the app parses argv itself; this tool's own flags are not its business
	sys.path.insert(0, str(HERE.parent.parent))
	# No PySide6 import before boot(): a Qt module imported ahead of the LevityDash package left datetimes the
	# frozen clock could not match (graph labels failed to build).
	from LevityDash.devtools._boot import boot, pump, render_image, resizeScene, settleAnimations, settleSwitches, shutdown

	board = args.board
	board_name = board
	out = Path(args.out)
	out.mkdir(parents=True, exist_ok=True)
	from datetime import datetime
	when = datetime.fromisoformat(args.freeze)
	when = when if when.tzinfo else when.astimezone()
	result = {'board': board, 'frontend': frontend, 'scale': args.scale, 'ok': False}
	started = time.perf_counter()
	app, dashboard = boot(
		seed=None, levity=args.file or str(CONFORMANCE / f'{board}.levity'), size=parseSize(args.size), settle=args.settle,
		windowed=True, freeze=when,
	)
	try:
		from LevityDash.devtools._boot import settleGraphs
		from PySide6.QtGui import QColor, QImage, QPainter
		window = app.main_window
		view = window.view
		resizeScene(app, parseSize(args.size))
		pump(app, 1.5)  # the scene follows the view on a later turn: without this it stayed 70 px short and the GPU layer drew it stretched
		if quick and getattr(window, 'quickBoard', None) is not None:
			# the board's own window is hidden, so it is not laid out when this tool resizes it: tell the board its Quick window is the size
			# (what a resize of the real window does), and let it grow the hidden window until the view matches
			window.quickBoard.hostResized(window.quickBoard.quick.size())
			pump(app, 2.0)
		scene = dashboard.scene
		rect = scene.sceneRect()
		want = parseSize(args.size)
		if (round(rect.width()), round(rect.height())) != want:
			result['error'] = f'scene is {rect.width():.0f}x{rect.height():.0f}, wanted {want[0]}x{want[1]}'
			return 1
		# Nothing may move after this point: beams on their own clock, switches, animations, graph plots.
		try:
			from LevityDash.lib.ui.frontends.PySide.Modules.beam.pulse_driver import PulseDriver
			driver = PulseDriver.shared()
			driver.set_time(0.0)
			if hasattr(driver, '_timer'):
				driver._timer.stop()
		except Exception as e:  # noqa: BLE001
			result['pulseDriver'] = f'{type(e).__name__}: {e}'
		settleSwitches(dashboard)
		settleAnimations(dashboard)
		app.main_window.view._refitAllText()
		pump(app, 0.5)
		settleGraphs(app, dashboard)
		from LevityDash.lib.ui.frontends.PySide.Modules.ErrorTile import ErrorTile
		result['errorTiles'] = sum(isinstance(i, ErrorTile) for i in scene.items())
		result['items'] = len(scene.items())
		layer = getattr(view, 'canvasLayer', None)
		result['mode'] = f'canvasMode={view.canvasMode} gpu={getattr(view, "gpuRenderer", None)}'

		result['geometry'] = f'window {window.width()}x{window.height()} view {view.width()}x{view.height()} viewport {view.viewport().width()}x{view.viewport().height()} scene {rect.width():.0f}x{rect.height():.0f} layer {getattr(layer, "width", lambda: 0)()}x{getattr(layer, "height", lambda: 0)()} dpr {view.devicePixelRatioF()}'

		# at the window's own pixel ratio: on a Retina screen the Quick window is grabbed at 2x, so the reference is drawn at 2x too
		refScale = args.scale * (view.devicePixelRatioF() if quick else 1.0)

		def reference():
			return render_image(scene, rect, refScale)

		if quick:
			from PySide6.QtGui import QImage as _QImage
			qb = getattr(window, 'quickBoard', None)
			if qb is None:
				result['error'] = 'the app did not start the Quick board'
				return 1
			pump(app, 2.0)
			if frontend == 'quick-moved':
				perturb(app, dashboard, scene, window, pump, settleAnimations, result)
				rect = scene.sceneRect()
			if frontend == 'quick-melt':
				box = gooBox(qb, scene)
				old = qb.quick.grabWindow().copy(box) if box is not None else None
				meltNow(app, scene, pump, result)
				qb._sync()
				pump(app, 0.1)
				qb._sync()
				result['meltFaces'] = {'targets': len(qb.extraTargets()), 'effects': len(qb._effects), 'faces': {k: [round(x, 1) if isinstance(x, float) else x for x in v[:5]] for k, v in qb._faces.items()}, 'rows': [dict((k, (round(v, 1) if isinstance(v, float) else v)) for k, v in r.items()) for r in qb.faceRows.rows], 'dirty': [getattr(e, 'dirty', None) for e in qb._effects.values()]}
			else:
				for _ in range(4):
					pump(app, 0.6)
					qb._sync()
				pump(app, 1.0)
			rect = scene.sceneRect()
			result['sceneNow'] = f'{rect.width():.0f}x{rect.height():.0f} viewport {view.viewport().width()}x{view.viewport().height()} window {window.width()}x{window.height()} quick {qb.quick.width()}x{qb.quick.height()}'
			img = qb.quick.grabWindow()
			# the reference: the same scene, painted whole by QPainter (the capture effects off, so cards paint their content)
			for effect in list(qb._effects.values()):
				effect.target.setGraphicsEffect(None)
			pump(app, 0.5)
			for it in scene.items():
				if getattr(it, '_quickSkip', False):
					it._quickSkip = False   # a live-layer display (the map) paints itself again for this picture
			scene._quickCapture = True   # the scene paints its ground (sky, gradient, stars) only for the Quick board's own capture
			try:
				ref = reference()
			finally:
				scene._quickCapture = False
			if frontend == 'quick-melt' and old is not None:
				pump(app, 3.0)
				qb._sync()
				pump(app, 0.5)
				new = qb.quick.grabWindow().copy(box)
				mid = img.copy(box)
				result['melt'] = {'mid_vs_old': float(meanDiff(mid, old)), 'mid_vs_new': float(meanDiff(mid, new)), 'old_vs_new': float(meanDiff(old, new))}
			img.setDevicePixelRatio(1.0)
			ref.setDevicePixelRatio(1.0)
			w, h = min(img.width(), ref.width()), min(img.height(), ref.height())
			result['sizeRef'] = f'{ref.width()}x{ref.height()}'
			result['sizeFrontend'] = f'{img.width()}x{img.height()}'
			img, ref = img.copy(0, 0, w, h), ref.copy(0, 0, w, h)
			a, b = arrays(ref, img)
			result.update(metrics(a, b))
			result['noise'] = 0.0
			result['recordMs'] = 0.0
			result['lossy'] = {}
			result['missing'] = {}
			result['moved_marks'] = qb.totals.get('moved_marks')
			if args.write_ref:
				ref.save(str(out / f'{board_name}-qpainter.png'))
			img.save(str(out / f'{board_name}-{frontend}.png'))
			side = QImage(ref.width() + img.width() + 8, max(ref.height(), img.height()), QImage.Format.Format_RGB32)
			side.fill(QColor('#888'))
			p = QPainter(side)
			p.drawImage(0, 0, ref)
			p.drawImage(ref.width() + 8, 0, img)
			p.end()
			side.save(str(out / f'{board_name}-{frontend}-side.png'))
			heat(a, b).save(str(out / f'{board_name}-{frontend}-diff.png'))
			result['ok'] = True
			return 0
		if not gpu:
			a = reference()
			pump(app, 0.5)
			b = reference()
			x, y = arrays(a, b)
			result['noise'] = metrics(x, y)['mean']
			a.save(str(out / f'{board}-qpainter.png'))
			result.update(ok=True, mean=0.0, p99=0.0, over16=0.0, recordMs=None, lossy={}, missing={})
			return 0
		if layer is None:
			result['error'] = 'no GPU layer was created'
			return 1
		if getattr(layer, 'effects', None) is not None:
			layer.effects.built = layer.effects.hits = 0
		layer.report.clear()
		layer.recordSeconds.clear()
		layer.frames.clear()
		frames = 5
		for _ in range(frames):
			layer._dirty = None  # a bare update() records nothing: ask for the whole frame
			layer.update()
			pump(app, 0.4)
		pump(app, 0.5)
		layer._dirty = None
		layer.update()
		pump(app, 0.6)
		img = layer.grabFramebuffer()  # the layer has drawn and is idle
		ref = reference()  # straight after, no events between: the same scene state
		pump(app, 0.8)
		ref2 = reference()  # after a pause, to measure what the harness cannot hold still
		img.setDevicePixelRatio(1.0)
		ref.setDevicePixelRatio(1.0)
		a, b, c = arrays(ref, img, ref2)
		m = metrics(a, b)
		result.update(m)
		result['noise'] = metrics(a, c)['mean']
		result['sizeRef'] = f'{ref.width()}x{ref.height()}'
		result['sizeFrontend'] = f'{img.width()}x{img.height()}'
		secs = layer.recordSeconds[-frames:] or [float('nan')]
		result['recordMs'] = statistics.median(secs) * 1000
		report = layer.report
		result['lossy'] = {k: n // frames for k, n in report.lossy.most_common()}
		result['missing'] = {k: n // frames for k, n in report.missing.most_common()}
		ref.save(str(out / f'{board}-qpainter.png')) if args.write_ref else None
		img.save(str(out / f'{board}-{frontend}.png'))
		side = QImage(ref.width() + img.width() + 8, max(ref.height(), img.height()), QImage.Format.Format_RGB32)
		side.fill(QColor('#888'))
		p = QPainter(side)
		p.drawImage(0, 0, ref)
		p.drawImage(ref.width() + 8, 0, img)
		p.end()
		side.save(str(out / f'{board}-{frontend}-side.png'))
		heat(a, b).save(str(out / f'{board}-{frontend}-diff.png'))
		result['ok'] = True
		return 0
	except Exception as e:  # noqa: BLE001
		import traceback
		result['error'] = f'{type(e).__name__}: {e}'
		traceback.print_exc()
		return 1
	finally:
		result['seconds'] = time.perf_counter() - started
		(out / f'{board}-{frontend}.json').write_text(json.dumps(result, indent=1))
		print(f"{board} [{frontend}] ok={result['ok']} mean={result.get('mean')} noise={result.get('noise')}")
		try:
			from LevityDash.lib.ui.frontends.PySide import itemLifetime
			itemLifetime.beginQuit()   # no paint reaches a view or the Quick window from here
			qb = getattr(getattr(dashboard.app, 'main_window', None), 'quickBoard', None)
			if qb is not None:
				qb.quiesce()
		except Exception as e:  # noqa: BLE001
			print(f'quiesce: {type(e).__name__}: {e}', file=sys.stderr)
		shutdown(dashboard)
		sys.stdout.flush()
		os._exit(0 if result['ok'] else 1)  # a plugin thread must not hold a one-shot process open


# ------------------------------------------------------------------------------------------------------ the runner

def runOne(job):
	board, frontend, cfg, a = job
	out = Path(a.out)
	cmd = [
		sys.executable, str(Path(__file__).resolve()), str(out), '--one', '--board', board, '--frontend', frontend,
		'--scenario', scenarioPath(Path(a.manifest).parent, str(cfg['scenario'])), '--size', str(cfg['size']),
		'--freeze', str(cfg['freeze']), '--settle', str(cfg['settle']), '--scale', str(a.scale),
		*(['--file', str((Path(a.manifest).parent / str(cfg['file'])).resolve())] if cfg.get('file') else []),
	]
	if a.writeRef.get(board) == frontend:
		cmd.append('--write-ref')
	env = {**os.environ, 'PYTHONPATH': str(REPO / 'src'), 'LEVITYDASH_CONFIG_DEBUG': '1'}
	env['QT_QPA_PLATFORM'] = platformFor(frontend)
	if frontend in QUICK:
		if sys.platform != 'darwin':
			env.setdefault('QSG_RHI_BACKEND', 'opengl')   # on a Mac Quick takes Metal itself
		env['LEVITY_QUICK_BOARD_LOG'] = str(out / f'{board}-{frontend}.qlog')
	log = out / f'{board}-{frontend}.log'
	with open(log, 'w') as f:
		try:
			rc = subprocess.call(cmd, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=a.timeout)
		except subprocess.TimeoutExpired:
			rc = -9
	jsonFile = out / f'{board}-{frontend}.json'
	if jsonFile.exists():
		row = json.loads(jsonFile.read_text())
	else:
		row = {'board': board, 'frontend': frontend, 'ok': False, 'error': f'no result (exit {rc}); see {log.name}'}
	row['exit'] = rc
	print(f"  {board:34s} {frontend:8s} " + (f"mean {row['mean']:.2f}  p99 {row['p99']:.1f}  noise {row.get('noise', 0):.3f}" if row.get('ok') else f"FAILED {row.get('error')}"), flush=True)
	return row


def fmtKinds(d, top=2):
	if not d:
		return ''
	items = sorted(d.items(), key=lambda kv: -kv[1])
	text = '; '.join(f'{k} x{n}' for k, n in items[:top])
	return f"{len(d)} kinds ({text}{'; ...' if len(items) > top else ''})"


def writeReport(rows, a, seconds):
	out = Path(a.out)
	rows = sorted(rows, key=lambda r: -(r.get('mean') if r.get('ok') else 1e9))
	lines = [
		f'# Conformance report: {", ".join(a.frontendList)}',
		'',
		f'Reference QPainter (`QGraphicsScene.render`), scale {a.scale:g}, {len(set(r["board"] for r in rows))} boards, {seconds:.0f} s. '
		f'Threshold: mean diff > {a.maxMean:g}/255 fails. `noise` is the QPainter reference against itself a moment later (the harness floor); '
		f'a board above {NOISY} is marked `unstable`.',
		'',
		'| board | frontend | mean | p99 | % px > 16 | record ms | noise | lossy (per frame) | missing (per frame) |',
		'|---|---|---:|---:|---:|---:|---:|---|---|',
	]
	failed = []
	for r in rows:
		if not r.get('ok'):
			lines.append(f"| {r['board']} | {r['frontend']} | FAILED | | | | | {r.get('error', '')} | |")
			failed.append(r)
			continue
		if r['frontend'] == 'qpainter':
			lines.append(f"| {r['board']} | qpainter | reference | | | | {r.get('noise', 0):.3f} | | |")
			continue
		flag = ' unstable' if r.get('noise', 0) > NOISY else ''
		over = ' **over**' if r['mean'] > a.maxMean else ''
		if r['mean'] > a.maxMean:
			failed.append(r)
		extra = f" sizes {r['sizeRef']} vs {r['sizeFrontend']}" if r['sizeRef'] != r['sizeFrontend'] else ''
		err = f" ERROR TILES {r['errorTiles']}" if r.get('errorTiles') else ''
		lines.append(
			f"| {r['board']} | {r['frontend']} | {r['mean']:.2f}{over} | {r['p99']:.1f} | {r['over16']:.2f} | {r['recordMs']:.0f} | "
			f"{r.get('noise', 0):.3f}{flag}{extra}{err} | {fmtKinds(r['lossy'])} | {fmtKinds(r['missing'])} |"
		)
	lines += ['', f'{len(failed)} board(s) over the threshold or failed.', '']
	(out / 'report.md').write_text('\n'.join(lines))
	return failed


def main():
	ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	ap.add_argument('out')
	ap.add_argument('--frontends', default='qpainter,canvas')
	ap.add_argument('--only', help='board name prefix, or several separated by commas')
	ap.add_argument('--jobs', type=int, default=2)
	ap.add_argument('--scale', type=float, default=1.0)
	ap.add_argument('--max-mean', dest='maxMean', type=float, default=2.0)
	ap.add_argument('--manifest', default=str(CONFORMANCE / 'manifest.yaml'))
	ap.add_argument('--timeout', type=int, default=300)
	ap.add_argument('--one', action='store_true', help=argparse.SUPPRESS)
	ap.add_argument('--board', help=argparse.SUPPRESS)
	ap.add_argument('--file', help=argparse.SUPPRESS)
	ap.add_argument('--frontend', help=argparse.SUPPRESS)
	ap.add_argument('--scenario', help=argparse.SUPPRESS)
	ap.add_argument('--size', default='1800x1100', help=argparse.SUPPRESS)
	ap.add_argument('--freeze', help=argparse.SUPPRESS)
	ap.add_argument('--settle', type=float, default=6.0, help=argparse.SUPPRESS)
	ap.add_argument('--write-ref', dest='write_ref', action='store_true', help=argparse.SUPPRESS)
	a = ap.parse_args()
	if a.one:
		return child(a)

	if not os.environ.get('DISPLAY') and shutil.which('xvfb-run'):
		return subprocess.call(['xvfb-run', '-a', '-s', '-screen 0 2400x1400x24', sys.executable, *sys.argv])
	a.frontendList = [f.strip() for f in a.frontends.split(',') if f.strip()]
	for f in a.frontendList:
		if f != 'qpainter' and f not in GPU and f not in QUICK:
			ap.error(f'unknown frontend {f}')
	boards = loadManifest(a.manifest)
	prefixes = tuple(p for p in (a.only or '').split(',') if p)
	boards = {k: v for k, v in boards.items() if k.startswith(prefixes)} if prefixes else boards
	Path(a.out).mkdir(parents=True, exist_ok=True)
	gpuList = [f for f in a.frontendList if f in GPU or f in QUICK]
	# The reference PNG comes from the first GPU frontend's process (same state as its picture); with none, from a plain run.
	a.writeRef = {b: gpuList[0] for b in boards} if gpuList else {}
	jobs = []
	for board, cfg in boards.items():
		if gpuList:
			jobs += [(board, f, cfg, a) for f in gpuList]
		else:
			jobs.append((board, 'qpainter', cfg, a))
	print(f'{len(boards)} boards, frontends {a.frontendList}, {len(jobs)} renders, {a.jobs} at a time')
	t = time.perf_counter()
	with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as pool:
		rows = list(pool.map(runOne, jobs))
	failed = writeReport(rows, a, time.perf_counter() - t)
	print(f'report: {Path(a.out) / "report.md"}  ({len(failed)} over threshold or failed)')
	return 1 if failed else 0


if __name__ == '__main__':
	raise SystemExit(main())
