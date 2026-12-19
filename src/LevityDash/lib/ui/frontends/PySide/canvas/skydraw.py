"""The drawing both Canvas Painter sky paths share: `CloudSky` (a widget's painter, inside a QRhiWidget frame) and the render
thread's own `QCanvasPainter` (`skythread.py`, `RhiWorker`, no widget). Both stroke the same contrail segments and march the
same custom brush, so the two cannot disagree. Nothing here makes a frame, a canvas or a thread; callers hand a painter in."""
import math

from PySide6.QtCanvasPainter import QCanvasImagePattern, QCanvasPainter
from PySide6.QtCore import QRectF
from PySide6.QtGui import QVector4D

__all__ = ['withoutLight', 'setSkyData', 'strokeSegments', 'drawGroundAndClouds', 'blendImage', 'LIGHT_SIZE', 'NOISE_SIZE', 'ATLAS_SIZE', 'noiseData', 'bakeData2', 'PAGE2_ROW', 'lightRequest', 'lightKey', 'rebakeDue', 'bakeData', 'frameData', 'canvasExtent']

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


#: Pixels a trail canvas grows by (its sides are rounded up to this), and how much bigger than needed it may stay before it is made smaller.
CANVAS_STEP = 256
CANVAS_SLACK = 4.0


def canvasExtent(need, have=None, step: int = CANVAS_STEP, slack: float = CANVAS_SLACK):
	"""The (width, height) of the canvas to draw a trail frame that needs `need` pixels, given the one already `have` (or None).
	A trail's box changes size and place at every frame, and a canvas (a texture on the GPU) made for each exact size is made and
	freed hundreds of times an hour: Metal keeps such a churn resident. So sizes are rounded up to `step`, a canvas that is big enough
	is kept, one that is too small grows in the side that needs it and keeps the other (so the sizes only climb), and one with more
	than `slack` times the area needed is replaced by a snug one. At most (window / step)^2 sizes exist."""
	w, h = max(1, int(need[0])), max(1, int(need[1]))
	snug = (-(-w // step) * step, -(-h // step) * step)
	if have is None:
		return snug
	grown = (max(snug[0], have[0]), max(snug[1], have[1]))
	if grown[0] * grown[1] > slack * snug[0] * snug[1]:
		return snug
	return grown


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


#: Seconds a changed weather key waits before it bakes again (a structural change, a jump of a cover or of the sun does not wait).
MIN_REBAKE = 15.0
#: A cover that moves by more than this, or a sun by more than JUMP_SUN degrees, since the last bake, bakes at once.
JUMP_COVER, JUMP_SUN = 0.25, 2.0
#: The wind angle's bucket (radians) and the covers' (the wind's speed is not in the key: the shader follows the drift from the cache age).
WIND_BUCKET, COVER_BUCKET = 0.3, 0.1


def lightKey(data):
	"""What a baked cache depends on, as `(structure, weather)`: the view, the flags and the cloud types (a change of these bakes at
	once), then the sun (a quarter degree), the wind's angle (0.3 rad) and the covers (0.1), coarse so gusty live data does not rebake
	every frame. Not the wind's speed, the clock or the clear window."""
	d1, d2, d3, d4 = data
	structure = (round(d1[0]), round(d1[1]), int(d1[3] % 100000), int(d1[3] // 100000) & ~FLAG_FLIP, int(d4[0]) % 100, int(d4[0] // 100) % 10 == 0 and round(d1[2], 1))
	weather = (round(math.degrees(d2[0]) * 4), round(math.degrees(d2[1]) * 4), round(d2[2] / WIND_BUCKET),
	           round(d3[0] / COVER_BUCKET), round(d3[1] / COVER_BUCKET), round((d3[3] % 2.0) / COVER_BUCKET))  # the storm: data3.w also carries the parts switched off (2 * F), which are no part of the bake
	return structure, weather


def rebakeDue(last, data, lastKey, since: float, interval: float = 60.0, minimum: float = MIN_REBAKE) -> bool:
	"""Whether the cache wants baking: `last` is the data of the previous bake (None: never), `lastKey` its key, `since` the seconds
	since. Never baked, a changed structure, or `interval` seconds: yes. A changed weather key: only after `minimum` seconds, unless a
	cover moved by more than `JUMP_COVER` or the sun by more than `JUMP_SUN` degrees."""
	if last is None or lastKey is None:
		return True
	key = lightKey(data)
	if key[0] != lastKey[0] or since > interval:
		return True
	if key[1] == lastKey[1]:
		return False
	if since >= minimum:
		return True
	covers = max(abs(data[2][i] - last[2][i]) for i in range(3))
	sun = max(abs(math.degrees(data[1][i] - last[1][i])) for i in (0, 1))
	return covers > JUMP_COVER or sun > JUMP_SUN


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
