"""Shares: a total cut into labelled coloured slices, on a bar or a ring.

A `shares:` block names the keys that make up a total. `Bar` stacks the slices end
to end along its track and a `Gauge` draws them round its arc (the ring form is
the same `shares:` on a `realtime.gauge` with an `arc:`). Both draw from one model
computed here, so they agree on every slice, its colour and its width.

```yaml
display:
  shares:
    total: sum                # sum, a number, or a key/expression holding the whole
    min-slice: 4%             # smaller slices fold into "Other"
    items:
      - {label: Solar, key: grid.mix.solar, color: $series-1}
      - {label: Wind,  key: grid.mix.wind,  color: $series-2}
      - {label: Gas,   key: grid.mix.gas,   color: $series-3}
  labels: auto                # none | auto | legend
```

Values are non-negative numbers in one unit. A value that is missing is counted
as not reporting: with `total: sum` an estimated `Unknown` piece (the average
known slice, once per missing key) keeps the bar from silently looking complete,
and with a total key the space it leaves is an `Unreported` piece. `min-slice`
folds small pieces into `Other`; `sort: desc` puts the largest first. A source
past `stale-after` (default `15m`) keeps its last value, dims and shows its age.
"""
import copy
import math
import re
from collections.abc import Mapping
from math import isfinite

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
	QBrush, QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPainterPathStroker, QPen,
)
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.ui import UILogger
from LevityDash.lib.ui.Geometry import DimensionType, parseWidth, size_px
from LevityDash.lib.ui.fonts import defaultFont
from LevityDash.lib.utils.shared import now as localNow
from LevityDash.lib.valuesource import openValueSource
from qolkit import Unset

log = UILogger.getChild('meter.shares')

__all__ = ['Shares', 'GaugeShares', 'SHARE_LABELS', 'paintBarShares', 'legendReserve', 'decodeShareLabels']

SHARE_LABELS = ('none', 'auto', 'legend')
DEFAULT_STALE = '15m'
_OTHER_COLOR = '$faint'
_UNKNOWN_COLOR = '$muted'


def _secondsOf(text) -> float:
	"""A duration such as ``15m``, ``90s``, ``2h`` or a bare number of seconds."""
	if isinstance(text, (int, float)) and not isinstance(text, bool):
		return float(text)
	value = str(text or DEFAULT_STALE).strip().lower()
	match = re.fullmatch(r'([0-9]+(?:\.[0-9]+)?)\s*(s|sec|m|min|h|hr|d)?', value)
	if not match:
		raise ValueError(f'stale-after is a duration like 15m, 90s or 2h, not {text!r}')
	number = float(match.group(1))
	unit = match.group(2) or 's'
	return number * {'s': 1.0, 'sec': 1.0, 'm': 60.0, 'min': 60.0, 'h': 3600.0, 'hr': 3600.0, 'd': 86400.0}[unit]


def decodeShareLabels(value):
	"""A ``labels:`` value for shares: ``none``, ``auto`` or ``legend`` (None when left out)."""
	if value is None:
		return None
	text = str(value).strip().lower()
	if text not in SHARE_LABELS:
		raise ValueError(f'labels must be one of {", ".join(SHARE_LABELS)}, not {value!r}')
	return text


def number(value):
	"""A float from whatever a key holds, as `marks` reads one: percentages are whole numbers."""
	if value is None or value is Unset:
		return None
	if isinstance(value, bool):
		return None
	try:
		result = float(value)
	except (TypeError, ValueError):
		return None
	if getattr(value, 'unit_symbol', None) == '%':
		result *= 100
	return None if math.isnan(result) else result


def _shareFraction(raw, name: str) -> float:
	"""A share of the whole: ``4%``, ``0.04`` or a number of percent up to 100."""
	if raw is None:
		return 0.0
	if isinstance(raw, bool):
		raise TypeError(f'{name} must be a size, not {raw!r}')
	if isinstance(raw, str) and raw.strip().endswith('%'):
		try:
			value = float(raw.strip()[:-1]) / 100.0
		except ValueError:
			raise ValueError(f'{name} {raw!r} is not a percentage') from None
	elif isinstance(raw, (int, float)):
		value = float(raw)
		if value > 1:
			value /= 100.0
	else:
		parsed = parseWidth(raw, None)
		if parsed is None:
			raise ValueError(f'{name} {raw!r} is not a size')
		value = float(size_px(parsed, 1.0, dimension=DimensionType.width))
	if not isfinite(value) or not 0 <= value <= 1:
		raise ValueError(f'{name} must be between 0% and 100%, not {raw!r}')
	return value


