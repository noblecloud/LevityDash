"""Prototype: live GPU glass behind a transparent QPainter board (two windows, nothing else moved to Qt Quick).

A Qt Quick window (own render thread, Metal on macOS) draws the sky picture and the glass card. A frameless, transparent
QGraphicsView sits exactly over it and draws the card's content with QPainter. The board owns the card: it pushes the card's
rectangle to Quick each frame while the card slides on its own or is dragged with the mouse, so the glass stays live.
Measures how late a 4 ms GUI-thread timer fires (the stall number the 12-09 QRhiWidget path failed).

  python -m LevityDash.devtools.glass_quick_board --seconds 20 [--api metal|opengl] [--size 1440x900] [--out report.json]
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

	view = QQuickView()
	view.engine().addImageProvider('ground', Ground())
	view.engine().addImportPath(str(HERE))
	view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
	view.setSource(QUrl.fromLocalFile(str(HERE / 'board.qml')))
	view.resize(w, h)
	view.setFlags(Qt.WindowType.FramelessWindowHint)
	view.show()
	root = view.rootObject()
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
	def push():
		r = card.pos()
		root.setProperty('cardX', r.x()); root.setProperty('cardY', r.y())
		pushes[0] += 1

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
	board.show()

	t0 = time.perf_counter()
	def slide():
		if args.period and not card.dragging:
			f = (time.perf_counter() - t0) * 1000 / args.period
			card.setPos(40 + (w - 460) * math.sin(math.pi * f / 2) ** 2, card.pos().y())
	late = []
	last = [time.perf_counter()]
	def tick():
		now = time.perf_counter()
		late.append((now - last[0]) * 1000 - 4)
		last[0] = now
		slide()
		if args.busy and int(now * 10) % 1 == 0 and len(late) % 25 == 0:
			time.sleep(args.busy / 1000)
	timer = QTimer(); timer.setTimerType(Qt.TimerType.PreciseTimer); timer.timeout.connect(tick); timer.start(4)

	frames = []
	view.frameSwapped.connect(lambda: frames.append(time.perf_counter()))
	def finish():
		if args.shot:
			QGuiApplication.primaryScreen().grabWindow(0).save(args.shot)
		late.sort()
		ms = [(b - a) * 1000 for a, b in zip(frames, frames[1:])]
		rep = {
			'api': os.environ.get('QSG_RHI_BACKEND', 'default'), 'window_logical': [w, h], 'device_ratio': view.devicePixelRatio(),
			'seconds': args.seconds, 'quick_frames': len(frames), 'quick_fps': round(len(frames) / args.seconds, 1),
			'quick_gap_p95_ms': round(sorted(ms)[int(len(ms) * .95)], 1) if ms else None,
			'quick_gap_max_ms': round(max(ms), 1) if ms else None,
			'gui_timer_late_median_ms': round(statistics.median(late), 2), 'gui_timer_late_p95_ms': round(late[int(len(late) * .95)], 2),
			'gui_timer_late_max_ms': round(late[-1], 1), 'gui_late_over_25ms': sum(1 for x in late if x > 25), 'gui_late_over_60ms': sum(1 for x in late if x > 60),
			'pushes': pushes[0], 'busy_ms': args.busy,
		}
		print(json.dumps(rep, indent=1))
		if args.out:
			Path(args.out).write_text(json.dumps(rep, indent=1))
		app.quit()
	QTimer.singleShot(int(args.seconds * 500) if args.shot else 10 ** 9, lambda: None)
	QTimer.singleShot(int(args.seconds * 1000), finish)
	return app.exec()


if __name__ == '__main__':
	sys.exit(main())
