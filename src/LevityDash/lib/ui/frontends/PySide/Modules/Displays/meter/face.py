"""A meter face with printed scale, bezel and glass — the art of a retro needle meter.

Set on a `realtime.gauge` with `display: {face: cream}` (or a mapping). The whole
dial — paper, printed scale, bezel and glass reflection — is baked into one cached
picture per size, style and range; only the needle (and the value labels) are live
scene items, so a needle meter is a cheap one-picture background and a swinging hand.
The gauge's own arc and ticks are hidden while the face prints the scale.

The palette is fixed art (a cream face is cream under any theme), like the retro
segment materials; `paper`, `ink`, `red` and `metal` can override it if wanted.
"""
from __future__ import annotations

import math
import random
from collections.abc import Mapping
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
	QBrush, QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
	QRadialGradient,
)
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.ticks import formatTick, niceTicks
from .track import ArcTrack

__all__ = ['FACE_STYLES', 'decodeFace', 'encodeFace', 'faceInk', 'GaugeFace']

FACE_DEFAULTS = {
	'style': 'cream',
	'bezel': True,
	'glass': True,
	'mirror': False,
	'logo': True,
	'scale': 'auto',
}

#: The two face materials: warm printed paper with dark ink, or a black panel with pale ink.
FACE_STYLES = {
	'cream': {
		'paper': '#e8ddbf', 'paper-light': '#f4edd9', 'paper-edge': '#c7b78f',
		'ink': '#211d17', 'red': '#b23a24',
		'metal': '#2a241c', 'metal-hi': '#947956', 'metal-lo': '#15100b',
	},
	'black': {
		'paper': '#151412', 'paper-light': '#201e1a', 'paper-edge': '#090807',
		'ink': '#e9e2ce', 'red': '#e04a2e',
		'metal': '#262523', 'metal-hi': '#8c9199', 'metal-lo': '#0d0d0c',
	},
}

_COLOUR_KEYS = ('paper', 'paper-light', 'paper-edge', 'ink', 'red', 'metal', 'metal-hi', 'metal-lo')


def _bool(value, default: bool, name: str) -> bool:
	if value is None:
		return default
	if isinstance(value, str):
		text = value.strip().lower()
		if text in ('true', 'yes', 'on'):
			return True
		if text in ('false', 'no', 'off', 'none'):
			return False
		raise ValueError(f'face {name} is true or false, not {value!r}')
	return bool(value)


def decodeFace(value) -> Optional[dict]:
	"""Read a `face:` setting into a plain mapping, or None when off."""
	if value is None or value is False or (isinstance(value, str) and value.strip().lower() in ('none', 'off', '')):
		return None
	if isinstance(value, str):
		style = value.strip().lower()
		if style not in FACE_STYLES:
			raise ValueError(f'face style is one of {sorted(FACE_STYLES)}, not {value!r}')
		return dict(FACE_DEFAULTS, style=style)
	if not isinstance(value, Mapping):
		raise ValueError(f'face takes a style name or a mapping, not {value!r}')
	allowed = set(FACE_DEFAULTS) | set(_COLOUR_KEYS)
	unknown = set(value) - allowed
	if unknown:
		raise ValueError(f'face has no {sorted(unknown)}; it takes {sorted(allowed)}')
	style = str(value.get('style') or 'cream').strip().lower()
	if style not in FACE_STYLES:
		raise ValueError(f'face style is one of {sorted(FACE_STYLES)}, not {value.get("style")!r}')
	config = dict(FACE_DEFAULTS, style=style)
	for flag in ('bezel', 'glass', 'mirror', 'logo'):
		if flag in value:
			config[flag] = _bool(value[flag], FACE_DEFAULTS[flag], flag)
	scale = str(value.get('scale') or 'auto').strip().lower()
	if scale not in ('auto', 'vu', 'none'):
		raise ValueError(f'face scale is auto, vu or none, not {value.get("scale")!r}')
	config['scale'] = scale
	for key in _COLOUR_KEYS:
		if key in value and value[key] is not None:
			config[key] = str(value[key])
	return config


def encodeFace(value) -> Optional[str | dict]:
	"""The short form a save writes: a style name when nothing else differs, else a mapping."""
	if not value:
		return None
	out = {'style': value['style']}
	for key in ('bezel', 'glass', 'mirror', 'logo'):
		if value.get(key, FACE_DEFAULTS[key]) != FACE_DEFAULTS[key]:
			out[key] = value[key]
	if value.get('scale', 'auto') != 'auto':
		out['scale'] = value['scale']
	for key in _COLOUR_KEYS:
		if key in value:
			out[key] = value[key]
	return out['style'] if len(out) == 1 else out