def _unitOf(value) -> str:
	"""The unit symbol of a reading, or '' when it has none."""
	try:
		symbol = getattr(value, 'unit_symbol', None)
		if symbol:
			return str(symbol)
	except Exception:  # noqa: BLE001
		pass
	try:
		unit = getattr(value, 'unit', None)
		return str(unit) if unit else ''
	except Exception:  # noqa: BLE001
		return ''


def _fmtNumber(value: float) -> str:
	if abs(value - round(value)) < 0.05:
		return f'{value:.0f}'
	return f'{value:.1f}'


def _valueText(value: float, unit: str) -> str:
	number = _fmtNumber(value)
	if unit == '%':
		return f'{number}%'
	return f'{number} {unit}'.strip()


def _ageText(seconds: float) -> str:
	seconds = max(0.0, seconds)
	if seconds < 90:
		return f'{seconds:.0f}s'
	if seconds < 5400:
		return f'{seconds / 60:.0f}m'
	if seconds < 86400 * 2:
		return f'{seconds / 3600:.0f}h'
	return f'{seconds / 86400:.0f}d'


def _luminance(color: QColor) -> float:
	return 0.2126 * color.redF() + 0.7152 * color.greenF() + 0.0722 * color.blueF()


def _contrast(under: QColor) -> QColor:
	return QColor('#101114') if _luminance(under) > 0.6 else QColor('#ffffff')


def _densityName(owner) -> str | None:
	"""The dashboard density in force (`room` or `near`), as the image item reads it."""
	try:
		from LevityDash.lib.ui import density
		from LevityDash.lib.config import userConfig
		scene = owner.scene()
		base = getattr(scene, 'base', None) if scene is not None else None
		dashboard = getattr(base, 'density', None)
		config = userConfig.get('Display', 'density', fallback=None)
		return density.choose(dashboard, config)
	except Exception:  # noqa: BLE001 - density is optional
		return None


def _sizeMode(owner) -> str:
	return 'room' if _densityName(owner) == 'room' else 'near'


def _labelMode(owner) -> str:
	return getattr(owner, '_labelsMode', None) or 'auto'


def legendReserve(owner, u: float) -> float:
	"""Height a bar should keep free under its track for a legend line, in px."""
	if getattr(owner, '_shares', None) is None:
		return 0.0
	mode = _labelMode(owner)
	if mode == 'none':
		return 0.0
	if mode == 'auto' and _sizeMode(owner) == 'room':
		return 0.0
	fontPx = max(8.0, u * 0.16)
	return fontPx * 2.1


def _font(owner, px: float) -> QFont:
	if hasattr(owner, '_valueFont'):
		try:
			return owner._valueFont(px)
		except Exception:  # noqa: BLE001
			pass
	font = QFont(defaultFont)
	font.setPixelSize(max(int(round(px)), 1))
	return font


def _color(owner, raw) -> QColor:
	try:
		if hasattr(owner, '_qc'):
			return QColor(owner._qc(raw))
		if hasattr(owner, 'colors'):
			return QColor(owner.colors.qcolor(raw))
	except Exception as e:  # noqa: BLE001
		log.warning(f'Shares colour {raw!r} not applied: {e!r}')
	try:
		from LevityDash.lib.ui import Color
		return QColor(Color.decode(raw).QColor)
	except Exception:  # noqa: BLE001
		return QColor('#ffffff')


