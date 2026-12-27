"""An image as the dashboard's ground, optionally blurred, dimmed and tinted.

``background:`` takes it as a mapping with ``image``::

	background:
	  image: ~/Pictures/hills.jpg      # absolute, ~, or relative to the dashboard's folder then the config's `images/` folder
	  fit: cover                       # cover (default: fills, crops), contain (all of it, bars of `fallback`), stretch
	  blur: 0.02                       # blur radius as a share of the shorter side (default 0)
	  dim: 0.3                         # black laid over it, 0 to 1 (default 0), so text stays readable
	  tint: $accent                    # a colour mixed in ...
	  tint-amount: 0.2                 # ... by this much (default 0.25 when a tint is given)
	  fallback: $background            # the ground while the image is missing, and behind `contain` (default the theme's background)

A missing or unreadable image is logged once and the ground is the fallback. The picture is resized, blurred and tinted for the
scene's size once and kept until the size or a setting changes: a frame is a blit. Frosted glass cards (`border.glass`)
blur whatever ground is behind them, so a wallpaper behind glass is the usual pair.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import numpy as np
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter

from LevityDash.lib.ui import UILogger
from LevityDash.lib.ui.colors import theme as _theme
from LevityDash.lib.ui.colors.color import Color
from LevityDash.lib.ui.glass import boxBlur

log = UILogger.getChild('Wallpaper')

KEYS = frozenset({'image', 'fit', 'blur', 'dim', 'tint', 'tint-amount', 'fallback'})
FITS = ('cover', 'contain', 'stretch')

#: Folders a relative image path is looked for in after the dashboard's own, set by the loader.
searchFolders: list[Path] = []
_warned: set[str] = set()


def resolve(name: str, extra: Optional[Path] = None) -> Optional[Path]:
	path = Path(name).expanduser()
	if path.is_absolute():
		return path if path.is_file() else None
	for folder in ([extra] if extra else []) + list(searchFolders):
		if (candidate := Path(folder) / path).is_file():
			return candidate
	return None


class Wallpaper:
	"""A decoded ``background: {image: …}``: the settings and the picture, with its processed copy for the last size asked."""

	def __init__(self, spec: dict, active: _theme.Theme, folder: Optional[Path] = None):
		unknown = set(map(str, spec)) - KEYS
		if unknown:
			raise _theme.ThemeError(f'background image: unknown keys {sorted(unknown)}; expected {", ".join(sorted(KEYS))}')
		self.name = str(spec['image'])
		self.fit = str(spec.get('fit', 'cover')).lower()
		if self.fit not in FITS:
			raise _theme.ThemeError(f'background image: fit is one of {", ".join(FITS)}, not {self.fit!r}')
		self._decodeFinish(spec, active)
		fallback = spec.get('fallback', '$background')
		self.fallback = Color.decode(active.resolve(fallback)).QColor
		self.path = resolve(self.name, folder)
		self._source: Optional[QImage] = None
		self._made: Optional[tuple[tuple, QImage]] = None
		if self.path is None and self.name not in _warned:
			_warned.add(self.name)
			log.warning(f'background image {self.name!r} was not found; the ground is {self.fallback.name()}')

	def _decodeFinish(self, spec: dict, active: _theme.Theme) -> None:
		"""What is done to the finished picture, whatever it is of: blur, tint and dim."""
		self.blur = min(0.5, max(0.0, float(spec.get('blur', 0.0))))
		self.dim = min(1.0, max(0.0, float(spec.get('dim', 0.0))))
		self.tint = Color.decode(active.resolve(spec['tint'])).QColor if spec.get('tint') is not None else None
		self.tintAmount = min(1.0, max(0.0, float(spec.get('tint-amount', 0.25 if self.tint else 0.0))))

	def _finishKey(self) -> tuple:
		return self.blur, self.dim, self.tint.rgba() if self.tint else None, self.tintAmount

	def key(self) -> tuple:
		return (str(self.path), self.fit, *self._finishKey(), self.fallback.rgba())

	def source(self) -> Optional[QImage]:
		if self._source is None and self.path is not None:
			image = QImage(str(self.path))
			if image.isNull():
				log.warning(f'background image {self.path} could not be read; the ground is {self.fallback.name()}')
				self.path = None
				return None
			self._source = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
		return self._source

	def _available(self) -> bool:
		return self.source() is not None

	def _paint(self, out: QImage, size: QSize) -> None:
		"""The picture itself, fitted to ``size``; blur, tint and dim come after."""
		source = self.source()
		painter = QPainter(out)
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		target = QRectF(0, 0, size.width(), size.height())
		sw, sh = source.width(), source.height()
		if self.fit == 'stretch':
			painter.drawImage(target, source)
		else:
			scale = (max if self.fit == 'cover' else min)(size.width() / sw, size.height() / sh)
			w, h = sw * scale, sh * scale
			painter.drawImage(QRectF((size.width() - w) / 2, (size.height() - h) / 2, w, h), source)
		painter.end()

	def render(self, size: QSize) -> QImage:
		"""The ground at ``size`` (device pixels): fitted, blurred, tinted and dimmed. The fallback colour when there is no picture."""
		key = (size.width(), size.height())
		if self._made is not None and self._made[0] == key:
			return self._made[1]
		out = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
		out.fill(self.fallback)
		if self._available() and size.width() > 0 and size.height() > 0:
			self._paint(out, size)
			if self.blur > 0:
				out = self._blurred(out, size)
			if self.tint is not None and self.tintAmount > 0:
				painter = QPainter(out)
				painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
				color = QColor(self.tint)
				color.setAlphaF(self.tintAmount)
				painter.fillRect(out.rect(), color)
				painter.end()
			if self.dim > 0:
				painter = QPainter(out)
				painter.fillRect(out.rect(), QColor(0, 0, 0, round(255 * self.dim)))
				painter.end()
		self._made = (key, out)
		return out

	def _blurred(self, image: QImage, size: QSize) -> QImage:
		"""Blur on a quarter-size copy (a wallpaper has no detail worth the full cost), then scale back up smoothly."""
		small = image.scaled(max(1, size.width() // 4), max(1, size.height() // 4), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
		small = small.convertToFormat(QImage.Format.Format_RGBA8888)
		w, h = small.width(), small.height()
		pixels = np.frombuffer(small.constBits(), dtype=np.uint8, count=w * h * 4).reshape(h, small.bytesPerLine() // 4 // 1, 4)[:, :w].astype(np.float32)
		radius = self.blur * min(w, h)
		pixels = boxBlur(pixels, radius)
		blurred = np.ascontiguousarray(np.clip(pixels, 0, 255).astype(np.uint8))
		result = QImage(blurred.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
		return result.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