def _qcolor(value, fallback: str) -> QColor:
	"""A colour value (hex, CSS name or `$theme` token) as a QColor."""
	raw = fallback if value is None else value
	if isinstance(raw, str) and raw.strip().startswith('$'):
		try:
			from LevityDash.lib.ui import Color
			return QColor(Color.decode(raw).QColor)
		except Exception:  # noqa: BLE001 - a theme token that does not resolve falls back
			raw = fallback
	try:
		color = QColor(raw)
		return color if color.isValid() else QColor(fallback)
	except Exception:  # noqa: BLE001
		return QColor(fallback)


def _palette(config: Mapping) -> dict[str, QColor]:
	base = FACE_STYLES.get(config.get('style', 'cream'), FACE_STYLES['cream'])
	return {key: _qcolor(config.get(key), base[key]) for key in _COLOUR_KEYS}


def scaleFraction(config: Optional[Mapping], value: float, lo: float, hi: float) -> float:
	"""Where a value sits along a face's scale, 0..1 (clamped).

	A `vu` face is a real moving-coil VU scale: deflection is linear in voltage, so
	the dB marks crowd at the bottom and open out toward 0 VU. Everything else is
	linear across the range.
	"""
	span = float(hi) - float(lo)
	if not span:
		return 0.0
	if config and config.get('scale') == 'vu':
		try:
			low_v = 10 ** (float(lo) / 20.0)
			high_v = 10 ** (float(hi) / 20.0)
			t = (10 ** (float(value) / 20.0) - low_v) / (high_v - low_v)
			return min(1.0, max(0.0, t))
		except (OverflowError, ZeroDivisionError):
			pass
	return min(1.0, max(0.0, (float(value) - float(lo)) / span))


def faceInk(config: Mapping) -> QColor:
	"""The colour of the printed scale, and the default needle colour, for `config`."""
	return _palette(config)['ink']


#: The VU scale's numbered marks (and its red zone above zero), in the meter's own unit.
VU_MARKS = (-20.0, -10.0, -7.0, -5.0, -3.0, -1.0, 0.0, 1.0, 2.0, 3.0)


def _vuLabel(value: float) -> str:
	if value > 0:
		return f'+{value:g}'
	return f'{value:g}'


class GaugeFace(QGraphicsItem):
	"""The baked dial art behind the needle: face, printed scale, bezel and glass.

	One cached QImage per (radius, pixel ratio, style, range, angles); `paint` is one
	blit. It lives in the gauge's own coordinates around the pivot, like `GaugeArc`.
	"""

	def __init__(self, gauge):
		super().__init__(gauge)
		self.gauge = gauge
		self.config: Optional[dict] = None
		self.stale: bool = False
		self._R = 0.0
		self._key = None
		self._image: Optional[QImage] = None
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.setZValue(-2000)
		self.setVisible(False)

	@staticmethod
	def _art(R: float) -> tuple[QPointF, float]:
		"""Where the round face sits relative to the pivot, and its outer radius.

		A top-arc dial's pivot is low in its box (the arc is centred, not the circle),
		so a face centred on the pivot would hang out of the panel. Centre it above the
		pivot, sized to hold the printed scale and leave a small lip below the hub.
		"""
		return QPointF(0, -0.44 * R), 0.72 * R

	def close(self):
		self.setVisible(False)
		self.config = None
		self._image = None
		self._key = None

	def refresh(self):
		if not self.config:
			self.close()
			return
		R = max(float(self.gauge.radius), 1.0)
		if abs(R - self._R) > 0.01:
			self.prepareGeometryChange()
			self._R = R
			self._key = None
		self.setPos(self.gauge.center)
		self.setVisible(True)
		self.update()

	def boundingRect(self) -> QRectF:
		R = self._R or max(float(self.gauge.radius), 1.0)
		center, radius = self._art(R)
		return QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius)

	def paint(self, painter: QPainter, option, widget=None):
		if not self.config:
			return
		R = self._R or max(float(self.gauge.radius), 1.0)
		image = self._picture(painter, R)
		if image is None:
			return
		center, radius = self._art(R)
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		painter.drawImage(QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius), image)
		painter.restore()

	def _picture(self, painter: QPainter, R: float) -> Optional[QImage]:
		gauge = self.gauge
		dpr = float(painter.device().devicePixelRatioF()) if painter.device() is not None else 1.0
		palette = _palette(self.config)
		range_ = gauge._range
		lo = float(range_.rounded_min)
		hi = float(range_.rounded_max)
		angles = (float(gauge.startAngle), float(gauge.endAngle))
		key = (
			round(R, 2), round(dpr, 3), tuple(sorted(self.config.items())), bool(self.stale),
			lo, hi, angles, tuple((k, v.name()) for k, v in palette.items()),
		)
		if key == self._key and self._image is not None:
			return self._image
		center, radius = self._art(R)
		size = max(2, int(round(2 * radius * dpr)))
		image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
		image.setDevicePixelRatio(dpr)
		image.fill(Qt.GlobalColor.transparent)
		p = QPainter(image)
		p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing | QPainter.RenderHint.SmoothPixmapTransform)
		p.translate(size / (2.0 * dpr), size / (2.0 * dpr))
		try:
			_paintFace(p, R, self.config, palette, gauge, lo, hi, angles, pivot=QPointF(0, -center.y()), lamp_on=not self.stale)
		finally:
			p.end()
		self._key = key
		self._image = image
		return image