class Shares:
	"""The value sources, values and slice model behind a `shares:` block."""

	def __init__(self, owner, spec: Mapping, changed=None):
		if not isinstance(spec, Mapping):
			raise TypeError('shares expects a mapping with items')
		self.owner = owner
		self._changed = changed
		self._spec = copy.deepcopy(dict(spec))
		self._items = []
		self._sources = []
		self._values = {}
		self._seen = {}
		self._totalSource = None
		self._totalValue = None
		self._totalSeen = None
		self._totalMode = 'sum'
		self._totalConst = None
		self._negativeWarned = set()
		self._incompleteWarned = False
		self._minSlice = 0.0
		self._sort = None
		self._stale = _secondsOf(DEFAULT_STALE)
		self._label = 'shares'
		try:
			self._label = str(getattr(getattr(owner, 'parent', None), 'key', '') or 'shares')
		except Exception:  # noqa: BLE001
			pass
		self._decode(self._spec)
		self._connect()

	# -- decoding and sources ----------------------------------------------------------------------

	def _decode(self, spec: Mapping):
		if unknown := set(spec) - {'items', 'total', 'min-slice', 'sort', 'stale-after'}:
			log.warning(f'Shares {self._label} ignored unknown keys {sorted(map(str, unknown))}')
		items = spec.get('items')
		if isinstance(items, Mapping):
			items = [items]
		if items is None:
			items = []
		if not isinstance(items, (list, tuple)):
			raise TypeError('shares items must be a list of {label, key, color}')
		for index, entry in enumerate(items):
			try:
				if not isinstance(entry, Mapping):
					raise TypeError('expected a mapping with a key')
				unknown = set(entry) - {'label', 'key', 'color'}
				if unknown:
					log.warning(f'Shares {self._label} item ignored unknown keys {sorted(map(str, unknown))}')
				key = entry.get('key')
				if key is None:
					raise ValueError('an item needs a key')
				label = entry.get('label')
				if not label:
					label = str(key).split('.')[-1].replace('_', ' ').replace('-', ' ').title()
				color = entry.get('color') if entry.get('color') is not None else f'$series-{index % 6 + 1}'
				self._items.append({'label': str(label), 'key': key, 'color': color, 'spec': copy.deepcopy(dict(entry))})
			except Exception as e:  # noqa: BLE001 - one bad item is skipped
				log.warning(f'Shares {self._label} skipped item {entry!r}: {e}')
		if 'min-slice' in spec:
			self._minSlice = _shareFraction(spec.get('min-slice'), 'min-slice')
		if (sort := spec.get('sort')) is not None:
			text = str(sort).strip().lower()
			if text not in ('desc', 'declaration', 'stable', 'none'):
				raise ValueError(f'sort must be desc or declaration, not {sort!r}')
			self._sort = None if text in ('declaration', 'stable', 'none') else text
		if 'stale-after' in spec:
			self._stale = _secondsOf(spec.get('stale-after'))
		total = spec.get('total', 'sum')
		if total is None:
			total = 'sum'
		if isinstance(total, str) and total.strip().lower() == 'sum':
			self._totalMode = 'sum'
		elif isinstance(total, bool):
			raise TypeError(f'total must be sum, a number or a key, not {total!r}')
		elif isinstance(total, (int, float)):
			if not isfinite(total):
				raise ValueError(f'total must be finite, not {total!r}')
			self._totalMode = 'value'
			self._totalConst = float(total)
		elif isinstance(total, str):
			self._totalMode = 'source'
			self._totalSpec = total
		else:
			raise TypeError(f'total must be sum, a number or a key, not {total!r}')

	def _connect(self):
		for index, item in enumerate(self._items):
			key = item['key']
			try:
				source = openValueSource(key, f'Shares {self._label} item {item["label"]}', 'its slice stays empty')
			except Exception as e:  # noqa: BLE001 - a bad key must not abort the load
				log.warning(f'Shares {self._label} item {key!r}: {e!r}; its slice stays empty')
				source = None
			item['source'] = source
			if source is None:
				continue
			self._sources.append(source)
			try:
				source.subscribe(lambda value, i=index: self._gotItem(i, value))
			except Exception as e:  # noqa: BLE001
				log.warning(f'Shares {self._label} item {key!r} could not subscribe: {e!r}')
			try:
				current = source.get()
			except Exception:  # noqa: BLE001
				current = Unset
			if current is not None and current is not Unset:
				self._values[index] = current
				self._seen[index] = self._clock()
		if self._totalMode == 'source':
			text = getattr(self, '_totalSpec', None)
			try:
				source = openValueSource(text, f'Shares {self._label} total', 'the total stays unknown')
			except Exception as e:  # noqa: BLE001
				log.warning(f'Shares {self._label} total {text!r}: {e!r}; the total stays unknown')
				source = None
			if source is not None:
				self._totalSource = source
				self._sources.append(source)
				try:
					source.subscribe(lambda value: self._gotTotal(value))
				except Exception as e:  # noqa: BLE001
					log.warning(f'Shares {self._label} total {text!r} could not subscribe: {e!r}')
				try:
					current = source.get()
				except Exception:  # noqa: BLE001
					current = Unset
				if current is not None and current is not Unset:
					self._totalValue = current
					self._totalSeen = self._clock()

	def release(self):
		"""Let go of every value source the shares hold. Safe to call twice."""
		for source in self._sources:
			try:
				if (release := getattr(source, 'release', None)) is not None:
					release()
			except Exception:  # noqa: BLE001
				pass
		self._sources = []
		for item in self._items:
			item['source'] = None
		self._totalSource = None

	@property
	def spec(self) -> dict:
		return copy.deepcopy(self._spec)

	@property
	def items(self) -> list:
		return self._items

	@property
	def minSlice(self) -> float:
		return self._minSlice

	@property
	def staleSeconds(self) -> float:
		return self._stale

	def _clock(self) -> float:
		return localNow().timestamp()

	def _notify(self):
		if self._changed is None:
			return
		try:
			self._changed()
		except RuntimeError:
			pass  # deleted by a reload while the source outlived it
		except Exception as e:  # noqa: BLE001
			log.debug(f'Shares {self._label} redraw failed: {e!r}')

	def _gotItem(self, index: int, value):
		if value is None or value is Unset:
			self._values.pop(index, None)
		else:
			self._values[index] = value
			self._seen[index] = self._clock()
		self._notify()

	def _gotTotal(self, value):
		if value is None or value is Unset:
			self._totalValue = None
		else:
			self._totalValue = value
			self._totalSeen = self._clock()
		self._notify()

	# -- the model ---------------------------------------------------------------------------------

	def _valid(self, index: int, raw):
		"""A non-negative number for a slice, or None; a negative value is rejected and logged once."""
		num = number(raw)
		if num is None:
			return None
		if num < 0:
			if index not in self._negativeWarned:
				self._negativeWarned.add(index)
				item = self._items[index]
				log.warning(f'Shares {self._label} item {item["label"]} ({item["key"]}) ignored: a share cannot be negative ({num:g})')
			return None
		return num

	def _totalNow(self, now: float):
		"""The total value for the divider, or None when a total key has no reading."""
		if self._totalMode == 'sum':
			return 'sum'
		if self._totalMode == 'value':
			return self._totalConst
		raw = self._totalValue
		if raw is None or raw is Unset:
			return None
		num = number(raw)
		if num is None or num < 0 or not isfinite(num):
			if not getattr(self, '_totalWarned', False):
				self._totalWarned = True
				log.warning(f'Shares {self._label} total {self._totalSpec!r} ignored: not a non-negative number ({raw!r})')
			return None
		return num

	def model(self, now=None, mode: str = 'near') -> dict:
		"""The slices now, as a mapping: slices, state, missing, unit, total, sum.

		Call it with ``mode='room'`` for the across-the-room form (at most five
		slices, largest first). The model never depends on the meter drawing it,
		so a bar and a ring given the same values agree slice for slice.
		"""
		now = self._clock() if now is None else float(now)
		unit = ''
		present = []
		missing = 0
		for index, item in enumerate(self._items):
			raw = self._values.get(index, Unset)
			if raw is None or raw is Unset:
				missing += 1
				continue
			if not unit:
				unit = _unitOf(raw)
			num = self._valid(index, raw)
			if num is None:
				missing += 1
				continue
			seen = self._seen.get(index, now)
			age = max(0.0, now - seen)
			present.append({
				'index': index, 'label': item['label'], 'color': item['color'], 'value': num,
				'age': age, 'stale': age > self._stale, 'raw': raw,
			})
		base = {'slices': [], 'state': 'empty', 'missing': missing, 'unit': unit, 'total': None, 'sum': 0.0}
		if not present:
			return base
		known_sum = sum(slice['value'] for slice in present)
		if known_sum <= 0:
			# All readings zero: there is nothing to divide; the track stays empty.
			return {**base, 'sum': 0.0}
		total = self._totalNow(now)
		if total is None:
			# A total key with no reading: do not silently renormalise the known pieces.
			return {**base, 'state': 'loading'}
		unknown_value = 0.0
		if total == 'sum':
			average = known_sum / len(present)
			unknown_value = missing * average
			denominator = known_sum + unknown_value
		else:
			denominator = float(total)
			if denominator <= 0:
				return {**base, 'sum': known_sum}
			unknown_value = max(0.0, denominator - known_sum)
			if known_sum > denominator + 1e-9 and not self._incompleteWarned:
				self._incompleteWarned = True
				log.warning(f'Shares {self._label}: the known slices sum to {known_sum:g}, more than the total {denominator:g}; they are cut off at the total')
		if denominator <= 0:
			return {**base, 'sum': known_sum}
		slices = []
		for entry in present:
			share = entry['value'] / denominator
			slices.append({**entry, 'share': share, 'unknown': False, 'other': False})
		if self._minSlice > 0:
			large = [s for s in slices if s['share'] >= self._minSlice]
			small = [s for s in slices if s['share'] < self._minSlice]
			if small:
				folded = {
					'index': None, 'label': 'Other', 'color': _OTHER_COLOR,
					'value': sum(s['value'] for s in small), 'share': sum(s['share'] for s in small),
					'age': max(s['age'] for s in small), 'stale': any(s['stale'] for s in small),
					'raw': None, 'unknown': False, 'other': True, 'folded': [s['index'] for s in small],
				}
				slices = large + [folded]
		if self._sort == 'desc':
			slices.sort(key=lambda s: s['value'], reverse=True)
		if mode == 'room':
			slices.sort(key=lambda s: s['value'], reverse=True)
			room_cap = 5 - (1 if unknown_value > 1e-9 else 0)
			if len(slices) > max(room_cap, 1):
				keep = slices[:max(room_cap - 1, 1)]
				rest = slices[max(room_cap - 1, 1):]
				if rest:
					folded = {
						'index': None, 'label': 'Other', 'color': _OTHER_COLOR,
						'value': sum(s['value'] for s in rest), 'share': sum(s['share'] for s in rest),
						'age': max(s['age'] for s in rest), 'stale': any(s['stale'] for s in rest),
						'raw': None, 'unknown': False, 'other': True, 'folded': [s['index'] for s in rest if s['index'] is not None],
					}
					slices = keep + [folded]
		if unknown_value > 1e-9:
			label = 'Unknown' if missing else 'Unreported'
			slices.append({
				'index': None, 'label': label, 'color': _UNKNOWN_COLOR, 'value': unknown_value,
				'share': unknown_value / denominator, 'age': 0.0, 'stale': False, 'raw': None,
				'unknown': True, 'other': False, 'folded': None,
			})
		total_share = sum(s['share'] for s in slices)
		if total_share > 1.0 + 1e-9:
			for s in slices:
				s['share'] = s['share'] / total_share
		return {
			'slices': slices, 'state': 'ok', 'missing': missing, 'unit': unit,
			'total': denominator, 'sum': known_sum, 'unknown': unknown_value,
		}


