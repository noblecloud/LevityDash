"""A switch shows one of several items.

```yaml
- type: switch
  hold: 30s        # a change must hold this long before the switch flips
  fade: 300ms
  cycle: 8s        # optional: take turns when more than one child matches
  cycle-offset: 3s # optional: keep turns in step with the clock, this much after each multiple of `cycle`
  style: spring    # fade (default), slide, spring, flap, pages, coin, cube, deck or unfold
  direction: up    # which way the old child leaves: up (default), down, left or right
  transition: 1.2s # how long a styled change takes (each style has its own default)
  bounce: 0.5      # 0 to 1: how far a spring runs past its stop
  items:
    - when: environment.precipitation.precipitation > 0
      type: group
      ...
    - type: realtime.gauge     # no `when`: always matches, so it is the default
      key: environment.light.uvi
```

Each child fills the switch. The first child whose `when` holds is shown; one with
no `when` always matches. The switch keeps its place in the stack or group that
holds it, so the space a hidden item frees goes to its replacement, not to
blank. With `cycle`, every matching child takes a turn. A choice never rebuilds
anything: the switch only toggles visibility and opacity. A `style` other than
`fade` draws both children into pictures first and moves those (`tileturn.py`); a
child that cannot be drawn that way (it is too big) fades.

`unfold` is a card that grows (`unfold.py`): the children keep their own `geometry`, a click on the card goes to the
other one, and the switch lies above what it grows over.

Nothing here raises. A bad `when` counts as false (and is logged by the
condition), and with no match the switch shows nothing.
"""
import time
from typing import Any, List, Optional

from PySide6.QtCore import QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtWidgets import QGraphicsItem

from LevityDash.lib.stateful import DefaultGroup, StateProperty
from LevityDash.lib.ui import UILogger as guiLog
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.condition import parseSeconds
from LevityDash.lib.ui.frontends.PySide.snapshot import renderSubtree
from LevityDash.lib.ui.frontends.PySide.tileturn import DIRECTIONS, STYLES, TileTurn
from LevityDash.lib.ui.frontends.PySide import unfold
from LevityDash.lib.ui.frontends.PySide.utils import itemLoader

__all__ = ["Switch"]

log = guiLog.getChild(__name__)


def _oneOf(name: str, value, known) -> str:
	key = str(value).strip().casefold()
	if key not in known:
		raise ValueError(f'{name} is {value!r}; it is one of {", ".join(known)}')
	return key


