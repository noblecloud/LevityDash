"""`type: marks`: a reading drawn as fine lines and dots, so the drawing is the data.

Eleven styles, each a small picture of one thing. All are drawn with one hairline weight, round caps, and a single
accent that marks "now" or "look here" at most once. Every size is a share of the item's own rectangle, so a mark
reads the same on a phone, a wall panel and a 5K render; only the hairline weight is a stroke width.

```yaml
- type: marks
  style: rules                   # rules | dots | hairs | waves | ticks | ranges | ring | compass | line | bars | moon
  key: environment.temperature.temperature
  color: $text                   # the ink
  accent: $accent                # now / look here
  track: auto                    # empty dots, unlit hairs: a colour, or auto for the ink at low strength
  weight: 1.3px                  # the hairline
  labels: true                   # the tiny captions (hours, ends, days)
  animate: false                 # lines grow in once; the sun pulses, rain falls, the waves drift
```

- `rules`: one horizontal line per hour for the next `hours` (24), row `i` is `at(key, ih)`. A line is as long as
  its value sits between `lo` and `hi` (default: the range of the rows). The first row (now) is the accent.
- `dots`: `hours` (12) columns of `rows` (9) dots. Column `i` is filled from the bottom by `at(key, ih)` as a share
  of `max` (default: the tallest column). The tallest column's top dot is the accent and, with `animate`, a drop
  falls onto it. Empty places are tiny and faint.
- `hairs`: daylight. A dotted arc from `sunrise` to `sunset` (keys holding a time), a hairline from the baseline up
  to the arc every few pixels, bright up to now and dim after, the accent sun riding the arc.
- `waves`: `rows` (9) wavy lines with slow drift, the line at `key` between `lo` and `hi` (0 to 100) in the accent.
- `ticks`: a scale `lo` to `hi` with a tick every `step` (1); ticks inside `band: [a, b]` are taller, the value
  of `key` is one long accent tick, and the ends are labelled.
- `ranges`: `days` (7) columns. Each is a hairline from `low` to `high` (keys; day `N` is `at(key, Nd)`), a filled
  dot at the top and a hollow one at the bottom, the numbers above and below, today's line in the accent and, from the
  `rain` key, a row of up to five small dots underneath (the week's wettest day fills all five unless `rain-max` says).

- `ring`: `rows` (60) ticks round a circle from the top, lit up to `key` between `lo` and `hi` (0 to 100); the last lit
  tick is the accent.
- `compass`: the same circle for a bearing in `key`: longer ticks every 45 degrees, the accent where it points.
- `line`: `key` as one smooth line over `hours` (24), starting `offset` hours from now (-24 is the day that has gone);
  a dotted rule marks the level it is at now and the accent dot rides the line at now.
- `bars`: the same window as `rows` round bars (default one an hour), each the mean of its share of the hours; the bar
  that holds now is the accent.
- `moon`: tonight's moon as a halftone: big dots where the sun reaches, pinpricks where it does not. Needs no key.

A value that is missing leaves its place empty; nothing is invented, and nothing raises.
"""
import math
import time
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Sequence

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.plugins.expressions import Expression, ExpressionError
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.colors import Color, theme
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.utils.shared import now as localNow
from LevityDash.lib.valuesource import openValueSource
from qolkit import Unset

__all__ = ['Marks', 'STYLES']

log = LevityPluginLog.getChild('Marks')

STYLES = ('rules', 'dots', 'hairs', 'waves', 'ticks', 'ranges', 'ring', 'compass', 'line', 'bars', 'moon')
#: Styles that move when `animate` is on, and so keep a frame timer.
_MOVING = {'dots', 'hairs', 'waves'}
#: Styles that read a whole series, not single values.
_SERIES = {'line', 'bars'}


# Section: values

def number(value) -> Optional[float]:
	"""A float from whatever a key holds (a measurement, a number), or None."""
	if value is None or value is Unset:
		return None
	try:
		result = float(value)
	except (TypeError, ValueError):
		return None
	if getattr(value, 'unit_symbol', None) == '%':
		result *= 100  # a percentage measurement is stored as a share: 83% is 0.83
	return None if math.isnan(result) else result


def seconds(value) -> Optional[float]:
	"""A moment as epoch seconds: a datetime, or a number of epoch seconds."""
	if value is None or value is Unset:
		return None
	if isinstance(value, datetime):
		return value.timestamp()
	if hasattr(value, 'timestamp'):
		try:
			return float(value.timestamp())
		except (TypeError, ValueError):
			return None
	result = number(value)
	return result if result is not None and result > 1e8 else None


def _oneOf(name: str, value, allowed: Sequence):
	if value not in allowed:
		raise ValueError(f'{name} is one of {", ".join(map(str, allowed))}, not {value!r}')
	return value


def _expression(name: str, value) -> Optional[str]:
	if value is None or str(value).strip() == '':
		return None
	text = str(value).strip()
	try:
		Expression.parse(text)
	except ExpressionError as error:
		raise ValueError(f'{name}: {error}') from None
	return text


def _count(name: str, low: int, high: int):
	def decode(value) -> int:
		return max(low, min(high, int(value)))
	return decode


def _optionalNumber(value) -> Optional[float]:
	return None if value is None else float(value)


def _size(value) -> float:
	"""A hairline weight: 1.3 or '1.3px'."""
	text = str(value).strip().lower()
	if text in ('', '{}', 'none'):
		return 1.3
	if text.endswith('px'):
		text = text[:-2]
	weight = float(text)
	if not 0.1 <= weight <= 20:
		raise ValueError(f'weight is a hairline between 0.1px and 20px, not {value!r}')
	return weight


def _color(value) -> Optional[str]:
	if value is None or str(value).strip().lower() in ('', 'auto', 'none'):
		return None
	Color.decode(str(value))  # says why a bad colour is bad
	return str(value)


def _band(value) -> Optional[tuple]:
	if value is None:
		return None
	low, high = (float(v) for v in value)
	return (min(low, high), max(low, high))


