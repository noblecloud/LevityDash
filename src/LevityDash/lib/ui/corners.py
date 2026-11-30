"""Corner shapes for cards: ``round`` (a circular arc) or ``squircle`` (continuous curvature, as on Apple's cards).

A squircle corner leaves the straight edge earlier and meets it with no visible change of direction, so the corner
looks softer than a circle of the same radius. `SQUIRCLE_REACH` is how far along the edge it starts, in radii.
"""
from PySide6.QtCore import QRectF
from PySide6.QtGui import QPainterPath

ROUND, SQUIRCLE = 'round', 'squircle'
SHAPES = (SQUIRCLE, ROUND)
DEFAULT = SQUIRCLE
SQUIRCLE_REACH = 1.3       # where the curve starts on each edge, in radii
_PULL = 0.30               # control point distance from the corner, as a share of the reach (circle would be 0.4477)


def decode(value) -> str:
	text = str(value).strip().lower()
	if text in ('round', 'rounded', 'circle', 'circular'):
		return ROUND
	if text in ('squircle', 'continuous', 'smooth'):
		return SQUIRCLE
	raise ValueError(f'{value!r} is not a corner shape (squircle or round)')


def addCard(path: QPainterPath, rect: QRectF, radius: float, shape: str = DEFAULT) -> None:
	"""Add `rect` with corners of `radius` to `path`."""
	if radius <= 0:
		path.addRect(rect)
	elif shape == ROUND:
		path.addRoundedRect(rect, radius, radius)
	else:
		reach = min(radius*SQUIRCLE_REACH, rect.width()/2, rect.height()/2)
		path.addPath(_squircle(rect, reach))


def _squircle(rect: QRectF, p: float) -> QPainterPath:
	l, t, r, b = rect.left(), rect.top(), rect.right(), rect.bottom()
	c = p*_PULL
	path = QPainterPath()
	path.moveTo(l + p, t)
	path.lineTo(r - p, t)
	path.cubicTo(r - c, t, r, t + c, r, t + p)
	path.lineTo(r, b - p)
	path.cubicTo(r, b - c, r - c, b, r - p, b)
	path.lineTo(l + p, b)
	path.cubicTo(l + c, b, l, b - c, l, b - p)
	path.lineTo(l, t + p)
	path.cubicTo(l, t + c, l + c, t, l + p, t)
	path.closeSubpath()
	return path
