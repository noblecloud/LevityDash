"""The drawing both Canvas Painter sky paths share: `CloudSky` (a widget's painter, inside a QRhiWidget frame) and the render
thread's own `QCanvasPainter` (`skythread.py`, `RhiWorker`, no widget). Both stroke the same contrail segments and march the
same custom brush, so the two cannot disagree. Nothing here makes a frame, a canvas or a thread; callers hand a painter in."""
from PySide6.QtCanvasPainter import QCanvasPainter
from PySide6.QtCore import QRectF
from PySide6.QtGui import QVector4D

__all__ = ['setSkyData', 'strokeSegments', 'drawGroundAndClouds', 'blendImage']


def setSkyData(brush, data) -> None:
	"""The shader's four vec4 (`SkySource._skyData`, or the first four of a trail segment) on a custom brush."""
	brush.setData1(QVector4D(*data[0]))
	brush.setData2(QVector4D(*data[1]))
	brush.setData3(QVector4D(*data[2]))
	brush.setData4(QVector4D(*data[3]))


def strokeSegments(painter, brush, segments) -> None:
	"""Stroke contrail segments, in order, each over the last. `segments` is `SkySource._trailSegments`:
	`(data1, data2, data3, data4, line width, a, b)`; the painter's transform places them (a window's logical pixels)."""
	painter.save()
	painter.setLineCap(QCanvasPainter.LineCap.Butt)
	for d1, d2, d3, d4, lineWidth, a, b in segments:
		setSkyData(brush, (d1, d2, d3, d4))
		painter.setLineWidth(lineWidth)
		painter.setStrokeStyle(brush)
		painter.beginPath()
		painter.moveTo(*a)
		painter.lineTo(*b)
		painter.stroke()
	painter.restore()


def drawGroundAndClouds(painter, brush, rect: QRectF, ground, data, clouds: bool = True) -> None:
	"""One opaque frame: the ground image over `rect`, then (`clouds`) the cloud shader over it (mode 2, premultiplied)."""
	painter.resetTransform()
	painter.setGlobalAlpha(1.0)
	if ground is not None:
		painter.drawImage(ground, rect)
	if clouds:
		setSkyData(brush, data)
		painter.setFillStyle(brush)
		painter.fillRect(rect)


def blendImage(painter, image, rect: QRectF, alpha: float) -> None:
	"""`image` over what the canvas holds at `alpha` (an opaque frame, so the result is the lerp of `clouds-accumulate`)."""
	painter.resetTransform()
	painter.setGlobalAlpha(alpha)
	painter.drawImage(image, rect)