# -- painting --------------------------------------------------------------------------------------


def _hatch(painter: QPainter, path: QPainterPath, width: float, cap: Qt.PenCapStyle, color: QColor):
	"""An empty piece: a faint outline filled with diagonal hatching, so colour never carries the state."""
	base = QColor(color)
	base.setAlphaF(max(0.0, base.alphaF()) * 0.22)
	pen = QPen(base, width)
	pen.setCapStyle(cap)
	painter.save()
	painter.setBrush(Qt.BrushStyle.NoBrush)
	painter.setPen(pen)
	painter.drawPath(path)
	stroker = QPainterPathStroker()
	stroker.setWidth(width)
	stroker.setCapStyle(cap)
	region = stroker.createStroke(path)
	painter.setClipPath(region)
	hatch = QColor(color)
	hatch.setAlphaF(min(1.0, max(hatch.alphaF(), 0.55)))
	pen = QPen(hatch, max(1.0, width * 0.06))
	pen.setCapStyle(Qt.PenCapStyle.FlatCap)
	painter.setPen(pen)
	bounds = region.boundingRect()
	step = max(3.0, width * 0.32)
	span = bounds.width() + bounds.height()
	for offset in range(-1, int(span / step) + 2):
		start = offset * step
		painter.drawLine(QPointF(bounds.left() + start, bounds.top()), QPointF(bounds.left() + start - bounds.height(), bounds.bottom()))
	painter.restore()