class Switch(Panel, tag='switch'):
	_active: Optional[Panel] = None
	_hold: float = 30.0
	_fade: float = 0.3
	_cycle: float = 0.0
	_cycleOffset: Optional[float] = None
	_style: str = 'fade'
	_direction: str = 'up'
	_transition: Optional[float] = None
	_bounce: float = 0.5
	_turn: Optional[TileTurn] = None
	_turning: tuple = ()
	_well: Optional[str] = None
	_anchor: Optional[str] = None
	_restingZ: Optional[float] = None     # `unfold`: its own stacking, while it lies over its neighbours
	_picked: Optional[tuple] = None     # (child, what matched when it was clicked)
	_pressed: Optional[tuple] = None
	_ready: Optional[tuple] = None       # `unfold`: (when, scale, faces) drawn ahead of a click

	def __init__(self, *args, **kwargs):
		self._pending: Optional[Panel] = None
		self._made: List[Panel] = []     # see `choices`
		self._holdTimer = QTimer()
		self._holdTimer.setSingleShot(True)
		self._holdTimer.timeout.connect(self._holdElapsed)
		self._cycleTimer = QTimer()
		self._cycleTimer.timeout.connect(self._advance)
		self._animations: dict = {}
		self._baseOpacity: dict = {}
		super().__init__(*args, **kwargs)

	# section choosing

	@property
	def choices(self) -> List[Panel]:
		"""The children in the order they were made, which is the file's. `childItems()` is the stacking order, which a move can change."""
		now = [child for child in self.childItems() if isinstance(child, Panel) and hasattr(child, 'condition')]
		known = set(now)
		self._made = [child for child in self._made if child in known]
		seen = set(self._made)
		self._made += [child for child in now if child not in seen]
		return list(self._made)

	@property
	def active(self) -> Optional[Panel]:
		return self._active

	def _matches(self) -> List[Panel]:
		return [child for child in self.choices if child.condition.holds]

	def _target(self, matches: List[Panel]) -> Optional[Panel]:
		if self._picked is not None:
			child, then = self._picked
			if tuple(matches) == then:
				return child
			self._picked = None
		if not matches:
			return None
		if self._cycle > 0 and self._active in matches:
			return self._active
		return matches[0]

	def childConditionChanged(self, child: Panel) -> None:
		self._evaluate()

	def _evaluate(self, settled: bool = False) -> None:
		"""Pick what to show. A change waits `hold` seconds, unless nothing is shown yet or `settled`."""
		try:
			matches = self._matches()
			target = self._target(matches)
			self._syncCycle(matches)
			if target is self._active and (target is not None or self._active is None):
				self._cancelHold()
				self._applyVisibility()
				return
			if settled or self._active is None or self._hold <= 0:
				self._cancelHold()
				self._show(target)
				return
			if target is self._pending and self._holdTimer.isActive():
				return
			self._pending = target
			self._holdTimer.start(int(self._hold * 1000))
		except Exception:
			log.exception('switch could not choose a child; leaving it as it is')

	def _holdElapsed(self) -> None:
		self._pending = None
		self._evaluate(settled=True)

	def _cancelHold(self) -> None:
		self._pending = None
		self._holdTimer.stop()

	def _syncCycle(self, matches: List[Panel]) -> None:
		wanted = self._cycle > 0 and len(matches) > 1
		if wanted and not self._cycleTimer.isActive():
			self._cycleTimer.start(self._untilTurn())
		elif not wanted and self._cycleTimer.isActive():
			self._cycleTimer.stop()

	def _untilTurn(self) -> int:
		"""Milliseconds to the next turn. With `cycle-offset` it is a moment of the clock, so several switches keep their distance for good."""
		if self._cycleOffset is None:
			return int(self._cycle * 1000)
		left = self._cycle - (time.time() - self._cycleOffset) % self._cycle
		return int((left if left > 0.25 else left + self._cycle) * 1000)

	def _advance(self) -> None:
		if self._cycleOffset is not None and self._cycle > 0:
			self._cycleTimer.start(self._untilTurn())
		matches = self._matches()
		if len(matches) < 2:
			self._cycleTimer.stop()
			return
		try:
			index = (matches.index(self._active) + 1) % len(matches) if self._active in matches else 0
		except ValueError:
			index = 0
		self._cancelHold()
		self._picked = None
		self._show(matches[index])

	# section showing

	def _show(self, target: Optional[Panel]) -> None:
		if self._turnRound(target):
			return
		self._endTurn()
		previous = self._active
		self._active = target
		self._stack()
		if previous is target:
			self._applyVisibility()
			return
		if previous is None and self._style == 'unfold' and self._transition != 0:
			QTimer.singleShot(2000, self._warm)
		for child in self.choices:
			if child is target or child is previous:
				continue
			self._stopFade(child)
			child.setVisible(False)
		if self._style != 'fade' and previous is not None and target is not None:
			if self._startUnfold(previous, target) if self._style == 'unfold' else self._startTurn(previous, target):
				return
		if previous is not None and previous.scene() is not None:
			self._fadeOut(previous)
		if target is not None:
			self._fadeIn(target, fromNothing=previous is None)

	def _startTurn(self, previous: Panel, target: Panel) -> bool:
		"""Run the change as pictures. False when it cannot: nobody is looking, or a child cannot be drawn into one."""
		if self._transition == 0 or not self.isVisible() or self.scene() is None or previous.scene() is None:
			return False
		self._stopFade(previous)
		self._stopFade(target)
		pictures = []
		target.setVisible(True)
		scale = max((view.devicePixelRatioF() * view.transform().m11() for view in self.scene().views()), default=1.0) or 1.0
		try:
			for child in (previous, target):
				if (drawn := renderSubtree(child, scale, effects=True)) is None:
					return False
				pixmap, rect = drawn
				pictures.append((pixmap, QRectF(rect.translated(child.pos()))))
		except Exception:
			log.exception('switch could not draw a child for its change; fading instead')
			return False
		self._turning = tuple((child, child.opacity()) for child in (previous, target))
		self._turn = TileTurn(self, self.rect(), *pictures, self._style, self._direction, self._transition, self._bounce, done=self._endTurn)
		self._turn.setZValue(max(previous.zValue(), target.zValue()) + 1)
		for child in (previous, target):
			child.setOpacity(0.0)
		self._turn.start()
		return True

	# section unfolding

	def _faces(self, a: Panel, b: Panel) -> tuple:
		area = lambda c: c.rect().width() * c.rect().height()
		return (a, b) if area(a) <= area(b) else (b, a)

	@property
	def restingFace(self) -> Optional[Panel]:
		"""The smallest face: the card the cards round an unfolding switch keep their shadows off."""
		return min(self.choices, key=lambda c: c.rect().width() * c.rect().height(), default=None)

	def _stack(self) -> None:
		"""A grown (or growing) card lies over what is beside it; a small one keeps its place in the stack, so it is drawn as ever."""
		if self._style != 'unfold':
			return
		up = isinstance(self._turn, unfold.Unfold) or (self._active is not None and self._active is not self.restingFace)
		if up and self._restingZ is None:
			holder = self.parentItem()
			above = max((c.zValue() for c in holder.childItems() if c is not self), default=0.0) if holder is not None else 0.0
			self._restingZ = self.zValue()
			self.setZValue(max(above, self._restingZ) + 1)
		elif not up and self._restingZ is not None:
			self.setZValue(self._restingZ)
			self._restingZ = None

	def _draw(self, small: Panel, big: Panel) -> Optional[tuple]:
		"""`(scale, pictures)` of the two faces, or None when they cannot be drawn."""
		scale = max((view.devicePixelRatioF() * view.transform().m11() for view in self.scene().views()), default=1.0) or 1.0
		try:
			faces = unfold.facesOf(self, small, big, scale, self._well, self._anchor)
		except Exception:
			log.exception('switch could not draw its faces to unfold; fading instead')
			return None
		return None if faces is None else (scale, faces)

	def _warm(self) -> None:
		"""Draw both faces once while nothing is happening, so the shadows and bevels of the big one are made before it is asked for."""
		try:
			if self._turn is None and self.isVisible() and self.scene() is not None and len(self.choices) > 1:
				small, big = self._faces(*self.choices[:2])
				if (drawn := self._draw(small, big)) is not None:
					unfold.warmLens(self, big, *drawn)
		except RuntimeError:
			pass  # deleted meanwhile

	def _startUnfold(self, previous: Panel, target: Panel) -> bool:
		ready, self._ready = self._ready, None
		if self._transition == 0 or not self.isVisible() or self.scene() is None or previous.scene() is None:
			return False
		self._stopFade(previous)
		self._stopFade(target)
		small, big = self._faces(previous, target)
		self._turning = tuple((child, child.opacity()) for child in (previous, target))
		drawn = ready[1:] if ready is not None and time.monotonic() - ready[0] < 1.0 else self._draw(small, big)
		if drawn is None:
			self._turning = ()
			return False
		scale, faces = drawn
		seconds = unfold.SECONDS if self._transition is None else self._transition
		self._turn = turn = unfold.Unfold(self, small, big, faces, scale, seconds, done=self._endTurn)
		turn.setZValue(max(previous.zValue(), target.zValue()) + 1)
		turn.setProgress(0.0 if previous is small else 1.0)
		for child in (previous, target):
			child.setVisible(True)
			child.setOpacity(0.0)
		self._stack()
		turn.go(0.0 if target is small else 1.0)
		return True

	def _turnRound(self, target: Optional[Panel]) -> bool:
		"""A change asked for while the card is still growing turns it round where it is."""
		turn = self._turn
		if not isinstance(turn, unfold.Unfold) or target not in (turn.smallChild, turn.bigChild) or self._style != 'unfold':
			return False
		if target is not self._active:
			self._active = target
			turn.go(0.0 if target is turn.smallChild else 1.0)
		return True

	def _cardAt(self, position) -> bool:
		"""Whether `position` is on the card as it stands."""
		if isinstance(turn := self._turn, unfold.Unfold):
			small, big = turn.smallChild, turn.bigChild
			rect = big.mapRectToParent(big.rect()) if turn.towards > 0.5 else small.mapRectToParent(small.rect())
		elif self._active is not None:
			rect = self._active.mapRectToParent(self._active.rect())
		else:
			return False
		return rect.contains(position)

	def flip(self) -> None:
		"""Go to the other face, whatever its `when`; a change in which faces match lets go of the pick again."""
		choices = self.choices
		if len(choices) < 2 or self._active not in choices:
			return
		target = choices[(choices.index(self._active) + 1) % len(choices)]
		self._picked = target, tuple(self._matches())
		self._cancelHold()
		self._cycleTimer.stop()
		self._show(target)
		self._syncCycle(self._matches())

	def mousePressEvent(self, event) -> None:
		if self._style != 'unfold':
			return super().mousePressEvent(event)
		self._pressed = None
		if event.button() != Qt.MouseButton.LeftButton or not self._cardAt(event.pos()):
			event.ignore()      # beside the card: what lies under the switch takes it
			return
		self._pressed = event.screenPos()
		event.accept()
		# the pictures are drawn while the button is down, so the card starts to move as it comes up
		if self._turn is None and self._transition != 0 and self.scene() is not None and len(self.choices) > 1:
			if (drawn := self._draw(*self._faces(*self.choices[:2]))) is not None:
				self._ready = (time.monotonic(), *drawn)

	def mouseReleaseEvent(self, event) -> None:
		if self._style != 'unfold':
			return super().mouseReleaseEvent(event)
		pressed, self._pressed = self._pressed, None
		if pressed is not None and (event.screenPos() - pressed).manhattanLength() < 8:
			self.flip()

	def mouseDoubleClickEvent(self, event) -> None:
		if self._style != 'unfold':
			return super().mouseDoubleClickEvent(event)
		self.mousePressEvent(event)

	def _endTurn(self) -> None:
		"""Put the real children back. Also the way a change that is still running is cut short."""
		turn, self._turn = self._turn, None
		children, self._turning = self._turning, ()
		if turn is None:
			return
		turn.remove()
		for child, opacity in children:
			try:
				child.setOpacity(opacity)
				child.setVisible(child is self._active)
			except RuntimeError:
				pass  # deleted meanwhile
		self._stack()

	def opacityToSave(self, child: Panel) -> float:
		"""A child's own opacity, not the one a change gives it for a moment, so a save in the middle of one is right."""
		for turning, opacity in self._turning:
			if turning is child:
				return opacity
		if child in self._animations:
			return self._baseOpacity.get(child, 1.0)
		return child.opacity()

	def _applyVisibility(self) -> None:
		if self._turn is not None:
			return
		for child in self.choices:
			if child is not self._active and child not in self._animations:
				child.setVisible(False)
		if self._active is not None and self._active not in self._animations:
			self._active.setVisible(True)

	def _base(self, child: Panel) -> float:
		return self._baseOpacity.setdefault(child, child.opacity())

	def _stopFade(self, child: Panel) -> None:
		if (animation := self._animations.pop(child, None)) is not None:
			animation.stop()
			child.setOpacity(self._baseOpacity.get(child, 1.0))

	def _fadeIn(self, child: Panel, fromNothing: bool) -> None:
		self._stopFade(child)
		base = self._base(child)
		child.setVisible(True)
		if self._fade <= 0 or fromNothing:
			child.setOpacity(base)
			return
		self._animate(child, 0.0, base, hideAtEnd=False)

	def _fadeOut(self, child: Panel) -> None:
		self._stopFade(child)
		base = self._base(child)
		if self._fade <= 0:
			child.setVisible(False)
			child.setOpacity(base)
			return
		self._animate(child, base, 0.0, hideAtEnd=True)

	def _animate(self, child: Panel, start: float, end: float, hideAtEnd: bool) -> None:
		animation = QVariantAnimation()
		animation.setStartValue(float(start))
		animation.setEndValue(float(end))
		animation.setDuration(int(self._fade * 1000))
		animation.valueChanged.connect(lambda value, c=child: c.setOpacity(float(value)))

		def done(c=child):
			if self._animations.get(c) is animation:
				del self._animations[c]
			if hideAtEnd:
				c.setVisible(False)
				c.setOpacity(self._baseOpacity.get(c, 1.0))
		animation.finished.connect(done)
		self._animations[child] = animation
		animation.start()

	# section items

	@StateProperty(
		sort=True,
		sortKey=lambda x: x.geometry.sortValue,
		default=DefaultGroup(None, []),
		dependencies={'geometry', 'margins'},
		sortOrder=-1,
	)
	def items(self) -> List[Panel]:
		return self.choices

	@items.setter
	def items(self, value: List[dict]):
		for item in value:
			if isinstance(item, dict) and 'geometry' not in item:
				item['geometry'] = {'fillParent': True}
		self._endTurn()
		self._picked = None
		self.geometry.updateSurface()
		itemLoader(self, value, existing=self.choices)
		for child in tuple(self._animations):
			self._stopFade(child)
		self._baseOpacity.clear()
		self._active = None
		self._evaluate()

	@items.condition(method='get')
	def items(owner: 'Switch') -> bool:
		return owner.hasChildren

	@items.condition(method={'get', 'set'})
	def items(value: List[Panel]) -> bool:
		return hasattr(value, '__len__') and len(value) > 0

	@StateProperty(default=30.0, allowNone=False, sortOrder=60)
	def hold(self) -> float:
		"""Seconds a change must last before the switch flips, so a value hovering at a threshold does not flap. The first pick is instant."""
		return self._hold

	@hold.setter
	def hold(self, value: float):
		self._hold = value

	@hold.decode
	def hold(self, value) -> float:
		return parseSeconds(value, 30.0)

	@StateProperty(default=0.3, allowNone=False, sortOrder=61)
	def fade(self) -> float:
		"""Seconds the old child fades out and the new one fades in. `0` swaps at once."""
		return self._fade

	@fade.setter
	def fade(self, value: float):
		self._fade = value

	@fade.decode
	def fade(self, value) -> float:
		return parseSeconds(value, 0.3)

	@StateProperty(default=0.0, allowNone=False, sortOrder=62)
	def cycle(self) -> float:
		"""Seconds each matching child stays up before the next takes over. `0` (the default) never rotates."""
		return self._cycle

	@cycle.setter
	def cycle(self, value: float):
		self._cycle = value
		self._evaluate()

	@cycle.decode
	def cycle(self, value) -> float:
		return parseSeconds(value, 0.0)

	@StateProperty(key='cycle-offset', default=None, allowNone=True, sortOrder=63)
	def cycleOffset(self) -> Optional[float]:
		"""Take turns by the clock, this many seconds after each multiple of `cycle`. Give switches with one `cycle` different offsets and they never turn together."""
		return self._cycleOffset

	@cycleOffset.setter
	def cycleOffset(self, value: Optional[float]):
		self._cycleOffset = value
		self._cycleTimer.stop()
		self._evaluate()

	@cycleOffset.decode
	def cycleOffset(self, value) -> Optional[float]:
		return None if value is None else parseSeconds(value, 0.0)

	@StateProperty(default='fade', allowNone=False, sortOrder=64)
	def style(self) -> str:
		"""How the old child becomes the new one: `fade`, `slide`, `spring` (a quick slider that settles without a wobble), `flap` (split-flap board), `pages` (a pad flicked through), `coin`, `cube`, `deck` or `unfold` (a card that grows)."""
		return self._style

	@style.setter
	def style(self, value: str):
		self._style = value
		self._stack()

	@style.decode
	def style(self, value) -> str:
		return _oneOf('style', value, (*STYLES, 'unfold'))

	@StateProperty(key='well', default=None, allowNone=True, sortOrder=68)
	def unfoldWell(self) -> Optional[str]:
		"""`unfold`: the name of the well, in both faces, whose content is uncovered as the card grows."""
		return self._well

	@unfoldWell.setter
	def unfoldWell(self, value: Optional[str]):
		self._well = None if value is None else str(value)

	@StateProperty(key='anchor', default=None, allowNone=True, sortOrder=69)
	def unfoldAnchor(self) -> Optional[str]:
		"""`unfold`: an item in the well of both faces that stays in step while the card grows."""
		return self._anchor

	@unfoldAnchor.setter
	def unfoldAnchor(self, value: Optional[str]):
		self._anchor = None if value is None else str(value)

	@StateProperty(default='up', allowNone=False, sortOrder=65)
	def direction(self) -> str:
		"""Which way the old child leaves: `up`, `down`, `left` or `right`. A fade has none."""
		return self._direction

	@direction.setter
	def direction(self, value: str):
		self._direction = value

	@direction.decode
	def direction(self, value) -> str:
		return _oneOf('direction', value, DIRECTIONS)

	@StateProperty(default=None, allowNone=True, sortOrder=66)
	def transition(self) -> Optional[float]:
		"""Seconds a change takes in any style but `fade`. Each style has its own default; `0` swaps as `fade` does."""
		return self._transition

	@transition.setter
	def transition(self, value: Optional[float]):
		self._transition = value

	@transition.decode
	def transition(self, value) -> Optional[float]:
		return None if value is None else parseSeconds(value, 1.0)

	@StateProperty(default=0.5, allowNone=False, sortOrder=67)
	def bounce(self) -> float:
		"""How far a change runs past its stop before it settles, 0 (not at all) to 1 (a twentieth of the way). It never swings twice."""
		return self._bounce

	@bounce.setter
	def bounce(self, value: float):
		self._bounce = value

	@bounce.decode
	def bounce(self, value) -> float:
		number = float(value)
		if not 0 <= number <= 1:
			raise ValueError('bounce is between 0 and 1')
		return number

	def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value: Any) -> Any:
		if change == QGraphicsItem.GraphicsItemChange.ItemSceneChange and value is None:
			# Leaving the scene (deleted, or the dashboard reloaded): stop every clock.
			self._holdTimer.stop()
			self._cycleTimer.stop()
			if self._turn is not None:
				self._turn.animation.stop()
			for animation in tuple(self._animations.values()):
				animation.stop()
			self._animations.clear()
		return super().itemChange(change, value)
