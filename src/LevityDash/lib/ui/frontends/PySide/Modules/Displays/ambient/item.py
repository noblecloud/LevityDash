"""`type: ambient`: a living picture whose mood is a reading, felt from across the room.

```yaml
- type: ambient
  geometry: {x: 60%, y: 20%, width: 36%, height: 60%}
  style: glow-orbs             # breath | glow-orbs | field | mushrooms | grass | an extension style
  mood:
    from: zones                # zones | percentile | expression
    keys: [tank.temperature, tank.ph, tank.oxygen]
    zones:                     # [low, high] for each key, or write each key as {key, zone}
      tank.temperature: [20, 26]
      tank.ph: [6.8, 7.4]
      tank.oxygen: [6, 9]
    combine: worst             # worst | mean
    scale: $good-to-bad        # theme scale, 0 bad to 1 good
  motion: calm                 # calm | lively | still
  caption: false               # up close only: the strongest cause, such as "humidity low"
  detail: auto                 # auto | room | close
  stale-after: 15m
```

The style turns the eased mood (0 bad to 1 good) into drawing and never sees the readings. Mood changes ease over
minutes; with no data the style rests dim and still; stale data fades to that resting state across the stale window.
Nothing flashes, jumps or blinks, and hue is never the only cue (brightness, size and posture carry mood too).
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QGraphicsItem
from shiboken6 import isValid

from LevityDash.lib import light as lightlib
from LevityDash.lib.log import LevityPluginLog
from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui import ambient as ambientstyles
from LevityDash.lib.ui.ambient import View, mix
from LevityDash.lib.ui.ambient.tuning import RESTING_MOOD
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.colors.gradient import Gradient
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.condition import parseSeconds
from LevityDash.lib.utils.shared import now as localNow
from LevityDash.lib.valuesource import openValueSource
from qolkit import Unset

from .model import (
	DEFAULT_SCALE, SPEED, KeySpec, MoodError, MoodSpec, Reading, Snapshot, approach, bucket, captionFor, clamp01,
	combineScores, number, parseMood, restTarget, scoreZones,
)

__all__ = ['Ambient', 'parseStyle']

log = LevityPluginLog.getChild('Ambient')

_DETAILS = ('auto', 'room', 'close')
_MOTIONS = ('calm', 'lively', 'still')
_TOKENS = ('background', 'surface', 'text', 'muted', 'faint', 'rule', 'accent', 'good', 'warn', 'bad')
_FALLBACK_SCALE = {0.0: '$bad', 0.5: '$warn', 1.0: '$good'}
_DEFAULT_STYLE = 'breath'


def _flag(value) -> bool:
	if isinstance(value, str):
		return value.strip().lower() in ('1', 'true', 'yes', 'on')
	return bool(value)


def parseStyle(value) -> tuple[str, dict]:
	"""`glow-orbs` or `{name: glow-orbs, ...settings}` to a checked style name and its settings."""
	if isinstance(value, str):
		name, extra = value.strip().lower(), {}
	elif isinstance(value, dict):
		raw = value.get('name', value.get('style'))
		if not isinstance(raw, str) or not raw.strip():
			raise MoodError(f'ambient style must be a name or {{name: ..., ...}} mapping, not {value!r}')
		name = raw.strip().lower()
		extra = {str(k): v for k, v in value.items() if k not in ('name', 'style')}
	else:
		raise MoodError(f'ambient style must be a name or {{name: ..., ...}} mapping, not {value!r}')
	if not name:
		raise MoodError('ambient style needs a name')
	try:
		effect = ambientstyles.load(name)
		settings = ambientstyles.settingsFor(effect, extra)
	except Exception as error:  # noqa: BLE001 - report the style problem as a config error
		raise MoodError(str(error)) from None
	return name, settings


class Ambient(Panel, tag='ambient'):
	"""A hosted ambient picture: its style is an effect, its mood is a reading, felt not read."""

	__exclude__ = {..., 'items'}
	_acceptsChildren = False

	def __init__(self, *args, **kwargs):
		self._ready = False
		self._styleRaw = _DEFAULT_STYLE
		self._styleName = _DEFAULT_STYLE
		self._styleOptions: dict = {}
		self._effect = None
		self._effectSettings: dict = {}
		self._moodRaw = None
		self._moodSpec: Optional[MoodSpec] = None
		self._motion = 'calm'
		self._caption = False
		self._detail = 'auto'
		self._fpsRaw = None
		self._fps = float(ambientstyles.fpsFor(ambientstyles.load(_DEFAULT_STYLE)))
		self._staleRaw = '15m'
		self._staleAfter: Optional[float] = 900.0
		# sources: slot -> (source, text), and the last value seen for each slot
		self._sources: dict = {}
		self._sourceText: dict = {}
		self._slots: dict = {}
		self._values: dict = {}
		self._seen: dict = {}
		# mood state
		self._shownMood = RESTING_MOOD
		self._shownRest = 1.0
		self._lastAdvance: Optional[float] = None
		self._started = False
		self._moodTarget = RESTING_MOOD
		self._restTarget = 1.0
		self._snap: Optional[Snapshot] = None
		self._gradient = None
		self._gradientNote = None
		self._paintError = None
		self._animNote = None
		self._timer: Optional[QTimer] = None
		self._lightTimer: Optional[QTimer] = None
		self._quickSkip = getattr(self, '_quickSkip', False)
		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemHasNoContents, False)
		self._loadStyle()
		self._refreshGradient()
		self._timer = QTimer()
		self._timer.timeout.connect(self._tick)
		self._lightTimer = QTimer()
		self._lightTimer.setInterval(60_000)
		self._lightTimer.timeout.connect(self._lightTick)
		self._lightTimer.start()
		self._ready = True
		self.signals.resized.connect(self._resized)
		theme.on_change(self._themeChanged, call_now=False)
		self._connect()
		self._syncTimer()

	# -- life -------------------------------------------------------------------------------

	@property
	def isEmpty(self) -> bool:
		# No data still draws the style's neutral resting state, never an empty box.
		return False

	def release(self):
		self._ready = False
		for timer in (getattr(self, '_timer', None), getattr(self, '_lightTimer', None)):
			if timer is not None:
				timer.stop()
		self._timer = None
		self._lightTimer = None
		for source, _text in list(self._sources.values()):
			try:
				source.release()
			except Exception:  # noqa: BLE001
				pass
		self._sources.clear()
		self._sourceText.clear()
		self._slots.clear()
		self._values.clear()
		self._seen.clear()
		self._snap = None

	def delete(self):
		self.release()
		super().delete()

	def _clock(self) -> float:
		return localNow().timestamp()

	def _resized(self, *_):
		if getattr(self, '_ready', False):
			self.update()

	def _themeChanged(self, *_):
		if getattr(self, '_ready', False):
			self._refreshGradient()
			self.update()

	def _lightTick(self):
		if getattr(self, '_ready', False) and self._runs():
			self.update()

	def itemChange(self, change, value):
		if change in (QGraphicsItem.GraphicsItemChange.ItemVisibleHasChanged, QGraphicsItem.GraphicsItemChange.ItemSceneHasChanged) and getattr(self, '_ready', False):
			self._syncTimer()
		return super().itemChange(change, value)

	def _runs(self) -> bool:
		"""True when the item is visible, in a scene, and (when the scene has views) on screen in one of them."""
		try:
			if not isValid(self) or not self.isVisible() or self.scene() is None:
				return False
			views = self.scene().views()
			if views:
				rect = self.sceneBoundingRect()
				for view in views:
					try:
						if view.mapFromScene(rect).boundingRect().intersects(view.viewport().rect()):
							return True
					except RuntimeError:
						continue
				return False
			return True
		except RuntimeError:
			return False

	# -- settings ---------------------------------------------------------------------------

	def _styleChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._loadStyle()
		self._syncTimer()
		self.update()

	def _moodChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._refreshGradient()
		self._connect()
		self._syncTimer()
		self.update()

	def _settingsChanged(self, *_):
		if not getattr(self, '_ready', False):
			return
		self._connect()
		self._syncTimer()
		self.update()

	def _loadStyle(self):
		try:
			effect = ambientstyles.load(self._styleName)
			settings = ambientstyles.settingsFor(effect, self._styleOptions)
		except Exception as error:  # noqa: BLE001 - a bad style must not take the dashboard down
			if self._animNote != repr(error):
				self._animNote = repr(error)
				log.warning(f'ambient style {self._styleName!r}: {error!r}; using {_DEFAULT_STYLE}')
			effect = ambientstyles.load(_DEFAULT_STYLE)
			settings = ambientstyles.settingsFor(effect, {})
		self._effect = effect
		self._effectSettings = settings
		if self._fpsRaw is not None:
			self._fps = float(self._fpsRaw)
		else:
			self._fps = ambientstyles.fpsFor(effect)
		if self._timer is not None:
			interval = max(33, int(round(1000.0 / max(1.0, self._fps))))
			self._timer.setInterval(interval)

	def _refreshGradient(self):
		spec = self._moodSpec.scale if self._moodSpec is not None else DEFAULT_SCALE
		try:
			self._gradient = Gradient.decode(spec)
			self._gradientNote = None
		except Exception as error:  # noqa: BLE001 - an unknown token falls back to the good/warn/bad scale
			if self._gradientNote != str(error):
				self._gradientNote = str(error)
				log.warning(f'ambient mood scale {spec!r}: {error}; using good/warn/bad')
			try:
				self._gradient = Gradient.decode(_FALLBACK_SCALE)
			except Exception:  # noqa: BLE001
				self._gradient = None

	# -- data -------------------------------------------------------------------------------

	def _wanted(self) -> dict:
		spec = self._moodSpec
		if spec is None:
			return {}
		if spec.source == 'expression':
			return {'mood': (spec.expression, KeySpec(spec.expression or 'mood', None, 'mood'))}
		if spec.source == 'percentile':
			return {
				('p', i): (f'percentile({key.key}, {spec.scope})', key)
				for i, key in enumerate(spec.keys)
			}
		return {('z', i): (key.key, key) for i, key in enumerate(spec.keys)}

	def _connect(self):
		if not getattr(self, '_ready', False):
			return
		wanted = self._wanted()
		for slot in list(self._sources):
			if slot not in wanted or self._sourceText.get(slot) != wanted[slot][0]:
				source, _text = self._sources.pop(slot)
				try:
					source.release()
				except Exception:  # noqa: BLE001
					pass
				self._sourceText.pop(slot, None)
				self._slots.pop(slot, None)
				self._values.pop(slot, None)
				self._seen.pop(slot, None)
		for slot, (text, key_spec) in wanted.items():
			if slot in self._sources:
				continue
			try:
				source = openValueSource(text, f'ambient {text}', 'it stays at rest')
			except Exception as error:  # noqa: BLE001 - a bad key must not abort the dashboard
				log.warning(f'ambient {text!r}: {error!r}; it stays at rest')
				continue
			if source is None:
				continue
			self._sources[slot] = (source, text)
			self._sourceText[slot] = text
			self._slots[slot] = key_spec
			source.subscribe(lambda value, slot=slot: self._got(slot, value))
			try:
				current = source.get()
			except Exception:  # noqa: BLE001
				current = Unset
			if current is not Unset:
				self._got(slot, current)
		self._wake()

	def _got(self, slot, value):
		if not getattr(self, '_ready', False):
			return
		now = self._clock()
		self._seen[slot] = now
		if value is None or value is Unset or getattr(value, '__class__', None).__name__ == 'NoValue':
			self._values[slot] = None
		else:
			self._values[slot] = value
		self._wake()
		self.update()

	def refresh(self):
		"""Re-read the readings and settings (after a test changes a source or setting)."""
		if getattr(self, '_ready', False):
			self._connect()
			self._syncTimer()
			self.update()

	# -- mood -------------------------------------------------------------------------------

	def _reading(self) -> Reading:
		spec = self._moodSpec
		if spec is None:
			return Reading(mood=None)
		if spec.source == 'expression':
			raw = self._values.get('mood')
			value = number(raw) if raw is not None else None
			if value is None:
				return Reading(mood=None, missing=(KeySpec('mood', None, 'data'),))
			return Reading(mood=clamp01(value))
		if spec.source == 'percentile':
			scores: list[float] = []
			missing: list[KeySpec] = []
			for i, key in enumerate(spec.keys):
				raw = self._values.get(('p', i))
				value = number(raw) if raw is not None else None
				if value is None:
					missing.append(key)
				else:
					scores.append(clamp01(value / 100.0))
			if missing:
				return Reading(mood=None, missing=tuple(missing))
			return Reading(mood=combineScores(scores, spec.combine))
		pairs = []
		for i, key in enumerate(spec.keys):
			raw = self._values.get(('z', i))
			value = number(raw) if raw is not None else None
			pairs.append((key, value))
		return scoreZones(pairs, spec.combine)

	def _slotsForStale(self) -> list:
		spec = self._moodSpec
		if spec is None:
			return []
		if spec.source == 'expression':
			return ['mood']
		if spec.source == 'percentile':
			return [('p', i) for i in range(len(spec.keys))]
		return [('z', i) for i in range(len(spec.keys))]

	def _advance(self, now: float) -> None:
		target_rest = self._restTarget
		dt = 0.0 if self._lastAdvance is None else max(0.0, now - self._lastAdvance)
		self._lastAdvance = now
		self._shownMood = approach(self._shownMood, self._moodTarget, dt, self._motion)
		self._shownRest = approach(self._shownRest, target_rest, dt, self._motion)

	def _evaluate(self, now: float) -> Snapshot:
		spec = self._moodSpec
		reading = self._reading()
		slots = self._slotsForStale()
		ages = [max(0.0, now - self._seen[slot]) for slot in slots if slot in self._seen]
		oldest = max(ages) if ages else 0.0
		stale = bool(reading.mood is not None and self._staleAfter and oldest > self._staleAfter)
		stale_age = oldest if stale else 0.0
		target_mood = RESTING_MOOD if reading.mood is None else float(reading.mood)
		target_rest = restTarget(reading.mood, oldest, self._staleAfter, stale)
		self._moodTarget = target_mood
		self._restTarget = target_rest
		if reading.mood is None:
			# no data or unknown: the neutral resting state at once, never the last good colour
			self._shownMood = RESTING_MOOD
			self._shownRest = 1.0
			self._lastAdvance = now
			self._started = False
		elif not self._started:
			# the first reading after loading (or after no data) is shown as it is; later changes ease
			self._shownMood = target_mood
			self._shownRest = target_rest
			self._lastAdvance = now
			self._started = True
		self._advance(now)
		shown = self._shownMood + (RESTING_MOOD - self._shownMood) * self._shownRest
		state = 'unknown' if reading.mood is None else 'stale' if stale else bucket(reading.mood)
		caption = captionFor(reading, stale, oldest if stale else 0.0)
		snap = Snapshot(
			mood=reading.mood, shown=clamp01(shown), rest=clamp01(self._shownRest), restTarget=target_rest,
			state=state, stale=stale, staleAge=stale_age, missing=reading.missingKeys, caption=caption,
		)
		self._snap = snap
		return snap

	def snapshot(self) -> Snapshot:
		"""The current picture's data: target mood, eased mood, staleness, state and caption."""
		return self._evaluate(self._clock())

	# -- timer ------------------------------------------------------------------------------

	def _needsFrames(self) -> bool:
		if self._snap is None or self._lastAdvance is None:
			return True
		if abs(self._shownMood - self._moodTarget) > 1e-4 or abs(self._shownRest - self._restTarget) > 1e-4:
			return True
		effect = self._effect
		if self._motion != 'still' and self._shownRest < 0.999 and getattr(effect, 'ANIMATED', True) and self._fps > 0:
			return True
		return False

	def _syncTimer(self):
		if not getattr(self, '_ready', False) or self._timer is None:
			return
		if self._snap is None:
			self._evaluate(self._clock())
		if not self._runs() or not self._needsFrames():
			if self._timer.isActive():
				self._timer.stop()
			return
		interval = max(33, int(round(1000.0 / max(1.0, self._fps))))
		if self._timer.interval() != interval:
			self._timer.setInterval(interval)
		if not self._timer.isActive():
			self._timer.start()

	def _wake(self):
		if not getattr(self, '_ready', False) or self._timer is None:
			return
		self._evaluate(self._clock())
		self._syncTimer()

	def _tick(self):
		if not getattr(self, '_ready', False) or self._timer is None:
			return
		if not self._runs():
			self._timer.stop()
			return
		self._evaluate(self._clock())
		self.update()
		if not self._needsFrames():
			self._timer.stop()

	# -- painting ---------------------------------------------------------------------------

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

	def _upClose(self) -> bool:
		if self._detail == 'close':
			return True
		if self._detail == 'room':
			return False
		return self._densityName() == 'near'

	@staticmethod
	def _token(active, name: str) -> QColor:
		try:
			return QColor(active.color(name).QColor)
		except Exception:  # noqa: BLE001 - a theme without the token falls back to its text
			try:
				return QColor(active.color('text').QColor)
			except Exception:  # noqa: BLE001
				return QColor('#ffffff')

	def _view(self, snap: Snapshot, rect: QRectF, now: float) -> View:
		active = theme.active()
		colors = {name: self._token(active, name) for name in _TOKENS}
		if self._gradient is not None:
			try:
				mood_color = QColor(self._gradient.get_color_for_value(clamp01(snap.shown)).QColor)
			except Exception:  # noqa: BLE001
				mood_color = QColor(colors['muted'])
		else:
			mood_color = QColor(colors['muted'])
		if snap.rest > 0:
			mood_color = mix(mood_color, colors['muted'], 0.55 * clamp01(snap.rest))
		light = lightlib.current()
		sky = lightlib.sky(light)
		return View(
			rect=rect, mood=clamp01(snap.shown), rest=clamp01(snap.rest),
			pace=SPEED.get(self._motion, 1.0) * (1.0 - clamp01(snap.rest)),
			time=now, motion=self._motion, light=float(sky.level), tone=tuple(sky.key),
			colors=colors, color=mood_color,
		)

	def paint(self, painter: QPainter, option=None, widget=None):
		rect = QRectF(self.marginRect)
		if rect.width() < 6 or rect.height() < 6:
			return
		try:
			painter.save()
			painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
			now = self._clock()
			snap = self._evaluate(now)
			painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
			if self._effect is not None:
				try:
					self._effect.draw(painter, self._view(snap, rect, now), **self._effectSettings)
				except Exception as error:  # noqa: BLE001 - a bad style must not take the dashboard down
					if self._paintError != repr(error):
						self._paintError = repr(error)
						log.exception(f'ambient style {self._styleName!r} failed to paint: {error!r}')
			if self._caption and snap.caption and self._upClose():
				self._drawCaption(painter, rect, snap.caption, theme.active())
		except Exception as error:  # noqa: BLE001 - a paint error must not take the dashboard down
			if self._paintError != repr(error):
				self._paintError = repr(error)
				log.exception(f'ambient failed to paint: {error!r}')
		finally:
			painter.restore()

	def _drawCaption(self, painter: QPainter, rect: QRectF, text: str, active):
		font = QFont(active.font('body'))
		size = max(9, min(20, int(round(min(rect.width(), rect.height()) * 0.075))))
		font.setPixelSize(size)
		font.setWeight(QFont.Weight.Medium)
		metrics = QFontMetricsF(font)
		width = metrics.horizontalAdvance(text)
		if width > rect.width() * 0.9:
			# keep it inside the item without ever truncating a word to nonsense
			size = max(7, int(size * rect.width() * 0.9 / width))
			font.setPixelSize(size)
			metrics = QFontMetricsF(font)
			width = metrics.horizontalAdvance(text)
		color = self._token(active, 'muted')
		color.setAlphaF(0.90)
		x = rect.center().x() - width / 2
		y = rect.bottom() - max(4.0, rect.height() * 0.035) - metrics.descent()
		painter.save()
		painter.setFont(font)
		painter.setPen(QPen(color))
		painter.drawText(QPointF(x, y), text)
		painter.restore()

	# -- settings as state ------------------------------------------------------------------

	@StateProperty(key='style', default='breath', allowNone=False, sortOrder=0, after=_styleChanged)
	def style(self) -> object:
		"""The look: `breath`, `glow-orbs`, `field`, `mushrooms`, `grass`, or an extension effect; a mapping `{name: ..., ...}` adds its settings."""
		return self._styleRaw

	@style.setter
	def style(self, value):
		raw = value if isinstance(value, str) else dict(value) if isinstance(value, dict) else value
		name, settings = parseStyle(value)
		self._styleRaw = raw
		self._styleName = name
		self._styleOptions = settings

	@style.decode
	def style(self, value):
		parseStyle(value)
		return value

	@style.encode
	def style(value):
		return value

	@StateProperty(key='mood', default=None, allowNone=True, sortOrder=1, after=_moodChanged)
	def mood(self) -> object:
		"""Where the mood comes from: `{from: zones, keys, zones, combine, scale}`, `{from: percentile, keys, scope}`, or `{from: expression, expression}`; a bare expression works too. Returns 0 (bad) to 1 (good)."""
		return self._moodRaw

	@mood.setter
	def mood(self, value):
		self._moodRaw = value
		self._moodSpec = parseMood(value) if value is not None else None

	@mood.decode
	def mood(self, value):
		parseMood(value)
		return value

	@mood.encode
	def mood(value):
		return value

	@StateProperty(key='motion', default='calm', allowNone=False, sortOrder=2, after=_settingsChanged)
	def motion(self) -> str:
		"""How the style moves: `calm` (default, slow), `lively` (a little busier) or `still` (no sway or breath)."""
		return self._motion

	@motion.setter
	def motion(self, value):
		self._motion = str(value).strip().lower()

	@motion.decode
	def motion(self, value):
		mode = str(value).strip().lower()
		if mode not in _MOTIONS:
			raise MoodError(f'motion is calm, lively or still, not {value!r}')
		return mode

	@StateProperty(key='caption', default=False, allowNone=False, sortOrder=3, after=_settingsChanged)
	def caption(self) -> bool:
		"""Show a tiny caption up close with the strongest cause, such as `humidity low` (`no oxygen`, `stale 20m`); hidden across the room."""
		return self._caption

	@caption.setter
	def caption(self, value):
		self._caption = _flag(value)

	@caption.decode
	def caption(self, value):
		return _flag(value)

	@StateProperty(key='detail', default='auto', allowNone=False, sortOrder=4, after=_settingsChanged)
	def detailMode(self) -> str:
		"""`auto` (default) follows the dashboard's `density`; `room` and `close` force a size."""
		return self._detail

	@detailMode.setter
	def detailMode(self, value):
		self._detail = str(value).strip().lower()

	@detailMode.decode
	def detailMode(self, value):
		mode = str(value).strip().lower()
		if mode not in _DETAILS:
			raise MoodError(f'detail is auto, room or close, not {value!r}')
		return mode

	@StateProperty(key='fps', default=None, allowNone=True, sortOrder=5, after=_settingsChanged)
	def fps(self) -> Optional[float]:
		"""Frames a second, overriding the style's own declared frame rate (default 10, at most 30); `null` uses the style's."""
		return self._fpsRaw

	@fps.setter
	def fps(self, value):
		if value is None:
			self._fpsRaw = None
		else:
			try:
				fps = float(value)
			except (TypeError, ValueError):
				raise MoodError(f'fps must be a number, not {value!r}') from None
			if not (0 < fps <= 30):
				raise MoodError(f'fps must be above 0 and at most 30, not {value!r}')
			self._fpsRaw = fps

	@fps.decode
	def fps(self, value):
		if value is None:
			return None
		try:
			fps = float(value)
		except (TypeError, ValueError):
			raise MoodError(f'fps must be a number, not {value!r}') from None
		if not (0 < fps <= 30):
			raise MoodError(f'fps must be above 0 and at most 30, not {value!r}')
		return fps

	@StateProperty(key='stale-after', default='15m', allowNone=True, sortOrder=6, after=_settingsChanged)
	def staleAfter(self) -> Optional[str]:
		"""How long without a fresh reading before the style starts fading to its resting state, default `15m`; `null` or `0` never stales."""
		return self._staleRaw

	@staleAfter.setter
	def staleAfter(self, value):
		self._staleRaw = value
		if value in (None, ''):
			self._staleAfter = None
		else:
			seconds = parseSeconds(value, 900.0)
			self._staleAfter = seconds if seconds > 0 else None

	@staleAfter.decode
	def staleAfter(self, value):
		return value if value in (None, '') else value