def _flag(value) -> bool:
	return bool(value)


def resolve(spec: Optional[str], fallback: QColor) -> QColor:
	"""A colour setting against the active theme, now (so a theme change follows)."""
	if spec is None:
		return QColor(fallback)
	try:
		return QColor(Color.decode(spec).QColor)
	except Exception:  # noqa: BLE001 - a bad colour must not stop a paint
		return QColor(fallback)


# Section: drawing

class Ink:
	"""What the drawings share: the painter, the colours, the hairline and the animation clock."""

	def __init__(self, painter: QPainter, rect: QRectF, text: QColor, accent: QColor, track: Optional[QColor],
	             family: str, weight: float = 1.3, labels: bool = True, grow: float = 1.0, phase: float = 0.0, pulse: float = 0.0,
	             animated: bool = False):
		self.p = painter
		self.rect = rect
		self.text = text
		self.accent = accent
		self.track = track
		self.family = family
		self.weight = weight
		self.labels = labels
		self.grow = grow          # 0..1, the entrance
		self.phase = phase        # radians, the waves' drift
		self.pulse = pulse        # 0..1, repeating
		self.animated = animated

	def dim(self, alpha: float) -> QColor:
		color = QColor(self.text)
		color.setAlphaF(max(0.0, min(1.0, alpha * self.text.alphaF())))
		return color

	def empty(self, alpha: float) -> QColor:
		"""What is not there yet: the track colour when there is one, else the ink, faint."""
		if self.track is None:
			return self.dim(alpha)
		return QColor(self.track)

	@property
	def pad(self) -> float:
		return max(min(self.rect.width(), self.rect.height()) * 0.045, self.weight * 2.5)

	def pen(self, color: QColor, weight: Optional[float] = None) -> QPen:
		pen = QPen(color, (weight or self.weight))
		pen.setCapStyle(Qt.PenCapStyle.RoundCap)
		pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
		return pen

	def line(self, x1: float, y1: float, x2: float, y2: float, color: QColor, weight: Optional[float] = None):
		self.p.setPen(self.pen(color, weight))
		self.p.drawLine(QPointF(x1, y1), QPointF(x2, y2))

	def dot(self, x: float, y: float, r: float, color: QColor):
		self.p.setPen(Qt.PenStyle.NoPen)
		self.p.setBrush(color)
		self.p.drawEllipse(QPointF(x, y), r, r)

	def ring(self, x: float, y: float, r: float, color: QColor, weight: Optional[float] = None):
		self.p.setPen(self.pen(color, weight))
		self.p.setBrush(Qt.BrushStyle.NoBrush)
		self.p.drawEllipse(QPointF(x, y), r, r)

	def pulseRing(self, x: float, y: float, r: float):
		"""The now marker's ripple: a ring that grows out of the dot and fades."""
		if not self.animated:
			return
		color = QColor(self.accent)
		color.setAlphaF(0.55 * (1 - self.pulse) * self.accent.alphaF())
		self.p.setPen(Qt.PenStyle.NoPen)
		self.p.setBrush(color)
		self.p.drawEllipse(QPointF(x, y), r * (1 + 1.1 * self.pulse), r * (1 + 1.1 * self.pulse))

	def text_(self, s: str, x: float, y: float, px: float, color: QColor, anchor: str = 'c', medium: bool = False):
		"""A caption with its baseline at `y`, anchored `l`, `c` or `r` at `x`. `medium` is a number: set tighter."""
		if px < 4:
			return
		font = QFont(self.family)
		font.setPixelSize(max(1, round(px)))
		font.setWeight(QFont.Weight.Medium)
		font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, (-0.035 if medium else 0.005) * px)
		metrics = QFontMetricsF(font)
		width = metrics.horizontalAdvance(s)
		left = x - (width if anchor == 'r' else width / 2 if anchor == 'c' else 0)
		self.p.setFont(font)
		self.p.setPen(color)
		self.p.drawText(QPointF(left, y), s)


def stagger(grow: float, i: int, n: int, spread: float = 0.55) -> float:
	"""Progress 0..1 of the i-th of n marks when the whole grows from 0 to 1, each starting a little after the last."""
	start = spread * i / max(n - 1, 1)
	return max(0.0, min(1.0, (grow - start) / (1 - spread)))


def _hour(i: int, now: datetime) -> str:
	h = (now.hour + i) % 24
	return f'{h % 12 or 12} {"pm" if h >= 12 else "am"}'


def _clock(moment: float) -> str:
	t = datetime.fromtimestamp(moment).astimezone()
	return f'{t.hour % 12 or 12}:{t.minute:02d}'


def drawRules(ink: Ink, values: Sequence[Optional[float]], lo: Optional[float] = None, hi: Optional[float] = None, hours: int = 24):
	"""A line per hour, as long as its value; the first (now) in the accent."""
	r, pad = ink.rect, ink.pad
	n = len(values)
	have = [v for v in values if v is not None]
	if have:
		low = min(have) if lo is None else lo
		high = max(have) if hi is None else hi
		if lo is None:
			low -= (high - low) * 0.12 or 1
	else:
		low, high = 0.0, 1.0
	span = (high - low) or 1.0
	fs = min(r.width() * 0.07, r.height() * 0.12)
	x0 = r.left() + pad
	room = r.width() - 2 * pad - (3.4 * fs if ink.labels else 0)
	top, bottom = r.top() + pad, r.bottom() - pad
	for i, v in enumerate(values):
		y = top + (bottom - top) * i / max(n - 1, 1)
		g = stagger(ink.grow, i, n)
		now = i == 0
		if v is None:
			ink.dot(x0, y, ink.weight * 0.6, ink.empty(0.3))
			continue
		length = room * (0.1 + 0.9 * max(0.0, min(1.0, (v - low) / span))) * g
		ink.line(x0, y, x0 + max(length, 0.01), y, ink.accent if now else ink.dim(0.9), ink.weight * (1.55 if now else 1.0))
	if ink.labels:
		muted = ink.dim(0.55)
		xr = r.right() - pad
		ink.text_('now', xr, top + fs * 0.35, fs, muted, 'r')
		ink.text_(f'+{hours} h', xr, bottom + fs * 0.35, fs, muted, 'r')


