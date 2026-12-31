"""`type: image`: a picture from a URL or a file, the base task 54 pins on.

```yaml
- type: image
  source: media.now.art        # a key holding a URL or path, or a literal URL/path
  fit: cover                   # cover | contain | fill
  focus: [0.5, 0.5]            # cover: the point to keep in frame, 0..1 of the picture
  align: center                # where the focus (or the picture, for contain) sits in the box
  radius: 6%                   # rounded corners, pixels or a share of the shorter side
  refresh: 10m                 # re-check a URL (or re-read a local file) this often
  tint: none                   # none | mono | duotone, in the theme's colours
  credit: true                 # show `<key>.credit` when the plugin publishes it
  caption: Made-up gradient    # text under the picture (hidden up close, like credit)
  stale-after: 30m             # dim the last picture after this long without a good fetch
  change-animation: fade       # cross-fade on change; `none` swaps at once
  when: media.now.art
```

A picture is fetched and decoded on a worker (`image/load.py`), downscaled to the item's size times the
device pixel ratio and kept; a repaint is one blit inside the rounded box. `focus` and the fit arithmetic
live in `image/fit.py` so the pin layer of task 54 answers from the same box model (`pictureFit`,
`imageRect`, `sourcePoint`).

**States.** Before a value (or after a failed fetch with no earlier picture) the item shows the theme's
loading placeholder glyph, `[Icons] placeholder`. A failed fetch never clears a picture already shown; after
`stale-after` without a good fetch the picture dims and its age is written small in the corner. A file or
answer that arrives but cannot be decoded, or is over the byte or pixel cap, is an error tile naming the
path (never a URL's query string or credentials).

**Privacy.** URLs are logged without query strings or credentials; the disk cache key is a hash of the URL,
not the URL. Only `http(s)` URLs and local files are read.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui.colors import Color, theme
from LevityDash.lib.ui.colors.bound import BoundColor, isBound as isBoundColor
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.condition import parseSeconds
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap import overlays
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.loader import Loader
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.weathermap.pinpaint import (
	paintLeader, paintPoint as paintPinPoint, pointBox as pinPointBox,
)
from LevityDash.lib.ui.icons import placeholderIcon
from LevityDash.lib.ui.value_change import ChangeSpec, direction as changeDirection, parse as parseChange
from LevityDash.lib.valuesource import openValueSource
from qolkit import Unset

from .fit import (
	Fit, displaySource, fitGeometry, isLiteralSource, keyCredit, parseAlign, parseFit, parseFocus,
	parseRadius, parseTint, redactUrl,
)
from .load import LoadError, Rendered, loadRendered, renderBody
from .pins import (
	SLOT_FIELDS, PinDefaults, PinList, PinSet, PinSlots, ageText, formatPinText, mapGeo, parseBounds,
	parsePinDefaults, parsePins, parseStyle,
)

__all__ = ['Image']

log = LevityPluginLog.getChild('Image')

_FADE = ChangeSpec('fade')
_ERROR_TITLES = {
	'too-big': 'Picture is too large',
	'too-many-pixels': 'Picture has too many pixels',
	'decode': "Picture can't be read",
	'unsupported': "Picture format isn't supported",
}


def _flag(value) -> bool:
	if isinstance(value, str):
		return value.strip().lower() in ('1', 'true', 'yes', 'on')
	return bool(value)


def _luma(rgb) -> float:
	return 0.2126*rgb[0] + 0.7152*rgb[1] + 0.0722*rgb[2]


def _ageText(seconds: float) -> str:
	seconds = max(0.0, float(seconds))
	if seconds < 90:
		return f'{int(seconds)}s ago'
	if seconds < 90*60:
		return f'{int(seconds/60)}m ago'
	if seconds < 48*3600:
		return f'{int(seconds/3600)}h ago'
	return f'{int(seconds/86400)}d ago'


def _asNumber(value):
	"""A plain number from a slot field whatever a plugin published (a measurement, a number). None otherwise."""
	if value is None or value is Unset or isinstance(value, bool):
		return None
	try:
		number = float(value)
	except (TypeError, ValueError):
		return None
	return None if number != number else number


def _colorKey(spec):
	if isinstance(spec, dict):
		return repr(sorted((str(k), repr(v)) for k, v in spec.items()))
	return f'plain:{spec!r}'


class _Pin:
	"""One live pin: its shared `Point`, the colour and size it reads through, and its reading's age."""

	__slots__ = (
		'point', 'color_spec', 'size', 'precision', 'style', 'source', 'sources', 'raw', 'updated', 'stale',
		'prev_text', 'change_at', 'change_dur', 'change_style', 'change_dir', 'slot', 'shown', 'outage',
	)

	def __init__(self, point: overlays.Point, color_spec, size: float, precision, style: str):
		self.point = point
		self.color_spec = color_spec
		self.size = size
		self.precision = precision
		self.style = style
		self.source = None
		self.sources = []
		self.raw = None
		self.updated = None
		self.stale = False
		self.prev_text = None
		self.change_at = None
		self.change_dur = 0.0
		self.change_style = 'fade'
		self.change_dir = 1
		self.slot = None
		self.shown = True
		self.outage = False


