#!/usr/bin/env python
"""Dev-only spike: temperatures drawn as live lava or ice by one Qt Quick shader, with frame times logged.

    python src/LevityDash/devtools/lava_quick_spike.py [--count 1] [--fps 0] [--seconds 15] [--size 1440x900] [--api metal|opengl|vulkan]
        [--no-lava] [--no-shimmer] [--ice] [--out report.json] [--shot window.png] [--suite DIR]

It opens its own window and needs neither the board nor the rest of the app. `--count 1` is one huge value; 4 fills the window with four.
`--fps 0` redraws on every screen refresh, `--fps 20` paces it with a timer. `--suite DIR` runs the cases worth comparing one after
another and writes a report and a picture for each, plus `summary.json`. The GPU time comes from Qt's own timestamps and is missing where
the graphics API has none.

`--ice` measures the ice instead, with `--suite` too. Ice does not move, so on a board it only costs something when what is behind it changes; here every
frame is redrawn on purpose, which is the most it can cost. The numbers are baked first, and the report says how long each took.
"""
import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent / 'lava_quick'
SUITE = {
	'empty': ['--no-lava'],
	'one': ['--count', '1'],
	'one-no-shimmer': ['--count', '1', '--no-shimmer'],
	'four': ['--count', '4'],
	'four-20fps': ['--count', '4', '--fps', '20'],
}

ICE_SUITE = {
	'empty': ['--no-lava'],
	'ice-one': ['--ice', '--count', '1'],
	'ice-four': ['--ice', '--count', '4'],
	'ice-four-20fps': ['--ice', '--count', '4', '--fps', '20'],
}
ICE_VALUES = '14°', '26°', '-3°', '8°'


