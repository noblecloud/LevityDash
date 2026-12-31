"""Shared glow, glass, bezel and colour helpers for the glowing tube gauges (task 71).

The `dekatron`, `eye` and `edge-lit` kinds all borrow the layered-pen glow, the dark glass
envelope, the metallic bezel and the daylight-aware gloss of the nixie kind (task 70). Those
pieces live here once so the three kinds only own their own shapes and motion.
"""
from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QConicalGradient, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

from LevityDash.lib.ui.colors import Color
from .glyphs import RetroError

__all__ = [
	'BEZELS', 'hexColor', 'number', 'flag', 'choice', 'mix', 'withAlpha', 'lightTerms', 'styleLightKey',
	'applyLight', 'glowGain', 'paintGlowStroke', 'paintDisc', 'paintBezel', 'paintReflection',
]

#: Bezel metals as `(body, highlight, shadow)`.
BEZELS = {
	'brass': ('#b08d57', '#f0d79a', '#6a4f2a'),
	'black': ('#2a2a2a', '#707070', '#0e0e0e'),
	'steel': ('#8b9197', '#dfe5ea', '#4b5156'),
}


def hexColor(spec: Any, fallback: str, where: str = 'retro') -> str:
	"""A colour setting (hex, name or `$token`) as #AARRGGBB, or `fallback` for none/empty."""
	if spec is None:
		return fallback
	if isinstance(spec, str) and spec.strip().lower() in ('', 'none', 'transparent'):
		return '#00000000'
	try:
		color = Color.decode(spec).QColor
	except Exception:  # noqa: BLE001 - a bad colour must not stop a paint
		return fallback
	if not color.isValid():
		return fallback
	return color.name(QColor.NameFormat.HexArgb)


def number(name: str, value, low: float, high: float, where: str = 'retro') -> float:
	if isinstance(value, bool) or not isinstance(value, (int, float)):
		raise RetroError(f'{where} look: {name} is a number from {low:g} to {high:g}, not {value!r}')
	value = float(value)
	if not low <= value <= high:
		raise RetroError(f'{where} look: {name} is from {low:g} to {high:g}, not {value!r}')
	return value


def flag(name: str, value, where: str = 'retro') -> bool:
	if not isinstance(value, bool):
		raise RetroError(f'{where} look: {name} is true or false, not {value!r}')
	return value


def choice(name: str, value, allowed, where: str = 'retro') -> str:
	text = str(value).strip().lower()
	if text not in allowed:
		raise RetroError(f'{where} look: {name} is one of {", ".join(allowed)}, not {value!r}')
	return text


def mix(a: QColor, b: QColor, t: float) -> QColor:
	t = max(0.0, min(1.0, float(t)))
	return QColor(
		round(a.red() + (b.red() - a.red()) * t),
		round(a.green() + (b.green() - a.green()) * t),
		round(a.blue() + (b.blue() - a.blue()) * t),
		round(a.alpha() + (b.alpha() - a.alpha()) * t),
	)


def withAlpha(color: QColor, alpha: float) -> QColor:
	out = QColor(color)
	out.setAlphaF(max(0.0, min(1.0, float(alpha) * color.alphaF())))
	return out


def lightTerms() -> tuple:
	"""`(daylight 0..1, tint rgb)` from the app light, or plain daylight when unavailable."""
	try:
		from LevityDash.lib import light as lightlib
		level = max(0.0, min(1.0, float(lightlib.sky().level)))
		tint = [round(float(c), 3) for c in lightlib.tint(lightlib.current())]
		return level, tint
	except Exception:  # noqa: BLE001 - no light or no location: plain daylight
		return 1.0, [1.0, 1.0, 1.0]


def styleLightKey() -> dict:
	"""The light level participates in a picture's key, so a day/night rebuild bakes its own picture."""
	level, _ = lightTerms()
	return {'light': round(level, 2)}


def applyLight(style: dict) -> dict:
	level, tint = lightTerms()
	style['daylight'] = level
	style['night'] = 1.0 - level
	style['tint'] = tint
	return style


def glowGain(style: dict) -> float:
	"""Glow is stronger after dark, like the nixie glow."""
	return 0.45 + 0.85 * float(style.get('night', 0.0))


def paintGlowStroke(painter: QPainter, path: QPainterPath, width: float, colour: QColor, intensity: float,
                    glow: float, gain: float = 1.0, white: Optional[QColor] = None, core: float = 0.42) -> None:
	"""A glowing engraved stroke: a layered pen is the bake-time blur (wide halo, body, white-hot core)."""
	if intensity <= 0.004:
		return
	white = white if white is not None else QColor(255, 248, 235, 255)
	glow = max(0.0, min(1.0, float(glow)))
	layers = (
		(width * (3.2 + 1.4 * glow), mix(colour, white, 0.05), intensity * glow * 0.16 * gain),
		(width * (1.8 + 0.6 * glow), colour, intensity * (0.28 + 0.26 * glow) * gain),
		(width, mix(colour, white, 0.22), intensity * 0.88),
		(width * core, mix(colour, white, 0.70), intensity * 0.96),
	)
	for widthPx, layerColor, layerAlpha in layers:
		if layerAlpha <= 0.004:
			continue
		pen = QPen(withAlpha(layerColor, layerAlpha), max(0.7, widthPx))
		pen.setCapStyle(Qt.PenCapStyle.RoundCap)
		pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
		painter.setPen(pen)
		painter.setBrush(Qt.BrushStyle.NoBrush)
		painter.drawPath(path)