class Image(Panel, tag='image'):
	"""A picture item. The settings are listed in the module docstring."""

	__exclude__ = {..., 'items'}
	_acceptsChildren = False
	quickLayer = True

	def __init__(self, *args, **kwargs):
		self._ready = False
		self._sourceSpec: Optional[str] = None
		self._value: Optional[str] = None
		self._keySource = None
		self._creditSource = None
		self._creditSpec: Optional[str] = None
		self._creditText: Optional[str] = None
		self._bytes: Optional[bytes] = None
		self._bytesSource: Optional[str] = None
		self._picture: Optional[Rendered] = None
		self._pictureSource: Optional[str] = None
		self._error: Optional[dict] = None
		self._errorSource: Optional[str] = None
		self._failedFor: Optional[str] = None
		self._lastGood: Optional[float] = None
		self._hadFailure = False
		self._stale = False
		self._localStamp = None
		self._token = 0
		self._serial = 0
		self._asked = set()
		self._loadJobKey = None
		self._renderJobKey = None
		self._renderedKey = None
		self._renderBox = None
		self._sourceSize: Optional[tuple[int, int]] = None
		self._warned: set = set()
		self._loader: Optional[Loader] = None
		self._refreshTimer: Optional[QTimer] = None
		self._staleTimer: Optional[QTimer] = None
		self._fadeFrom: Optional[QImage] = None
		self._fadeSpec: Optional[ChangeSpec] = None
		self._fadeStart = 0.0
		self._fadeTimer: Optional[QTimer] = None
		self._fadeFrame = None
		# settings
		self._fit = 'cover'
		self._radius = None
		self._align = 'center'
		self._focus = None
		self._refresh = None
		self._tint = 'none'
		self._credit = False
		self._caption: Optional[str] = None
		self._staleAfter: Optional[float] = 1800.0
		self._changeRaw = None
		self._changeSpec: Optional[ChangeSpec] = _FADE
		self._changeDisabled = False
		self._paintError = None
		self._quickSkip = getattr(self, '_quickSkip', False)
		# pin layer (task 54): settings and live pin state
		self._pinsRaw = None
		self._pinsParsed = None
		self._pinDefaultsRaw = None
		self._pinDefaults = PinDefaults()
		self._bounds: Optional[tuple] = None
		self._pins: list[_Pin] = []
		self._pinSources: list = []
		self._pinBounds: dict = {}
		self._pinColorFeeds: dict = {}
		self._pinColorValues: dict = {}
		self._pinWarned: set = set()
		self._slotFields: dict = {}
		self._slotCount = None
		self._slotCountSeen = False
		self._slotOutageSince = None
		self._pinLayer: Optional[overlays.Layer] = None
		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		self._loader = Loader(workers=2)
		self._refreshTimer = QTimer()
		self._refreshTimer.timeout.connect(self._refreshNow)
		self._staleTimer = QTimer()
		self._staleTimer.setSingleShot(True)
		self._staleTimer.timeout.connect(self._checkStale)
		self._fadeTimer = QTimer()
		self._fadeTimer.setInterval(33)
		self._fadeTimer.timeout.connect(self._fadeStep)
		self._pinStaleTimer = QTimer()
		self._pinStaleTimer.setSingleShot(True)
		self._pinStaleTimer.timeout.connect(self._pinStaleTick)
		self._pinAnimTimer = QTimer()
		self._pinAnimTimer.setInterval(33)   # 30 fps only while a pin's reading is changing
		self._pinAnimTimer.timeout.connect(self._pinAnimTick)
		self._ready = True
		self.signals.resized.connect(self._resized)
		theme.on_change(self._themeChanged, call_now=False)
		self._rebindSource()
		self._rebindCredit()
		self._rebindPins()
		self._restartTimers()

	# -- life ---------------------------------------------------------------------------------

	@property
	def isEmpty(self) -> bool:
		return False

	def release(self):
		"""Stop the timers and let go of every source and the loader. A reload and `delete` both end here."""
		self._ready = False
		for timer in (getattr(self, '_refreshTimer', None), getattr(self, '_staleTimer', None),
		              getattr(self, '_fadeTimer', None), getattr(self, '_pinStaleTimer', None),
		              getattr(self, '_pinAnimTimer', None)):
			if timer is not None:
				timer.stop()
		self._releasePins()
		if (loader := self._loader) is not None:
			self._loader = None
			loader.close()
		if (source := self._keySource) is not None:
			self._keySource = None
			try:
				source.release()
			except Exception:  # noqa: BLE001
				pass
		if (source := self._creditSource) is not None:
			self._creditSource = None
			try:
				source.release()
			except Exception:  # noqa: BLE001
				pass

	def delete(self):
		self.release()
		super().delete()

	# -- settings helpers (defined before the properties that use them) -----------------------

	def _sourceChanged(self, *_):
		if getattr(self, '_ready', False):
			self._rebindSource()

	def _creditChanged(self, *_):
		if getattr(self, '_ready', False):
			self._rebindCredit()
			self.update()

	def _settingsChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._renderedKey = None
		self._maybeRequest()
		self.update()

	def _radiusChanged(self, *_):
		if getattr(self, '_ready', False):
			self.update()

	def _refreshChanged(self, *_):
		if getattr(self, '_ready', False):
			self._restartTimers()
			self.update()

	def _staleChanged(self, *_):
		if getattr(self, '_ready', False):
			self._checkStale()
			self.update()

	def _changeChanged(self, *_):
		if getattr(self, '_ready', False):
			self.update()

	def _resized(self, *_):
		if getattr(self, '_ready', False):
			self._maybeRequest()
			self.update()

	def _themeChanged(self, active=None):
		if not getattr(self, '_ready', False):
			return
		if self._tint != 'none':
			self._renderedKey = None
			self._maybeRequest()
		self.update()

	def _pinsChanged(self, *_):
		if getattr(self, '_ready', False):
			self._rebindPins()

	def _pinDefaultsChanged(self, *_):
		if getattr(self, '_ready', False):
			self._rebindPins()

	def _boundsChanged(self, *_):
		if getattr(self, '_ready', False):
			self._rebindPins()

	# -- pins (task 54) ------------------------------------------------------------------------

	def _warnPinOnce(self, tag, message: str):
		if tag not in self._pinWarned:
			self._pinWarned.add(tag)
			log.warning(message)

	def _releasePins(self):
		sources, self._pinSources = getattr(self, '_pinSources', []), []
		for source in sources:
			try:
				source.release()
			except Exception:  # noqa: BLE001
				pass
		for pin in getattr(self, '_pins', []):
			if pin.source is not None and pin.source not in sources:
				try:
					pin.source.release()
				except Exception:  # noqa: BLE001
					pass
			pin.source = None
		self._pins = []
		self._pinBounds = {}
		self._pinColorFeeds = {}
		self._pinColorValues = {}
		self._slotFields = {}
		self._slotCount = None
		self._slotCountSeen = False
		self._slotOutageSince = None
		if hasattr(self, '_slotLimit'):
			self._slotLimit = 0
		for timer in (getattr(self, '_pinStaleTimer', None), getattr(self, '_pinAnimTimer', None)):
			if timer is not None:
				timer.stop()

	def _rebindPins(self):
		if not getattr(self, '_ready', False):
			return
		self._releasePins()
		try:
			self._pinDefaults = parsePinDefaults(self._pinDefaultsRaw)
		except Exception as error:  # noqa: BLE001 - a bad pin-defaults must not take the board down
			self._warnPinOnce(('defaults', repr(error)), f'image pin-defaults could not be read ({error!r}); using the defaults')
			self._pinDefaults = PinDefaults()
		try:
			parsed = parsePins(self._pinsRaw) if self._pinsRaw is not None else None
		except Exception as error:  # noqa: BLE001
			self._warnPinOnce(('pins', repr(error)), f'image pins could not be read ({error!r}); the pins are left out')
			parsed = None
		self._pinsParsed = parsed
		defaults = self._pinDefaults
		self._pinLayer = overlays.Layer(
			kind=defaults.style or 'dot', shape='dot', color='accent', flash=0.0, fade=1e12, floor=1.0,
			label=False, label_size=1.05, max=512,
		)
		if parsed is None:
			self.update()
			return
		if isinstance(parsed, PinSet):
			self._buildFixedPins(PinList(parsed.pins), defaults)
			if parsed.slots is not None:
				self._buildSlotPins(parsed.slots, defaults)
		elif isinstance(parsed, PinSlots):
			self._buildSlotPins(parsed, defaults)
		else:
			self._buildFixedPins(parsed, defaults)
		self.update()
		self._schedulePinStale()

	def _buildFixedPins(self, parsed: PinList, defaults: PinDefaults):
		now = time.time()
		for index, spec in enumerate(parsed.pins):
			x, y = spec.x, spec.y
			if x is None or y is None:
				if self._bounds is None:
					self._warnPinOnce(('bounds', index, spec.lat, spec.lon), f'image pin {spec.label or index!r} has lat/lon but the image has no bounds; it is left out')
					continue
				x, y = mapGeo(spec.lat, spec.lon, self._bounds)
			style = spec.style or defaults.style or 'dot'
			key = spec.key
			point = overlays.Point(
				lat=spec.lat if spec.lat is not None else 0.0, lon=spec.lon if spec.lon is not None else 0.0,
				time=now, id=spec.id, label=spec.label, x=x, y=y, kind=style, key=key,
			)
			pin = _Pin(
				point, spec.color if spec.color is not None else defaults.color,
				spec.size if spec.size is not None else defaults.size,
				spec.precision if spec.precision is not None else defaults.precision, style,
			)
			self._pins.append(pin)
			self._registerPinColor(pin.color_spec)
			if key:
				try:
					source = openValueSource(key, f'image pin {spec.label or key!r}', 'the pin shows no reading')
				except Exception as error:  # noqa: BLE001
					log.warning(f'image pin key {key!r} could not be opened: {error!r}')
					source = None
				if source is not None:
					pin.source = source
					self._pinSources.append(source)
					source.subscribe(lambda value, pin=pin: self._pinValue(pin, value))
					current = source.get()
					if current is not Unset:
						self._pinValue(pin, current, initial=True)

	def _buildSlotPins(self, parsed: PinSlots, defaults: PinDefaults):
		self._slotLimit = parsed.slots
		self._slotFields = {}
		self._openSlotSource(f'{parsed.prefix}.count', None, 'count')
		for n in range(1, parsed.slots + 1):
			for field in SLOT_FIELDS:
				self._openSlotSource(f'{parsed.prefix}.{n}.{field}', n, field)

	def _openSlotSource(self, key: str, slot, field: str):
		try:
			source = openValueSource(key, f'image pin {key}', 'the pin shows no reading')
		except Exception as error:  # noqa: BLE001
			log.warning(f'image pin slot {key!r} could not be opened: {error!r}')
			return
		if source is None:
			return
		self._pinSources.append(source)
		source.subscribe(lambda value, slot=slot, field=field: self._slotValue(slot, field, value))
		current = source.get()
		if current is not Unset:
			self._slotValue(slot, field, current)

	def _slotValue(self, slot, field: str, value):
		if value is Unset:
			return
		if field == 'count':
			if value is None:
				if self._slotCountSeen and self._slotOutageSince is None:
					self._slotOutageSince = time.time()
				self._slotCount = None
			else:
				number = _asNumber(value)
				if number is not None:
					count = max(0, int(round(number)))
					was_outage = self._slotOutageSince is not None
					self._slotCountSeen = True
					self._slotCount = count
					self._slotOutageSince = None
					if was_outage:
						now = time.time()
						for pin in self._pins:
							if pin.slot is not None:
								pin.outage = False
								if pin.raw is not None:
									pin.updated = now
			self._updateSlotVisibility()
			self.update()
			self._schedulePinStale()
			return
		fields = self._slotFields.setdefault(slot, {})
		if value is None:
			fields.pop(field, None)
		else:
			fields[field] = value
		if field in ('x', 'y', 'lat', 'lon'):
			self._ensureSlotPin(slot)
		elif field == 'label':
			pin = self._slotPin(slot)
			if pin is not None:
				pin.point.label = None if value is None else str(value)
		elif field == 'kind':
			pin = self._slotPin(slot)
			if pin is not None:
				try:
					style = parseStyle(value)
				except ValueError:
					style = self._pinDefaults.style or 'dot'
				pin.style = style
				pin.point.kind = style
		elif field == 'value':
			pin = self._ensureSlotPin(slot)
			if pin is not None:
				initial = pin.raw is None and pin.change_at is None
				self._pinValue(pin, value, initial=initial)
		self.update()

	def _slotPin(self, slot):
		for pin in self._pins:
			if pin.slot == slot:
				return pin
		return None

	def _ensureSlotPin(self, slot):
		pin = self._slotPin(slot)
		fields = self._slotFields.get(slot, {})
		x = _asNumber(fields.get('x'))
		y = _asNumber(fields.get('y'))
		lat = _asNumber(fields.get('lat'))
		lon = _asNumber(fields.get('lon'))
		if (x is None or y is None) and lat is not None and lon is not None:
			if self._bounds is None:
				if pin is None:
					self._warnPinOnce(('slot-bounds', slot), f'image pin slot {slot} has lat/lon but the image has no bounds; it is left out')
				return pin
			x, y = mapGeo(lat, lon, self._bounds)
		if x is None or y is None:
			return pin
		if pin is None:
			style = 'dot'
			if fields.get('kind') is not None:
				try:
					style = parseStyle(fields['kind'])
				except ValueError:
					style = self._pinDefaults.style or 'dot'
			else:
				style = self._pinDefaults.style or 'dot'
			label = fields.get('label')
			point = overlays.Point(
				lat=lat if lat is not None else 0.0, lon=lon if lon is not None else 0.0, time=time.time(),
				label=None if label is None else str(label), x=x, y=y, kind=style,
			)
			pin = _Pin(point, self._pinDefaults.color, self._pinDefaults.size, self._pinDefaults.precision, style)
			pin.slot = slot
			pin.outage = self._slotOutageSince is not None
			self._pins.append(pin)
			self._registerPinColor(pin.color_spec)
			if fields.get('label') is not None:
				pin.point.label = str(fields['label'])
			if fields.get('kind') is not None:
				try:
					pin.style = parseStyle(fields['kind'])
					pin.point.kind = pin.style
				except ValueError:
					pass
			if 'value' in fields:
				self._pinValue(pin, fields['value'], initial=True)
			self._updateSlotVisibility()
		else:
			pin.point.x = x
			pin.point.y = y
			if lat is not None:
				pin.point.lat, pin.point.lon = lat, lon if lon is not None else 0.0
		return pin

	def _updateSlotVisibility(self):
		count = self._slotCount
		outage = self._slotOutageSince is not None
		for pin in self._pins:
			if pin.slot is None:
				continue
			pin.shown = count is None or pin.slot <= count
			pin.outage = outage

	def _registerPinColor(self, spec):
		if spec is None:
			return
		key = _colorKey(spec)
		if not (isinstance(spec, dict) and isBoundColor(spec)):
			return
		if key not in self._pinBounds:
			try:
				bound = BoundColor(spec)
			except Exception as error:  # noqa: BLE001 - a bad colour must not take the board down
				self._warnPinOnce(('colour', key), f'image pin colour {spec!r} could not be read ({error!r}); using the accent')
				self._pinBounds[key] = None
				return
			self._pinBounds[key] = bound
		bound = self._pinBounds.get(key)
		if bound is None or bound.of == 'value' or key in self._pinColorFeeds:
			return
		try:
			source = openValueSource(bound.of, f'pin colour {bound.of}', 'the pins keep their fallback colour')
		except Exception as error:  # noqa: BLE001
			log.warning(f'image pin colour key {bound.of!r} could not be opened: {error!r}')
			return
		if source is None:
			return
		self._pinColorFeeds[key] = source
		self._pinSources.append(source)
		source.subscribe(lambda value, key=key: self._pinColorValue(key, value))
		current = source.get()
		if current is not Unset:
			self._pinColorValue(key, current)

	def _pinColorValue(self, key, value):
		self._pinColorValues[key] = None if value is Unset else value
		self.update()

	def _pinColor(self, pin: _Pin) -> Color:
		spec = pin.color_spec
		key = _colorKey(spec)
		try:
			if isinstance(spec, dict) and isBoundColor(spec):
				bound = self._pinBounds.get(key)
				if bound is None:
					return Color.decode('$muted')
				raw = pin.raw if bound.of == 'value' else self._pinColorValues.get(key)
				colour = bound.colorFor(raw) if raw is not None else None
				if colour is None:
					if pin.raw is None and bound.fallback is None:
						colour = Color.decode('$muted')
					elif bound.fallback is not None:
						colour = bound.fallback
					else:
						colour = Color.decode('$muted')
				return colour
			return Color.decode(spec)
		except Exception as error:  # noqa: BLE001
			self._warnPinOnce(('colour', key), f'image pin colour {spec!r} could not be read ({error!r}); using the accent')
			return Color.decode('$accent')

	def _pinShowLabels(self) -> bool:
		mode = self._pinDefaults.label if self._pinDefaults else 'on-near'
		if mode == 'always':
			return True
		if mode == 'off':
			return False
		return self._densityName() == 'near'

	def _pinShowUnits(self) -> bool:
		mode = self._pinDefaults.units if self._pinDefaults else 'on-near'
		if mode == 'always':
			return True
		if mode == 'off':
			return False
		return self._densityName() == 'near'

	def _pinTextFor(self, pin: _Pin, raw):
		if raw is None:
			return None
		return formatPinText(raw, pin.precision, units=self._pinShowUnits())

	def _pinValue(self, pin: _Pin, value, initial: bool = False):
		if value is Unset:
			value = None
		old_raw = pin.raw
		old_text = self._pinTextFor(pin, old_raw)
		new_text = self._pinTextFor(pin, value)
		spec = self._pinDefaults.change if self._pinDefaults else None
		if (not initial and spec is not None and old_raw is not None and value is not None
				and old_text and new_text and old_text != new_text):
			pin.prev_text = old_text
			pin.change_at = time.monotonic()
			pin.change_dur = max(0.001, float(spec.duration))
			pin.change_style = spec.style
			pin.change_dir = changeDirection(old_text, new_text) or 1
			self._startPinAnim()
		else:
			pin.prev_text = None
			pin.change_at = None
		pin.raw = value
		pin.stale = False
		pin.updated = None if value is None else time.time()
		self._schedulePinStale()
		self.update()

	def _pinStaleState(self, pin: _Pin, now: float):
		if pin.outage:
			since = self._slotOutageSince
			return True, (max(0.0, now - since) if since is not None else None)
		if pin.raw is None:
			return False, None
		limit = self._pinDefaults.stale_after if self._pinDefaults else None
		if not limit or pin.updated is None:
			return False, None
		age = max(0.0, now - pin.updated)
		return age > limit, age

	def _refreshPinStale(self):
		now = time.time()
		for pin in self._pins:
			pin.stale, _age = self._pinStaleState(pin, now)
		return now

	def _schedulePinStale(self):
		timer = getattr(self, '_pinStaleTimer', None)
		if timer is None or not getattr(self, '_ready', False):
			return
		timer.stop()
		now = time.time()
		limit = self._pinDefaults.stale_after if self._pinDefaults else None
		deadline = None
		any_stale = False
		for pin in self._pins:
			if pin.outage:
				any_stale = True
				continue
			if pin.raw is None:
				continue
			if not limit or pin.updated is None:
				continue
			if now - pin.updated > limit:
				any_stale = True
				continue
			at = pin.updated + limit
			if deadline is None or at < deadline:
				deadline = at
		if deadline is not None:
			delay = max(0.0, deadline - now)
			timer.start(int(min(delay*1000, 3600_000)) + 50)
		elif any_stale:
			timer.start(60_000)   # keep the age words moving while stale

	def _pinStaleTick(self):
		if not getattr(self, '_ready', False):
			return
		self._refreshPinStale()
		self.update()
		self._schedulePinStale()

	def _startPinAnim(self):
		timer = getattr(self, '_pinAnimTimer', None)
		if timer is None or not getattr(self, '_ready', False):
			return
		if self.isVisible() and not timer.isActive():
			timer.start()

	def _pinAnimTick(self):
		if not self.isVisible():
			self._pinAnimTimer.stop()
			return
		now = time.monotonic()
		active = any(pin.prev_text and pin.change_at is not None and now - pin.change_at < pin.change_dur for pin in self._pins)
		if not active:
			self._pinAnimTimer.stop()
		self.update()

	def _pinPosition(self, point: overlays.Point) -> QPointF:
		x = 0.5 if point.x is None else point.x
		y = 0.5 if point.y is None else point.y
		return self.sourcePoint(x, y)

	def _drawPinAge(self, painter: QPainter, rect: QRectF, box: QRectF, base: float, age: float):
		text = ageText(age)
		active = theme.active()
		font = QFont(active.font('body'))
		font.setPixelSize(int(max(8.0, round(base*0.85))))
		painter.save()
		painter.setFont(font)
		metrics = QFontMetricsF(font)
		width = metrics.horizontalAdvance(text)
		height = metrics.height()
		left = box.left()
		top = box.bottom() + 2
		if top + height > rect.bottom() - 2:
			top = box.top() - height - 2
		if top < rect.top() + 2:
			top = rect.top() + 2
		left = max(rect.left() + 2, min(left, rect.right() - 2 - width))
		back = active.color('background').QColor
		back.setAlpha(110)
		painter.setPen(Qt.PenStyle.NoPen)
		painter.setBrush(QBrush(back))
		painter.drawRoundedRect(QRectF(left - 2, top - 1, width + 4, height + 2), 2, 2)
		ink = active.color('muted').QColor
		ink.setAlpha(235)
		painter.setPen(ink)
		painter.drawText(QPointF(left, top + metrics.ascent()), text)
		painter.restore()

	def _paintPins(self, painter: QPainter, rect: QRectF):
		if not self._pins:
			return
		now = time.time()
		mono = time.monotonic()
		defaults = self._pinDefaults
		layer = self._pinLayer
		if layer is None:
			layer = self._pinLayer = overlays.Layer(shape='dot', color='accent', flash=0.0, fade=1e12, floor=1.0)
		layer.kind = defaults.style or 'dot'
		layer.shape = 'dot'
		layer.color = 'accent'
		layer.label = self._pinShowLabels()
		layer.label_size = 1.05
		layer.flash = 0.0
		layer.fade = 1e12
		layer.floor = 1.0
		entries = []
		for pin in self._pins:
			if not pin.shown:
				continue
			point = pin.point
			style = pin.style or defaults.style or 'dot'
			point.kind = style
			at = self._pinPosition(point)
			px, py = at.x(), at.y()
			base = max(3.0, min(rect.width(), rect.height())*pin.size/2.0)
			text = self._pinTextFor(pin, pin.raw) if style in ('value', 'alert') else None
			point.text = text
			point.color = self._pinColor(pin).QColor.name()
			stale, age = self._pinStaleState(pin, now)
			pin.stale = stale
			if pin.prev_text and pin.change_at is not None:
				phase = (mono - pin.change_at)/max(0.001, pin.change_dur)
				if phase >= 1.0:
					pin.prev_text = None
					pin.change_at = None
					point.prev_text = None
					point.text_phase = 1.0
				else:
					point.prev_text = pin.prev_text
					point.text_phase = phase
					point.text_style = pin.change_style
					point.text_direction = pin.change_dir
			else:
				point.prev_text = None
				point.text_phase = 1.0
			point.anchor = None
			entries.append((pin, point, px, py, base, stale, age))
		if not entries:
			self._schedulePinStale()
			return
		boxes = [pinPointBox(layer, point, px, py, base, rect) for _pin, point, px, py, base, _s, _a in entries]
		gap = min(rect.width(), rect.height())*0.004
		bounds = (rect.left(), rect.top(), rect.right(), rect.bottom())
		offsets = overlays.separate([(b.left(), b.top(), b.width(), b.height()) for b in boxes], gap=gap, bounds=bounds)
		active = theme.active()
		leader = active.color('muted').QColor
		leader.setAlpha(135)
		for (pin, point, px, py, base, stale, age), box, (dx, dy) in zip(entries, boxes, offsets):
			nx, ny = px + dx, py + dy
			moved = abs(dx) > 0.5 or abs(dy) > 0.5
			opacity = 0.48 if stale else 1.0
			painter.save()
			if moved:
				point.anchor = (px, py)
				painter.save()
				painter.setOpacity(min(opacity, 1.0))
				paintLeader(painter, px, py, nx, ny, leader, max(1.0, min(rect.width(), rect.height())*0.0015))
				painter.restore()
			painter.setOpacity(opacity)
			paintPinPoint(painter, layer, point, now, nx, ny, base, 0.0, (), bounds=rect)
			painter.restore()
			if stale and age is not None:
				painter.save()
				painter.setOpacity(0.85)
				moved_box = box.translated(dx, dy)
				self._drawPinAge(painter, rect, moved_box, base, age)
				painter.restore()
		self._schedulePinStale()

	# -- data ---------------------------------------------------------------------------------

	def _folders(self) -> list[Path]:
		"""Where a relative fixed file is looked for: the board's folder, then the config, then a pack's."""
		out, seen = [], set()

		def add(path):
			try:
				folder = Path(path)
			except Exception:  # noqa: BLE001
				return
			if folder not in seen:
				seen.add(folder)
				out.append(folder)

		scene = self.scene()
		base = getattr(scene, 'base', None) if scene is not None else None
		file_path = getattr(base, 'filePath', None)
		if file_path is not None:
			path = file_path.path if hasattr(file_path, 'path') else file_path
			if path:
				add(Path(path).parent)
		try:
			from LevityDash.lib.ui.colors import wallpaper
			for folder in wallpaper.searchFolders:
				add(folder)
		except Exception:  # noqa: BLE001
			pass
		try:
			from LevityDash.lib.config import userConfig
			add(userConfig.userPath.path / 'images')
		except Exception:  # noqa: BLE001
			pass
		try:
			from LevityDash.lib.addons import addOns
			for addon in addOns().values():
				if getattr(addon, 'contentsUsed', False):
					add(addon.folder)
					add(addon.folder / 'images')
		except Exception:  # noqa: BLE001
			pass
		return out

	def _rebindSource(self):
		if (old := self._keySource) is not None:
			self._keySource = None
			try:
				old.release()
			except Exception:  # noqa: BLE001
				pass
		spec = self._sourceSpec
		if spec is None:
			self._setValue(None)
			return
		if isLiteralSource(spec):
			self._setValue(spec)
			return
		try:
			source = openValueSource(spec, f'image source {spec}', 'the picture stays empty')
		except Exception as error:  # noqa: BLE001 - a bad key must not abort the dashboard
			log.warning(f'image source {spec!r}: {error!r}; it stays empty')
			source = None
		if source is None:
			self._setValue(None)
			return
		self._keySource = source
		source.subscribe(self._keyValue)
		current = source.get()
		if current is not Unset and current is not None:
			self._keyValue(current)
		else:
			self._setValue(None)

	def _keyValue(self, value):
		if value is None or value is Unset:
			self._setValue(None)
			return
		text = str(getattr(value, 'value', value)).strip()
		self._setValue(text or None)

	def _rebindCredit(self):
		if (old := self._creditSource) is not None:
			self._creditSource = None
			self._creditSpec = None
			self._creditText = None
			try:
				old.release()
			except Exception:  # noqa: BLE001
				pass
		if not self._credit or self._sourceSpec is None or isLiteralSource(self._sourceSpec):
			self.update()
			return
		credit_key = keyCredit(self._sourceSpec)
		if not credit_key:
			self.update()
			return
		try:
			source = openValueSource(credit_key, f'image credit {credit_key}', 'no credit line')
		except Exception as error:  # noqa: BLE001
			log.warning(f'image credit {credit_key!r}: {error!r}')
			source = None
		if source is None:
			self.update()
			return
		self._creditSource = source
		self._creditSpec = credit_key
		source.subscribe(self._creditValue)
		current = source.get()
		if current is not Unset and current is not None:
			self._creditValue(current)
		self.update()

	def _creditValue(self, value):
		text = None if value in (None, Unset) else str(getattr(value, 'value', value)).strip() or None
		if text != self._creditText:
			self._creditText = text
			self.update()

	def _setValue(self, text: Optional[str]):
		changed = text != self._value
		self._value = text
		if changed:
			self._token += 1
			self._loadJobKey = None
			self._renderJobKey = None
			self._asked.clear()
			self._bytes = None
			self._bytesSource = None
			self._localStamp = None
			self._error = None
			self._errorSource = None
			self._failedFor = None
			self._hadFailure = False
			self._stale = False
			self._renderedKey = None
			self._stopFade()
			if text is None:
				self._picture = None
				self._pictureSource = None
				self._sourceSize = None
				self._lastGood = None
				self._staleTimer.stop()
				self._refreshTimer.stop()
			else:
				self._restartTimers()
				self._maybeRequest()
				if self._lastGood is None:
					self._lastGood = time.time()
			self.update()

	def _restartTimers(self):
		if not getattr(self, '_ready', False) or self._refreshTimer is None:
			return
		self._refreshTimer.stop()
		if self._value is not None and self._refresh:
			interval = max(50, int(round(float(self._refresh)*1000)))
			self._refreshTimer.start(interval)

	def _refreshNow(self):
		if not getattr(self, '_ready', False) or self._value is None:
			return
		self._requestLoad(have_image=self._picture is not None and self._pictureSource == self._value)

	def _scale(self) -> float:
		scene = self.scene()
		views = scene.views() if scene is not None else []
		if views:
			view = views[0]
			try:
				return max(1.0, float(view.devicePixelRatioF()) * abs(float(view.transform().m11())))
			except Exception:  # noqa: BLE001
				return 1.0
		return 1.0

	def _boxPixels(self) -> tuple[int, int]:
		rect = self.marginRect
		scale = self._scale()
		return max(1, int(round(rect.width()*scale))), max(1, int(round(rect.height()*scale)))

	def _tintStops(self):
		if self._tint == 'none':
			return None
		try:
			active = theme.active()

			def rgb(token):
				colour = active.color(token).QColor
				return colour.red(), colour.green(), colour.blue()

			if self._tint == 'mono':
				bg, text = rgb('background'), rgb('text')
				try:
					muted = rgb('muted')
				except Exception:  # noqa: BLE001
					muted = None
				low, high = (bg, text) if _luma(bg) <= _luma(text) else (text, bg)
				if muted is not None and _luma(low) < _luma(muted) < _luma(high):
					return ((0.0, low), (0.5, muted), (1.0, high))
				return ((0.0, low), (1.0, high))
			bg, accent = rgb('background'), rgb('accent')
			low, high = (bg, accent) if _luma(bg) <= _luma(accent) else (accent, bg)
			return ((0.0, low), (1.0, high))
		except Exception:  # noqa: BLE001 - no theme yet
			return None

	def _geometryKey(self):
		w, h = self._boxPixels()
		return (w, h, self._fit, self._align, self._focus, self._tint, self._tintStops())

	def _maybeRequest(self):
		if not getattr(self, '_ready', False) or self._loader is None or self._value is None:
			return
		geom = self._geometryKey()
		if self._error is not None and self._errorSource == self._value:
			return
		if self._failedFor == self._value:
			return
		if self._bytes is not None and self._bytesSource == self._value:
			if self._renderedKey == geom or self._renderJobKey is not None:
				return
			self._requestRender(geom)
			return
		if self._loadJobKey is not None:
			return
		self._requestLoad(have_image=self._picture is not None and self._pictureSource == self._value)

	def _requestLoad(self, have_image: bool):
		if not getattr(self, '_ready', False) or self._loader is None or self._value is None:
			return
		if self._loadJobKey is not None:
			return
		token = self._token
		source = self._value
		geom = self._geometryKey()
		serial = self._serial = self._serial + 1
		job_key = ('load', token, serial)
		self._loadJobKey = job_key
		folders = self._folders()
		tint_stops = self._tintStops()
		fit, align, focus, tint = self._fit, self._align, self._focus, self._tint
		box = geom[:2]
		stamp = self._localStamp if self._bytesSource == source else None
		display = displaySource(source)

		def job():
			try:
				return loadRendered(
					source, folders, box=box, fit=fit, align=align, focus=focus, tint=tint,
					tint_stops=tint_stops, have_image=have_image, previous_stamp=stamp,
				)
			except LoadError as error:
				if not error.display:
					error.display = display
				raise

		asked = self._asked

		def done(key, result, error):
			if token != self._token:
				return
			if self._loadJobKey == job_key:
				self._loadJobKey = None
			asked.discard(job_key)
			self._onLoaded(token, job_key, geom, result, error)

		if self._loader.request(job_key, job, done):
			asked.add(job_key)
		else:
			self._loadJobKey = None

	def _requestRender(self, geom):
		if not getattr(self, '_ready', False) or self._loader is None or self._bytes is None:
			return
		if self._renderJobKey is not None:
			return
		token = self._token
		body = self._bytes
		serial = self._serial = self._serial + 1
		job_key = ('render', token, serial)
		self._renderJobKey = job_key
		fit, align, focus, tint = self._fit, self._align, self._focus, self._tint
		tint_stops = self._tintStops()
		box = geom[:2]
		display = displaySource(self._value or '')

		def job():
			return renderBody(body, box=box, fit=fit, align=align, focus=focus, tint=tint,
			                  tint_stops=tint_stops, display=display)

		def done(key, result, error):
			if token != self._token:
				return
			if self._renderJobKey == job_key:
				self._renderJobKey = None
			self._onRendered(token, job_key, geom, result, error)

		if not self._loader.request(job_key, job, done):
			self._renderJobKey = None

	def _onLoaded(self, token, job_key, geom, result, error):
		if error is not None:
			self._loadFailed(error)
			return
		if result is None:
			return
		if result.not_modified:
			if result.failed or result.stale:
				self._hadFailure = True
				self._warnFailure()
			else:
				self._succeeded(result.saved_at or time.time())
			self._checkStale()
			self.update()
			return
		self._bytes = result.body
		self._bytesSource = self._value
		self._localStamp = result.stamp
		if result.failed or result.stale:
			self._applyPicture(result, geom, crossfade=False)
			self._lastGood = result.saved_at
			self._hadFailure = True
			self._warnFailure()
		else:
			self._applyPicture(result, geom, crossfade=True)
			self._succeeded(result.saved_at or time.time())
		self._checkStale()
		self.update()

	def _onRendered(self, token, job_key, geom, result, error):
		if error is not None:
			if isinstance(error, LoadError) and error.tile:
				self._showError(error)
			else:
				log.warning(f'image {displaySource(self._value or "")}: could not render ({error!r})')
			return
		if result is None or result.image is None:
			return
		self._picture = result
		self._renderedKey = geom
		self._renderBox = geom[:2]
		self._sourceSize = result.source_size
		self.update()

	def _succeeded(self, saved_at: float):
		self._lastGood = saved_at
		self._hadFailure = False
		self._failedFor = None
		self._error = None
		self._errorSource = None
		self._stale = False

	def _applyPicture(self, result: Rendered, geom, crossfade: bool):
		old = self._picture
		self._picture = result
		self._pictureSource = self._value
		self._renderedKey = geom
		self._renderBox = geom[:2]
		self._sourceSize = result.source_size
		self._error = None
		self._errorSource = None
		self._failedFor = None
		if crossfade and old is not None and old.image is not None and result.image is not None and not self._changeDisabled:
			spec = self._changeSpec or _FADE
			self._fadeFrom = old.image
			self._fadeSpec = spec
			self._fadeStart = time.monotonic()
			self._fadeTimer.start()
		else:
			self._stopFade()

	def _stopFade(self):
		self._fadeFrom = None
		self._fadeSpec = None
		if getattr(self, '_fadeTimer', None) is not None:
			self._fadeTimer.stop()

	def _fadeStep(self):
		if self._fadeFrom is None:
			self._fadeTimer.stop()
			return
		if self._fadeProgress() >= 1.0:
			self._stopFade()
		self.update()

	def _fadeProgress(self) -> float:
		if self._fadeFrom is None or self._fadeSpec is None:
			return 1.0
		duration = max(1e-3, float(self._fadeSpec.duration))
		return min(1.0, max(0.0, (time.monotonic() - self._fadeStart)/duration))

	def _warnFailure(self):
		source = self._value
		if source is None:
			return
		tag = ('fetch', redactUrl(source))
		if tag not in self._warned:
			self._warned.add(tag)
			log.warning(f'image {redactUrl(source)} could not be fetched; keeping the last picture')
		self._failedFor = source

	def _loadFailed(self, error):
		if isinstance(error, LoadError) and error.tile:
			self._showError(error)
			return
		message = ''
		if isinstance(error, LoadError):
			message = error.detail or error.kind
			display = error.display or displaySource(self._value or '')
		else:
			display = displaySource(self._value or '')
			message = type(error).__name__
		if isinstance(error, LoadError) and error.kind == 'not-found':
			display = error.display or display
		tag = ('fetch', display)
		if tag not in self._warned:
			self._warned.add(tag)
			where = redactUrl(self._value or '') if self._value and not display else display
			log.warning(f'image {where} could not be loaded ({message}); keeping the last picture')
		self._hadFailure = True
		if self._value:
			self._failedFor = self._value
		self._checkStale()
		self.update()

	def _showError(self, error: LoadError):
		path = error.display or displaySource(self._value or '')
		title = _ERROR_TITLES.get(error.kind, "Picture can't be shown")
		self._error = {'kind': error.kind, 'path': path, 'title': title}
		self._errorSource = self._value
		self._picture = None
		self._pictureSource = None
		self._sourceSize = None
		self._bytes = None
		self._bytesSource = None
		self._stopFade()
		tag = ('error', path)
		if tag not in self._warned:
			self._warned.add(tag)
			log.warning(f'image {path}: {title} ({error.detail or error.kind})')
		self.update()

	def _checkStale(self):
		if not getattr(self, '_ready', False):
			return
		now = time.time()
		last = self._lastGood
		if last is None:
			return
		tracked = bool(self._hadFailure or self._refresh)
		limit = self._staleAfter
		stale = False
		if self._picture is not None and limit and tracked and now - last > float(limit):
			stale = True
		if stale != self._stale:
			self._stale = stale
			self.update()
		if self._picture is None or not limit or not tracked or stale:
			return
		remaining = float(limit) - (now - last)
		if remaining > 0:
			self._staleTimer.start(int(min(remaining, 3600)*1000) + 50)

	# -- box model, shared with task 54's pin layer -------------------------------------------

	def pictureFit(self) -> Optional[Fit]:
		"""The fitted picture's geometry in the item's own coordinates; None before a picture size is known."""
		if not self._sourceSize:
			return None
		rect = QRectF(self.marginRect)
		fit = fitGeometry(self._sourceSize[0], self._sourceSize[1], rect.width(), rect.height(),
		                  self._fit, self._align, self._focus)
		dx, dy, dw, dh = fit.dest
		return Fit((rect.x() + dx, rect.y() + dy, dw, dh), fit.source, fit.fit)

	def imageRect(self) -> QRectF:
		"""The stable inner rectangle the picture occupies (the whole margin box when nothing is known)."""
		fit = self.pictureFit()
		if fit is None:
			return QRectF(self.marginRect)
		return QRectF(*fit.dest)

	def sourcePoint(self, x: float, y: float) -> QPointF:
		"""A 0..1 share of the picture in item coordinates, for pins; the centre before a picture size is known."""
		fit = self.pictureFit()
		if fit is None:
			rect = QRectF(self.marginRect)
			return rect.topLeft() + QPointF(rect.width()*x, rect.height()*y)
		bx, by = fit.toBox(x, y)
		return QPointF(bx, by)

	# -- painting -----------------------------------------------------------------------------

	def _cornerRadius(self, rect: QRectF) -> float:
		value = self._radius
		if value is None:
			return 0.0
		if isinstance(value, str):
			return min(rect.width(), rect.height())*float(value.rstrip('%'))/100.0
		return float(value)

	def _dimAlpha(self) -> float:
		return 0.62 if self._stale else 1.0

	def _showText(self) -> bool:
		"""Credit and caption ride on the picture across a room and hide at the up-close (`near`) density."""
		return self._densityName() != 'near'

	def _densityName(self):
		try:
			from LevityDash.lib.ui import density
			from LevityDash.lib.config import userConfig
			scene = self.scene()
			base = getattr(scene, 'base', None) if scene is not None else None
			dashboard = getattr(base, 'density', None)
			config = userConfig.get('Display', 'density', fallback=None)
			return density.choose(dashboard, config)
		except Exception:  # noqa: BLE001
			return None

	def paint(self, painter: QPainter, option=None, widget=None):
		rect = QRectF(self.marginRect)
		if rect.width() < 4 or rect.height() < 4:
			return
		try:
			self._maybeRequest()
			painter.save()
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
			path = QPainterPath()
			radius = self._cornerRadius(rect)
			if radius > 0:
				path.addRoundedRect(rect, radius, radius)
			else:
				path.addRect(rect)
			painter.setClipPath(path, Qt.ClipOperation.IntersectClip)
			if self._error is not None:
				self._drawError(painter, rect)
				self._paintPins(painter, rect)
			elif self._picture is not None and self._picture.image is not None:
				self._drawPicture(painter, rect)
				self._paintPins(painter, rect)
				if self._showText():
					self._drawTexts(painter, rect)
			else:
				if self._pins:
					self._drawPlainCard(painter, rect)
					self._paintPins(painter, rect)
				else:
					self._drawPlaceholder(painter, rect)
		except Exception as error:  # noqa: BLE001 - a paint error must not take the dashboard down
			if self._paintError != repr(error):
				self._paintError = repr(error)
				log.exception(f'image failed to paint: {error!r}')
		finally:
			painter.restore()

	def _drawPicture(self, painter: QPainter, rect: QRectF):
		image = self._picture.image
		base = self._dimAlpha()
		progress = self._fadeProgress()
		if self._fadeFrom is not None and progress < 1.0:
			painter.setOpacity(base)
			painter.drawImage(rect, self._fadeFrom)
			self._drawIncoming(painter, rect, image, base, progress)
		else:
			painter.setOpacity(base)
			painter.drawImage(rect, image)
		painter.setOpacity(1.0)

	def _drawIncoming(self, painter: QPainter, rect: QRectF, image: QImage, base: float, progress: float):
		style = (self._fadeSpec.style if self._fadeSpec is not None else 'fade')
		match style:
			case 'wipe':
				painter.save()
				painter.setClipRect(QRectF(rect.x(), rect.y(), rect.width()*progress, rect.height()), Qt.ClipOperation.IntersectClip)
				painter.setOpacity(base)
				painter.drawImage(rect, image)
				painter.restore()
			case 'slide':
				painter.save()
				painter.setOpacity(base)
				painter.drawImage(rect.translated(0, rect.height()*(1.0 - progress)), image)
				painter.restore()
			case 'pop':
				painter.save()
				scale = 0.94 + 0.06*progress
				centre = rect.center()
				painter.translate(centre)
				painter.scale(scale, scale)
				painter.translate(-centre)
				painter.setOpacity(base*progress)
				painter.drawImage(rect, image)
				painter.restore()
			case _:
				painter.setOpacity(base*progress)
				painter.drawImage(rect, image)

	def _drawPlaceholder(self, painter: QPainter, rect: QRectF):
		try:
			icon = placeholderIcon()
		except Exception:  # noqa: BLE001
			icon = None
		colour = theme.active().color('muted').QColor
		colour.setAlphaF(0.7)
		size = max(10.0, min(rect.width(), rect.height())*0.2)
		painter.save()
		if icon is not None and getattr(icon, 'isVector', False):
			path = icon.painterPath(size)
			bounds = path.boundingRect()
			painter.translate(rect.center() - bounds.center())
			painter.fillPath(path, QBrush(colour))
		elif icon is not None:
			font = QFont(icon.font)
			font.setPixelSize(int(max(8, size)))
			painter.setFont(font)
			painter.setPen(colour)
			painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), str(icon))
		else:
			font = QFont(theme.active().font('body'))
			font.setPixelSize(int(max(8, size)))
			painter.setFont(font)
			painter.setPen(colour)
			painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), '…')
		painter.restore()

	def _drawPlainCard(self, painter: QPainter, rect: QRectF):
		"""No picture yet or it failed: a quiet card so the pins' readings are never hidden by a broken image."""
		active = theme.active()
		fill = active.color('surface').QColor
		fill.setAlphaF(0.55)
		edge = active.color('rule').QColor
		edge.setAlphaF(0.7)
		radius = self._cornerRadius(rect)
		painter.save()
		painter.setPen(QPen(edge, max(1.0, min(rect.width(), rect.height())*0.006)))
		painter.setBrush(QBrush(fill))
		if radius > 0:
			painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
		else:
			painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))
		painter.restore()

	def _drawError(self, painter: QPainter, rect: QRectF):
		active = theme.active()
		side = min(rect.width(), rect.height())
		margin = max(3.0, side*0.03)
		box = rect.adjusted(margin, margin, -margin, -margin)
		radius = min(self._cornerRadius(rect), side*0.12)
		fill = active.color('surface').QColor
		fill.setAlphaF(0.55)
		border = active.color('muted').QColor
		pen = QPen(border, max(1.0, side*0.008))
		painter.save()
		painter.setPen(pen)
		painter.setBrush(QBrush(fill))
		painter.drawRoundedRect(box, radius, radius)
		border = active.color('bad').QColor
		font = QFont(active.font('body'))
		font.setPixelSize(int(max(8.0, min(side*0.075, 18.0))))
		painter.setFont(font)
		painter.setPen(border)
		pad = max(4.0, side*0.04)
		title = self._error.get('title', "Picture can't be shown")
		path = self._error.get('path', '')
		text = f'{title}\n{path}' if path else title
		painter.drawText(box.adjusted(pad, pad, -pad, -pad), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), text)
		painter.restore()

	def _drawTexts(self, painter: QPainter, rect: QRectF):
		active = theme.active()
		pad = max(4.0, min(rect.width(), rect.height())*0.025)
		size = max(7.0, min(rect.width(), rect.height())*0.045)
		font = QFont(active.font('body'))
		font.setPixelSize(int(max(7, round(size))))
		painter.save()
		painter.setFont(font)
		metrics = QFontMetricsF(font)
		text_colour = active.color('text').QColor
		muted = active.color('muted').QColor
		back = active.color('background').QColor
		back.setAlphaF(0.55)

		def draw(text: str, x_right: bool, colour: QColor):
			if not text:
				return
			text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(10.0, rect.width() - 2*pad))
			width = metrics.horizontalAdvance(text)
			height = metrics.height()
			if x_right:
				x = rect.right() - pad - width
			else:
				x = rect.left() + pad
			y = rect.bottom() - pad - height
			painter.setPen(Qt.PenStyle.NoPen)
			painter.setBrush(QBrush(back))
			painter.drawRoundedRect(QRectF(x - 3, y - 1, width + 6, height + 2), 3, 3)
			painter.setPen(QPen(colour))
			painter.drawText(QPointF(x, y + metrics.ascent()), text)

		credit = self._creditText if self._credit else None
		caption = self._caption
		age = _ageText(time.time() - self._lastGood) if (self._stale and self._lastGood) else None
		if caption and age:
			caption = f'{caption} · {age}'
		elif age and not caption:
			caption = age
		draw(caption, False, text_colour)
		draw(credit, True, muted)
		painter.restore()

	# -- properties ---------------------------------------------------------------------------

	@StateProperty(key='source', default=None, allowNone=True, sortOrder=0, after=_sourceChanged, repr=True)
	def source(self) -> Optional[str]:
		"""A key holding a URL or path, or a literal `https://` URL / file path. A relative file is looked for next to the board file, then in an add-on's (pack) folder and the config's `images/` folder."""
		return self._sourceSpec

	@source.setter
	def source(self, value):
		self._sourceSpec = None if value is None else str(value).strip() or None

	@source.decode
	def source(self, value):
		return None if value is None else str(value).strip() or None

	@source.encode
	def source(value):
		return value

	@StateProperty(key='fit', default='cover', allowNone=False, sortOrder=1, after=_settingsChanged)
	def fit(self) -> str:
		"""`cover` fills the box and crops, `contain` shows all of it with bars, `fill` stretches it."""
		return self._fit

	@fit.setter
	def fit(self, value):
		self._fit = parseFit(value)

	@fit.decode
	def fit(self, value):
		return parseFit(value)

	@StateProperty(key='focus', default=None, allowNone=True, sortOrder=2, after=_settingsChanged)
	def focus(self) -> Optional[tuple[float, float]]:
		"""With `fit: cover`: `[x, y]` as 0..1 shares of the picture to keep in frame (default centre)."""
		return self._focus

	@focus.setter
	def focus(self, value):
		self._focus = parseFocus(value)

	@focus.decode
	def focus(self, value):
		return parseFocus(value)

	@focus.encode
	def focus(value):
		return list(value) if value is not None else None

	@StateProperty(key='align', default='center', allowNone=False, sortOrder=3, after=_settingsChanged)
	def align(self) -> str:
		"""Where the picture sits in its box: `center` (default), `top`, `bottom`, `left`, `right` or a corner such as `top-right`."""
		return self._align

	@align.setter
	def align(self, value):
		self._align = parseAlign(value)

	@align.decode
	def align(self, value):
		return parseAlign(value)

	@StateProperty(key='radius', default=None, allowNone=True, sortOrder=4, after=_radiusChanged)
	def radius(self) -> Optional[str | float]:
		"""Round the picture's corners: pixels, or a share of its shorter side (`6%`)."""
		return self._radius

	@radius.setter
	def radius(self, value):
		self._radius = parseRadius(value)

	@radius.decode
	def radius(self, value):
		return parseRadius(value)

	@StateProperty(key='refresh', default=None, allowNone=True, sortOrder=5, after=_refreshChanged)
	def refreshSeconds(self) -> Optional[float]:
		"""How often to check a URL again (or re-read a local file), e.g. `10m`; unset only loads on a key change."""
		return self._refresh

	@refreshSeconds.setter
	def refreshSeconds(self, value):
		if value is None:
			self._refresh = None
		else:
			seconds = parseSeconds(value, 0.0)
			self._refresh = seconds if seconds > 0 else None

	@refreshSeconds.decode
	def refreshSeconds(self, value):
		if value is None:
			return None
		seconds = parseSeconds(value, 0.0)
		return seconds if seconds > 0 else None

	@StateProperty(key='stale-after', default=1800.0, allowNone=True, sortOrder=6, after=_staleChanged)
	def staleAfter(self) -> Optional[float]:
		"""After this long without a good fetch (while refreshing or after a failure), dim the last picture and show its age; `null` or `0` never dims."""
		return self._staleAfter

	@staleAfter.setter
	def staleAfter(self, value):
		if value is None:
			self._staleAfter = None
		else:
			seconds = parseSeconds(value, 1800.0)
			self._staleAfter = seconds if seconds > 0 else None

	@staleAfter.decode
	def staleAfter(self, value):
		if value is None:
			return None
		seconds = parseSeconds(value, 1800.0)
		return seconds if seconds > 0 else None

	@StateProperty(key='tint', default='none', allowNone=False, sortOrder=7, after=_settingsChanged)
	def tint(self) -> str:
		"""`none` (default), `mono` (the theme's background, muted and text) or `duotone` (background and accent), so a photo sits in an Ink or e-paper board."""
		return self._tint

	@tint.setter
	def tint(self, value):
		self._tint = parseTint(value)

	@tint.decode
	def tint(self, value):
		return parseTint(value)

	@StateProperty(key='credit', default=False, allowNone=False, sortOrder=8, after=_creditChanged)
	def credit(self) -> bool:
		"""Show the plugin's `<key>.credit` text small in the corner (hidden at the up-close `near` density)."""
		return self._credit

	@credit.setter
	def credit(self, value):
		self._credit = _flag(value)

	@StateProperty(key='caption', default=None, allowNone=True, sortOrder=9, after=_radiusChanged)
	def caption(self) -> Optional[str]:
		"""Fixed text over the bottom edge of the picture (hidden at the up-close `near` density)."""
		return self._caption

	@caption.setter
	def caption(self, value):
		self._caption = None if value is None else str(value)

	@StateProperty(key='change-animation', default=None, allowNone=True, sortOrder=10, after=_changeChanged)
	def changeAnimation(self) -> Optional[str | dict | bool]:
		"""How a new picture arrives: cross-fade by default; `none` swaps at once; a style and time such as `fade 600ms` (other styles cross-fade with their duration)."""
		return self._changeRaw

	@changeAnimation.setter
	def changeAnimation(self, value):
		self._changeRaw = value
		if value is None:
			self._changeSpec = _FADE
			self._changeDisabled = False
			return
		spec = parseChange(value)
		if spec is None:
			self._changeSpec = None
			self._changeDisabled = True
		else:
			self._changeSpec = spec
			self._changeDisabled = False

	@changeAnimation.encode
	def changeAnimation(self, value):
		if isinstance(value, ChangeSpec):
			return value.encode()
		return value

	@StateProperty(key='pins', default=None, allowNone=True, sortOrder=11, after=_pinsChanged)
	def pins(self) -> Optional[list | dict]:
		"""Readings pinned on the picture: a list of `{x, y, label, key, style}` (x and y are 0..1 shares of the picture; `lat`/`lon` with image `bounds`), or `{prefix: room}` to read `room.N.x`, `.y`, `.label`, `.value` slots. Styles are the shared pin kinds: `dot`, `value` (a reading in a bubble) or `alert` (a ringed dot)."""
		return self._pinsRaw

	@pins.setter
	def pins(self, value):
		self._pinsRaw = value
		self._pinsParsed = parsePins(value) if value is not None else None

	@pins.decode
	def pins(value):
		import copy as _copy
		parsePins(value)
		return _copy.deepcopy(value)

	@StateProperty(key='pin-defaults', default=None, allowNone=True, sortOrder=12, after=_pinDefaultsChanged)
	def pinDefaults(self) -> Optional[dict]:
		"""What every pin starts with: `{size: 5%, color: $accent | {scale: $temperature, of: value}, label: on-near | always | off, units: on-near | always | off, precision, stale-after: 15m, change-animation: fade, style: value}`."""
		return self._pinDefaultsRaw

	@pinDefaults.setter
	def pinDefaults(self, value):
		self._pinDefaultsRaw = value

	@pinDefaults.decode
	def pinDefaults(value):
		if value is None:
			return None
		import copy as _copy
		parsePinDefaults(value)
		return _copy.deepcopy(value)

	@StateProperty(key='bounds', default=None, allowNone=True, sortOrder=13, after=_boundsChanged)
	def bounds(self) -> Optional[list]:
		"""Geographic bounds of a drawn map picture: `{west, east, south, north}` or `[west, south, east, north]`; pins with `lat`/`lon` are placed in the picture by them."""
		return list(self._bounds) if self._bounds is not None else None

	@bounds.setter
	def bounds(self, value):
		try:
			self._bounds = parseBounds(value)
		except ValueError as error:
			self._warnPinOnce(('bounds-setting', repr(error)), f'image bounds could not be read ({error!r}); lat/lon pins are left out')
			self._bounds = None

	@bounds.decode
	def bounds(value):
		parsed = parseBounds(value)
		return list(parsed) if parsed is not None else None
