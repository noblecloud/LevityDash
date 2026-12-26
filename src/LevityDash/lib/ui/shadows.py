"""Paints a stacked drop shadow (`lib/shadowstack.py`) for an outline: one picture, made once and then only blitted.

Each layer is drawn at the size where its blur is a few pixels wide, so the wide far layer, the costly one, is the
smallest picture of the three; Qt's smooth scaling grows them back into one image.
"""

import math
from typing import NamedTuple

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath

from LevityDash.lib import shadowstack
from LevityDash.lib.shadowstack import EXTENT

__all__ = ['stackImage', 'stackBounds', 'knockOut', 'clipTo', 'Cast', 'sunCast', 'castRoom', 'paintCast']

#: The blur radius, in pixels, each layer is drawn at.
BLUR_PX = 4
#: The largest shadow picture, in pixels; a bigger one is made smaller and grown when drawn.
MAX_PIXELS = 1_500_000


def stackBounds(rect: QRectF, layers) -> QRectF:
	"""What a stack thrown by something as big as ``rect`` can cover."""
	out = QRectF()
	for layer in layers:
		pad = layer.blur * EXTENT
		out = out.united(rect.translated(layer.dx, layer.dy).adjusted(-pad, -pad, pad, pad))
	return out


def _layerImage(path: QPainterPath, layer, box: QRectF, scale: float, colour: QColor) -> QImage:
	"""``path`` blurred by the layer's radius, over ``box``, as a small picture in ``colour``."""
	from LevityDash.lib.ui.raised import _blur
	w, h = max(1, math.ceil(box.width() * scale)), max(1, math.ceil(box.height() * scale))
	mask = QImage(w, h, QImage.Format.Format_Alpha8)
	mask.fill(0)
	painter = QPainter(mask)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	painter.scale(w / box.width(), h / box.height())
	painter.translate(layer.dx - box.left(), layer.dy - box.top())
	painter.fillPath(path, QColor(255, 255, 255))
	painter.end()
	alpha = np.frombuffer(mask.constBits(), np.uint8).reshape(h, mask.bytesPerLine())[:, :w].astype(np.float32)
	if (radius := round(layer.blur * scale)) >= 1:
		alpha = np.clip(_blur(np.ascontiguousarray(alpha), radius), 0, 255)
	rgba = np.empty((h, w, 4), np.uint8)
	for channel, value in enumerate((colour.redF(), colour.greenF(), colour.blueF(), 1.0)):
		rgba[..., channel] = alpha * value + 0.5
	return QImage(rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()


def stackImage(path: QPainterPath, layers, scale: float = 1.0, colour: QColor = None, strength: float = 1.0) -> tuple[QImage, QRectF]:
	"""The shadow ``path`` throws, and the rectangle (in the path's coordinates) to draw it in. ``layers`` are in the
	path's units, ``scale`` is device pixels per unit and ``strength`` how dark the shadow is, 0 to 1."""
	colour = QColor(0, 0, 0) if colour is None else colour
	bounds = stackBounds(path.boundingRect(), layers)
	scale = min(scale, math.sqrt(MAX_PIXELS / max(bounds.width() * bounds.height(), 1e-6)))
	w, h = max(1, math.ceil(bounds.width() * scale)), max(1, math.ceil(bounds.height() * scale))
	bounds = QRectF(bounds.topLeft(), bounds.size())
	bounds.setWidth(w / scale)
	bounds.setHeight(h / scale)
	out = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
	out.fill(0)
	painter = QPainter(out)
	painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
	painter.scale(scale, scale)
	painter.translate(-bounds.topLeft())
	for layer in layers:
		small = min(scale, BLUR_PX / max(layer.blur, 1e-6))
		box = stackBounds(path.boundingRect(), (layer,)).adjusted(-2 / small, -2 / small, 2 / small, 2 / small)
		painter.setOpacity(min(1.0, layer.weight * strength))
		painter.drawImage(box, _layerImage(path, layer, box, small, colour))
	painter.end()
	return out, bounds


def clipTo(image: QImage, scale: float, path: QPainterPath) -> None:
	"""Keep only what is inside ``path`` (in picture units times ``scale``), with its antialiased edge."""
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
	mask = QImage(image.size(), QImage.Format.Format_ARGB32_Premultiplied)
	mask.fill(0)
	inner = QPainter(mask)
	inner.setRenderHint(QPainter.RenderHint.Antialiasing)
	inner.scale(scale, scale)
	inner.fillPath(path, QColor(0, 0, 0))
	inner.end()
	painter.drawImage(0, 0, mask)
	painter.end()


def knockOut(image: QImage, bounds: QRectF, path: QPainterPath) -> None:
	"""Clear ``path`` out of a shadow picture, so a see-through card is not darkened by its own shadow."""
	painter = QPainter(image)
	painter.setRenderHint(QPainter.RenderHint.Antialiasing)
	painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
	painter.scale(image.width() / bounds.width(), image.height() / bounds.height())
	painter.translate(QPointF(-bounds.left(), -bounds.top()))
	painter.fillPath(path, QColor(0, 0, 0))
	painter.end()


#: The most a low sun stretches (`lib/light.reach`) and softens (`lib/light.soften`) a cast, so its room can be fixed.
MAX_REACH, MAX_SOFT = 1.6, 2.6


class Cast(NamedTuple):
	"""The shadow something throws, as plain values a paint worker can use."""
	layers: tuple
	strength: float


def sunCast(size: float, depth: float, softness: float, strength: float) -> Cast | None:
	"""How the light throws a shadow now, for something ``size`` big: ``depth`` and ``softness`` are shares of that size, as
	in a ``text-effect: shadow``. None when there is no light to throw one."""
	from LevityDash.lib import facing, light as lightlib
	light = lightlib.current()
	if (strength := min(1.0, strength * lightlib.shadowStrength(light))) <= 0.01:
		return None
	try:
		bearing = facing.resolveFacing(default=None) if light.body != 'fixed' else None
	except facing.FacingError:
		bearing = None
	dx, dy = lightlib.lean(light, bearing)
	length = math.hypot(dx, dy) or 1.0
	far = depth * size * min(MAX_REACH, lightlib.reach(light)) * shadowstack.REACH
	blur = softness * size * min(MAX_SOFT, lightlib.soften(light)) * shadowstack.SPREAD
	return Cast(shadowstack.stack(dx / length * far, dy / length * far, blur), strength)


def castRoom(size: float, depth: float, softness: float) -> float:
	"""How far past the outline a :func:`sunCast` can ever reach, whatever the light."""
	return size * (depth * MAX_REACH * shadowstack.REACH + softness * MAX_SOFT * shadowstack.SPREAD * EXTENT)


def paintCast(painter: QPainter, path: QPainterPath, cast: Cast, scale: float, seeThrough: bool = False) -> None:
	"""Paint the shadow of ``path``, before the thing itself. ``seeThrough`` leaves it out under the outline, for a fill the
	shadow would otherwise show through. Safe off the GUI thread: it paints images only."""
	if path.isEmpty():
		return
	image, bounds = stackImage(path, cast.layers, scale, strength=cast.strength)
	if seeThrough:
		knockOut(image, bounds, path)
	painter.save()
	painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
	painter.drawImage(bounds, image)
	painter.restore()
