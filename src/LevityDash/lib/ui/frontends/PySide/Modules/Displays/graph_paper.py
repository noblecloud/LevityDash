"""Paper chart recorder art for a graph: scrolling ruled paper and a pen at the edge.

`type: graph` (or `mini-graph`) takes `paper:`::

    paper: {colour: '#efe6c8', grid: red, speed: auto, pen: black, holes: false, drum: false}

The paper — colour, grain, ruled grid, margin holes — is baked once into a single
picture wider than the panel by one grid period and moved by a blit as the time axis
advances (no grid is redrawn per frame). A separate light item draws the pen as a
bright dot with a small ink bleed at the line's end; when the source is stale it lifts
off the paper and leaves a shadow. The plot itself already scrolls left with time, so
the paper and the line share the graph's own window and data.
"""
from __future__ import annotations

import math
import random
import re
from collections.abc import Mapping
from typing import Optional

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
	QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient,
)
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.utils.shared import now

__all__ = ['PAPER_DEFAULTS', 'decodePaper', 'encodePaper', 'ruleSeconds', 'RecorderPaper', 'RecorderPen']

PAPER_DEFAULTS = {
	'colour': '#efe6c8',
	'grid': '#b23a2a',
	'speed': 'auto',
	'pen': '#1b1a17',
	'holes': False,
	'drum': False,
	'grain': 0.35,
}

_DURATION = re.compile(r'^\s*([0-9]+(?:\.[0-9]+)?)\s*(ms|s|m|min|h|hr|d)?\s*$', re.I)


def _flag(value, default: bool, name: str) -> bool:
	if value is None:
		return default
	if isinstance(value, str):
		text = value.strip().lower()
		if text in ('true', 'yes', 'on'):
			return True
		if text in ('false', 'no', 'off', 'none'):
			return False
		raise ValueError(f'paper {name} is true or false, not {value!r}')
	return bool(value)


def _duration(value, name: str) -> float | str:
	"""`auto`, or a number of seconds / a span like `15m`, `2h`."""
	if isinstance(value, str) and value.strip().lower() == 'auto':
		return 'auto'
	if isinstance(value, (int, float)) and not isinstance(value, bool):
		seconds = float(value)
	else:
		match = _DURATION.match(str(value))
		if not match:
			raise ValueError(f'paper {name} is auto or a span such as 30m or 1h, not {value!r}')
		number = float(match.group(1))
		unit = (match.group(2) or 's').lower()
		factor = {'ms': 0.001, 's': 1.0, 'm': 60.0, 'min': 60.0, 'h': 3600.0, 'hr': 3600.0, 'd': 86400.0}[unit]
		seconds = number * factor
	if seconds <= 0:
		raise ValueError(f'paper {name} must be positive, not {value!r}')
	return seconds


def decodePaper(value) -> Optional[dict]:
	"""Read a `paper:` setting into a plain mapping, or None when off."""
	if value is None or value is False or (isinstance(value, str) and value.strip().lower() in ('none', 'off', '')):
		return None
	if value is True:
		return dict(PAPER_DEFAULTS)
	if not isinstance(value, Mapping):
		raise ValueError(f'paper takes true or a mapping, not {value!r}')
	unknown = set(value) - set(PAPER_DEFAULTS)
	if unknown:
		raise ValueError(f'paper has no {sorted(unknown)}; it takes {sorted(PAPER_DEFAULTS)}')
	config = dict(PAPER_DEFAULTS)
	for key in ('colour', 'pen'):
		if key in value and value[key] is not None:
			config[key] = str(value[key])
	if 'grid' in value:
		grid = value['grid']
		config['grid'] = None if grid is False or grid is None or (isinstance(grid, str) and grid.strip().lower() in ('none', 'off', '')) else str(grid)
	if 'speed' in value:
		config['speed'] = _duration(value['speed'], 'speed')
	for key in ('holes', 'drum'):
		if key in value:
			config[key] = _flag(value[key], PAPER_DEFAULTS[key], key)
	if 'grain' in value:
		try:
			config['grain'] = min(1.0, max(0.0, float(value['grain'])))
		except (TypeError, ValueError):
			raise ValueError(f'paper grain is a number 0 to 1, not {value["grain"]!r}')
	return config


def encodePaper(value) -> Optional[dict]:
	if not value:
		return None
	out = {}
	for key, default in PAPER_DEFAULTS.items():
		if value.get(key, default) != default:
			out[key] = value[key]
	return out or dict(PAPER_DEFAULTS)


def _qcolor(value, fallback: str) -> QColor:
	raw = fallback if value is None else value
	if isinstance(raw, str) and raw.strip().startswith('$'):
		try:
			from LevityDash.lib.ui import Color
			return QColor(Color.decode(raw).QColor)
		except Exception:  # noqa: BLE001
			raw = fallback
	try:
		color = QColor(raw)
		return color if color.isValid() else QColor(fallback)
	except Exception:  # noqa: BLE001
		return QColor(fallback)