def runSuite(folder: Path, args) -> int:
	folder.mkdir(parents=True, exist_ok=True)
	summary = {}
	for name, extra in (ICE_SUITE if args.ice else SUITE).items():
		out = folder / f'{name}.json'
		out.unlink(missing_ok=True)  # never report an earlier run's numbers for a case that failed
		command = [sys.executable, str(Path(__file__).resolve()), *extra, '--seconds', str(args.seconds), '--size', args.size, '--out', str(out), '--shot', str(folder / f'{name}.png')]
		code = subprocess.run(command + (['--api', args.api] if args.api else [])).returncode
		summary[name] = json.loads(out.read_text()) if out.exists() else {'failed': code}
	(folder / 'summary.json').write_text(json.dumps(summary, indent=1))
	return 1 if any('failed' in report for report in summary.values()) else 0


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('--api', choices=['metal', 'opengl', 'vulkan', 'd3d11'], help="QSG_RHI_BACKEND (default: Qt's choice)")
	p.add_argument('--count', type=int, default=1, help='how many values')
	p.add_argument('--fps', type=int, default=0, help='0 = every screen refresh')
	p.add_argument('--seconds', type=float, default=15.0)
	p.add_argument('--size', default='1440x900', help='logical pixels')
	p.add_argument('--no-lava', action='store_true', help='the same window without the shader, as the baseline')
	p.add_argument('--no-shimmer', action='store_true')
	p.add_argument('--rays', type=float, help='strength of the light rays, 0 = none (default: what the look uses)')
	p.add_argument('--ice', action='store_true', help='ice instead of lava')
	p.add_argument('--out', help='write the report here as JSON')
	p.add_argument('--shot', help='save a picture of the window at the end')
	p.add_argument('--suite', type=Path, help='run every case and write the reports into this folder')
	args = p.parse_args()
	if args.suite:
		return runSuite(args.suite, args)
	if args.api:
		os.environ['QSG_RHI_BACKEND'] = args.api
	os.environ['QSG_RENDER_TIMING'] = '1'
	from PySide6.QtCore import Qt, QTimer, QUrl
	from PySide6.QtGui import QGuiApplication
	from PySide6.QtQuick import QQuickGraphicsConfiguration, QQuickView

	# Qt writes its timings to stderr from the render thread. A Python message handler there waits for the GUI thread and locks both up,
	# so send stderr to a file and read it at the end.
	log = tempfile.TemporaryFile('w+')
	screen = os.dup(2)
	os.dup2(log.fileno(), 2)
	app = QGuiApplication(sys.argv[:1])
	view = QQuickView()
	view.setTitle('Lava spike')
	config = QQuickGraphicsConfiguration()
	config.setTimestamps(True)
	view.setGraphicsConfiguration(config)
	view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
	view.setSource(QUrl.fromLocalFile(str(HERE / 'spike.qml')))
	if view.status() != QQuickView.Status.Ready:
		print('QML errors:', [e.toString() for e in view.errors()])
		return 2
	root = view.rootObject()
	for name, value in {'count': args.count, 'lava': not args.no_lava, 'fps': args.fps, 'running': True}.items():
		root.setProperty(name, value)
	if args.no_shimmer:
		root.setProperty('shimmer', 0.0)
	if args.rays is not None:
		root.setProperty('rays', args.rays)
	baked, folder = {}, tempfile.TemporaryDirectory()
	if args.ice:
		sys.path.insert(0, str(HERE))
		from freeze import freeze
		folders = []
		for text in ICE_VALUES[:args.count]:
			path, begun = Path(folder.name) / str(len(folders)), time.perf_counter()
			path.mkdir()
			for name, picture in freeze(text).items():
				picture.save(str(path / f'{name}.png'))
			baked[text] = round((time.perf_counter() - begun) * 1000)
			folders.append(QUrl.fromLocalFile(str(path)).toString())
		root.setProperty('iceValues', folders)
		root.setProperty('ice', True)
	view.resize(*(int(n) for n in args.size.split('x')))
	stamps = []
	view.frameSwapped.connect(lambda: stamps.append(time.perf_counter()))
	view.show()
	started, warm, marks = time.perf_counter(), 2.0, {}
	if args.no_lava or args.ice:  # nothing moves in these cases, so ask for the frames
		if args.fps:
			ticker = QTimer(interval=round(1000 / args.fps), timerType=Qt.TimerType.PreciseTimer)
			ticker.timeout.connect(view.update)
			ticker.start()
		else:
			view.frameSwapped.connect(view.update)

	def finish():
		marks['end'] = time.perf_counter(), time.process_time()
		if args.shot:
			view.grabWindow().save(args.shot)
		app.quit()

	QTimer.singleShot(int(warm * 1000), lambda: marks.update(start=(time.perf_counter(), time.process_time())))
	QTimer.singleShot(int((warm + args.seconds) * 1000), finish)
	app.exec()
	os.dup2(screen, 2)
	log.seek(0)
	lines = log.read().splitlines()
	gpu = [float(m[1]) for m in (re.search(r'GPU frame time was ([\d.]+) ms', line) for line in lines) if m]
	warnings = [line for line in lines if not line.startswith('qt.scenegraph')]
	(t0, c0), (t1, c1) = marks['start'], marks['end']
	frames = [t for t in stamps if t0 <= t <= t1]
	gaps = sorted((b - a) * 1000 for a, b in zip(frames, frames[1:]))
	times = sorted(ms for ms in gpu[len(gpu) // 8:] if ms > 0)  # without the first frames
	ratio = view.devicePixelRatio()
	report = {'api': view.rendererInterface().graphicsApi().name, 'window_device': [round(view.width() * ratio), round(view.height() * ratio)], 'device_ratio': ratio,
	          'count': 0 if args.no_lava else args.count, 'shimmer': not (args.no_shimmer or args.no_lava or args.ice), 'fps_asked': args.fps, 'seconds': args.seconds, 'startup_s': round(stamps[0] - started, 2) if stamps else None,
	          'frames': len(frames), 'cpu_percent': round(100 * (c1 - c0) / (t1 - t0), 1), 'warnings': warnings[:10]}
	if baked:
		report.update({'look': 'ice', 'bake_ms': baked})
	if gaps:
		report.update({'fps': round(1000 * len(gaps) / sum(gaps), 1), 'gap_ms_median': round(statistics.median(gaps), 1), 'gap_ms_p95': round(gaps[int(len(gaps) * .95)], 1), 'gap_ms_max': round(gaps[-1], 1), 'over_50ms': sum(g > 50 for g in gaps)})
	if times:
		report.update({'gpu_ms_median': round(statistics.median(times), 2), 'gpu_ms_p95': round(times[int(len(times) * .95)], 2)})
	print(json.dumps(report, indent=1))
	if args.out:
		Path(args.out).write_text(json.dumps(report, indent=1))
	return 0


if __name__ == '__main__':
	raise SystemExit(main())