def paintDisc(painter: QPainter, circle: QRectF, style: dict, rim: QColor, upClose: bool) -> None:
	"""The dark glass disc: a radial interior with a faint rim."""
	background = QColor(style.get('background', '#00000000'))
	center = circle.center()
	radius = max(1.0, circle.width() * 0.5)
	grad = QRadialGradient(center, radius)
	grad.setColorAt(0.0, mix(background, rim, 0.16))
	grad.setColorAt(0.72, background)
	grad.setColorAt(1.0, mix(background, rim, 0.08))
	painter.save()
	painter.setPen(Qt.PenStyle.NoPen)
	painter.setBrush(grad)
	painter.drawEllipse(circle)
	rimPen = QPen(withAlpha(mix(rim, QColor(235, 230, 215, 255), 0.35), 0.30 if upClose else 0.18),
	              max(0.7, circle.width() * 0.012))
	painter.setPen(rimPen)
	painter.setBrush(Qt.BrushStyle.NoBrush)
	painter.drawEllipse(circle)
	painter.restore()


def paintBezel(painter: QPainter, outer: QRectF, inner: QRectF, name: str, upClose: bool) -> None:
	"""A metallic ring between `outer` and `inner`, with a conical sheen when up close."""
	if name not in BEZELS:
		return
	body, highlight, shadow = (QColor(c) for c in BEZELS[name])
	path = QPainterPath()
	path.setFillRule(Qt.FillRule.OddEvenFill)
	path.addEllipse(outer)
	path.addEllipse(inner)
	painter.save()
	painter.setPen(Qt.PenStyle.NoPen)
	if upClose:
		grad = QConicalGradient(outer.center(), 135.0)
		grad.setColorAt(0.0, body)
		grad.setColorAt(0.22, highlight)
		grad.setColorAt(0.48, body)
		grad.setColorAt(0.72, shadow)
		grad.setColorAt(1.0, body)
		painter.setBrush(grad)
	else:
		painter.setBrush(mix(body, shadow, 0.45))
	painter.drawPath(path)
	painter.setPen(QPen(withAlpha(highlight if upClose else shadow, 0.45 if upClose else 0.55),
	                    max(0.7, outer.width() * 0.008)))
	painter.setBrush(Qt.BrushStyle.NoBrush)
	painter.drawEllipse(outer)
	painter.drawEllipse(inner)
	painter.restore()


def paintReflection(painter: QPainter, clip: QPainterPath, rect: QRectF, style: dict, upClose: bool) -> None:
	"""A soft gloss band and a thin glint on glass (up close only)."""
	if not upClose:
		return
	tint = style.get('tint') or (1.0, 1.0, 1.0)
	alpha = 0.04 + 0.20 * float(style.get('daylight', 1.0))
	glossColor = QColor(round(255 * tint[0]), round(248 * tint[1]), round(235 * tint[2]), 255)
	painter.save()
	painter.setClipPath(clip)
	painter.setPen(Qt.PenStyle.NoPen)
	x0 = rect.left() + rect.width() * 0.18
	x1 = rect.left() + rect.width() * 0.32
	grad = QLinearGradient(QPointF(x0, rect.top()), QPointF(x1, rect.bottom()))
	grad.setColorAt(0.0, QColor(glossColor.red(), glossColor.green(), glossColor.blue(), 0))
	grad.setColorAt(0.25, QColor(glossColor.red(), glossColor.green(), glossColor.blue(), int(255 * alpha)))
	grad.setColorAt(0.55, QColor(glossColor.red(), glossColor.green(), glossColor.blue(), int(255 * alpha * 0.45)))
	grad.setColorAt(1.0, QColor(glossColor.red(), glossColor.green(), glossColor.blue(), 0))
	painter.setBrush(grad)
	band = QRectF(x0, rect.top() + rect.height() * 0.12, x1 - x0, rect.height() * 0.72)
	radius = max(1.0, (x1 - x0) * 0.5)
	painter.drawRoundedRect(band, radius, radius)
	glint = QPen(QColor(glossColor.red(), glossColor.green(), glossColor.blue(), int(255 * alpha * 0.65)),
	             max(0.7, rect.width() * 0.012))
	glint.setCapStyle(Qt.PenCapStyle.RoundCap)
	painter.setPen(glint)
	painter.drawLine(QPointF(rect.left() + rect.width() * 0.64, rect.top() + rect.height() * 0.16),
	                 QPointF(rect.left() + rect.width() * 0.78, rect.top() + rect.height() * 0.21))
	painter.restore()
