"""Qt adapter for the segment materials (`lib/ui/retro/materials`, task 69).

The material modules are numpy-only (like `lib/ui/textlooks`). This module is what the Qt retro
kinds call: it resolves a `look:` into material settings (theme tokens resolved to hex), turns the
numpy pictures into `QImage`s and draws paper / ghost / lit into a cell. It also computes the
padding a material needs around a cell from its `REACH`, so the shared item can bake a padded
atlas picture and blit it without clipping the glow.

The `blocks` reference kind uses this today (`look: {material: vfd, ...}`) to exercise task 69
before task 68's `segments` kind lands; when it does, its kinds will call the same functions with
their own segment masks.
"""
from __future__ import annotations

from typing import Optional

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui.colors import Color
from LevityDash.lib.ui.retro import materials as core

__all__ = [
	'MaterialError', 'names', 'normalize', 'resolveStyle', 'styleSettings', 'cellPad', 'padPixels',
	'toQImage', 'pictures', 'transition', 'paper', 'drawLayer',
]

MaterialError = core.MaterialError


def names() -> tuple:
	return core.names()


def _resolveColour(spec) -> Optional[str]:
	text = str(spec).strip()
	if text.lower() in ('none', 'transparent'):
		return 'none'
	try:
		color = Color.decode(spec).QColor
	except Exception:  # noqa: BLE001 - an unknown token is refused by the material
		return None
	if not color.isValid():
		return None
	return color.name(QColor.NameFormat.HexRgb)


def normalize(name, raw: Optional[dict] = None, upClose: bool = True) -> tuple:
	"""Validate a material look, resolving theme colours; `(canonical name, settings)`."""
	return core.normalize(name, raw, upClose=upClose, colourResolver=_resolveColour)


def resolveStyle(name, raw: Optional[dict], upClose: bool) -> dict:
	"""A resolved, JSON-safe style dict: `{material: name, colour: '#..', glow: .., ...}`."""
	canonical, settings = normalize(name, raw, upClose=upClose)
	return {'material': canonical, **settings}


def styleSettings(style: dict) -> dict:
	"""Only the material settings from a style dict (for the numpy renderer)."""
	name = style.get('material')
	if not name:
		return {}
	known = core.settingsSpec(name)
	return {key: value for key, value in style.items() if key in known}


def cellPad(style: dict) -> tuple:
	"""The padding shares of a styled cell: the material's `REACH`, or zeros for plain blocks."""
	name = style.get('material') if isinstance(style, dict) else None
	if not name:
		return (0.0, 0.0, 0.0, 0.0)
	return core.reach(name)


def padPixels(style: dict, pixelHeight: int) -> tuple:
	"""`(left, top, right, bottom)` pixels of picture padding for a cell `pixelHeight` px tall."""
	name = style.get('material') if isinstance(style, dict) else None
	if not name:
		return (0, 0, 0, 0)
	return core.padding(name, pixelHeight)


def toQImage(array: np.ndarray) -> QImage:
	"""Premultiplied RGBA float picture (0..1) as a `QImage`."""
	data = (np.clip(np.nan_to_num(array), 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
	h, w = data.shape[:2]
	return QImage(data.tobytes(), w, h, w * 4, QImage.Format.Format_RGBA8888_Premultiplied).copy()


def paper(name: str, settings: dict, width: int, height: int) -> np.ndarray:
	return core.paper(name, width, height, settings)


def pictures(name: str, settings: dict, lit, unlit, px: float) -> tuple:
	"""`(lit picture, ghost picture)` as premultiplied RGBA arrays; padding is inside them."""
	return core.render(name, lit, unlit, px, settings)


def transition(name: str, settings: dict, oldLit, newLit, unlit, px: float, t: float) -> tuple:
	return core.transition(name, oldLit, newLit, unlit, px, t, settings)


def drawLayer(painter: QPainter, target: QRectF, array: np.ndarray, opacity: float = 1.0) -> None:
	"""Draw one premultiplied picture into `target` (logical coordinates) with an extra opacity."""
	opacity = max(0.0, min(1.0, float(opacity)))
	if opacity <= 0.001:
		return
	image = toQImage(array)
	if opacity >= 0.999:
		painter.drawImage(target, image)
		return
	before = painter.opacity()
	painter.setOpacity(before * opacity)
	painter.drawImage(target, image)
	painter.setOpacity(before)


def targetRect(coreRect: QRectF, padPx: tuple, dpr: float) -> QRectF:
	"""The padded picture's rectangle in logical coordinates around `coreRect`."""
	pl, pt, pr, pb = padPx
	return QRectF(coreRect.left() - pl / dpr, coreRect.top() - pt / dpr,
	              coreRect.width() + (pl + pr) / dpr, coreRect.height() + (pt + pb) / dpr)
