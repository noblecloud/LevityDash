"""A band shows a row (or column) of items and scrolls through the ones that do not fit.

```yaml
- type: band
  mode: step          # step (a page at a time, with a pause) or continuous (a marquee)
  visible: 3          # how many items are in view at once (may be fractional: 3.5 lets the next one peek in)
  direction: left     # left, right, up or down: which way the content moves
  gap: 2%             # space between items, a share of the band's length
  dwell: 8s           # step: how long each stop lasts
  transition: 600ms   # step: how long a move takes
  bounce: 0.5         # step: 0 to 1, a quick move that runs a touch past its stop and settles (none: the plain ease)
  step: 1             # step: items per move (`page` moves a whole page of `visible`)
  speed: 0.25         # continuous: items per second
  fps: 30             # continuous: frames per second (a lower number costs less on a slow machine)
  items:
    - type: group
      ...
```

A swipe on the trackpad (or the wheel) moves the cards with it, and they settle on a whole item when it stops.

Every item is as long as `(band - gaps) / visible` and as wide as the band is tall (or the other way round when the
band scrolls up or down). The items sit in a ring: the one that leaves one end comes in at the other, so the wrap has no
seam. A band needs at least `visible + 1` items to scroll; with fewer it shows them in a row and stands still.

It is made to be cheap. The layout is worked out once, as shares of the band, and never again, so a resize costs
what it costs any group. A move only changes each item's own translation, with no geometry update, and in continuous
mode each item is drawn once into a pixmap that is then just moved (`cache: false` turns that off, for an item with
something that changes every frame). A step band draws every item it shows into one picture each just before a move
(`snapshot.py`) and slides the pictures, so a frame of the move is a few blits rather than a repaint of every item
in every card; the real items come back when the move ends. Between moves it does nothing at all.

## Sticky items

An item with `sticky:` (a key, an expression or a bool, like `when:`) is pinned at the band's `sticky-slot` while the
condition holds, and is shown even when its `when:` does not. It is queued as the next item to come in, slides like any
other until it reaches the slot (at once for `last`), and then stays. The rest keep cycling through the remaining slots
and slide under it. When the condition stops holding it rejoins the ring where it stands and slides off in turn.
`sticky-slot` is `first` (the default), `last`, or a slot number (negative counts from the end). Several sticky items
sit side by side from that slot.

```yaml
- type: band
  sticky-slot: first
  items:
    - name: rainCard
      sticky: at(environment.precipitation.precipitation, 1h) > 0.1 mm/hr
```

Nothing here raises. A band that is not on screen does not tick.
"""
import math
import os
import time
from typing import Any, List, Optional

from PySide6.QtCore import QEasingCurve, QTimer, QVariantAnimation
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QTransform
from PySide6.QtWidgets import QGraphicsItem, QGraphicsOpacityEffect

from LevityDash.lib.stateful import DefaultGroup, StateProperty
from LevityDash.lib.ui import UILogger as guiLog, motion
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel, _glassFaces
from LevityDash.lib.ui.frontends.PySide.Modules.condition import parseSeconds
from LevityDash.lib.ui.frontends.PySide.snapshot import Snapshot, renderSubtree
from LevityDash.lib.ui.frontends.PySide.utils import itemLoader

__all__ = ["Band"]

log = guiLog.getChild(__name__)

MODES = {'step': 'step', 'piecewise': 'step', 'page': 'step', 'pages': 'step',
         'continuous': 'continuous', 'marquee': 'continuous', 'smooth': 'continuous'}
SWIPE_IDLE_MS = 140      # no wheel event for this long: the swipe, and its momentum, are over
SWIPE_SETTLE_MS = 260    # the glide onto a whole item
SWIPE_BIAS = 0.35        # a swipe that gets this far past an item carries on to the next one
DIRECTIONS = ('left', 'right', 'up', 'down')


def slots(count: int, position: float, sign: int) -> List[float]:
	"""Where each of `count` items in a ring sits, in item steps from the start of the window.

	At position 0 item `i` is at slot `i`. Moving by `position` steps shifts every slot back (`sign` 1) or forward
	(`sign` -1), and an item that leaves one end comes in at the other: slots are always in [-1, count - 1).
	"""
	return [((i - sign * position + 1) % count) - 1 for i in range(count)]


def scrolls(count: int, visible: float) -> bool:
	"""Whether there is anything to scroll: at least one item more than is in view, so the wrap happens off screen."""
	return count - 1 >= visible and count > 1


def _pauseFaces(seconds: float) -> None:
	"""Hold the glass face worker for `seconds` (0: let it go now)."""
	try:
		worker = _glassFaces()
		worker.pause(seconds) if seconds > 0 else worker.resume()
	except Exception:  # noqa: BLE001 - faces are a nicety
		pass


