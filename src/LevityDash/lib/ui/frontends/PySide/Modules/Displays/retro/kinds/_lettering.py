"""Shared lettering helpers for the split-flap and drum kinds: colours, glyph characters, fitted text."""
from __future__ import annotations

from typing import Any, Optional

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter

from LevityDash.lib.ui.colors import Color

__all__ = ['hexColor', 'withAlpha', 'mix', 'glyphChar', 'displayFamily', 'drawGlyph']


def hexColor(spec: Any, fallback: str) -> str:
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


def withAlpha(color: QColor, alpha: float) -> QColor:
	out = QColor(color)
	out.setAlphaF(max(0.0, min(1.0, float(alpha) * max(0.0, color.alphaF()))))
	return out


def mix(a: QColor, b: QColor, t: float) -> QColor:
	t = max(0.0, min(1.0, float(t)))
	return QColor(
		round(a.red() + (b.red() - a.red()) * t),
		round(a.green() + (b.green() - a.green()) * t),
		round(a.blue() + (b.blue() - a.blue()) * t),
		round(a.alpha() + (b.alpha() - a.alpha()) * t),
	)


def glyphChar(table, glyph: Optional[str]) -> str:
	"""The character a glyph key draws: the table's value is a string (or `{char: ...}`)."""
	if glyph is None:
		return ''
	data = table.dataFor(glyph)
	if isinstance(data, str):
		return data
	if isinstance(data, dict):
		for key in ('char', 'text', 'glyph'):
			value = data.get(key)
			if isinstance(value, str):
				return value
	if isinstance(glyph, str) and len(glyph) == 1:
		return glyph
	return ''


def displayFamily(token: str = 'display') -> str:
	try:
		from LevityDash.lib.ui.colors import theme
		return str(theme.active().font(token) or '')
	except Exception:  # noqa: BLE001
		return ''


def drawGlyph(painter: QPainter, rect: QRectF, char: str, color: QColor, family: Optional[str] = None,
              weight: QFont.Weight = QFont.Weight.Bold, fit: float = 0.80, widthFit: float = 0.82,
              alpha: float = 1.0) -> None:
	"""Draw `char` centred in `rect`, its tight bounds fitted to `widthFit` x `fit` of the box."""
	if not char or rect.width() <= 0 or rect.height() <= 0:
		return
	font = QFont(family) if family else QFont()
	font.setWeight(weight)
	font.setPixelSize(max(4, int(rect.height())))
	metrics = QFontMetricsF(font)
	bounds = metrics.boundingRect(char)
	if bounds.width() <= 0 or bounds.height() <= 0:
		return
	scale = min(widthFit * rect.width() / bounds.width(), fit * rect.height() / bounds.height())
	pixel = max(4, int(round(font.pixelSize() * max(0.01, min(1.0, scale)))))
	font.setPixelSize(pixel)
	metrics = QFontMetricsF(font)
	bounds = metrics.boundingRect(char)
	baseline = QPointF(rect.center().x() - bounds.center().x(), rect.center().y() - bounds.center().y())
	painter.save()
	painter.setFont(font)
	painter.setPen(withAlpha(color, alpha) if alpha < 0.999 else color)
	painter.drawText(baseline, char)
	painter.restore()