def _stroke(painter: QPainter, path: QPainterPath, color: QColor, width: float, cap, glow=None):
	if path.isEmpty() or width <= 0:
		return
	pen = QPen(QBrush(color), width)
	pen.setCapStyle(cap)
	painter.save()
	painter.setBrush(Qt.BrushStyle.NoBrush)
	painter.setPen(pen)
	painter.drawPath(path)
	painter.restore()


def _drawCentered(painter: QPainter, text: str, font: QFont, color: QColor, at: QPointF):
	fm = QFontMetricsF(font)
	painter.setFont(font)
	painter.setPen(color)
	width = fm.horizontalAdvance(text)
	height = fm.capHeight() or fm.height() * 0.7
	painter.drawText(QPointF(at.x() - width / 2, at.y() + height / 2), text)


def _drawAlong(painter: QPainter, text: str, font: QFont, color: QColor, at: QPointF, angle: float):
	"""Text following a track's tangent at `at`, kept upright on the lower half of a ring."""
	if angle > 90 or angle < -90:
		angle += 180
	fm = QFontMetricsF(font)
	width = fm.horizontalAdvance(text)
	height = fm.capHeight() or fm.height() * 0.7
	painter.save()
	try:
		painter.translate(at)
		painter.rotate(angle)
		painter.setFont(font)
		painter.setPen(color)
		painter.drawText(QPointF(-width / 2, height / 2), text)
	finally:
		painter.restore()


def _visibleSlices(model: dict):
	return [s for s in model.get('slices', []) if s.get('share', 0) > 0]


def _sharePct(share: float) -> str:
	value = share * 100
	if value >= 10:
		return f'{value:.0f}%'
	return f'{value:.1f}%'