def ruleSeconds(graph, speed) -> float:
	"""Seconds between vertical rules (one paper feed period)."""
	if speed != 'auto':
		return float(speed)
	try:
		span = float(graph.timeframe.seconds)
	except Exception:  # noqa: BLE001
		span = 86400.0
	if span >= 12 * 3600:
		return 3600.0
	if span >= 3 * 3600:
		return 1800.0
	if span >= 3600:
		return 600.0
	return 300.0


class RecorderPaper(QGraphicsItem):
	"""The scrolling paper: one cached picture, one blit, no grid redrawn per frame."""

	def __init__(self, graph):
		super().__init__(graph)
		self.graph = graph
		self.config: Optional[dict] = None
		self._cache_key = None
		self._image: Optional[QImage] = None
		self.setZValue(-10000)
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

	def close(self):
		self.config = None
		self._cache_key = None
		self._image = None
		self.setVisible(False)

	def refresh(self):
		if not self.config:
			self.close()
			return
		self.setVisible(True)
		self.prepareGeometryChange()
		self.update()

	def boundingRect(self) -> QRectF:
		return QRectF(self.graph.rect())

	def paint(self, painter: QPainter, option, widget=None):
		if not self.config:
			return
		graph = self.graph
		W, H = float(graph.width()), float(graph.height())
		if W <= 0 or H <= 0:
			return
		dpr = float(painter.device().devicePixelRatioF()) if painter.device() is not None else 1.0
		rule = ruleSeconds(graph, self.config['speed'])
		pps = float(graph.pixelsPerSecond) if graph.pixelsPerSecond else 0.0
		tile_w = max(6.0, rule * pps)
		if tile_w > W * 4:
			tile_w = max(6.0, W * 4)

		left = graph.leftTime or graph.timeframe.start
		period = rule
		seconds = left.timestamp()
		# x of the first rule to the right of the left edge, 0..tile_w
		to_next = (math.ceil(seconds / period) * period - seconds) if period > 0 else 0.0
		phase = (to_next * pps) % tile_w

		image = self._picture(W, H, dpr, tile_w, H)
		if image is None:
			return
		painter.save()
		painter.setClipRect(QRectF(0, 0, W, H))
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
		# The picture has a rule at every multiple of tile_w, so shifting it by
		# phase - tile_w puts one at phase and the rest behind it.
		painter.drawImage(QPointF(phase - tile_w, 0), image)
		if self.config.get('holes', False):
			self._paintHoles(painter, W, H)
		if self.config.get('drum', False):
			self._paintDrum(painter, W, H)
		painter.restore()

	def _picture(self, W: float, H: float, dpr: float, tile_w: float, height: float) -> Optional[QImage]:
		paper = _qcolor(self.config.get('colour'), PAPER_DEFAULTS['colour'])
		grid_spec = self.config.get('grid')
		grid = None if grid_spec in (None, False) else _qcolor(grid_spec, PAPER_DEFAULTS['grid'])
		grain = float(self.config.get('grain', 0.35))
		key = (
			round(W, 2), round(H, 2), round(dpr, 3), round(tile_w, 2), paper.rgba(),
			None if grid is None else grid.rgba(), round(grain, 2),
		)
		if key == self._cache_key and self._image is not None:
			return self._image
		img_w = W + tile_w
		image = QImage(max(2, int(round(img_w * dpr))), max(2, int(round(H * dpr))), QImage.Format.Format_ARGB32_Premultiplied)
		image.setDevicePixelRatio(dpr)
		image.fill(paper)
		p = QPainter(image)
		p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
		try:
			# Faint paper fibre shading and specks (deterministic, so renders agree).
			p.fillRect(QRectF(0, 0, img_w, H), QBrush(paper))
			wash = QLinearGradient(0, 0, img_w, H)
			wash.setColorAt(0.0, QColor(255, 255, 255, 20))
			wash.setColorAt(0.55, QColor(255, 255, 255, 0))
			wash.setColorAt(1.0, QColor(0, 0, 0, 20))
			p.setPen(Qt.PenStyle.NoPen)
			p.setBrush(QBrush(wash))
			p.drawRect(QRectF(0, 0, img_w, H))
			shade = QColor(0, 0, 0, 10)
			p.setPen(Qt.PenStyle.NoPen)
			rng = random.Random(7410 + int(tile_w) + int(round(H)))
			if grain > 0:
				specks = int(img_w * H / 1500 * grain)
				ink = QColor(paper.darker(140))
				for _ in range(min(specks, 2800)):
					x, y = rng.uniform(0, img_w), rng.uniform(0, H)
					ink.setAlpha(rng.randint(8, 28))
					p.setBrush(ink)
					p.drawEllipse(QPointF(x, y), rng.uniform(0.4, 1.4), rng.uniform(0.4, 1.1))
				# Subtle horizontal fibres: very light long dashes.
				fibre = QColor(paper.darker(115))
				fibre.setAlpha(int(24 * grain))
				p.setPen(QPen(fibre, 0.8))
				for _ in range(int(24 * grain) + 3):
					y = rng.uniform(0, H)
					x0 = rng.uniform(0, img_w * 0.7)
					p.drawLine(QPointF(x0, y), QPointF(min(img_w, x0 + rng.uniform(img_w * 0.1, img_w * 0.35)), y))

			if grid is not None:
				# Horizontal rules every 1/12 of the height, a heavier one every fourth.
				rows = 12
				row_h = H / rows
				p.setPen(Qt.PenStyle.NoPen)
				for row in range(1, rows):
					y = row * row_h
					c = QColor(grid)
					c.setAlpha(112 if row % 4 == 0 else 66)
					p.setPen(QPen(c, 1.2 if row % 4 == 0 else 0.8))
					p.drawLine(QPointF(0, y), QPointF(img_w, y))
				# Vertical rules at every tile (the feed period), a lighter one halfway.
				c_major = QColor(grid)
				c_major.setAlpha(104)
				c_minor = QColor(grid)
				c_minor.setAlpha(42)
				n = int(math.ceil(img_w / tile_w)) + 1
				for k in range(n):
					x = k * tile_w
					if tile_w >= 34:
						p.setPen(QPen(c_minor, 0.7))
						p.drawLine(QPointF(x + tile_w / 2, 0), QPointF(x + tile_w / 2, H))
					p.setPen(QPen(c_major, 1.25))
					p.drawLine(QPointF(x, 0), QPointF(x, H))
				# Faint edge shading on the paper's own left/right (gives the sheet depth).
				for x, w in ((0.0, max(2.0, img_w * 0.006)), (img_w, -max(2.0, img_w * 0.006))):
					grad = QLinearGradient(x, 0, x + w, 0)
					grad.setColorAt(0.0, QColor(0, 0, 0, 20))
					grad.setColorAt(1.0, QColor(0, 0, 0, 0))
					p.setPen(Qt.PenStyle.NoPen)
					p.setBrush(QBrush(grad))
					p.drawRect(QRectF(min(x, x + w), 0, abs(w), H))
		finally:
			p.end()
		self._cache_key = key
		self._image = image
		return image

	def _paintHoles(self, painter: QPainter, W: float, H: float):
		"""Punched margin holes, drawn at the panel's left edge over the paper."""
		r = max(2.0, min(W, H) * 0.011)
		x = max(r * 1.8, W * 0.028)
		step = max(H / 8, r * 5)
		edge = QColor(0, 0, 0, 110)
		hole = QColor(0, 0, 0, 30)
		for i in range(8):
			y = step * (i + 0.5)
			if y > H:
				break
			painter.setPen(QPen(edge, max(0.8, r * 0.25)))
			painter.setBrush(QBrush(hole))
			painter.drawEllipse(QPointF(x, y), r, r)

	def _paintDrum(self, painter: QPainter, W: float, H: float):
		"""A softly curved platen look: darkened edges of a drum."""
		width = max(4.0, W * 0.07)
		for x, direction in ((0.0, 1.0), (W, -1.0)):
			grad = QLinearGradient(x, 0, x + direction * width, 0)
			grad.setColorAt(0.0, QColor(0, 0, 0, 105))
			grad.setColorAt(0.45, QColor(0, 0, 0, 28))
			grad.setColorAt(1.0, QColor(0, 0, 0, 0))
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(QBrush(grad))
			rect = QRectF(x if x == 0 else x - width, 0, width, H)
			painter.drawRect(rect)