def drawDots(ink: Ink, values: Sequence[Optional[float]], rows: int = 9, top: Optional[float] = None, now: Optional[datetime] = None):
	"""Columns of dots filled from the bottom; the tallest column's top dot in the accent, with a drop falling onto it."""
	r, pad = ink.rect, ink.pad
	n = len(values)
	have = [v for v in values if v is not None and v > 0]
	scale = top if top else (max(have) if have else 1.0)
	fs = min(r.width() * 0.07, r.height() * 0.12)
	labelH = fs * 1.7 if ink.labels else 0.0
	x0, x1 = r.left() + pad + pad * 0.5, r.right() - pad - pad * 0.5
	y1, y0 = r.bottom() - pad - labelH, r.top() + pad
	dx = (x1 - x0) / max(n - 1, 1)
	dy = (y1 - y0) / max(rows - 1, 1)
	cell = min(dx, dy)
	full, tip, hole = cell * 0.32, cell * 0.45, max(cell * 0.12, ink.weight * 0.4)
	tallest = max(range(n), key=lambda i: (values[i] or 0)) if have else None
	for i, v in enumerate(values):
		x = x0 + dx * i
		filled = 0
		if v is not None and v > 0:
			filled = max(1, min(rows, round(v / scale * rows)))
		g = stagger(ink.grow, i, n)
		for k in range(rows):
			y = y1 - dy * k
			if k < filled:
				isTip = i == tallest and k == filled - 1
				ink.dot(x, y, (tip if isTip else full) * (0.3 + 0.7 * g), ink.accent if isTip else ink.dim(g))
			else:
				ink.dot(x, y, hole, ink.empty(0.28))
	if tallest is not None:
		filled = max(1, min(rows, round(values[tallest] / scale * rows)))
		if filled < rows:
			x = x0 + dx * tallest
			rest = y1 - dy * filled
			if ink.animated:
				fall = ink.pulse
				y = rest - dy * 1.7 * (1 - fall)
				color = QColor(ink.accent)
				color.setAlphaF(math.sin(math.pi * fall) * ink.accent.alphaF())
				ink.dot(x, y, tip * 0.8, color)
			else:
				ink.dot(x, rest, full, ink.accent)
	if ink.labels:
		now = now or localNow()
		step = max(1, round(n / 4))
		for i in range(0, n, step):
			ink.text_(_hour(i, now), x0 + dx * i, r.bottom() - pad, fs, ink.dim(0.55), 'c')


def arcPoint(x0: float, x1: float, base: float, amp: float, t: float) -> QPointF:
	return QPointF(x0 + (x1 - x0) * t, base - math.sin(math.pi * t) * amp)


def drawHairs(ink: Ink, rise: Optional[float], sunset: Optional[float], at: Optional[float] = None):
	"""Daylight: a dotted arc, hairlines under it bright until `at`, the sun on the arc. Times are epoch seconds."""
	r, pad = ink.rect, ink.pad
	known = rise is not None and sunset is not None and sunset > rise
	if at is None:
		at = datetime.now().timestamp()
	fs = min(r.width() * 0.07, r.height() * 0.13)
	dotR = max(ink.weight * 2.4, min(r.width(), r.height()) * 0.045)
	labelH = fs * 1.8 if ink.labels else 0.0
	x0, x1 = r.left() + pad + dotR, r.right() - pad - dotR
	base = r.bottom() - pad - labelH
	amp = base - (r.top() + pad + dotR * 1.6)
	width = x1 - x0
	step = max(ink.weight * 2.4, width * 0.018)
	n = max(8, int(width / step))
	gap = ink.weight * 2.6
	for i in range(1, n):
		t = i / n
		p = arcPoint(x0, x1, base, amp, t)
		if p.y() + gap >= base - ink.weight:
			continue
		lit = known and rise + (sunset - rise) * t <= at
		g = stagger(ink.grow, i, n, 0.6)
		ink.line(p.x(), base, p.x(), base - (base - p.y() - gap) * g, ink.dim(1.0) if lit else ink.empty(0.2), ink.weight * 0.8)
	path = QPainterPath()
	for i in range(0, 61):
		p = arcPoint(x0, x1, base, amp, i / 60)
		path.moveTo(p) if i == 0 else path.lineTo(p)
	pen = ink.pen(ink.dim(0.9 * ink.grow), ink.weight)
	pen.setDashPattern([0.01, max(3.0, 4.5 * ink.weight / ink.weight)])
	pen.setDashPattern([0.01, 4.6])
	ink.p.setPen(pen)
	ink.p.setBrush(Qt.BrushStyle.NoBrush)
	ink.p.drawPath(path)
	ink.line(x0 - dotR * 1.4, base, x1 + dotR * 1.4, base, ink.dim(0.5), ink.weight * 0.8)
	if known and rise < at < sunset:
		t = (at - rise) / (sunset - rise)
		p = arcPoint(x0, x1, base, amp, t)
		ink.dot(p.x(), p.y(), dotR, ink.accent)
		ink.pulseRing(p.x(), p.y(), dotR)
	if ink.labels and known:
		ink.text_(_clock(rise), x0, r.bottom() - pad, fs, ink.dim(0.55), 'c')
		ink.text_(_clock(sunset), x1, r.bottom() - pad, fs, ink.dim(0.55), 'c')


