import time

from PySide6.QtCore import QCoreApplication, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui.frontends.PySide.flipbook import Flipbook
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar import draw, radar


def _wait(book, seconds=20):
	end = time.time() + seconds
	while not book.ready and time.time() < end:
		QCoreApplication.processEvents()
		time.sleep(0.01)


def test_a_flipbook_of_the_sweep_matches_the_live_draw(dashboard):
	look = draw.Look(*(QColor(c) for c in ('#ffffff', '#88ccff', '#999999', '#00ffcc', '#223344')))
	rect = QRectF(0, 0, 300, 300)
	count = 24

	def make(i):
		angle = i * 360.0 / count
		box = radar.sweepBounds(rect, angle, 0.0).adjusted(-2, -2, 2, 2)
		image = QImage(round(box.width()), round(box.height()), QImage.Format.Format_ARGB32_Premultiplied)
		image.fill(Qt.GlobalColor.transparent)
		p = QPainter(image)
		p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		p.translate(-box.topLeft())
		radar.drawSweep(p, look, rect, angle, 0.0)
		p.end()
		return image, box.topLeft()

	book = Flipbook(count, make)
	book.start('k')
	assert book.frame(0) is None
	_wait(book)
	assert book.ready
	image, at = book.frame(5)
	live = QImage(300, 300, QImage.Format.Format_ARGB32_Premultiplied)
	live.fill(Qt.GlobalColor.transparent)
	p = QPainter(live)
	p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
	radar.drawSweep(p, look, rect, 5 * 360.0 / count, 0.0)
	p.end()
	baked = QImage(300, 300, QImage.Format.Format_ARGB32_Premultiplied)
	baked.fill(Qt.GlobalColor.transparent)
	p = QPainter(baked)
	p.drawImage(at, image)
	p.end()
	assert baked == live or sum(abs(baked.pixelColor(x, y).alpha() - live.pixelColor(x, y).alpha()) for x in range(0, 300, 7) for y in range(0, 300, 7)) < 200
	book.start('other')  # a new key drops the old frames
	assert book.frame(0) is None