class RecorderPen(QGraphicsItem):
	"""The pen: a bright dot with a small ink bleed at the line's right end."""

	def __init__(self, graph):
		super().__init__(graph)
		self.graph = graph
		self.config: Optional[dict] = None
		self.setZValue(10000)
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

	def close(self):
		self.config = None
		self.setVisible(False)

	def refresh(self):
		if not self.config:
			self.close()
			return
		self.setVisible(True)
		self.prepareGeometryChange()
		self.update()

	def boundingRect(self) -> QRectF:
		return QRectF(self.graph.rect())

	def paint(self, painter: QPainter, option, widget=None):
		if not self.config:
			return
		anchor = self._anchor()
		if anchor is None:
			return
		x, y, plot, figure = anchor
		stale = _plotIsStale(plot)
		colour = _qcolor(self.config.get('pen'), PAPER_DEFAULTS['pen'])
		H = float(self.graph.height())
		W = float(self.graph.width())
		r = max(3.6, min(W, H) * 0.0155)
		# The whole nib sits at the plot's right edge with its core inside the paper.
		x = min(x, W - r * 1.5)
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing)
		if stale:
			# The pen is lifted off the paper: muted nib and its shadow below.
			lift = max(5.0, H * 0.052)
			shadow = QColor(0, 0, 0, 70)
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(shadow)
			painter.drawEllipse(QPointF(x, y), r * 1.12, r * 0.56)
			nib = QColor(colour)
			nib.setAlpha(155)
			painter.setBrush(nib)
			painter.drawEllipse(QPointF(x, y - lift), r, r * 0.92)
			painter.setBrush(QColor(255, 255, 255, 60))
			painter.drawEllipse(QPointF(x - r * 0.3, y - lift - r * 0.28), r * 0.28, r * 0.24)
			painter.restore()
			return
		# Ink bleed: a soft halo of the pen colour sinking into the paper.
		bleed = QRadialGradient(QPointF(x, y), r * 3.6)
		bleed.setColorAt(0.0, QColor(colour.red(), colour.green(), colour.blue(), 120))
		bleed.setColorAt(0.42, QColor(colour.red(), colour.green(), colour.blue(), 45))
		bleed.setColorAt(1.0, QColor(colour.red(), colour.green(), colour.blue(), 0))
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(QBrush(bleed))
		painter.drawEllipse(QPointF(x, y), r * 3.6, r * 3.6)
		# The bright nib dot: a small paper-coloured clearing so it reads against
		# the line, a lighter nib bead, and a tiny glint.
		paper = _qcolor(self.config.get('colour'), PAPER_DEFAULTS['colour'])
		clearing = QColor(paper)
		clearing.setAlpha(225)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(clearing)
		painter.drawEllipse(QPointF(x, y), r * 1.42, r * 1.42)
		nib = QColor(
			int(colour.red() * 0.12 + 255 * 0.88),
			int(colour.green() * 0.12 + 251 * 0.88),
			int(colour.blue() * 0.12 + 240 * 0.88),
		)
		edge = QColor(colour)
		edge.setAlpha(150)
		painter.setPen(QPen(edge, max(1.0, r * 0.30)))
		painter.setBrush(nib)
		painter.drawEllipse(QPointF(x, y), r * 1.15, r * 1.15)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(QColor(255, 255, 255, 240))
		painter.drawEllipse(QPointF(x - r * 0.32, y - r * 0.32), r * 0.34, r * 0.27)
		painter.restore()

	def _anchor(self):
		graph = self.graph
		figures = [figure for figure in graph.figures if figure.plots]
		if not figures:
			return None
		figure = figures[0]
		plot = figure.plots[0]
		try:
			times = np.asarray(plot.data[0])
			values = np.asarray(plot.data[1], dtype=float)
			if not len(values):
				return None
			value_range = figure.dataValueRange
			lo = float(value_range.min)
			span = float(value_range.range) or 1.0
			cutoff = float(graph.timeframe.end.timestamp())
			at_or_before = np.nonzero(times <= cutoff + 1.0)[0]
			value = float(values[at_or_before[-1]]) if len(at_or_before) else float(values[-1])
			share = min(1.0, max(0.0, (value - lo) / span))
			point = figure.figureTransform.map(QPointF(1.0, share))
			# The pen sits at the plot's right edge, exactly where the drawn line ends.
			y = point.y()
			try:
				line = plot.graphic.path()
				proxy = figure.parentItem()
				target_x = point.x() - (proxy.pos().x() if proxy is not None else 0.0)
				previous = None
				for index in range(line.elementCount()):
					element = line.elementAt(index)
					if previous is not None and previous[0] <= target_x <= element.x:
						dx = element.x - previous[0]
						ratio = 0.0 if dx == 0 else (target_x - previous[0]) / dx
						y = previous[1] + (element.y - previous[1]) * ratio
						break
					previous = (element.x, element.y)
			except Exception:  # noqa: BLE001 - fall back to the value's own height
				pass
			return point.x(), y, plot, figure
		except Exception:  # noqa: BLE001 - a graph without data has no pen
			return None


def _plotIsStale(plot) -> bool:
	"""Whether the graph's source has gone quiet (the shared stale rule, or the default age)."""
	try:
		container = getattr(plot, 'container', None)
		if container is not None:
			from LevityDash.lib.plugins.dispatcher import _isStale
			if _isStale(container):
				return True
	except Exception:  # noqa: BLE001
		pass
	last = getattr(plot, 'lastUpdate', None)
	if last is None:
		return False
	try:
		return (now() - last) > __import__('datetime').timedelta(minutes=15)
	except Exception:  # noqa: BLE001
		return False