def drawWaves(ink: Ink, value: Optional[float], rows: int = 9, lo: float = 0.0, hi: float = 100.0):
	"""Wavy lines with a slow drift; the one at `value` between `lo` and `hi` is the accent."""
	r, pad = ink.rect, ink.pad
	height = r.height() - 2 * pad
	spacing = height / (rows - 1 + 2 * 1.35)
	amp = spacing * 1.35
	x0, x1 = r.left() + pad, r.right() - pad
	y0 = r.top() + pad + amp
	hot = None
	if value is not None and hi != lo:
		hot = round(max(0.0, min(1.0, (value - lo) / (hi - lo))) * (rows - 1))
	points = 72
	order = [k for k in range(rows) if k != (rows - 1 - hot if hot is not None else -1)]
	if hot is not None:
		order.append(rows - 1 - hot)
	for k in order:
		base = y0 + spacing * k
		isHot = hot is not None and k == rows - 1 - hot
		path = QPainterPath()
		for i in range(points + 1):
			t = i / points
			env = math.sin(math.pi * t)
			wobble = (math.sin(t * 9 + k * 1.3 + ink.phase) + 0.6 * math.sin(t * 23 + k * 2.1 + ink.phase * 1.6)) / 1.6
			p = QPointF(x0 + (x1 - x0) * t, base - env * amp * wobble)
			path.moveTo(p) if i == 0 else path.lineTo(p)
		g = stagger(ink.grow, k, rows, 0.5)
		color = ink.accent if isHot else ink.dim(0.9)
		color.setAlphaF(color.alphaF() * g)
		ink.p.setPen(ink.pen(color, ink.weight * (1.4 if isHot else 1.0)))
		ink.p.setBrush(Qt.BrushStyle.NoBrush)
		ink.p.drawPath(path)


def drawTicks(ink: Ink, value: Optional[float], lo: float, hi: float, band: Optional[tuple] = None, step: float = 1.0):
	"""A scale one tick per `step`, taller inside the band, the value one long accent tick, the ends labelled."""
	r, pad = ink.rect, ink.pad
	if hi <= lo:
		return
	fs = min(r.height() * 0.17, r.width() * 0.12)
	x0, x1 = r.left() + pad, r.right() - pad
	tall = (r.height() - 2 * pad - (fs * 1.7 if ink.labels else 0)) / 2   # half the accent tick
	cy = r.top() + pad + tall
	count = int(round((hi - lo) / step))
	every = max(1, math.ceil(count / 90))
	for i in range(0, count + 1, every):
		v = lo + i * step
		x = x0 + (x1 - x0) * (v - lo) / (hi - lo)
		inside = band is not None and band[0] <= v <= band[1]
		half = tall * (0.62 if inside else 0.3) * stagger(ink.grow, i, count + 1)
		ink.line(x, cy - half, x, cy + half, ink.dim(1.0) if inside else ink.empty(0.38), ink.weight * 0.85)
	if value is not None:
		x = x0 + (x1 - x0) * (max(lo, min(hi, value)) - lo) / (hi - lo)
		half = tall * ink.grow
		ink.line(x, cy - half, x, cy + half, ink.accent, ink.weight * 1.85)
	if ink.labels:
		y = r.bottom() - pad
		ink.text_(f'{lo:g}', x0, y, fs, ink.dim(0.55), 'l')
		ink.text_(f'{hi:g}', x1, y, fs, ink.dim(0.55), 'r')


def drawRanges(ink: Ink, highs: Sequence[Optional[float]], lows: Sequence[Optional[float]], rain: Sequence[Optional[float]] = (),
               lo: Optional[float] = None, hi: Optional[float] = None, rainMax: Optional[float] = None, suffix: str = '°',
               now: Optional[datetime] = None):
	"""A hairline per day from low to high, numbers above and below, today in the accent, rain dots underneath."""
	r, pad = ink.rect, ink.pad
	n = len(highs)
	now = now or localNow()
	hs = [v for v in highs if v is not None]
	ls = [v for v in lows if v is not None]
	if lo is None or hi is None:
		allv = hs + ls
		a, b = (min(allv), max(allv)) if allv else (0.0, 1.0)
		margin = ((b - a) or 1.0) * 0.1
		lo = a - margin if lo is None else lo
		hi = b + margin if hi is None else hi
	span = (hi - lo) or 1.0
	colW = (r.width() - 2 * pad) / n
	x = lambda i: r.left() + pad + colW * (i + 0.5)
	inner = r.height() - 2 * pad
	fs = min(colW * 0.30, inner * 0.085)
	big, small = fs * 1.55, fs * 1.25
	rs = min(colW * 0.11, inner * 0.06)
	rainH = rs + fs * 0.9 if any(v is not None for v in rain) else 0.0
	dayY = r.top() + pad + fs
	dotR = max(min(colW * 0.11, inner * 0.034), ink.weight * 1.3)
	a = dayY + big * 1.55 + dotR
	b = r.bottom() - pad - rainH - small * 1.35 - dotR
	b = max(b, a + inner * 0.1)
	m = lambda v: b - (b - a) * (max(lo, min(hi, v)) - lo) / span
	rainTop = max([v for v in rain if v is not None] or [0.0])
	scale = rainMax if rainMax else rainTop
	for i in range(n):
		today = i == 0
		color = ink.accent if today else ink.text
		label = (now + timedelta(days=i)).strftime('%a')
		if ink.labels:
			ink.text_(label, x(i), dayY, fs, ink.accent if today else ink.dim(0.55), 'c')
		g = stagger(ink.grow, i, n)
		high, low = highs[i], lows[i]
		if high is not None and low is not None:
			top = m(high)
			bottom = m(low)
			ink.line(x(i), bottom - dotR, x(i), bottom - dotR + (top - bottom + dotR) * g, color, ink.weight)
			ink.dot(x(i), top, dotR, color)
			ink.ring(x(i), bottom, dotR, color, ink.weight)
			ink.text_(f'{high:.0f}{suffix}', x(i) + big * 0.1, top - dotR - big * 0.32, big, ink.text, 'c', medium=True)
			ink.text_(f'{low:.0f}{suffix}', x(i) + small * 0.1, bottom + dotR + small * 1.2, small, ink.dim(0.55), 'c')
		else:
			ink.dot(x(i), (a + b) / 2, dotR * 0.5, ink.empty(0.3))
		if rainH:
			lit = 0
			rv = rain[i] if i < len(rain) else None
			if rv is not None and rv > 0 and scale:
				lit = max(1, min(5, round(rv / scale * 5)))
			for k in range(5):
				at, y = x(i) + (k - 2) * rs, r.bottom() - pad - rs * 0.4
				if k < lit:
					ink.dot(at, y, rs * 0.36, ink.dim(1.0))
				else:
					ink.dot(at, y, rs * 0.14, ink.empty(0.28))