class Band(Panel, tag='band'):
	_mode: str = 'step'
	_visible: float = 3.0
	_direction: str = 'left'
	_gap: float = 0.0
	_dwell: float = 8.0
	_transition: float = 0.6
	_bounce: Optional[float] = None
	_stepSize: Optional[float] = 1.0
	_speed: float = 0.25
	_fps: float = 30.0
	_cache: bool = True
	_stickySlot: Any = 'first'
	_stickyHold: float = 300.0

	def __init__(self, *args, **kwargs):
		self._position = 0.0
		self._order: list = []     # see `choices`
		self._ring: list = []      # the items that cycle, in ring order (explicit: a sticky item is queued as the next in)
		self._pinned: list = []    # the sticky items standing at the sticky slot, in the order they were pinned
		self._queued: list = []    # sticky items on their way to the slot
		self._started = 0.0
		self._applied: dict = {}
		self._moving = False
		self._dwellTimer = QTimer()
		self._dwellTimer.setSingleShot(True)
		self._dwellTimer.timeout.connect(self._advance)
		# Shortly before a step the pictures it will slide are drawn while nothing moves (`_preRender`), so the slide
		# does not start with a 60-160 ms draw (the wall's stutter right before each slide).
		self._preTimer = QTimer()
		self._preTimer.setSingleShot(True)
		self._preTimer.timeout.connect(self._preRender)
		self._ready: dict = {}
		self._readyKey = None
		self._frameTimer = QTimer()
		self._frameTimer.timeout.connect(self._frame)
		self._animation: Optional[QVariantAnimation] = None
		self._snapshots: dict = {}
		self._masks: dict = {}
		self._stickySeen: dict = {}
		self._placedSlots: dict = {}   # where `place` last put each item, as a slot of the band
		self._pinKey: tuple = ()       # which items were pinned, in order, at the last `place`
		self._morphFrom: dict = {}     # slots to slide from after the pinned block changed
		self._morphT = 1.0
		self._morph: Optional[QVariantAnimation] = None
		self._holdTimers: set = set()
		self._liveGlass: set = set()  # glass cards that move live during a step
		self._stepCached: list = []  # items given a cache for the length of a step
		self._swiping = False
		self._stepping = False  # a step is under way: see `glassHeld` on a border
		self._swipeDirection = 0.0
		self._swipeTimer = QTimer()
		self._swipeTimer.setSingleShot(True)
		self._swipeTimer.timeout.connect(self._swipeEnded)
		super().__init__(*args, **kwargs)
		self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape, True)

	# section ring

	@property
	def choices(self) -> List[Panel]:
		"""The band's items in the order they were made, which is the file's. Not `childItems()` as it is: that is the
		stacking order, and `place` puts the pinned ones on top, which would move every card after them."""
		now = [child for child in self.childItems() if isinstance(child, Panel) and hasattr(child, 'condition')]
		known = set(now)
		self._order = [child for child in self._order if child in known]
		seen = set(self._order)
		self._order += [child for child in now if child not in seen]
		return list(self._order)

	def _present(self, child: Panel) -> bool:
		"""Whether an item is on the band at all: its `when:` holds, or it is sticky (sticky wins over `when:`)."""
		return child.condition.holds or self._stickyHolds(child)

	def _isSticky(self, child: Panel) -> bool:
		return self._stickyHolds(child)

	def _stickyHolds(self, child: Panel) -> bool:
		"""Whether an item is sticky now. One that stops being sticky is held for `sticky-hold` seconds first, so a
		reading that hovers around its threshold (rain at 0.1 mm/hr) does not pin and release the card over and over,
		each time moving every card in the band."""
		if (sticky := child.__dict__.get('_stickyCondition')) is None:
			return False
		now = time.monotonic()
		if sticky.holds:
			self._stickySeen[child] = now
			return True
		seen = self._stickySeen.get(child)
		if seen is None or self._stickyHold <= 0:
			return False
		left = seen + self._stickyHold - now
		if left <= 0:
			self._stickySeen.pop(child, None)
			return False
		if child not in self._holdTimers:
			self._holdTimers.add(child)
			QTimer.singleShot(int(left * 1000) + 50, lambda c=child: self._holdOver(c))
		return True

	def _holdOver(self, child: Panel) -> None:
		self._holdTimers.discard(child)
		try:
			self._reflowShown()
		except RuntimeError:
			pass  # the band is gone

	@property
	def shown(self) -> List[Panel]:
		"""The items that cycle now, in ring order: those on the band that are not pinned."""
		present = {child for child in self.choices if self._present(child)}
		ring = [child for child in self._ring if child in present and child not in self._pinned]
		# an item this has not seen yet (a fresh load, or an item that just appeared) joins at its place in the file
		ring += [child for child in self.choices if child in present and child not in ring and child not in self._pinned]
		return ring

	@property
	def pinned(self) -> List[Panel]:
		# in the order of the board file, whichever locked first, so the same cards always stand in the same places
		order = {child: index for index, child in enumerate(self.choices)}
		return sorted((child for child in self._pinned if self._present(child)), key=lambda child: order.get(child, len(order)))

	def childConditionChanged(self, child: Panel) -> None:
		"""An item's `when:` or `sticky:` changed: it leaves or joins the ring, and the others close up around it."""
		self._reflowShown()

	def _reflowShown(self) -> None:
		"""Hide the items that are not on the band, and pin or release the sticky ones. Each item keeps its laid-out
		slot; `place` translates the rest to close the gap."""
		self._stopClock()
		self._sync()
		for child in self.choices:
			child.setVisible(self._present(child))
		self._applied.clear()
		self._restart()

	def _rotate(self) -> None:
		"""Put the ring at rest in position 0: a rotation of the list that looks the same."""
		present = {child for child in self.choices if self._present(child)}
		ring = [child for child in self._ring if child in present and child not in self._pinned] or self.shown
		count = len(ring)
		if count:
			turn = int(round(self._position)) * self.sign
			ring = [ring[(index + turn) % count] for index in range(count)]
		self._ring, self._position = ring, 0.0

	def _ringVisible(self, pinned: Optional[int] = None) -> float:
		return max(self._visible - (len(self._pinned) if pinned is None else pinned), 1e-6)

	def _blockStart(self, pinned: int) -> int:
		"""The first slot of a block of `pinned` sticky items."""
		whole = max(1, int(math.floor(self._visible + 1e-9)))
		room = max(0, whole - pinned)
		slot = self._stickySlot
		if slot == 'first':
			return 0
		if slot == 'last':
			return room
		return min(room, slot) if slot >= 0 else max(0, whole + slot - pinned + 1)

	def _open(self, x: float, start: int, pinned: int) -> float:
		"""A ring slot as a slot of the band, with room made for the block of pinned items at `start`.

		Slots before the block stay; slots from it on move past it; the stretch between is stretched, so an item
		crossing the block slides under it rather than jumping. When the block stands at the edge the ring leaves by
		(`first` going toward the start, `last` going toward the end) the items have nowhere to emerge, so they slide
		just one step, behind the block, and park there out of sight (see `_parked`)."""
		if pinned == 0:
			return x
		if self._exitsBehind(start, pinned):
			if self.sign > 0:
				return x + pinned if x > start - 1 else start + pinned - 1
			return min(x, start)
		if x <= start - 1:
			return x
		if x >= start:
			return x + pinned
		return x + pinned * (x - (start - 1))

	def _exitsBehind(self, start: int, pinned: int) -> bool:
		"""Whether the pinned block stands on the edge that the ring leaves by."""
		if self.sign > 0:
			return start == 0
		return start + pinned >= max(1, int(math.floor(self._visible + 1e-9)))

	def _parked(self, x: float, start: int, pinned: int) -> bool:
		"""Whether a ring item at ring slot `x` has slid completely behind the pinned block and is out of sight."""
		if not pinned or not self._exitsBehind(start, pinned):
			return False
		return x <= start - 1 + 1e-6 if self.sign > 0 else x >= start - 1e-6

	def _slotsAt(self, position: float) -> dict:
		"""Where each item on the band sits with the ring at `position`, as a slot of the band."""
		ring = self.shown
		count = len(ring)
		pinned = self.pinned
		k = len(pinned)
		start = self._blockStart(k)
		if count:
			moving = scrolls(count, self._ringVisible(k))
			xs = slots(count, position, self.sign) if moving else list(range(count))
		else:
			xs = []
		where = {child: self._open(x, start, k) for child, x in zip(ring, xs)}
		self._parkedItems = {child for child, x in zip(ring, xs) if self._parked(x, start, k)}
		for index, child in enumerate(pinned):
			where[child] = start + index
		return where

	def _sync(self) -> None:
		"""Bring the ring and the pinned items in line with `sticky:`: queue an item that turned sticky as the next to
		come in, pin it once it reaches the slot, and release it into the ring when it stops being sticky."""
		self._rotate()
		present = [child for child in self.choices if self._present(child)]
		# an item that was out of the ring comes back where the file has it, after the item before it
		ring = self.shown
		known = set(self._ring)
		for child in present:
			if child in known or child in self._pinned or not self._ring:
				continue
			earlier = [c for c in self.choices[:self.choices.index(child)] if c in self._ring]
			self._ring.insert(self._ring.index(earlier[-1]) + 1 if earlier else 0, child)
			known.add(child)
		sticky = [child for child in present if self._isSticky(child)]
		before = self._slotsAt(0.0)
		ring = list(self.shown)
		released = [child for child in self._pinned if child not in sticky]
		self._pinned = [child for child in self._pinned if child in sticky]
		self._queued = [child for child in self._queued if child in sticky]
		for child in released:
			if child in present:  # it stands where it was and slides off with the others
				ring.insert(min(len(ring), max(0, int(round(before.get(child, 0))))), child)
		self._ring = ring
		ring = self.shown
		for child in sticky:
			if child in self._pinned or child in self._queued:
				continue
			self._queued.append(child)
			if child in ring:
				ring.remove(child)
			# the next one in: just past the last slot in view (or the one waiting before the start, going the other way)
			ahead = int(math.ceil(self._ringVisible() - 1e-9)) if self.sign > 0 else len(ring)
			ring.insert(min(len(ring), max(0, ahead)), child)
		self._ring = ring
		self._pinArrived()

	def _pinArrived(self) -> None:
		"""Pin each queued item that has reached the place the block grows into. The ring must be at rest."""
		changed = False
		for child in list(self._queued):
			ring = self.shown
			if child not in ring:
				continue
			k = len(self._pinned)
			start = self._blockStart(k + 1)
			# where it stands in the band now, with the block as it is
			slot = self._slotsAt(self._position).get(child)
			if slot is None or not start <= slot < start + k + 1:
				continue
			self._queued.remove(child)
			self._ring = [item for item in ring if item is not child]
			self._pinned.append(child)
			changed = True
		if changed:
			self._applied.clear()

	@property
	def vertical(self) -> bool:
		return self._direction in ('up', 'down')

	@property
	def sign(self) -> int:
		return 1 if self._direction in ('left', 'up') else -1

	@property
	def running(self) -> bool:
		return scrolls(len(self.shown), self._ringVisible(len(self.pinned)))

	@property
	def position(self) -> float:
		"""How many item steps the ring has moved."""
		return self._position

	def _length(self) -> float:
		"""Pixels along the scroll axis."""
		rect = self.rect()
		return rect.height() if self.vertical else rect.width()

	def _share(self) -> float:
		"""One item's length as a share of the band."""
		visible = max(self._visible, 1e-6)
		return max(0.0, (1.0 - self._gap * (math.ceil(visible) - 1)) / visible)

	def _stride(self) -> float:
		"""Distance between two neighbours as a share of the band."""
		return self._share() + self._gap

	def place(self, position: Optional[float] = None) -> None:
		"""Move every item to where `position` puts it. Only translations change; nothing is laid out."""
		if position is not None:
			self._position = position
		every = self.choices
		placed = self._slotsAt(self._position)
		if not placed:
			return
		placed = self._morphed(placed)
		length = self._length()
		stride = self._stride() * length
		moved = False
		parked = getattr(self, '_parkedItems', set())
		pinned = self.pinned
		order = {child: index for index, child in enumerate(every)}
		blockEnd = self._blockStart(len(pinned)) + len(pinned)
		quick = getattr(self.scene(), 'quickBoard', None)
		if quick is not None and hasattr(quick, 'setBandCut'):
			quick.setBandCut(self, self.cutWindow(blockEnd, len(pinned)))   # the Quick board cuts the cards' pictures itself
		for child, slot in placed.items():
			# a pinned item stands over the ones that slide behind it; one that has slid fully behind is out of sight
			hidden = child in parked
			# A card is cut with a short alpha ramp where it leaves the band, and where it slips behind the pinned block
			# (the pinned cards are glass, so it must not show through them, nor draw over them). `lo` and `hi` are
			# where what shows starts and ends, in pixels along the band from the card's own start.
			width = self._share() * length
			lo, hi = -slot * stride, length - slot * stride
			if pinned and child not in self._pinned and not hidden and self._exitsBehind(blockEnd - len(pinned), len(pinned)):
				if self.sign > 0:
					lo = max(lo, (blockEnd - 1) * stride + width - slot * stride)
				else:
					hi = min(hi, (blockEnd - len(pinned)) * stride - slot * stride)
			if hidden or child in self._pinned or (lo <= 1e-3 and hi >= width - 1e-3) or hi <= 1e-3 or lo >= width - 1e-3:
				lo = hi = None   # all of it shows, or none of it does (off the band): nothing to cut
			self._maskAt(child, lo, hi, width)
			# Pinned items stand over the ones that slide under them. By z: every item has its own, so the stacking
			# order among siblings (`stackBefore`) would change nothing.
			depth = float(order[child] + (len(every) if child in self._pinned else 0))
			for target in {child, self._snapshots.get(child)} - {None}:
				if target.zValue() != depth:
					target.setZValue(depth)
			for target in {child, self._snapshots.get(child)} - {None}:
				if hidden == target.isVisible():
					target.setVisible(not hidden and self._present(child))
			# Each item was laid out at its place in the file; a hidden one before it leaves a gap to close.
			delta = round((slot - order[child]) * stride, 2)
			transform = QTransform.fromTranslate(0.0, delta) if self.vertical else QTransform.fromTranslate(delta, 0.0)
			if (snapshot := self._snapshots.get(child)) is not None:
				snapshot.setTransform(transform)  # mid-step: the picture moves, the real item waits for `_thaw`
				continue
			if self._applied.get(child) == delta:
				continue
			self._applied[child] = delta
			child.setTransform(transform)
			if child in self._liveGlass:
				moved = True
		if moved and not self._stepping:
			# A glass card's face is drawn by the sky layer behind the scene (`[Sky] gpu-glass`): it has to be told
			# every frame, or the face follows the card a few times a second and the slide shows two frames. Not
			# during a step: there the card carries its own face (`Border.glassHeld`), and a layer frame per slide
			# frame is a whole-window composite (250 ms on the wall) that left a step with four frames in 2.5 s.
			layer = (getattr(self.scene(), 'quickGlass', None) or getattr(self.scene(), 'skyLayer', None))
			if layer is not None:
				layer.update()

	def cutWindow(self, blockEnd: int, locked: int):
		"""Where what shows along the band starts and ends, in scene pixels: (vertical, lo, hi, ramp). The band's own ends, and the pinned
		block's edge on the side cards leave by (`place` cuts each card at these, relative to its own start)."""
		length = self._length()
		stride = self._stride() * length
		width = self._share() * length
		origin = self.mapToScene(self.rect().topLeft())
		start = origin.y() if self.vertical else origin.x()
		lo, hi = start, start + length
		if locked and self._exitsBehind(blockEnd - locked, locked):
			if self.sign > 0:
				lo = start + (blockEnd - 1) * stride + width
			else:
				hi = start + (blockEnd - locked) * stride
		return (bool(self.vertical), lo, hi, max(1.0, self.RAMP * width))

	RAMP = 0.1   # the alpha ramp at the cut, as a share of a card's length

	def _maskAt(self, child: Panel, lo: Optional[float], hi: Optional[float], width: float) -> None:
		"""Cut `child` where what shows starts (`lo`) and ends (`hi`), in pixels along the band from the card's own
		start, with a short alpha ramp inside each cut. Both None takes the mask off."""
		target = self._snapshots.get(child) or child
		held = self._masks.get(child)
		if getattr(self.scene(), 'quickBoard', None) is not None:
			lo = hi = None   # the Quick board cuts the picture (`cutWindow`); a second graphics effect would replace its capture
		if lo is None and hi is None:
			if held is not None:
				effect, was = held
				try:
					if was.graphicsEffect() is effect:
						was.setGraphicsEffect(None)
				except RuntimeError:
					pass  # the snapshot it was on is gone
				del self._masks[child]
			return
		if held is not None and held[1] is not target:
			try:
				if held[1].graphicsEffect() is held[0]:
					held[1].setGraphicsEffect(None)
			except RuntimeError:
				pass  # the snapshot it was on is gone
			held = None
		if held is None:
			effect = QGraphicsOpacityEffect()
			target.setGraphicsEffect(effect)
			held = self._masks[child] = (effect, target)
		effect = held[0]
		rect = target.boundingRect() if target is not child else child.boundingRect().united(child.childrenBoundingRect())
		ramp = max(1.0, self.RAMP * width)
		vertical = self.vertical
		origin = rect.top() if vertical else rect.left()
		size = rect.height() if vertical else rect.width()
		a = (lo - origin) if lo is not None and lo > 0 else None     # a cut that is inside the card
		b = (hi - origin) if hi is not None and hi < width else None
		start = a if a is not None else 0.0
		end = b if b is not None else size
		if end - start < 2 * ramp:   # cuts closer than two ramps: one smooth bump
			ramp = max(0.5, (end - start) / 2)
		gradient = QLinearGradient(0.0, 0.0, 0.0, size) if vertical else QLinearGradient(0.0, 0.0, size, 0.0)
		size = max(size, 1e-6)
		stops = []
		if a is not None:
			stops += [(a, 0.0), (a + ramp, 1.0)]
		else:
			stops += [(0.0, 1.0)]
		if b is not None:
			stops += [(b - ramp, 1.0), (b, 0.0)]
		else:
			stops += [(size, 1.0)]
		last = -1.0
		for position, alpha in stops:
			at = min(1.0, max(0.0, position / size))
			at = max(at, last)   # stops must not run backwards
			gradient.setColorAt(at, QColor(0, 0, 0, round(255 * alpha)))
			last = at
		if a is not None and a >= size:
			gradient.setColorAt(1.0, QColor(0, 0, 0, 0))
		gradient.setSpread(QLinearGradient.Spread.PadSpread)
		effect.setOpacityMask(QBrush(gradient))

	MORPH_MAX = 3.5   # slots: a move longer than this is a card wrapping round, not one that should slide

	def _morphed(self, placed: dict) -> dict:
		"""When the block of pinned cards changes (one locks or lets go, or two swap their order), slide every card that
		moves to its new place with the band's own easing, instead of jumping there."""
		key = tuple(self.pinned)
		if key != self._pinKey:
			first = not self._pinKey and not self._placedSlots
			self._pinKey = key
			if self._placedSlots and not first and self._transition > 0 and self.isVisible():
				self._morphFrom = dict(self._placedSlots)
				self._startMorph()
		if self._morphT < 1.0 and self._morphFrom:
			e = QEasingCurve(QEasingCurve.Type.InOutCubic).valueForProgress(self._morphT)
			blended = {}
			for child, slot in placed.items():
				old = self._morphFrom.get(child)
				blended[child] = slot if old is None or abs(slot - old) > self.MORPH_MAX else old + (slot - old) * e
			placed = blended
		self._placedSlots = dict(placed)
		return placed

	def _startMorph(self) -> None:
		if self._morph is not None:
			self._morph.stop()
		self._morphT = 0.0
		animation = QVariantAnimation()
		animation.setStartValue(0.0)
		animation.setEndValue(1.0)
		animation.setDuration(int(max(0.25, self._transition) * 1000))

		def tick(value) -> None:
			self._morphT = float(value)
			if not self._stepping:  # a step is placing the band every frame already
				self.place()

		def done() -> None:
			self._morphT = 1.0
			self._morphFrom = {}
			self._morph = None
			if not self._stepping:
				self.place()

		animation.valueChanged.connect(tick)
		animation.finished.connect(done)
		self._morph = animation
		animation.start()

	def afterSurface(self):
		"""The band was sized or moved: translations are in pixels, so work them out again for the new length."""
		super().afterSurface()
		length = self._length()
		if length != getattr(self, '_placedLength', None):
			self._placedLength = length
			self._thaw()  # a picture drawn at the old size would slide on at the wrong size
			self._applied.clear()
			self.place()  # also when it all fits: a hidden item before a card still leaves a gap to close

	# section clock

	def _wanted(self) -> bool:
		return self.running and self.scene() is not None and self.isVisible()

	def _restart(self) -> None:
		"""Start, stop or switch the clock to match the settings and the items."""
		self._stopClock()
		self.place(self._position if self.running else 0.0)
		self._cacheChildren(self._cache and self._mode == 'continuous' and self.running)
		self._warmCarriedFaces()
		if not self._wanted():
			return
		if self._mode == 'continuous':
			self._started = time.monotonic() - self._position / max(self._speed, 1e-6)
			if self._speed > 0:
				self._frameTimer.start(max(1, int(1000 / max(self._fps, 1.0))))
		else:
			self._startDwell()

	def _startDwell(self) -> None:
		self._dwellTimer.start(int(max(self._dwell, 0.05) * 1000))
		if self._cache and self._dwell > 1.5 and self._transition > 0:
			self._preTimer.start(int((self._dwell - self.PRE_RENDER_S) * 1000))

	PRE_RENDER_S = 0.7

	def _nextStep(self):
		count = len(self.shown)
		step = self._stepSize if self._stepSize else max(1.0, math.floor(self._visible))
		start = self._position
		return count, start, start + step

	def _preRender(self) -> None:
		"""Draw the pictures the next step will slide, now, while the band is still."""
		self._dropReady()
		if self._animation is not None or self._stepping or not self._wanted() or self.scene() is None:
			return
		try:
			count, start, end = self._nextStep()
			if count == 0:
				return
			scale = self._deviceScale()
			only = self._onShowAt(start % count) | self._onShowAt(end % count)
			# Drawn as the step will draw them: a glass card paints the face it carries (`Border.glassHeld`), not the
			# nothing it paints while the sky layer draws its face.
			self._stepping = True
			try:
				for child in only:
					if self._quickHost() and self._hasGlass(child):
						continue   # the Quick board draws a glass card from its own picture: no snapshot to slide
					drawn = renderSubtree(child, scale)
					if drawn is not None:
						self._ready[child] = drawn
			finally:
				self._stepping = False
			self._readyKey = (round(start, 4), scale)
			self.scene().changed.connect(self._readyChanged)
		except Exception:  # noqa: BLE001 - the step draws them itself then
			log.debug('band could not draw ahead', exc_info=True)
			self._dropReady()

	def _readyChanged(self, regions) -> None:
		"""Something repainted while the pictures wait: a card it touched is drawn again at the step."""
		for child in list(self._ready):
			try:
				box = child.sceneBoundingRect()
			except RuntimeError:
				self._ready.pop(child, None)
				continue
			if any(box.intersects(region) for region in regions):
				self._ready.pop(child, None)

	def _dropReady(self) -> None:
		if self._readyKey is not None:
			try:
				self.scene().changed.disconnect(self._readyChanged)
			except Exception:  # noqa: BLE001 - not connected, or no scene
				pass
		self._ready, self._readyKey = {}, None

	def _stopClock(self) -> None:
		self._preTimer.stop()
		self._dropReady()
		self._dwellTimer.stop()
		self._frameTimer.stop()
		animation, self._animation = self._animation, None
		self._stepping = False
		if animation is not None:
			animation.stop()
			# A move cut short (an item's `when:` changed, the band was hidden, the dashboard reloaded)
			# leaves the ring between two slots; land it on the nearer one, or every card stays a fraction
			# of a stride off for the rest of the lap.
			self._position = float(round(self._position))
		self._thaw()
		if animation is not None:
			self.place(self._position)

	def _frame(self) -> None:
		if not self._wanted():
			return
		try:
			elapsed = time.monotonic() - self._started
			count = len(self.shown)
			self.place((elapsed * self._speed) % count)
		except Exception:
			log.exception('band could not move; stopping it')
			self._frameTimer.stop()

	def _advance(self) -> None:
		if not self._wanted():
			self._startDwell()  # look again later; costs nothing
			return
		try:
			count = len(self.shown)
			step = self._stepSize if self._stepSize else max(1.0, math.floor(self._visible))
			start, end = self._position, self._position + step
			if self._transition <= 0:
				self._arrive(end % count)
				return
			if self._quickSlide(start, end, count):
				return
			# A glass card cannot be drawn into a picture while the sky layer draws its face, so a step moves it
			# live: the border then paints the face it carries instead (see `Border.glassHeld`), for its length.
			self._stepping = True
			animation = QVariantAnimation()
			animation.setStartValue(float(start))
			animation.setEndValue(float(end))
			animation.setDuration(int(self._transition * 1000))
			if self._bounce is not None:
				animation.setStartValue(0.0)
				animation.setEndValue(1.0)
				animation.valueChanged.connect(lambda t: self.place((start + (end - start) * motion.spring(float(t), self._bounce)) % count))
			else:
				animation.setEasingCurve(motion.curve() if motion.curveName() == 'spring' else QEasingCurve(QEasingCurve.Type.InOutCubic))
				animation.valueChanged.connect(lambda value: self.place(float(value) % count))
			animation.finished.connect(lambda: self._arrive(end % count))
			self._animation = animation
			self._prepareFaces(end % count)
			# Only the cards on show at either end of the step are drawn into pictures (the step is at most a screen
			# wide): the rest are off screen the whole way, move live and cost nothing. Drawing all of them was half
			# the 60-160 ms `_freeze` the wall paid right before each slide.
			self._freeze(only=self._onShowAt(start % count) | self._onShowAt(end % count))
			_pauseFaces(self._transition + 0.2)  # a face build takes the GIL in stretches: not during the slide
			animation.start()
		except Exception:
			self._stepping = False
			log.exception('band could not step; stopping it')

	_slideEnd = None
	slideFallbacks: dict = {}

	@staticmethod
	def _slideWhy(why: str) -> None:
		Band.slideFallbacks[why[:90]] = Band.slideFallbacks.get(why[:90], 0) + 1   # every step that did not become a Quick slide, with its reason (the bench prints it)
		if os.environ.get('LEVITY_QUICK_SLIDE_DEBUG'):
			print('[band] quick slide', why, flush=True)

	def _quickSlide(self, start: float, end: float, count: int) -> bool:
		"""In the Quick board a step is handed over whole: a picture of each card on show at either end, how far each travels and how
		long, and Quick moves them itself. Nothing moves in the scene until the step lands, so the GUI thread does no work per frame.
		False (nothing done) when the board cannot, or a card cannot be drawn into a picture: the step then runs as before."""
		board = getattr(self.scene(), 'quickBoard', None)
		if board is not None and hasattr(board, 'watchBand'):
			board.watchBand(self)
		if board is None or not getattr(board, 'slides', False) or self._transition <= 0 or motion.curveName() == 'spring':
			self._slideWhy(f'no: board {board is not None} slides {getattr(board, "slides", None)} transition {self._transition} curve {motion.curveName()}')
			return False
		try:
			only = self._onShowAt(start % count) | self._onShowAt(end % count)
			if not only:
				self._slideWhy('no card on show')
				return False
			before, after = self._slotsAt(start % count), self._slotsAt(end % count)
			stride = self._stride() * self._length()
			if os.environ.get('LEVITY_QUICK_SLIDE_DEBUG'):
				for c in self.choices:
					print(f'[band] choice {c.name if hasattr(c, "name") else type(c).__name__!s:.12} slot {before.get(c)} -> {after.get(c)} onshow {c in only} pinned {c in self.pinned} x {c.sceneBoundingRect().x():.0f} w {c.sceneBoundingRect().width():.0f} visible {c.isVisible()} dx {c.transform().dx():.0f}', flush=True)
				print(f'[band] area {self.sceneBoundingRect().getRect()} stride {stride:.1f} start {start} end {end} count {count}', flush=True)
			scale = self._deviceScale()
			plan = []
			# The ring is a loop: a card's slot is only known modulo its length, and one that comes in from the far end is at the
			# wrong side of the band before the step. Slide every card by the common step; the ones that wrapped start a whole
			# ring further along (`shift`), where they come in from.
			ring = count * stride
			# Pinned cards stay put (0), so counting them lets two pinned cards outvote the moving ones: the median becomes 0 and every
			# moving card is told it travels nowhere, then jumps when the step lands. Only the cards that move set the common step.
			steps = sorted(round((after[c] - before[c]) * stride, 2) for c in only if c in before and c in after and c not in self.pinned)
			common = steps[len(steps) // 2] if steps else 0.0
			plan = []
			for child in only:
				if child not in before or child not in after:
					self._slideWhy(f'{child} is not in both rings')
					return False
				if not child.isVisible():
					continue   # parked behind the pinned cards (or hidden): nothing to see move, and no picture to take. Refusing it sent the whole step down the live path, which bounced
				drawn = board.cardPicture(child, scale)
				if drawn is None:
					why = [f'{type(i).__name__}:{type(i.graphicsEffect()).__name__}' for i in [child, *self._descendants(child)] if i.graphicsEffect() is not None and i.graphicsEffect().isEnabled() and i.isVisible()]
					self._slideWhy(f'{type(child).__name__} cannot be drawn into a picture: effects {why[:4]}')
					return False
				along = round((after[child] - before[child]) * stride, 2)
				wraps = round((along - common) / ring) if ring > 1.0 and child not in self.pinned else 0
				along -= wraps * ring
				if child in self.pinned:
					along, wraps = 0.0, 0   # a pinned card is not carried by the step
				elif abs(along - common) > 1.0:
					along = common
				shift = wraps * ring
				plan.append((child, drawn[0], drawn[1], (0.0, along) if self.vertical else (along, 0.0), (0.0, shift) if self.vertical else (shift, 0.0)))
			milliseconds = int(self._transition * 1000)
			if not board.beginSlide(self, plan, milliseconds):
				self._slideWhy('the board refused (a step is already on, or no plan)')
				return False
		except Exception:
			log.exception('band could not hand a step to the Quick board; stepping as before')
			return False
		self._stepping = True
		self._slideEnd = end % count
		_pauseFaces(self._transition + 0.2)
		QTimer.singleShot(milliseconds + 120, self._slideDone)
		return True

	def prepareSlide(self) -> None:
		"""Called by the Quick board a few times a second: in the last seconds before the next step, makes the pictures that step will
		need (one card per call), so the step itself only hands them over."""
		board = getattr(self.scene(), 'quickBoard', None)
		if board is None or not getattr(board, 'slides', False) or self._stepping or self._transition <= 0 or not self.running:
			return
		try:
			left = self._dwellTimer.remainingTime()
			if left < 0 or left > 1500 or not self._wanted():
				return
			count = len(self.shown)
			step = self._stepSize if self._stepSize else max(1.0, math.floor(self._visible))
			start = self._position
			cards = self._onShowAt(start % count) | self._onShowAt((start + step * self.sign) % count)
			board.prepare(cards, self._deviceScale())
		except Exception:
			log.debug('slide preparation failed', exc_info=True)

	def _slideDone(self) -> None:
		end, self._slideEnd = self._slideEnd, None
		if end is not None:
			self._arrive(end)

	# section swipe

	def wheelEvent(self, event) -> None:
		"""A trackpad swipe or the wheel moves the cards with the fingers, a fraction of an item at a time.

		The clock waits while the swipe (and the momentum after it) lasts; a moment after the last event the ring
		settles on a whole item in the direction it was going, then the clock carries on from there.
		"""
		if not self.running or not self.isVisible():
			super().wheelEvent(event)
			return
		delta = float(event.delta() if hasattr(event, 'delta') else event.angleDelta().y())
		if not delta:
			event.accept()
			return
		stride = self._stride() * self._length() * self._deviceScale()
		if stride <= 0:
			super().wheelEvent(event)
			return
		if not self._swiping:
			self._beginSwipe()
		step = -self.sign * delta / stride
		self._swipeDirection = 1.0 if step > 0 else -1.0
		self.place((self._position + step) % len(self.shown))
		self._swipeTimer.start(SWIPE_IDLE_MS)
		event.accept()

	def _beginSwipe(self) -> None:
		"""Stop the clock where it is, without settling, and slide pictures of the cards instead of repainting them."""
		self._swiping = True
		if self._slideEnd is not None:
			self._slideDone()   # a hand on the band: land the step the board is moving first
		self._dwellTimer.stop()
		self._frameTimer.stop()
		animation, self._animation = self._animation, None
		if animation is not None:
			animation.stop()
		if self._mode == 'step':
			self._freeze()

	def _swipeEnded(self) -> None:
		if not self._swiping:
			return
		if self._mode == 'continuous' or not self.shown:
			self._swiping = False
			self._restart()
			return
		count = len(self.shown)
		target = float(round(self._position + SWIPE_BIAS * self._swipeDirection))
		start = self._position
		if abs(target - start) < 1e-3:
			self._swiping = False
			self._arrive(target % count)
			return
		animation = QVariantAnimation()
		animation.setStartValue(float(start))
		animation.setEndValue(float(target))
		animation.setDuration(SWIPE_SETTLE_MS)
		animation.setEasingCurve(QEasingCurve.Type.OutCubic)
		animation.valueChanged.connect(lambda value: self.place(float(value) % count))
		animation.finished.connect(self._swipeSettled(target % count))
		self._animation = animation
		animation.start()

	def _swipeSettled(self, position: float):
		def settled() -> None:
			self._swiping = False
			self._arrive(position)
		return settled

	def _arrive(self, position: float) -> None:
		_pauseFaces(0)
		self._animation = None
		self._stepping = False  # the cards land with the layer's own faces again
		# Glass cards keep painting their carried face over the layer's until it has drawn them here, then fade it out
		# (`Border._settleShare`), and the view must paint once more without it.
		self._landedAt = time.monotonic()
		from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Border
		QTimer.singleShot(int(1000 * Border.GLASS_SETTLE_S) + 50, self._settled)
		self._thaw()
		self._position = position
		if self._queued:
			self._rotate()
			self._pinArrived()
		self.place()
		if (board := getattr(self.scene(), 'quickBoard', None)) is not None:
			board.endSlide(self)
		self._startDwell()
		# Once this step's faces have landed, build the faces the next step brings in from off screen, at the place they
		# will land: they then slide in already wearing them instead of a stale face or the plain stand-in.
		QTimer.singleShot(int(min(4.0, max(0.5, self._dwell / 3)) * 1000), self._prepareAhead)

	_landedAt = None

	def _settled(self) -> None:
		scene = self.scene()
		if scene is not None:
			scene.update(self.sceneBoundingRect())

	def _prepareAhead(self) -> None:
		if self._animation is not None or self._stepping or not self.running or self.scene() is None:
			return
		count = len(self.shown)
		if count == 0:
			return
		step = self._stepSize if self._stepSize else max(1.0, math.floor(self._visible))
		self._prepareFaces((self._position + step) % count, ahead=True)
		# With `[Sky] gpu-glass` the cards slide wearing a CPU face: keep it the face for the sky and light of now.
		self._warmCarriedFaces()

	def _prepareFaces(self, position: float, ahead: bool = False) -> None:
		"""Ask each glass card that will be on show at `position` for its face there.

		A face is built on a worker in a few hundred ms (seconds for a whole band on the wall), and used to be asked
		for only after the card landed and sat still: for a second or more after every step the cards showed the face
		from where they came from, then changed one by one. A step calls this as it starts; `_prepareAhead` calls it
		well before (`ahead`: the faces are only kept, and a card on show keeps the face for where it is until it lands).
		A card coming in whose face is from somewhere else (built minutes ago under another sky, or from the smeared
		edge of the picture) drops it for the stand-in (`Border._paintStandIn`) rather than slide in a different shade.
		"""
		scene = self.scene()
		if scene is None or not hasattr(scene, 'groundArray'):
			return
		before = self._position
		borders = [item for child in self.shown for item in [child, *self._descendants(child)] if hasattr(item, 'prepareFace')]
		offScreen = set()
		for item in borders:
			rect = item.path().boundingRect()
			if not item._onScene(scene, rect, item.mapToScene(rect.topLeft())):
				offScreen.add(item)
		try:
			self.place(position)
			for item in borders:
				try:
					item.prepareFace(dropStale=item in offScreen and not ahead, ahead=ahead)
				except Exception:  # noqa: BLE001 - a face is a nicety, never take the band down
					log.debug('glass face could not be prepared', exc_info=True)
		finally:
			self.place(before)

	def _warmCarriedFaces(self) -> None:
		"""Ask each card's border for the face it carries through a step, now rather than mid-slide.

		Building one reads the sky back, a GPU stall of a second or more the first time on the wall, so the first
		one must land while the dashboard is loading and never inside a step. Once a card has a face this asks for
		nothing (`Border.carriedFace`).
		"""
		for child in self.shown:
			for item in [child, *self._descendants(child)]:
				warm = getattr(item, 'carriedFace', None)
				if warm is None:
					continue
				try:
					warm()
				except Exception:  # noqa: BLE001 - a face is a nicety, never take the band down
					pass

	def _deviceScale(self) -> float:
		"""Device pixels per scene unit on the sharpest view showing this band."""
		scene = self.scene()
		views = scene.views() if scene is not None else []
		return max((view.devicePixelRatioF() * view.transform().m11() for view in views), default=1.0) or 1.0

	@staticmethod
	def _hasGlass(item) -> bool:
		"""Whether `item` or anything below it is a glass card: its face is drawn by the cloud sky layer behind the
		scene, so a picture of it would come out with no face at all."""
		glassed = getattr(item, '_glassed', None)
		if callable(glassed):
			try:
				if glassed():
					return True
			except Exception:
				pass
		return any(Band._hasGlass(child) for child in item.childItems())

	def _onShowAt(self, position: float) -> set:
		"""The items that are (even partly) inside the band with it at `position`. Worked out, not placed: moving the
		items there and back marks them changed, which threw away the pictures drawn ahead (`_preRender`)."""
		every = self.choices
		stride = self._stride() * self._length()
		area = self.sceneBoundingRect()
		shown = set()
		for child, slot in self._slotsAt(position).items():
			if child in self._pinned:
				continue  # it stands still: it is never one of the pictures that slide
			delta = round((slot - every.index(child)) * stride, 2) - child.transform().dx() - child.transform().dy()
			box = child.sceneBoundingRect().translated(0.0, delta) if self.vertical else child.sceneBoundingRect().translated(delta, 0.0)
			if box.intersects(area):
				shown.add(child)
		return shown

	def _quickHost(self) -> bool:
		"""The whole board is one Qt Quick window (`canvas/quickboard.py`): a glass card is a picture there and slides as one."""
		return getattr(self.scene(), 'quickBoard', None) is not None

	def _freeze(self, only: Optional[set] = None) -> None:
		"""Before a step: draw each item once and slide the pictures, so a frame is a few blits instead of
		repainting every item in every card. An item that cannot be drawn this way (it has an effect) moves live,
		and so does one not in `only` (given: the items on show at some point of the step)."""
		self._thaw()
		ready = self._ready if self._readyKey == (round(self._position, 4), self._deviceScale()) else {}
		self._dropReady()
		if not self._cache:
			return
		scale = self._deviceScale()
		for child in self.shown:
			if only is not None and child not in only:
				continue
			if child in ready and self._stepping:
				self._snapshots[child] = Snapshot(child, *ready[child])
				continue
			if self._hasGlass(child) and (not self._stepping or self._quickHost()):
				# Its face is painted by the sky layer, so it moves live; its contents move as cached pictures
				# (a translation of a device-coordinate cache is a blit), so a frame does not repaint every text.
				self._liveGlass.add(child)
				for item in [child, *self._descendants(child)]:
					if item.cacheMode() == QGraphicsItem.CacheMode.NoCache and item.graphicsEffect() is None:
						item.setCacheMode(QGraphicsItem.CacheMode.DeviceCoordinateCache)
						self._stepCached.append(item)
				continue
			try:
				drawn = renderSubtree(child, scale)
			except Exception:
				log.exception('band could not draw an item ahead of a step; moving it live')
				drawn = None
			if drawn is not None:
				self._snapshots[child] = Snapshot(child, *drawn)

	@staticmethod
	def _ancestors(item):
		while (item := item.parentItem()) is not None:
			yield item

	@staticmethod
	def _descendants(item):
		for child in item.childItems():
			yield child
			yield from Band._descendants(child)

	def _thaw(self) -> None:
		"""Put the real items back where the pictures were."""
		cached, self._stepCached = self._stepCached, []
		for item in cached:
			try:
				item.setCacheMode(QGraphicsItem.CacheMode.NoCache)
			except RuntimeError:
				pass  # deleted meanwhile
		self._liveGlass = set()
		if not self._snapshots:
			return
		snapshots, self._snapshots = self._snapshots, {}
		for child, snapshot in snapshots.items():
			child.setTransform(snapshot.transform())
			self._applied.pop(child, None)
			snapshot.release()

	def _cacheChildren(self, on: bool) -> None:
		mode = QGraphicsItem.CacheMode.DeviceCoordinateCache if on else QGraphicsItem.CacheMode.NoCache
		for child in self.choices:
			if child.cacheMode() != mode:
				child.setCacheMode(mode)

	def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value: Any) -> Any:
		if change == QGraphicsItem.GraphicsItemChange.ItemSceneChange and value is None:
			self._stopClock()  # leaving the scene: the dashboard reloaded or this was deleted
		elif change == QGraphicsItem.GraphicsItemChange.ItemSceneHasChanged and value is not None:
			QTimer.singleShot(0, self._restart)
		elif change == QGraphicsItem.GraphicsItemChange.ItemVisibleHasChanged:
			QTimer.singleShot(0, self._restart)
		return super().itemChange(change, value)

	# section items

	def _layout(self, items: List[dict]) -> None:
		"""Give each item its share of the band, once. A resize then needs nothing: shares follow the parent."""
		share, stride = self._share(), self._stride()
		for index, item in enumerate(items):
			if not isinstance(item, dict):
				continue
			if self.vertical:
				item['geometry'] = {'x': '0%', 'y': f'{index * stride * 100:.4f}%', 'width': '100%', 'height': f'{share * 100:.4f}%'}
			else:
				item['geometry'] = {'x': f'{index * stride * 100:.4f}%', 'y': '0%', 'width': f'{share * 100:.4f}%', 'height': '100%'}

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
		self._rawItems = [dict(item) if isinstance(item, dict) else item for item in value]
		self._layout(value)
		self.geometry.updateSurface()
		self._applied.clear()
		itemLoader(self, value, existing=self.choices)
		self._reflowShown()

	@items.condition(method='get')
	def items(owner: 'Band') -> bool:
		return owner.hasChildren

	@items.condition(method={'get', 'set'})
	def items(value: List[Panel]) -> bool:
		return hasattr(value, '__len__') and len(value) > 0

	__child_exclude__ = {'geometry', 'movable'}

	def _relayout(self) -> None:
		"""A setting that changes the shares (`visible`, `gap`, `direction`) places the items again."""
		raw = getattr(self, '_rawItems', None)
		children = self.choices
		if not children or not self.scene():
			return
		for index, child in enumerate(sorted(children, key=lambda c: c.geometry.sortValue)):
			share, stride = self._share(), self._stride()
			geometry = ({'x': '0%', 'y': f'{index * stride * 100:.4f}%', 'width': '100%', 'height': f'{share * 100:.4f}%'} if self.vertical else
			            {'x': f'{index * stride * 100:.4f}%', 'y': '0%', 'width': f'{share * 100:.4f}%', 'height': '100%'})
			try:
				child.state = {'geometry': geometry}
			except Exception:
				log.exception('band could not place an item')
		self._applied.clear()
		self._restart()

	# section settings

	def opacityToSave(self, child: Panel) -> float:
		"""The opacity a save should write for `child`: a snapshot holds the card at 0 while its picture slides.

		The card's own opacity is the move's, not the card's. Without this, saving the dashboard during a step writes
		`opacity: 0` into the file and every card in the band comes back invisible on the next load.
		"""
		if (snapshot := self._snapshots.get(child)) is not None:
			return snapshot.savedOpacity
		return child.opacity()

	@StateProperty(default='step', allowNone=False, sortOrder=60)
	def mode(self) -> str:
		"""`step` moves a page at a time and rests between moves (`dwell`, `transition`, `step`); `continuous` scrolls smoothly like a marquee (`speed`, `fps`)."""
		return self._mode

	@mode.setter
	def mode(self, value: str):
		self._mode = value
		self._restart()

	@mode.decode
	def mode(self, value) -> str:
		key = str(value).strip().casefold()
		if key not in MODES:
			raise ValueError(f'mode is {value!r}; it is step or continuous')
		return MODES[key]

	@StateProperty(default=3.0, allowNone=False, sortOrder=61)
	def visible(self) -> float:
		"""How many items are in view at once. A fraction (`3.5`) lets the next item peek in at the edge."""
		return self._visible

	@visible.setter
	def visible(self, value: float):
		self._visible = value
		self._relayout()

	@visible.decode
	def visible(self, value) -> float:
		number = float(value)
		if number < 1:
			raise ValueError('visible is at least 1')
		return number

	@StateProperty(default='left', allowNone=False, sortOrder=62)
	def direction(self) -> str:
		"""Which way the content moves: `left` (new items come in from the right; the default), `right`, `up` or `down`."""
		return self._direction

	@direction.setter
	def direction(self, value: str):
		was = self.vertical
		self._direction = value
		if was != self.vertical:
			self._relayout()
		else:
			self._restart()

	@direction.decode
	def direction(self, value) -> str:
		key = str(value).strip().casefold()
		if key not in DIRECTIONS:
			raise ValueError(f'direction is {value!r}; it is {", ".join(DIRECTIONS)}')
		return key

	@StateProperty(default=0.0, allowNone=False, sortOrder=63)
	def gap(self) -> float:
		"""Space between items as a share of the band's length: `2%` or `0.02`."""
		return self._gap

	@gap.setter
	def gap(self, value: float):
		self._gap = value
		self._relayout()

	@gap.decode
	def gap(self, value) -> float:
		text = str(value).strip()
		number = float(text[:-1]) / 100 if text.endswith('%') else float(text)
		if not 0 <= number < 0.5:
			raise ValueError('gap is between 0% and 50%')
		return number

	@gap.encode
	def gap(self, value) -> str:
		return f'{value * 100:g}%'

	@StateProperty(default=8.0, allowNone=False, sortOrder=64)
	def dwell(self) -> float:
		"""Step mode: seconds each stop lasts."""
		return self._dwell

	@dwell.setter
	def dwell(self, value: float):
		self._dwell = value
		self._restart()

	@dwell.decode
	def dwell(self, value) -> float:
		return parseSeconds(value, 8.0)

	@StateProperty(default=0.6, allowNone=False, sortOrder=65)
	def transition(self) -> float:
		"""Step mode: seconds one move takes. `0` jumps."""
		return self._transition

	@transition.setter
	def transition(self, value: float):
		self._transition = value

	@transition.decode
	def transition(self, value) -> float:
		return parseSeconds(value, 0.6)

	@StateProperty(default=None, allowNone=True, sortOrder=66)
	def bounce(self) -> Optional[float]:
		"""Step mode: a quick, springy move, 0 to 1. It is off at once, runs at most a touch past its stop and settles. Leave it out for the plain ease."""
		return self._bounce

	@bounce.setter
	def bounce(self, value: Optional[float]):
		self._bounce = value

	@bounce.decode
	def bounce(self, value) -> Optional[float]:
		if value is None:
			return None
		number = float(value)
		if not 0 <= number <= 1:
			raise ValueError('bounce is between 0 and 1')
		return number

	@StateProperty(default=1.0, allowNone=False, sortOrder=66)
	def step(self) -> float | str:
		"""Step mode: items per move. `page` moves a whole page (`visible` items)."""
		return 'page' if not self._stepSize else self._stepSize

	@step.setter
	def step(self, value):
		self._stepSize = value

	@step.decode
	def step(self, value):
		if isinstance(value, str) and value.strip().casefold() in ('page', 'pages'):
			return None
		number = float(value)
		if number <= 0:
			raise ValueError('step is above 0, or `page`')
		return number

	@StateProperty(default=0.25, allowNone=False, sortOrder=67)
	def speed(self) -> float:
		"""Continuous mode: items per second (`0.25` is four seconds an item). `0` stands still."""
		return self._speed

	@speed.setter
	def speed(self, value: float):
		self._speed = value
		self._restart()

	@speed.decode
	def speed(self, value) -> float:
		number = float(value)
		if number < 0:
			raise ValueError('speed is not negative; use `direction` to go the other way')
		return number

	@StateProperty(default=30.0, allowNone=False, sortOrder=68)
	def fps(self) -> float:
		"""Continuous mode: frames per second. Lower it on a slow machine."""
		return self._fps

	@fps.setter
	def fps(self, value: float):
		self._fps = value
		self._restart()

	@fps.decode
	def fps(self, value) -> float:
		number = float(value)
		if not 1 <= number <= 120:
			raise ValueError('fps is between 1 and 120')
		return number

	@StateProperty(key='sticky-hold', default=300.0, allowNone=False, sortOrder=71)
	def stickyHold(self) -> float:
		"""Seconds an item stays pinned after its `sticky:` stops holding (0: release at once)."""
		return self._stickyHold

	@stickyHold.setter
	def stickyHold(self, value: float):
		self._stickyHold = max(0.0, float(value))

	@stickyHold.decode
	def stickyHold(self, value) -> float:
		return float(value)

	@StateProperty(key='sticky-slot', default='first', allowNone=False, sortOrder=70)
	def stickySlot(self) -> str | int:
		"""Where an item with `sticky:` stands while it is sticky: `first` (the default), `last`, or a slot number (0 is the first; negative counts from the end)."""
		return self._stickySlot

	@stickySlot.setter
	def stickySlot(self, value):
		self._stickySlot = value
		self._reflowShown()

	@stickySlot.decode
	def stickySlot(self, value):
		if isinstance(value, bool):
			raise ValueError('sticky-slot is first, last or a slot number')
		if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().lstrip('-').isdigit()):
			return int(value)
		key = str(value).strip().casefold()
		if key not in ('first', 'last'):
			raise ValueError(f'sticky-slot is {value!r}; it is first, last or a slot number')
		return key

	@StateProperty(default=True, allowNone=False, sortOrder=69)
	def cache(self) -> bool:
		"""Draw each item once and move the picture: all the time in continuous mode, during each move in step mode.
		Turn it off for an item that changes every frame."""
		return self._cache

	@cache.setter
	def cache(self, value: bool):
		self._cache = bool(value)
		self._restart()