def _sliceText(slice: dict, unit: str) -> str:
	# A percentage source is a share already: show the slice's own share of the track, never the
	# source's value over a different whole (a missing key or a total key changes the whole).
	value = _sharePct(slice['share']) if unit == '%' else _valueText(slice['value'], unit)
	text = f'{slice["label"]} {value}'
	if slice.get('stale'):
		text += f' · {_ageText(slice.get("age", 0.0))}'
	return text


def _legendLines(entries, fm: QFontMetricsF, maxWidth: float, swatch: float, gap: float):
	"""Split legend entries into lines that fit `maxWidth`, keeping entry order."""
	lines, line, width = [], [], 0.0
	for entry in entries:
		advance = fm.horizontalAdvance(entry['text']) + swatch + gap * 2
		if line and width + advance > maxWidth:
			lines.append(line)
			line, width = [], 0.0
		line.append(entry)
		width += advance
	if line:
		lines.append(line)
	return lines


def _paintLegend(painter: QPainter, owner, entries, rect: QRectF, fontPx: float, align: str = 'left'):
	"""Draw legend entries (swatch + text) inside `rect`; returns how many lines it used."""
	if not entries or rect.width() <= 0 or rect.height() <= 0:
		return 0
	font = _font(owner, fontPx)
	fm = QFontMetricsF(font)
	swatch = max(4.0, fontPx * 0.62)
	gap = max(3.0, fontPx * 0.38)
	entries = [dict(e, color=_color(owner, e['color'])) for e in entries]
	for entry in entries:
		if entry['slice'].get('stale'):
			entry['color'].setAlphaF(entry['color'].alphaF() * 0.4)
	lines = _legendLines(entries, fm, rect.width(), swatch, gap)
	lineHeight = fm.height() * 1.28
	totalHeight = lineHeight * len(lines)
	if totalHeight > rect.height() and len(lines) > 1:
		fontPx = max(7.0, fontPx * rect.height() / totalHeight)
		font = _font(owner, fontPx)
		fm = QFontMetricsF(font)
		lineHeight = fm.height() * 1.28
		totalHeight = lineHeight * len(lines)
	y = rect.top() + max(0.0, (rect.height() - totalHeight) / 2)
	for line in lines:
		lineWidth = sum(fm.horizontalAdvance(e['text']) + swatch + gap * 2 for e in line) - gap * 2
		x = rect.left() + (max(0.0, rect.width() - lineWidth) / 2 if align == 'center' else 0.0)
		for entry in line:
			color = entry['color']
			painter.save()
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(color if not entry['slice'].get('unknown') else QBrush(color, Qt.BrushStyle.BDiagPattern))
			painter.drawEllipse(QPointF(x + swatch / 2, y + lineHeight / 2), swatch / 2, swatch / 2)
			painter.restore()
			painter.setFont(font)
			painter.setPen(_color(owner, '$muted'))
			textX = x + swatch + gap
			baseline = y + lineHeight / 2 + (fm.capHeight() or fm.height() * 0.7) / 2
			painter.drawText(QPointF(textX, baseline), entry['text'])
			x += fm.horizontalAdvance(entry['text']) + swatch + gap * 2
		y += lineHeight
	return len(lines)


