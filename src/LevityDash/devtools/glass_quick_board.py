"""Prototype: live GPU glass behind a transparent QPainter board (two windows, nothing else moved to Qt Quick).

A Qt Quick window (own render thread, Metal on macOS) draws the sky picture and the glass card. A frameless, transparent
QGraphicsView sits exactly over it and draws the card's content with QPainter. The board owns the card: it pushes the card's
rectangle to Quick each frame while the card slides on its own or is dragged with the mouse, so the glass stays live.
Measures how late a 4 ms GUI-thread timer fires (the stall number the 12-09 QRhiWidget path failed).

  python src/LevityDash/devtools/glass_quick_board.py --seconds 20   (run as a plain script: -m imports the package, which reads the arguments)
  e.g. --seconds 20 [--api metal|opengl] [--size 1440x900] [--out report.json]
"""
import argparse
import json
import math
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

_ARGV, sys.argv = sys.argv[1:], sys.argv[:1]
HERE = Path(__file__).resolve().parent / 'glass_quick'


def main() -> int:
	p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
	p.add_argument('--api', choices=['metal', 'opengl', 'vulkan', 'd3d11'])
	p.add_argument('--seconds', type=float, default=20.0)
	p.add_argument('--size', default='1440x900', help='logical px')
	p.add_argument('--period', type=int, default=2400, help='ms per slide across (0 = no sliding, drag only)')
	p.add_argument('--busy', type=int, default=0, help='ms of fake GUI work every 100 ms, to see if lateness tracks it')
	p.add_argument('--mode', choices=['layers', 'texture'], default='layers', help='layers = two windows; texture = card content drawn into the Quick scene as an image')
	p.add_argument('--selftest-drag', action='store_true', help='post mouse events to our own window: press the card, drag it around for ~3 s, release; reports how far it moved')
	p.add_argument('--animate-face', type=int, default=0, metavar='N', help='texture mode: N cards whose face image is replaced every frame (odometer/goo-like), at the window\'s device ratio, to cost the re-upload')
	p.add_argument('--fullscreen', choices=['cover'], help='layers mode on the whole screen: a frameless window over the screen geometry with the menu bar and Dock hidden (no permission needed). (A native showFullScreen() hung on lev with a transparent window over a Quick window, so it is not offered.)')
	p.add_argument('--out')
	p.add_argument('--shot')
	args = p.parse_args(_ARGV)
	if args.api:
		os.environ['QSG_RHI_BACKEND'] = args.api

	from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, QUrl
	from PySide6.QtGui import QBrush, QColor, QFont, QGuiApplication, QPainter, QPen, QImage
	from PySide6.QtQuick import QQuickImageProvider, QQuickView
	from PySide6.QtWidgets import QApplication, QGraphicsItem, QGraphicsScene, QGraphicsView

	sys.path.insert(0, str(Path(__file__).parent))
	from glass_quick_spike import _sky

	w, h = (int(v) for v in args.size.lower().split('x'))
	app = QApplication(sys.argv)
	ground = Path(tempfile.mkdtemp()) / 'sky.png'
	_sky(ground, w, h)
	skyImage = QImage(str(ground))

	class Ground(QQuickImageProvider):
		def __init__(self):
			super().__init__(QQuickImageProvider.ImageType.Image)
		def requestImage(self, id, size, requested):
			return skyImage

	# The card face as a picture (what the board would hand to Quick in texture mode).
	face = QImage(420, 260, QImage.Format.Format_ARGB32_Premultiplied)
	face.fill(Qt.GlobalColor.transparent)
	fp = QPainter(face)
	fp.setRenderHint(QPainter.RenderHint.Antialiasing); fp.setRenderHint(QPainter.RenderHint.TextAntialiasing)
	fp.setPen(Qt.GlobalColor.white); fp.setFont(QFont('Helvetica', 44, QFont.Weight.DemiBold))
	fp.drawText(QRectF(28, 28, 360, 80), Qt.AlignmentFlag.AlignLeft, '72°')
	fp.setFont(QFont('Helvetica', 18))
	fp.drawText(QRectF(30, 120, 360, 40), Qt.AlignmentFlag.AlignLeft, 'drag me · glass stays live')
	fp.end()

	class Face(QQuickImageProvider):
		def __init__(self):
			super().__init__(QQuickImageProvider.ImageType.Image)
		def requestImage(self, id, size, requested):
			if args.animate_face:
				ratio = 2 if h >= 800 else 1
				img = QImage(420 * ratio, 260 * ratio, QImage.Format.Format_ARGB32_Premultiplied)
				img.fill(Qt.GlobalColor.transparent)
				q = QPainter(img); q.setRenderHint(QPainter.RenderHint.TextAntialiasing)
				q.scale(ratio, ratio); q.setPen(Qt.GlobalColor.white); q.setFont(QFont('Helvetica', 44, QFont.Weight.DemiBold))
				q.drawText(QRectF(28, 28, 360, 80), Qt.AlignmentFlag.AlignLeft, f'{int(id.split("/")[-1]) % 100:02d}°')
				q.end()
				return img
			return face

	view = QQuickView()
	view.engine().addImageProvider('cardface', Face())
	view.engine().addImageProvider('ground', Ground())
	view.engine().addImportPath(str(HERE))
	view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
	view.setSource(QUrl.fromLocalFile(str(HERE / 'board.qml')))
	screen = QGuiApplication.primaryScreen()
	if args.fullscreen:
		w, h = screen.size().width(), screen.size().height()
		view.setGeometry(screen.geometry())
	else:
		view.resize(w, h)
	view.setFlags(Qt.WindowType.FramelessWindowHint)
	view.show()
	root = view.rootObject()
	texture = args.mode == 'texture'
	if root is not None:
		root.setProperty('textureMode', texture); root.setProperty('animateFaces', args.animate_face if texture else 0); root.setProperty('period', args.period if texture else 0)
	if root is None:
		print('QML failed to load', file=sys.stderr)
		return 2

	class Card(QGraphicsItem):
		"""The board's card: transparent, draws its content only. Draggable."""
		W, H = 420, 260
		def __init__(self):
			super().__init__()
			self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
			self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
			self.dragging = False
		def boundingRect(self):
			return QRectF(0, 0, self.W, self.H)
		def paint(self, painter, option, widget=None):
			painter.setRenderHint(QPainter.RenderHint.Antialiasing)
			painter.setPen(Qt.GlobalColor.white)
			painter.setFont(QFont('Helvetica', 44, QFont.Weight.DemiBold))
			painter.drawText(QRectF(28, 28, 360, 80), Qt.AlignmentFlag.AlignLeft, '72°')
			painter.setFont(QFont('Helvetica', 18))
			painter.drawText(QRectF(30, 120, 360, 40), Qt.AlignmentFlag.AlignLeft, 'drag me · glass stays live')
		def itemChange(self, change, value):
			if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
				push()
			return super().itemChange(change, value)
		def mousePressEvent(self, e):
			self.dragging = True
			super().mousePressEvent(e)
		def mouseReleaseEvent(self, e):
			self.dragging = False
			super().mouseReleaseEvent(e)

	pushes = [0]
	pushT = [0.0]
	def push():
		r = card.pos()
		root.setProperty('cardX', r.x()); root.setProperty('cardY', r.y())
		pushes[0] += 1
		if not pushT[0]:
			pushT[0] = time.perf_counter()

	scene = QGraphicsScene(0, 0, w, h)
	scene.setBackgroundBrush(Qt.BrushStyle.NoBrush)
	card = Card()
	scene.addItem(card)
	card.setPos(40, (h - 260) / 2)
	board = QGraphicsView(scene)
	board.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
	board.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
	board.viewport().setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
	board.setStyleSheet('background: transparent; border: 0;')
	board.setFrameShape(QGraphicsView.Shape.NoFrame)
	board.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
	board.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
	board.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
	board.setGeometry(view.geometry())
	if not texture:
		if args.fullscreen:
			import importlib.util
			spec = importlib.util.spec_from_file_location('glassquick_mac', Path(__file__).resolve().parents[1] / 'lib/ui/frontends/PySide/canvas/glassquick_mac.py')
			mac = importlib.util.module_from_spec(spec); spec.loader.exec_module(mac)
			hideMenuBarAndDock = mac.hideMenuBarAndDock
			print('menu bar and Dock hidden:', hideMenuBarAndDock(), flush=True)
		board.show()
		print('quick window:', view.geometry().getRect(), 'visible', view.isVisible(), 'board:', board.geometry().getRect(), 'cover', bool(args.fullscreen), flush=True)

	t0 = time.perf_counter()
	def slide():
		if not texture and args.period and not card.dragging:
			f = (time.perf_counter() - t0) * 1000 / args.period
			card.setPos(40 + (w - 460) * math.sin(math.pi * f / 2) ** 2, card.pos().y())
	late = []
	lateAt = []
	last = [time.perf_counter()]
	def tick():
		now = time.perf_counter()
		late.append((now - last[0]) * 1000 - 4)
		if late[-1] > 100:
			lateAt.append((round(now - t0, 2), round(late[-1])))
		last[0] = now
		slide()
		if args.busy and int(now * 10) % 1 == 0 and len(late) % 25 == 0:
			time.sleep(args.busy / 1000)
	timer = QTimer(); timer.setTimerType(Qt.TimerType.PreciseTimer); timer.timeout.connect(tick); timer.start(4)

	frames = []
	lag = []
	def swapped():
		now = time.perf_counter()
		frames.append(now)
		if pushT[0]:
			lag.append((now - pushT[0]) * 1000); pushT[0] = 0.0
	view.frameSwapped.connect(swapped)
	def finish():
		if args.shot:
			QGuiApplication.primaryScreen().grabWindow(0).save(args.shot)
		late.sort()
		ms = [(b - a) * 1000 for a, b in zip(frames, frames[1:])]
		def phase(lo, hi):
			g = [((b - a) * 1000, a - t0) for a, b in zip(frames, frames[1:]) if lo <= a <= hi]
			n = sum(1 for a in frames if lo <= a <= hi)
			return {'seconds': round(hi - lo, 1), 'fps': round(n / max(hi - lo, 1e-6), 1), 'gap_max_ms': round(max((x for x, _ in g), default=0), 1),
			        'gaps_over_100ms_at_s': [round(at, 2) for x, at in g if x > 100][:12]}
		phases = {'startup_before_drag': phase(frames[0], drag['t0']), 'drag': phase(drag['t0'], drag['t1']), 'after': phase(drag['t1'], frames[-1])} if drag.get('t1') else None
		rep = {
			'api': os.environ.get('QSG_RHI_BACKEND', 'default'), 'window_logical': [w, h], 'device_ratio': view.devicePixelRatio(),
			'seconds': args.seconds, 'quick_frames': len(frames), 'quick_fps': round(len(frames) / args.seconds, 1),
			'quick_gap_p95_ms': round(sorted(ms)[int(len(ms) * .95)], 1) if ms else None,
			'quick_gap_max_ms': round(max(ms), 1) if ms else None,
			'gui_timer_late_median_ms': round(statistics.median(late), 2), 'gui_timer_late_p95_ms': round(late[int(len(late) * .95)], 2),
			'gui_timer_late_max_ms': round(late[-1], 1), 'gui_late_over_25ms': sum(1 for x in late if x > 25), 'gui_late_over_60ms': sum(1 for x in late if x > 60),
			'late_over_100ms_at_s_and_ms': lateAt[:20],
			'mode': args.mode, 'pushes': pushes[0], 'busy_ms': args.busy,
			# push -> next swap, so only layers mode has one; texture mode has no push (position and picture share the frame)
			'lens_latency_ms_median': round(statistics.median(lag), 1) if lag and not texture else None, 'lens_latency_ms_p95': round(sorted(lag)[int(len(lag) * .95)], 1) if lag and not texture else None,
			'phases': phases,
			'drag_selftest_moved_xy': drag['moved'],
		}
		print(json.dumps(rep, indent=1))
		if args.out:
			Path(args.out).write_text(json.dumps(rep, indent=1))
		app.quit()
	drag = {'moved': None}
	def selftest():
		from PySide6.QtCore import QEvent, QPoint
		from PySide6.QtGui import QMouseEvent
		target, pos0 = (view, QPointF(250, h / 2)) if texture else (board.viewport(), QPointF(250, h / 2))
		def ev(kind, pt, buttons):
			e = QMouseEvent(kind, pt, target.mapToGlobal(pt.toPoint()) if hasattr(target, 'mapToGlobal') else pt, Qt.MouseButton.LeftButton if kind != QEvent.Type.MouseMove else Qt.MouseButton.NoButton, buttons, Qt.KeyboardModifier.NoModifier)
			QApplication.sendEvent(target, e)
		start = (card.pos().x(), card.pos().y()) if not texture else (root.childItems()[-1].x(), root.childItems()[-1].y())
		ev(QEvent.Type.MouseButtonPress, pos0, Qt.MouseButton.LeftButton)
		ext = [0.0, 0.0]
		n, t_start = 150, time.perf_counter()
		drag['t0'] = time.perf_counter()
		def step(i=[0]):
			i[0] += 1
			f = i[0] / n
			pt = QPointF(250 + 500 * math.sin(f * 2 * math.pi), h / 2 + 200 * math.sin(f * 4 * math.pi))
			ev(QEvent.Type.MouseMove, pt, Qt.MouseButton.LeftButton)
			cur = (card.pos().x(), card.pos().y()) if not texture else (root.childItems()[-1].x(), root.childItems()[-1].y())
			ext[0] = max(ext[0], abs(cur[0] - start[0])); ext[1] = max(ext[1], abs(cur[1] - start[1]))
			if i[0] < n:
				QTimer.singleShot(20, step)
			else:
				ev(QEvent.Type.MouseButtonRelease, pt, Qt.MouseButton.NoButton)
				end = (card.pos().x(), card.pos().y()) if not texture else (root.childItems()[-1].x(), root.childItems()[-1].y())
				drag['t1'] = time.perf_counter()
				drag['moved'] = {'max_dx': round(ext[0], 1), 'max_dy': round(ext[1], 1), 'returned_to_start': abs(end[0] - start[0]) < 2}
		QTimer.singleShot(50, step)
	if args.selftest_drag:
		QTimer.singleShot(1500, selftest)
	QTimer.singleShot(int(args.seconds * 500) if args.shot else 10 ** 9, lambda: None)
	QTimer.singleShot(int(args.seconds * 1000), finish)
	return app.exec()


if __name__ == '__main__':
	sys.exit(main())