def _spoke(cx: float, cy: float, angle: float, inner: float, outer: float) -> tuple:
	"""The two ends of a tick on a circle; `angle` in degrees, clockwise from the top."""
	a = math.radians(angle)
	return cx + math.sin(a) * inner, cy - math.cos(a) * inner, cx + math.sin(a) * outer, cy - math.cos(a) * outer


def drawRing(ink: Ink, value: Optional[float], lo: float = 0.0, hi: float = 100.0, count: int = 60):
	"""Ticks round a circle from the top, lit up to the value; the last lit one is the accent."""
	c = ink.rect.center()
	outer = min(ink.rect.width(), ink.rect.height()) / 2 - ink.weight
	length = outer * 0.13
	lit = 0
	if value is not None and hi != lo:
		share = max(0.0, min(1.0, (value - lo) / (hi - lo)))
		lit = round(share * count * ink.grow)
		if share > 0:
			lit = max(lit, 1)
	for i in range(count):
		head, on = i == lit - 1, i < lit
		inner = outer - length * (1.0 if on else 0.62)
		color = ink.accent if head else ink.dim(1.0) if on else ink.empty(0.3)
		ink.line(*_spoke(c.x(), c.y(), 360 * i / count, inner, outer), color, ink.weight * (1.9 if head else 1.25 if on else 0.85))


def drawCompass(ink: Ink, bearing: Optional[float]):
	"""A circle of ticks, longer at the eight points, the accent where `bearing` points."""
	c = ink.rect.center()
	outer = min(ink.rect.width(), ink.rect.height()) / 2 - ink.weight
	for angle in range(0, 360, 5):
		point = angle % 45 == 0
		inner = outer - outer * (0.13 if point else 0.07)
		ink.line(*_spoke(c.x(), c.y(), angle, inner, outer), ink.dim(1.0) if point else ink.empty(0.38), ink.weight * (1.25 if point else 0.85))
	if bearing is not None:
		x1, y1, x2, y2 = _spoke(c.x(), c.y(), bearing, outer * 0.78, outer)
		ink.line(x1, y1, x2, y2, ink.accent, ink.weight * 2.4)


def sample(times: Sequence[float], values: Sequence[float], at: float, reach: float = 2 * 3600) -> Optional[float]:
	"""The series at one moment, between the samples round it; None past `reach` seconds from the nearest."""
	i = bisect_right(times, at)
	before = (times[i - 1], values[i - 1]) if i else None
	after = (times[i], values[i]) if i < len(times) else None
	if before and after:
		if min(at - before[0], after[0] - at) > reach:
			return None
		t = (at - before[0]) / ((after[0] - before[0]) or 1)
		return before[1] + (after[1] - before[1]) * t
	near = before or after
	return near[1] if near is not None and abs(at - near[0]) <= reach else None


def smooth(points: Sequence[QPointF]) -> QPainterPath:
	"""A curve through the points that never swings past them (monotone cubic, as in Fritsch and Carlson)."""
	path = QPainterPath(points[0])
	n = len(points)
	if n < 3:
		for p in points[1:]:
			path.lineTo(p)
		return path
	dx = [points[i + 1].x() - points[i].x() for i in range(n - 1)]
	slope = [(points[i + 1].y() - points[i].y()) / (dx[i] or 1e-9) for i in range(n - 1)]
	m = [slope[0]] + [0.0 if slope[i - 1] * slope[i] <= 0 else 2 * slope[i - 1] * slope[i] / (slope[i - 1] + slope[i]) for i in range(1, n - 1)] + [slope[-1]]
	for i in range(n - 1):
		a, b, third = points[i], points[i + 1], dx[i] / 3
		path.cubicTo(QPointF(a.x() + third, a.y() + m[i] * third), QPointF(b.x() - third, b.y() - m[i + 1] * third), b)
	return path


def drawLine(ink: Ink, values: Sequence[Optional[float]], nowAt: Optional[float] = 0.0, lo: Optional[float] = None, hi: Optional[float] = None):
	"""Evenly spaced values as one smooth line. `nowAt` is where now is, 0 (the left end) to 1 (the right)."""
	r = ink.rect
	dot = max(ink.weight * 2.6, min(r.width(), r.height()) * 0.045)
	have = [v for v in values if v is not None]
	x0, x1, y0, y1 = r.left() + dot, r.right() - dot, r.top() + dot, r.bottom() - dot
	if not have:
		ink.line(x0, (y0 + y1) / 2, x1, (y0 + y1) / 2, ink.empty(0.28))
		return
	low, high = min(have) if lo is None else lo, max(have) if hi is None else hi
	flat = high - low < 1e-9
	n = len(values)
	y = lambda v: (y0 + y1) / 2 if flat else y1 - (y1 - y0) * max(0.0, min(1.0, (v - low) / (high - low)))
	x = lambda i: x0 + (x1 - x0) * i / max(n - 1, 1)
	here = None
	if nowAt is not None and 0 <= nowAt <= 1:
		i = nowAt * (n - 1)
		a, b = values[int(i)], values[min(int(i) + 1, n - 1)]
		v = a if b is None else b if a is None else a + (b - a) * (i - int(i))
		if v is not None:
			here = QPointF(x(i), y(v))
	if here is not None:
		pen = ink.pen(ink.empty(0.45), ink.weight * 0.85)
		pen.setDashPattern([0.01, 4.6])
		ink.p.setPen(pen)
		ink.p.drawLine(QPointF(x0, here.y()), QPointF(x1, here.y()))
	ink.p.save()
	ink.p.setClipRect(QRectF(r.left(), r.top(), r.width() * ink.grow, r.height()), Qt.ClipOperation.IntersectClip)
	ink.p.setBrush(Qt.BrushStyle.NoBrush)
	ink.p.setPen(ink.pen(ink.dim(1.0), ink.weight * 1.25))
	run: list = []
	for i, v in enumerate([*values, None]):
		if v is not None:
			run.append(QPointF(x(i), y(v)))
		elif run:
			ink.p.drawPath(smooth(run))
			run = []
	ink.p.restore()
	if here is not None:
		ink.dot(here.x(), here.y(), dot, ink.accent)