def paintBarShares(owner, painter: QPainter, layout: dict):
	"""Paint the slices and their labels over a bar's track. The bar draws its own track first."""
	shares: Shares = owner._shares
	line = layout['line']
	lineLen = max(line.lengthPx, 1.0)
	w = layout['weight']
	u = layout['u']
	rect: QRectF = layout['rect']
	avail: QRectF = layout['avail']
	vertical = layout['vertical']
	mode = _sizeMode(owner)
	labelMode = _labelMode(owner)
	model = shares.model(mode=mode)
	slices = _visibleSlices(model)
	if not slices:
		return
	unit = model.get('unit', '')
	gapPx = max(w * 0.22, u * 0.04)
	single = len(slices) == 1

	def placed():
		t = 0.0
		out = []
		for slice in slices:
			t0 = t
			t1 = min(1.0, t + slice['share'])
			t = t1
			if t1 <= t0:
				continue
			gapT = 0.0 if single else min((gapPx / lineLen) / 2, (t1 - t0) * 0.2)
			out.append((slice, t0, t0 + gapT, t1 - gapT, t1))
		return out

	placedSlices = placed()
	cap = layout['cap'] if single else Qt.PenCapStyle.FlatCap
	for slice, t0, g0, g1, t1 in placedSlices:
		if g1 <= g0:
			continue
		color = _color(owner, slice['color'])
		if slice['stale']:
			color.setAlphaF(color.alphaF() * 0.35)
		path = line.subPath(g0, g1)
		if slice['unknown']:
			_hatch(painter, path, w, cap, color)
		else:
			_stroke(painter, path, color, w, cap)

	# -- labels ---------------------------------------------------------------------------------
	if labelMode == 'none':
		return
	fontBase = max(8.0, min(w * 0.58, u * 0.17))
	fmBase = QFontMetricsF(_font(owner, fontBase))
	legend = []
	for slice, t0, g0, g1, t1 in placedSlices:
		text = _sliceText(slice, unit)
		mid = (t0 + t1) / 2

		def onSlice():
			widthPx = (t1 - t0) * lineLen - (gapPx if not single else 0)
			heightPx = w
			return fmBase.horizontalAdvance(text) + u * 0.12 <= widthPx and fmBase.height() <= heightPx * 0.92

		if labelMode == 'legend':
			legend.append({'text': text, 'color': slice['color'], 'slice': slice})
		elif mode == 'room':
			continue
		elif not slice['unknown'] and onSlice():
			color = _color(owner, slice['color'])
			textColor = _contrast(color) if not slice.get('stale') else QColor(_contrast(color).red(), _contrast(color).green(), _contrast(color).blue(), 130)
			_drawCentered(painter, text, _font(owner, fontBase), textColor, line.pointAt(mid))
		else:
			legend.append({'text': text, 'color': slice['color'], 'slice': slice})

	if mode == 'room' and labelMode == 'auto':
		# Across the room: the dominant slice gets one big percentage, and nothing else.
		dominant = max(slices, key=lambda s: s['share'])
		for slice, t0, g0, g1, t1 in placedSlices:
			if slice is dominant:
				color = _color(owner, slice['color'])
				if slice['stale']:
					color.setAlphaF(color.alphaF() * 0.55)
				bigPx = max(10.0, min(w * 1.05, u * 0.52))
				pct = f'{slice["share"] * 100:.0f}%'
				textColor = _color(owner, '$text') if slice['unknown'] else _contrast(_color(owner, slice['color']))
				_drawCentered(painter, pct, _font(owner, bigPx), textColor, line.pointAt((t0 + t1) / 2))
				break
		return

	if model.get('missing') and (labelMode == 'legend' or mode == 'near'):
		legend.append({'text': f'{model["missing"]} not reporting', 'color': '$faint', 'slice': {'unknown': True}})
	if not legend:
		return
	if vertical:
		legendRect = QRectF(rect.left(), rect.bottom() - max(0.0, (legendReserve(owner, u))), rect.width(), max(0.0, legendReserve(owner, u)))
	else:
		legendRect = QRectF(avail.left(), rect.bottom() - max(0.0, legendReserve(owner, u)), avail.width(), max(0.0, legendReserve(owner, u)))
	# The track's far side may leave a little more room than the reserved strip; keep clear of the track.
	trackMid = line.pointAt(0.5).y()
	if not vertical:
		top = trackMid + w / 2 + u * 0.08
		legendRect = QRectF(avail.left(), top, avail.width(), max(0.0, rect.bottom() - top))
	_paintLegend(painter, owner, legend, legendRect, max(8.0, u * 0.16), align='left')


