"""A changed source is blurred on a worker thread: the last picture stays up, and the newest source is the one that ends up shown."""
import time

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QGraphicsEffect, QGraphicsRectItem, QGraphicsScene

from LevityDash.lib.ui.progressiveblur import ProgressiveBlur, ProgressiveBlurEffect


def _pump(app, until, seconds=10.0):
	end = time.monotonic() + seconds
	while time.monotonic() < end and not until():
		app.processEvents()
		time.sleep(0.01)
	return until()


def test_a_changed_source_is_blurred_off_the_gui_thread_and_the_newest_wins():
	app = QApplication.instance() or QApplication([])
	scene = QGraphicsScene(0, 0, 200, 60)
	item = QGraphicsRectItem(0, 0, 200, 60)
	item.setBrush(QColor('white'))
	scene.addItem(item)
	effect = ProgressiveBlurEffect(ProgressiveBlur(), owner=item)
	item.setGraphicsEffect(effect)

	def render():
		image = QImage(200, 60, QImage.Format.Format_ARGB32_Premultiplied)
		image.fill(Qt.GlobalColor.black)
		painter = QPainter(image)
		scene.render(painter, image.rect().toRectF(), scene.sceneRect())
		painter.end()
		return image

	render()   # the first picture is made at once
	first = effect._cache
	assert first is not None and not effect._stale
	for colour in ('red', 'blue', 'green'):   # three changes close together (Qt tells the effect when a view repaints; here it is told directly)
		item.setBrush(QColor(colour))
		effect.sourceChanged(QGraphicsEffect.ChangeFlag.SourceInvalidated)
	render()
	assert effect._cache is first and effect._stale   # still the old picture: nothing was blurred on this thread
	assert _pump(app, lambda: effect._cache is not first and not effect._stale and not effect._pending)
	assert effect._generation <= 3   # (at most one in flight at a time: not a queue of old sources)
	after = render()
	pixel = after.pixelColor(10, 30)
	assert pixel.green() > pixel.red() and pixel.green() > pixel.blue()   # it ends on the newest source


def test_two_scales_keep_one_picture_each():
	"""A screenshot at scale 1 while the board draws at 2 must not blur the strip again every time it alternates."""
	import LevityDash.lib.ui.progressiveblur as pb
	app = QApplication.instance() or QApplication([])
	scene = QGraphicsScene(0, 0, 200, 60)
	item = QGraphicsRectItem(0, 0, 200, 60)
	item.setBrush(QColor('white'))
	scene.addItem(item)
	effect = ProgressiveBlurEffect(ProgressiveBlur(), owner=item)
	item.setGraphicsEffect(effect)
	calls = []
	real = pb.blend
	pb.blend = lambda *a, **k: (calls.append(1), real(*a, **k))[1]
	try:
		def render(ratio):
			image = QImage(int(200 * ratio), int(60 * ratio), QImage.Format.Format_ARGB32_Premultiplied)
			image.fill(Qt.GlobalColor.black)
			painter = QPainter(image)
			scene.render(painter, image.rect().toRectF(), scene.sceneRect())
			painter.end()
		for ratio in (1, 2, 1, 2, 1):
			render(ratio)
		assert len(calls) == 2   # one blur for each scale, not one for each draw
	finally:
		pb.blend = real
