"""An empty Qt Quick window that animates one rectangle, measured the way quick_board.py measures the board: the gap between swaps over
`--seconds`, so the machine's own hitches (GPU shared with the sky, the compositor) can be told from ours. Same numbers as the board's
`frame_gap_ms`: median, p95, max and how many gaps passed 40 ms. A plain script (it must not import LevityDash).

    QSG_RHI_BACKEND=opengl xvfb-run -a python quick_empty.py --seconds 15 --size 1440x790 [--out-json F]
"""
import argparse, json, os, sys, time

from PySide6.QtCore import QTimer, Qt, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuick import QQuickView

QML = b"import QtQuick\nRectangle { color: '#101820'; Rectangle { id: r; width: 120; height: 120; color: '#4aa3ff'; y: 100\n NumberAnimation on x { from: 0; to: 1000; duration: 3000; loops: Animation.Infinite } } }\n"


def main() -> None:
	ap = argparse.ArgumentParser()
	ap.add_argument('--seconds', type=float, default=15)
	ap.add_argument('--size', default='1440x790')
	ap.add_argument('--out-json')
	args = ap.parse_args()
	w, h = (int(v) for v in args.size.split('x'))
	app = QGuiApplication(sys.argv)
	view = QQuickView()
	import tempfile, os
	with tempfile.NamedTemporaryFile(suffix='.qml', delete=False) as f:
		f.write(QML)
	view.setSource(QUrl.fromLocalFile(f.name))
	view.resize(w, h)
	view.show()
	gaps, state = [], {'swap': None}

	def swapped():
		now = time.perf_counter()
		if state['swap'] is not None and state['t0']:
			gaps.append((now - state['swap']) * 1000)
		state['swap'] = now
	state['t0'] = 0.0
	view.frameSwapped.connect(swapped, Qt.ConnectionType.DirectConnection)
	QTimer.singleShot(3000, lambda: state.__setitem__('t0', 1.0))   # settle first
	def finish():
		"""Write the numbers and leave from inside the timer: asking the loop to quit and tearing the window down hung on lev (twice, no output at all)."""
		gaps.sort()
		n = len(gaps)
		out = {'frames': n, 'fps': round(n / args.seconds, 1), 'gap_ms': {'median': round(gaps[n // 2], 1), 'p95': round(gaps[int(n * .95)], 1), 'max': round(gaps[-1], 1)}, 'over_40ms': sum(g > 40 for g in gaps)} if n else {'frames': 0}
		print(json.dumps(out), flush=True)
		if args.out_json:
			with open(args.out_json, 'w') as handle:
				handle.write(json.dumps(out))
				handle.flush()
				os.fsync(handle.fileno())
		os.unlink(f.name)
		os._exit(0)
	QTimer.singleShot(int(3000 + args.seconds * 1000), finish)
	app.exec()


main()
