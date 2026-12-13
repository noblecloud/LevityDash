"""The drawing both Canvas Painter sky paths share: `CloudSky` (a widget's painter, inside a QRhiWidget frame) and the render
thread's own `QCanvasPainter` (`skythread.py`, `RhiWorker`, no widget). Both stroke the same contrail segments and march the
same custom brush, so the two cannot disagree. Nothing here makes a frame, a canvas or a thread; callers hand a painter in."""
import math

from PySide6.QtCanvasPainter import QCanvasImagePattern, QCanvasPainter
from PySide6.QtCore import QRectF
from PySide6.QtGui import QVector4D

__all__ = ['withoutLight', 'setSkyData', 'strokeSegments', 'drawGroundAndClouds', 'blendImage', 'LIGHT_SIZE', 'NOISE_SIZE', 'ATLAS_SIZE', 'noiseData', 'bakeData2', 'PAGE2_ROW', 'lightRequest', 'lightKey', 'bakeData', 'frameData']

#: The light cache's picture (see the header of shaders/clouds.frag): 96 x 48 x 96 voxels per layer, two layers.
LIGHT_SIZE = (1152, 768)
#: The noise tile's picture: 96 slices of 96 x 96, 12 across and 8 down (mode 5).
NOISE_SIZE = (1152, 768)
#: What the cloud pass reads as `tex`: the light cache on top (rows 0..767), the noise tile under it (rows 768..1535).
#: Under them the light cache's second page (illuminated mass, light from below; shader modes 6 and 7), rows 1536..2303.
ATLAS_SIZE = (1152, 2304)
#: The row of the picture where the second page starts.
PAGE2_ROW = 1536
#: The flags in `data1.w / 100000`: bit 0 the cache, bit 1 the picture stored bottom up, bits 2..5 the realism x 10, bit 6 the noise tile for value noise.
FLAG_CACHE, FLAG_FLIP, FLAG_NOISE_TILE = 1, 2, 64


def lightRequest(data):
	"""None, or the realism (0..1) when the frame's flags (`data1.w / 100000`, bit 0) ask for the light cache."""
	flags = int(data[0][3] // 100000)
	return ((flags & 63) >> 2) / 10.0 if flags & 1 and int(data[3][0] // 100) % 10 in (0, 2) else None


def withoutLight(data):
	"""`data` with the light cache flags cleared (the own-context GL engine has no cache to read)."""
	d1, d2, d3, d4 = data
	if int(d1[3] // 100000) == 0 or int(d4[0] // 100) % 10 not in (0, 2):
		return data
	return (d1[0], d1[1], d1[2], d1[3] % 100000), d2, d3, d4


def lightKey(data):
	"""What a baked cache depends on: the view, the sun (to a quarter degree), the wind, the covers and cloud types. Not the clock or the clear window."""
	d1, d2, d3, d4 = data
	return (round(d1[0]), round(d1[1]), int(d1[3] % 100000), int(d1[3] // 100000) & ~FLAG_FLIP, int(d4[0]) % 100, round(math.degrees(d2[0]) * 4), round(math.degrees(d2[1]) * 4),
	        round(d2[2], 1), round(d2[3], 1), round(d3[0] * 50), round(d3[1] * 50), round(d3[3] * 20), int(d4[0] // 100) % 10 == 0 and round(d1[2], 1))


def bakeData(data, flip: bool = False):
	"""The same sky, as the shader's bake mode (3, or 4 where the frame is mode 0, which has wisps). `flip`: the noise picture it
	reads is stored bottom up (bit 1 of the flags)."""
	d1, d2, d3, d4 = data
	mode = int(d4[0] // 100) % 10
	return (d1[0], d1[1], d1[2], d1[3] + (200000.0 if flip else 0.0)), d2, d3, (d4[0] + 100 * ((3 if mode == 2 else 4) - mode), d4[1], d4[2], d4[3])


def bakeData2(data, flip: bool = False):
	"""The second page's bake (shader mode 6, or 7 where the frame is mode 0): the same sky and flags as `bakeData`."""
	d1, d2, d3, d4 = bakeData(data, flip)
	mode = int(d4[0] // 100) % 10
	return d1, d2, d3, (d4[0] + 100 * (6 + (mode == 4) - mode), d4[1], d4[2], d4[3])


def noiseData(data):
	"""The shader's noise bake (mode 5); it reads nothing."""
	d1, d2, d3, d4 = data
	mode = int(d4[0] // 100) % 10
	return d1, d2, d3, (d4[0] + 100 * (5 - mode), d4[1], d4[2], d4[3])


def frameData(data, flip: bool, age: float):
	"""A frame's data with what the cache needs set: how the picture is stored (bit 1 of the flags) and the age of the bake (in
	thousandths of the shader's T, x 4 above the wisp in `data1.z`)."""
	d1, d2, d3, d4 = data
	wisp = d1[2] % 4.0
	return (d1[0], d1[1], wisp + 4.0 * max(0, round(age * 1000)), d1[3] + (200000.0 if flip else 0.0)), d2, d3, d4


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


def drawGroundAndClouds(painter, brush, rect: QRectF, ground, data, clouds: bool = True, light=None) -> None:
	"""One opaque frame: the ground image over `rect`, then (`clouds`) the cloud shader over it (mode 2, premultiplied).
	`light`: the baked light cache and noise picture (`ATLAS_SIZE`), set as the fill's pattern just before the brush so the shader reads it as `tex`."""
	painter.resetTransform()
	painter.setGlobalAlpha(1.0)
	if ground is not None:
		painter.drawImage(ground, rect)
	if clouds:
		setSkyData(brush, data)
		if light is not None:
			painter.setFillStyle(QCanvasImagePattern(light, 0.0, 0.0, float(ATLAS_SIZE[0]), float(ATLAS_SIZE[1])))
		painter.setFillStyle(brush)
		painter.fillRect(rect)


def blendImage(painter, image, rect: QRectF, alpha: float) -> None:
	"""`image` over what the canvas holds at `alpha` (an opaque frame, so the result is the lerp of `clouds-accumulate`)."""
	painter.resetTransform()
	painter.setGlobalAlpha(alpha)
	painter.drawImage(image, rect)