def _point(radius: float, angle: float, origin: Optional[QPointF] = None) -> QPointF:
	"""A point at a dial angle (0 is up, clockwise positive) and radius from the pivot."""
	theta = math.radians(angle - 90)
	point = QPointF(radius * math.cos(theta), radius * math.sin(theta))
	if origin is not None:
		point += origin
	return point


def _scaleAngle(config: Mapping, gauge, value: float, lo: float, hi: float, angles: tuple[float, float]) -> float:
	start, end = angles
	return start + scaleFraction(config, value, lo, hi) * (end - start)


def _paintFace(p: QPainter, R: float, config: Mapping, palette: Mapping[str, QColor], gauge, lo: float, hi: float, angles: tuple[float, float], pivot: QPointF, lamp_on: bool = True):
	# Local origin is the centre of the round face; the pivot (needle hub) sits below it.
	r_outer = R * 0.705
	r_face = R * 0.645

	# --- the bezel ring, behind the face ---
	if config.get('bezel', True):
		ring = QPainterPath()
		ring.setFillRule(Qt.FillRule.OddEvenFill)
		ring.addEllipse(QPointF(0, 0), r_outer, r_outer)
		ring.addEllipse(QPointF(0, 0), r_face, r_face)
		metal = palette['metal']
		metal_hi = palette['metal-hi']
		metal_lo = palette['metal-lo']
		grad = QLinearGradient(-r_outer, -r_outer, r_outer, r_outer)
		grad.setColorAt(0.0, metal_hi)
		grad.setColorAt(0.22, metal)
		grad.setColorAt(0.48, metal_lo)
		grad.setColorAt(0.72, metal)
		grad.setColorAt(0.9, metal_hi)
		grad.setColorAt(1.0, metal)
		p.fillPath(ring, QBrush(grad))
		# A soft bright line on the top-left of the rim and a dark one opposite.
		for start, end, colour, alpha in ((-150, -35, '#ffffff', 95), (40, 130, '#000000', 80)):
			path = ArcTrack(QRectF(-(r_face + r_outer) / 2, -(r_face + r_outer) / 2, r_face + r_outer, r_face + r_outer), start, end).subPath(0, 1)
			c = QColor(colour)
			c.setAlpha(alpha)
			p.setPen(QPen(c, max(0.8, R * 0.018), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
			p.setBrush(Qt.BrushStyle.NoBrush)
			p.drawPath(path)
		# The lip where the glass meets the bezel.
		p.setPen(QPen(QColor(0, 0, 0, 90), max(1.0, R * 0.012)))
		p.setBrush(Qt.BrushStyle.NoBrush)
		p.drawEllipse(QPointF(0, 0), r_face - R * 0.004, r_face - R * 0.004)

	# --- the face disc: paper, print texture and vignette ---
	face_path = QPainterPath()
	face_path.addEllipse(QPointF(0, 0), r_face, r_face)
	paper = palette['paper']
	paper_light = palette['paper-light']
	paper_edge = palette['paper-edge']
	grad = QRadialGradient(QPointF(-r_face * 0.22, -r_face * 0.30), r_face * 1.45)
	grad.setColorAt(0.0, paper_light)
	grad.setColorAt(0.55, paper)
	grad.setColorAt(1.0, paper_edge)
	p.fillPath(face_path, QBrush(grad))

	# A faint print/paper grain: deterministic specks so renders and tests agree.
	p.save()
	p.setClipPath(face_path)
	rng = random.Random(7400 + int(lo * 17) + int(hi * 7))
	grain = QColor(palette['ink'])
	dot_count = max(24, int(r_face / 7))
	for _ in range(dot_count):
		angle = rng.uniform(0, 2 * math.pi)
		rad = r_face * math.sqrt(rng.random())
		x, y = rad * math.cos(angle), rad * math.sin(angle)
		grain.setAlpha(rng.randint(5, 22))
		p.setPen(Qt.PenStyle.NoPen)
		p.setBrush(grain)
		p.drawEllipse(QPointF(x, y), r_face * rng.uniform(0.002, 0.006), r_face * rng.uniform(0.002, 0.006))
	# Vignette from the rim inward.
	vignette = QRadialGradient(QPointF(0, 0), r_face)
	vignette.setColorAt(0.0, QColor(0, 0, 0, 0))
	vignette.setColorAt(0.72, QColor(0, 0, 0, 0))
	vignette.setColorAt(1.0, QColor(0, 0, 0, 52))
	p.setPen(Qt.PenStyle.NoPen)
	p.setBrush(vignette)
	p.drawEllipse(QPointF(0, 0), r_face, r_face)
	p.restore()

	# --- the printed scale (around the pivot) ---
	_drawScale(p, R, r_face, config, palette, gauge, lo, hi, angles, pivot)

	# --- the optional mirror strip (panel meters) ---
	if config.get('mirror', False):
		_drawMirror(p, R, r_face, palette, angles, pivot)

	# --- glass reflection, clipped to the face so it never crosses the bezel ---
	if config.get('glass', True):
		_drawGlass(p, R, r_face, palette, dark=config.get('style') == 'black')

	# The small pilot lamp in the blank lower corner: glowing when live, dark when stale.
	_drawLamp(p, R, r_face, palette, lamp_on)

	# A dark inner edge over the face's rim gives the glass some depth.
	p.setBrush(Qt.BrushStyle.NoBrush)
	p.setPen(QPen(QColor(0, 0, 0, 46), max(1.0, R * 0.015)))
	p.drawEllipse(QPointF(0, 0), r_face - R * 0.007, r_face - R * 0.007)


def _drawScale(p: QPainter, R: float, r_face: float, config: Mapping, palette: Mapping[str, QColor], gauge, lo: float, hi: float, angles: tuple[float, float], pivot: QPointF):
	mode = config.get('scale', 'auto')
	if mode == 'none' or hi <= lo:
		return
	ink = palette['ink']
	red = palette['red']
	r_scale = R * 0.76
	r_label = r_scale - R * 0.17
	base_width = max(1.0, R * 0.012)
	tick_major = max(1.5, R * 0.010)
	tick_minor = max(1.0, R * 0.005)
	font_px = max(8.0, R * 0.095)

	font = QFont('Roboto Condensed')
	font.setPixelSize(max(1, int(round(font_px))))
	font.setBold(True)

	# At a room-sized dial the full scale would be a grey mush: print only the marks
	# that still read across the room, keep the ticks, and open the type a little.
	room = R < 84
	if mode == 'vu':
		vu_marks = VU_MARKS if not room else (-20.0, -10.0, -5.0, 0.0, 3.0)
		major_values = [v for v in vu_marks if lo - 1e-9 <= v <= hi + 1e-9]
		step = 1.0
		minor_values = []
		v = math.ceil(min(lo, major_values[0] if major_values else lo) - 1e-9)
		while v <= max(hi, major_values[-1] if major_values else hi) + 1e-9:
			minor_values.append(float(v))
			v += step
		red_from = 0.0
		labels = {value: _vuLabel(value) for value in major_values}
		red_labels = {value for value in major_values if value > 0}
	else:
		major_values = niceTicks(lo, hi, 3 if room else 5)
		labels = {value: formatTick(value, None) for value in major_values}
		step = (major_values[1] - major_values[0]) if len(major_values) > 1 else 0.0
		minor_values = []
		if step > 0:
			sub = step / (3.0 if room else 5.0)
			count = int(round((major_values[-1] - major_values[0]) / sub))
			minor_values = [round(major_values[0] + i * sub, 10) for i in range(count + 1)]
		red_from = None
		red_labels = set()

	start, end = angles
	track = ArcTrack(QRectF(pivot.x() - r_scale, pivot.y() - r_scale, 2 * r_scale, 2 * r_scale), start, end)
	p.setBrush(Qt.BrushStyle.NoBrush)
	p.setPen(QPen(ink, base_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
	p.drawPath(track.subPath(0, 1))

	# Red zone arc above zero (VU).
	if red_from is not None and hi > red_from:
		t0 = scaleFraction(config, red_from, lo, hi)
		t1 = scaleFraction(config, hi, lo, hi)
		if t1 > t0:
			red_path = track.subPath(t0, t1)
			p.setPen(QPen(red, max(1.0, R * 0.018), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
			p.drawPath(red_path)

	for value in minor_values:
		if any(abs(value - major) < 1e-6 for major in major_values):
			continue
		if not lo - 1e-9 <= value <= hi + 1e-9:
			continue
		angle = _scaleAngle(config, gauge, value, lo, hi, angles)
		p0 = _point(r_scale - r_face * 0.055, angle, pivot)
		p1 = _point(r_scale, angle, pivot)
		p.setPen(QPen(ink, tick_minor, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
		p.drawLine(p0, p1)

	p.setFont(font)
	metrics = QFontMetricsF(font)
	for value in major_values:
		if not lo - 1e-9 <= value <= hi + 1e-9:
			continue
		angle = _scaleAngle(config, gauge, value, lo, hi, angles)
		p0 = _point(r_scale - r_face * 0.12, angle, pivot)
		p1 = _point(r_scale, angle, pivot)
		colour = red if value in red_labels else ink
		p.setPen(QPen(colour, tick_major, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
		p.drawLine(p0, p1)
		text = labels.get(value, '')
		if not text:
			continue
		pos = _point(r_label, angle, pivot)
		width = metrics.horizontalAdvance(text) + 4
		height = metrics.height() + 2
		p.setPen(QPen(colour))
		p.drawText(QRectF(pos.x() - width / 2, pos.y() - height / 2, width, height), int(Qt.AlignmentFlag.AlignCenter), text)


def _drawMirror(p: QPainter, R: float, r_face: float, palette: Mapping[str, QColor], angles: tuple[float, float], pivot: QPointF):
	"""A thin reflective band under the scale, the panel meter's anti-parallax mirror."""
	radius = R * 0.655
	start, end = angles
	track = ArcTrack(QRectF(pivot.x() - radius, pivot.y() - radius, 2 * radius, 2 * radius), start + 6, end - 6)
	path = track.subPath(0, 1)
	grad = QLinearGradient(pivot.x() - radius, pivot.y(), pivot.x() + radius, pivot.y())
	light = QColor('#ffffff')
	mid = QColor('#8d9398')
	dark = QColor('#3d4246')
	grad.setColorAt(0.0, dark)
	grad.setColorAt(0.26, light)
	grad.setColorAt(0.44, mid)
	grad.setColorAt(0.58, light)
	grad.setColorAt(0.72, mid)
	grad.setColorAt(1.0, dark)
	pen = QPen(QBrush(grad), max(1.6, R * 0.034), Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap)
	p.setPen(pen)
	p.setBrush(Qt.BrushStyle.NoBrush)
	p.setOpacity(p.opacity() * 0.80)
	p.drawPath(path)
	p.setOpacity(1.0)


def _drawGlass(p: QPainter, R: float, r_face: float, palette: Mapping[str, QColor], dark: bool):
	face_path = QPainterPath()
	face_path.addEllipse(QPointF(0, 0), r_face, r_face)
	p.save()
	p.setClipPath(face_path)
	strength = 0.26 if dark else 0.24

	# A broad soft bank of reflection from the upper left.
	p.save()
	p.translate(-r_face * 0.22, -r_face * 0.44)
	p.rotate(-32)
	grad = QLinearGradient(-r_face * 1.3, 0, r_face * 1.3, 0)
	grad.setColorAt(0.0, QColor(255, 255, 255, 0))
	grad.setColorAt(0.35, QColor(255, 255, 255, int(255 * strength * 0.35)))
	grad.setColorAt(0.52, QColor(255, 255, 255, int(255 * strength)))
	grad.setColorAt(0.68, QColor(255, 255, 255, int(255 * strength * 0.25)))
	grad.setColorAt(1.0, QColor(255, 255, 255, 0))
	p.setPen(Qt.PenStyle.NoPen)
	p.setBrush(QBrush(grad))
	p.drawRoundedRect(QRectF(-r_face * 1.25, -r_face * 0.075, r_face * 2.5, r_face * 0.15), r_face * 0.075, r_face * 0.075)
	p.restore()

	# A thin sharp streak above it.
	p.save()
	p.translate(-r_face * 0.30, -r_face * 0.57)
	p.rotate(-32)
	streak = QLinearGradient(-r_face * 0.6, 0, r_face * 0.6, 0)
	streak.setColorAt(0.0, QColor(255, 255, 255, 0))
	streak.setColorAt(0.5, QColor(255, 255, 255, int(255 * strength * 1.1)))
	streak.setColorAt(1.0, QColor(255, 255, 255, 0))
	p.setPen(Qt.PenStyle.NoPen)
	p.setBrush(QBrush(streak))
	p.drawRoundedRect(QRectF(-r_face * 0.55, 0, r_face * 1.1, r_face * 0.045), r_face * 0.02, r_face * 0.02)
	p.restore()

	# The faint bottom-right bounce.
	p.save()
	p.translate(r_face * 0.28, r_face * 0.42)
	p.rotate(-32)
	bounce = QLinearGradient(-r_face * 0.5, 0, r_face * 0.5, 0)
	bounce.setColorAt(0.0, QColor(255, 255, 255, 0))
	bounce.setColorAt(0.5, QColor(255, 255, 255, int(255 * strength * 0.22)))
	bounce.setColorAt(1.0, QColor(255, 255, 255, 0))
	p.setPen(Qt.PenStyle.NoPen)
	p.setBrush(QBrush(bounce))
	p.drawRoundedRect(QRectF(-r_face * 0.45, 0, r_face * 0.9, r_face * 0.10), r_face * 0.05, r_face * 0.05)
	p.restore()
	p.restore()


def _drawLamp(p: QPainter, R: float, r_face: float, palette: Mapping[str, QColor], on: bool):
	"""A small jewel lamp low on the face: lit while live, dark on stale."""
	center = QPointF(-0.30 * R, 0.48 * R)
	bezel_r = R * 0.052
	lens_r = R * 0.034
	if on:
		# A warm halo behind the lens, spilling onto the paper a little.
		halo = QRadialGradient(center, R * 0.18)
		halo.setColorAt(0.0, QColor(255, 185, 95, 120))
		halo.setColorAt(0.45, QColor(255, 160, 60, 55))
		halo.setColorAt(1.0, QColor(255, 150, 50, 0))
		p.setPen(Qt.PenStyle.NoPen)
		p.setBrush(QBrush(halo))
		p.drawEllipse(center, R * 0.18, R * 0.18)
	# Brass bezel ring.
	metal = QLinearGradient(center.x() - bezel_r, center.y() - bezel_r, center.x() + bezel_r, center.y() + bezel_r)
	metal.setColorAt(0.0, palette['metal-hi'])
	metal.setColorAt(0.45, palette['metal'])
	metal.setColorAt(1.0, palette['metal-lo'])
	p.setPen(Qt.PenStyle.NoPen)
	p.setBrush(QBrush(metal))
	p.drawEllipse(center, bezel_r, bezel_r)
	# The lens.
	if on:
		lens = QRadialGradient(QPointF(center.x() - lens_r * 0.28, center.y() - lens_r * 0.30), lens_r * 1.25)
		lens.setColorAt(0.0, QColor('#fff6d8'))
		lens.setColorAt(0.35, QColor('#ffd070'))
		lens.setColorAt(0.75, QColor('#ff9a3d'))
		lens.setColorAt(1.0, QColor('#b3521d'))
		p.setBrush(QBrush(lens))
	else:
		lens = QRadialGradient(QPointF(center.x() - lens_r * 0.3, center.y() - lens_r * 0.3), lens_r * 1.3)
		lens.setColorAt(0.0, QColor('#5c5146'))
		lens.setColorAt(0.6, QColor('#342b22'))
		lens.setColorAt(1.0, QColor('#1c1611'))
		p.setBrush(QBrush(lens))
	p.drawEllipse(center, lens_r, lens_r)
	# A little specular tick.
	glint = QColor(255, 255, 255, 190 if on else 80)
	p.setBrush(glint)
	p.drawEllipse(QPointF(center.x() - lens_r * 0.32, center.y() - lens_r * 0.36), lens_r * 0.28, lens_r * 0.22)