class GaugeShares(QGraphicsItem):
	"""The slice band drawn over a gauge's arc, plus its labels and legend (the ring form).

	It sits at the gauge centre like `GaugeZones`, follows the gauge's recenter
	transform, and paints from the same `Shares` model a bar uses.
	"""

	#: Over the arc (-800) and under the needle (-500).
	Z_VALUE = -650

	def __init__(self, gauge, shares: Shares):
		super().__init__(gauge)
		self._gauge = gauge
		self._shares = shares
		self._rect = QRectF()
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
		self.setZValue(self.Z_VALUE)
		self.refresh()

	@property
	def gauge(self):
		return self._gauge

	@property
	def shares(self) -> Shares:
		return self._shares

	def close(self):
		self._shares = None

	def _arcRect(self) -> QRectF:
		return QRectF(self._gauge.arc.centered_gauge_rect)

	def refresh(self):
		self.prepareGeometryChange()
		try:
			rect = self._arcRect()
			weight = self._gauge.arc.weight_px
			self._rect = rect.adjusted(-weight * 2.2, -weight * 2.2, weight * 2.2, weight * 2.2)
		except Exception as e:  # noqa: BLE001 - not laid out yet
			log.debug(f'Shares ring not sized yet: {e!r}')
			self._rect = QRectF()
		try:
			self.setPos(self._gauge.center)
		except Exception:  # noqa: BLE001
			pass
		self.update()

	def boundingRect(self) -> QRectF:
		return self._rect

	def paint(self, painter: QPainter, option, widget=None):
		if self._shares is None:
			return
		try:
			self._paint(painter)
		except Exception as e:  # noqa: BLE001 - a ring that cannot draw must not take the dashboard
			log.warning(f'Gauge {getattr(self._gauge.parent, "key", "")} shares not drawn: {e!r}')

	def _paint(self, painter: QPainter):
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.meter.track import ArcTrack

		gauge = self._gauge
		painter.setRenderHint(QPainter.RenderHint.Antialiasing)
		rect = self._arcRect()
		if rect.width() <= 2 or rect.height() <= 2:
			return
		weight = max(1.0, gauge.arc.weight_px)
		track = ArcTrack(rect, float(gauge.startAngle), float(gauge.endAngle))
		lineLen = max(track.lengthPx, 1.0)
		mode = _sizeMode(gauge)
		labelMode = _labelMode(gauge)
		model = self._shares.model(mode=mode)
		slices = _visibleSlices(model)
		if not slices:
			return
		unit = model.get('unit', '')
		gapPx = max(weight * 0.18, 2.0)
		gapT = min((gapPx / lineLen) / 2, 0.02)
		single = len(slices) == 1
		placed = []
		t = 0.0
		for slice in slices:
			t0 = t
			t1 = min(1.0, t + slice['share'])
			t = t1
			if t1 <= t0:
				continue
			g = 0.0 if single else min(gapT, (t1 - t0) * 0.2)
			placed.append((slice, t0, t0 + g, t1 - g, t1))
		for slice, t0, g0, g1, t1 in placed:
			if g1 <= g0:
				continue
			color = _color(gauge, slice['color'])
			if slice['stale']:
				color.setAlphaF(color.alphaF() * 0.35)
			path = track.subPath(g0, g1)
			cap = Qt.PenCapStyle.FlatCap
			if slice['unknown']:
				_hatch(painter, path, weight, cap, color)
			else:
				_stroke(painter, path, color, weight, cap)

		hole = max(rect.width() - weight * 1.2, rect.width() * 0.2)
		if labelMode == 'none':
			return
		fontBase = max(8.0, min(weight * 0.58, rect.width() * 0.055))
		fmBase = QFontMetricsF(_font(gauge, fontBase))
		legend = []
		for slice, t0, g0, g1, t1 in placed:
			text = _sliceText(slice, unit)
			if labelMode == 'legend':
				legend.append({'text': text, 'color': slice['color'], 'slice': slice})
				continue
			if mode == 'room':
				continue
			arcWidth = (t1 - t0) * lineLen - gapPx
			if (not slice['unknown'] and fmBase.horizontalAdvance(text) * 1.12 <= arcWidth
					and fmBase.height() <= weight * 0.82 and weight >= fmBase.height() * 1.15):
				mid = (t0 + t1) / 2
				color = _color(gauge, slice['color'])
				textColor = _contrast(color)
				if slice['stale']:
					textColor.setAlpha(130)
				_drawAlong(painter, text, _font(gauge, min(fontBase, weight * 0.46)), textColor, track.pointAt(mid), track.angleAt(mid))
			else:
				legend.append({'text': text, 'color': slice['color'], 'slice': slice})
		if mode == 'room' and labelMode == 'auto':
			dominant = max(slices, key=lambda s: s['share'])
			bigPx = max(9.0, hole * 0.30)
			text = f'{dominant["share"] * 100:.0f}%'
			font = _font(gauge, bigPx)
			fm = QFontMetricsF(font)
			if fm.horizontalAdvance(text) > hole * 0.86:
				font = _font(gauge, bigPx * hole * 0.86 / max(fm.horizontalAdvance(text), 1.0))
			color = _color(gauge, dominant['color'])
			_drawCentered(painter, text, font, color if not dominant.get('stale') else QColor(color.red(), color.green(), color.blue(), 130), rect.center())
			return
		if not legend:
			if not (model.get('missing') and (labelMode == 'legend' or mode == 'near')):
				return
		# The hole is the legend's room: a line per row of swatches and text, centred below the middle.
		box = QRectF(rect.center().x() - hole * 0.46, rect.center().y() - hole * 0.36, hole * 0.92, hole * 0.72)
		if model.get('missing') and (labelMode == 'legend' or mode == 'near'):
			legend.append({'text': f'{model["missing"]} not reporting', 'color': '$faint', 'slice': {'unknown': True}})
		_paintLegend(painter, gauge, legend, box, max(8.0, min(rect.width() * 0.048, hole * 0.07)), align='center')