def drawBars(ink: Ink, values: Sequence[Optional[float]], nowIndex: Optional[int] = 0, lo: Optional[float] = None, hi: Optional[float] = None):
	"""Round bars from one ground, the one that holds now in the accent. A bar of nothing is a dot."""
	r = ink.rect
	n = len(values)
	have = [v for v in values if v is not None]
	low = (min(0.0, min(have)) if have else 0.0) if lo is None else lo
	high = (max(have) if have else 1.0) if hi is None else hi
	span = (high - low) or 1.0
	step = r.width() / n
	w = min(step * 0.5, r.height() * 0.16)
	base, room = r.bottom() - w / 2, r.height() - w
	for i, v in enumerate(values):
		x = r.left() + step * (i + 0.5)
		if v is None:
			ink.dot(x, base, w * 0.18, ink.empty(0.3))
			continue
		share = max(0.0, min(1.0, (v - low) / span)) * stagger(ink.grow, i, n)
		color = ink.accent if i == nowIndex else ink.dim(1.0)
		if share * room < w * 0.2:
			ink.dot(x, base, w * 0.3, color if i == nowIndex else ink.empty(0.4))
		else:
			ink.line(x, base, x, base - room * share, color, w)


def moonAge() -> float:
	"""How far through its month the moon is now: 0 new, 0.5 full."""
	import ephem
	at = ephem.Date(localNow().astimezone(timezone.utc).replace(tzinfo=None))
	last, following = ephem.previous_new_moon(at), ephem.next_new_moon(at)
	return float((at - last) / (following - last))


def drawMoon(ink: Ink, age: float, rows: int = 15):
	"""A halftone moon: each dot is as big as the light that reaches that place on the ball."""
	c = ink.rect.center()
	radius = min(ink.rect.width(), ink.rect.height()) / 2
	pitch = 2 * radius / rows
	phase = 2 * math.pi * age
	sx, sz = math.sin(phase), -math.cos(phase)   # where the sun stands: right of the moon while it waxes, behind us when full
	row = pitch * math.sqrt(3) / 2
	reach = int(radius / row) + 1
	for j in range(-reach, reach + 1):
		for i in range(-rows, rows + 1):
			x, y = (i + (0.5 if j % 2 else 0)) * pitch, j * row
			d = math.hypot(x, y) / radius
			if d > 0.97:
				continue
			light = max(0.0, x / radius * sx + math.sqrt(1 - d * d) * sz)
			size = pitch * 0.5 * (0.2 + 0.8 * math.sqrt(light)) if light > 0.02 else pitch * 0.09
			ink.dot(c.x() + x, c.y() + y, size * (0.3 + 0.7 * ink.grow), ink.dim(1.0) if light > 0.02 else ink.empty(0.4))


# Section: the item

def _refresh(self):
	self._restart()


class _Owner(Panel):
	"""Stands in for `Marks` while its properties are made in a helper, since a StateProperty reads its owner's name from the caller's frame."""


_Owner.__name__ = 'Marks'


#: What each setting holds, for the ones that are not a number.
RETURNS = {'style': str, 'key': str, 'high': str, 'low': str, 'rain': str, 'sunrise': str, 'sunset': str, 'color': str, 'accent': str, 'track': str,
           'suffix': str, 'labels': bool, 'animate': bool, 'band': list, 'hours': int, 'rows': int, 'days': int}


def _setting(name: str, default, decode, key: Optional[str] = None, allowNone: bool = False, after=_refresh):
	"""A `StateProperty` that stores into `_name`, decoded by `decode`."""
	attr = {'color': '_inkColor', 'weight': '_inkWeight'}.get(name, f'_{name}')

	def fget(self):
		return getattr(self, attr)

	def fset(self, value):
		setattr(self, attr, value)

	def fdecode(self, value):
		if isinstance(value, dict) and not value:
			return decode(default) if default is not None else None  # statekit hands an empty mapping for a setting nobody wrote
		return decode(value)

	for function in (fget, fset, fdecode):
		function.__name__ = name
	fget.__annotations__ = {'return': RETURNS.get(name, float)}   # a save asks whether the default is one of these
	prop = StateProperty(fget, owner=_Owner, key=key or name, default=default, allowNone=allowNone, after=after)
	return prop.setter(fset).decode(fdecode)


class Marks(Panel, tag='marks'):
	"""A reading drawn as fine lines and dots. The settings are listed in the module docstring."""

	__exclude__ = {..., 'items'}
	_acceptsChildren = False

	def __init__(self, *args, **kwargs):
		self._style = 'rules'
		self._key = None
		self._high = None
		self._low = None
		self._rain = None
		self._sunrise = None
		self._sunset = None
		self._inkColor = None
		self._accent = None
		self._track = None
		self._inkWeight = 1.3
		self._labels = True
		self._animate = False
		self._hours = None
		self._rows = None
		self._days = 7
		self._max = None
		self._lo = None
		self._hi = None
		self._band = None
		self._step = 1.0
		self._suffix = '°'
		self._offset = 0.0
		self._feed = None             # the series behind `line` and `bars`
		self._feedText = None
		self._rainMax = None
		self._sources: dict = {}      # name -> (source, text)
		self._values: dict = {}       # name -> the last value the source gave
		self._grow = 1.0
		self._pulse = 0.0
		self._phase = 0.0
		self._growAnimation = None
		self._ready = False
		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		self._frames = QTimer(interval=33)
		self._frames.timeout.connect(self._frame)
		# Daylight, the day names and the hour captions move with the clock.
		self._clockTimer = QTimer(interval=60_000)
		self._clockTimer.timeout.connect(self.update)
		self._clockTimer.start()
		self._ready = True
		self._restart()

	@property
	def isEmpty(self) -> bool:
		return False

	# -- settings -----------------------------------------------------------------------------

	style = _setting('style', 'rules', lambda v: _oneOf('style', str(v).lower(), STYLES))
	key = _setting('key', None, lambda v: _expression('key', v), allowNone=True)
	high = _setting('high', None, lambda v: _expression('high', v), allowNone=True)
	low = _setting('low', None, lambda v: _expression('low', v), allowNone=True)
	rain = _setting('rain', None, lambda v: _expression('rain', v), allowNone=True)
	sunrise = _setting('sunrise', None, lambda v: _expression('sunrise', v), allowNone=True)
	sunset = _setting('sunset', None, lambda v: _expression('sunset', v), allowNone=True)
	color = _setting('color', None, _color, allowNone=True, after=lambda self: self.update())
	accent = _setting('accent', None, _color, allowNone=True, after=lambda self: self.update())
	track = _setting('track', None, _color, allowNone=True, after=lambda self: self.update())
	weight = _setting('weight', 1.3, _size, after=lambda self: self.update())
	labels = _setting('labels', True, _flag, after=lambda self: self.update())
	animate = _setting('animate', False, _flag)
	hours = _setting('hours', None, lambda v: None if v is None else _count('hours', 2, 384)(v), allowNone=True)
	offset = _setting('offset', 0.0, float, after=lambda self: self.update())
	rows = _setting('rows', None, lambda v: None if v is None else _count('rows', 2, 120)(v), allowNone=True, after=lambda self: self.update())
	days = _setting('days', 7, _count('days', 2, 14))
	max = _setting('max', None, _optionalNumber, allowNone=True, after=lambda self: self.update())
	lo = _setting('lo', None, _optionalNumber, allowNone=True, after=lambda self: self.update())
	hi = _setting('hi', None, _optionalNumber, allowNone=True, after=lambda self: self.update())
	band = _setting('band', None, _band, allowNone=True, after=lambda self: self.update())
	step = _setting('step', 1.0, lambda v: max_(0.01, float(v)), after=lambda self: self.update())
	suffix = _setting('suffix', '°', str, after=lambda self: self.update())
	rainMax = _setting('rainMax', None, _optionalNumber, key='rain-max', allowNone=True, after=lambda self: self.update())

	# -- data ---------------------------------------------------------------------------------

	def _wanted(self) -> dict:
		"""The expression each name reads: one source per value the picture needs."""
		match self._style:
			case 'rules' | 'dots' if self._key:
				n = min(self._hours or (24 if self._style == 'rules' else 12), 48)
				return {i: (self._key if i == 0 else f'at({self._key}, {i}h)') for i in range(n)}
			case 'hairs':
				return {name: text for name, text in (('rise', self._sunrise), ('set', self._sunset)) if text}
			case 'waves' | 'ticks' | 'ring' | 'compass' if self._key:
				return {'v': self._key}
			case 'ranges':
				out = {}
				for field, text in (('hi', self._high), ('lo', self._low), ('rain', self._rain)):
					if text:
						out.update({(field, i): (text if i == 0 else f'at({text}, {i}d)') for i in range(self._days)})
				return out
		return {}

	def _connect(self):
		"""Open a source for each value the style reads, and let go of the ones it no longer reads."""
		wanted = self._wanted()
		for name in list(self._sources):
			if wanted.get(name) != self._sources[name][1]:
				self._drop(name)
		for name, text in wanted.items():
			if name in self._sources:
				continue
			try:
				source = openValueSource(text, f'marks {name}', 'its place stays empty')
			except Exception as error:  # noqa: BLE001 - a bad key must not abort the dashboard load
				log.warning(f'marks {name} {text!r}: {error!r}; its place stays empty')
				continue
			if source is None:
				continue
			self._sources[name] = (source, text)
			source.subscribe(lambda value, name=name: self._got(name, value))
			current = source.get()
			if current is not Unset and current is not None:
				self._values[name] = current

	def _connectSeries(self):
		"""Follow the whole series of `key` while the style draws one; let go of it otherwise."""
		text = self._key if self._style in _SERIES else None
		if text == self._feedText:
			return
		if self._feed is not None:
			self._feed.close()
		self._feed, self._feedText = None, text
		if text is None:
			return
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.polar.feed import openFeed
		try:
			self._feed = openFeed(text, self.update)
		except Exception as error:  # noqa: BLE001 - a bad key must not abort the dashboard load
			log.warning(f'marks {self._style} {text!r}: {error!r}; it stays empty')

	def _window(self, moments: Sequence[float]) -> list:
		"""The series at each of `moments` (hours from now)."""
		series = getattr(self._feed, 'series', None)
		if series is None or not len(series):
			return [None] * len(moments)
		raw = series.raw if series.raw is not None else series.values   # the measurement, so a percentage reads as 0 to 100
		pairs = [(t.timestamp(), v) for t, v in ((t, number(v)) for t, v in zip(series.times, raw)) if v is not None]
		pairs.sort()
		times, values = [t for t, _ in pairs], [v for _, v in pairs]
		now = localNow().timestamp()
		return [sample(times, values, now + h * 3600) for h in moments]

	def _lineValues(self) -> tuple[list, Optional[float]]:
		hours = self._hours or 24
		n = min(max(hours, 12), 96)
		at = -self._offset / hours
		return self._window([self._offset + hours * i / n for i in range(n + 1)]), at if -1e-6 <= at <= 1 + 1e-6 else None

	def _barValues(self) -> tuple[list, Optional[int]]:
		"""Each bar is the mean of four looks at its share of the window; now belongs to the bar it falls in."""
		hours = self._hours or 24
		n = self._rows or min(hours, 48)
		width = hours / n
		looks = self._window([self._offset + width * (i + (k + 0.5) / 4) for i in range(n) for k in range(4)])
		out = []
		for i in range(n):
			have = [v for v in looks[4 * i:4 * i + 4] if v is not None]
			out.append(sum(have) / len(have) if have else None)
		at = -self._offset / width
		return out, min(int(at + 1e-6), n - 1) if -1e-6 <= at <= n + 1e-6 else None

	def _drop(self, name):
		source, _ = self._sources.pop(name)
		self._values.pop(name, None)
		try:
			source.release()
		except Exception:  # noqa: BLE001
			pass

	def _got(self, name, value):
		self._values[name] = value
		try:
			self.update()
		except RuntimeError:
			pass  # deleted by a reload while the source outlived it

	def _restart(self):
		"""A setting that changes what is read or how it moves."""
		if not getattr(self, '_ready', False):
			return
		self._connect()
		self._connectSeries()
		self._syncFrames()
		if self._animate:
			self._startGrow()
		else:
			self._grow = 1.0
		self.update()

	def _num(self, name) -> Optional[float]:
		return number(self._values.get(name))

	def _series(self, field: Optional[str] = None, count: Optional[int] = None) -> list:
		count = count or (len(self._wanted()) if field is None else self._days)
		return [self._num(i if field is None else (field, i)) for i in range(count)]

	# -- motion -------------------------------------------------------------------------------

	def _startGrow(self):
		if self._growAnimation is not None:
			self._growAnimation.stop()
		self._grow = 0.0
		animation = QVariantAnimation(startValue=0.0, endValue=1.0, duration=1100)
		animation.setEasingCurve(QEasingCurve.Type.OutCubic)
		animation.valueChanged.connect(self._setGrow)
		self._growAnimation = animation
		animation.start()

	def _setGrow(self, value):
		self._grow = float(value)
		self.update()

	def _syncFrames(self):
		moving = self._animate and self._style in _MOVING
		if moving and not self._frames.isActive():
			self._frames.start()
		elif not moving and self._frames.isActive():
			self._frames.stop()
			self._pulse, self._phase = 0.0, 0.0

	def _frame(self):
		clock = time.monotonic()
		self._pulse = (clock / 1.8) % 1.0
		self._phase = (clock / 9.0) % (2 * math.pi)
		self.update()

	def release(self):
		"""Stop the timers and let go of every source. A dashboard reload and `delete` both end here."""
		for timer in (getattr(self, '_frames', None), getattr(self, '_clockTimer', None)):
			if timer is not None:
				timer.stop()
		if self._growAnimation is not None:
			self._growAnimation.stop()
		for name in list(self._sources):
			self._drop(name)
		if self._feed is not None:
			self._feed.close()
			self._feed = self._feedText = None

	def delete(self):
		self.release()
		super().delete()

	# -- painting -----------------------------------------------------------------------------

	def _ink(self, painter: QPainter, rect: QRectF) -> Ink:
		active = theme.active()
		text = resolve(self._inkColor, active.color('text').QColor)
		accent = resolve(self._accent, active.color('accent').QColor)
		track = None if self._track is None else resolve(self._track, text)
		return Ink(painter, rect, text, accent, track, active.font('display'), self._inkWeight, self._labels,
		           self._grow if self._animate else 1.0, self._phase, self._pulse, self._animate and self._style in _MOVING)

	def paint(self, painter: QPainter, option=None, widget=None):
		rect = QRectF(self.rect())
		if rect.width() < 8 or rect.height() < 8:
			return
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
		try:
			self.drawInto(painter, rect)
		except Exception as error:  # noqa: BLE001 - a paint error must not take the dashboard down
			if getattr(self, '_paintError', None) != repr(error):
				self._paintError = repr(error)
				log.exception(f'marks {self._style} failed to paint: {error!r}')
		finally:
			painter.restore()

	def drawInto(self, painter: QPainter, rect: QRectF):
		"""The picture of the current style on `painter`, in `rect`. Also what the tests and renders call."""
		ink = self._ink(painter, rect)
		match self._style:
			case 'rules':
				n = min(self._hours or 24, 48)
				drawRules(ink, self._series(count=n), self._lo, self._hi, n)
			case 'dots':
				n = min(self._hours or 12, 48)
				drawDots(ink, self._series(count=n), self._rows or 9, self._max)
			case 'hairs':
				drawHairs(ink, seconds(self._values.get('rise')), seconds(self._values.get('set')), localNow().timestamp())
			case 'waves':
				drawWaves(ink, self._num('v'), self._rows or 9, 0.0 if self._lo is None else self._lo, 100.0 if self._hi is None else self._hi)
			case 'ticks':
				lo, hi = self._lo, self._hi
				drawTicks(ink, self._num('v'), 0.0 if lo is None else lo, 100.0 if hi is None else hi, self._band, self._step)
			case 'ring':
				drawRing(ink, self._num('v'), 0.0 if self._lo is None else self._lo, 100.0 if self._hi is None else self._hi, self._rows or 60)
			case 'compass':
				drawCompass(ink, self._num('v'))
			case 'line':
				values, now = self._lineValues()
				drawLine(ink, values, now, self._lo, self._hi)
			case 'bars':
				values, now = self._barValues()
				drawBars(ink, values, now, self._lo, self._hi)
			case 'moon':
				drawMoon(ink, moonAge(), self._rows or 15)
			case 'ranges':
				drawRanges(ink, self._series('hi'), self._series('lo'), self._series('rain'), self._lo, self._hi, self._rainMax, self._suffix)


max_ = max
