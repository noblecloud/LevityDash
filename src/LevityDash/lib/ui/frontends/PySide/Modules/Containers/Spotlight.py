"""A spotlight shows one item big and the others small beside it, and they take turns being the big one.

```yaml
- type: spotlight
  side: right         # where the small ones wait: right (default), left, top or bottom
  share: 68%          # how much of the length the big one takes
  gap: 1%             # space between tiles, a share of the spotlight's length
  slots: 4            # how many small ones are in view; the rest wait their turn out of sight
  cycle: 12s          # how long each one stays big
  transition: 0.85s   # how long a change takes (0 swaps at once)
  bounce: 0.35        # 0 to 1
  hold: 5s            # a `sticky:` must last this long before it takes the big place
  items:
    - name: rain
      sticky: environment.precipitation.precipitation > 0   # takes the big place, and keeps it while this holds
      items:
        - {name: big, type: group, items: [...]}      # everything there is to say
        - {name: small, type: group, items: [...]}    # the same thing in a word and a number
```

Each item holds two layouts of its own, named `big` and `small`, so the small one is a simpler tile and not a shrunken
copy. An item without a `small` is only ever seen big. The small tiles stand in the order they will come up, the next
one first, and the one that steps down goes to the end. `when:` takes an item out altogether, as in a band, and
`sticky:` gives it the big place out of turn (several take turns among themselves).

Nothing is laid out again when they trade places: both layouts keep their size, and a change moves pictures of them
(`tileturn.TileMoves`). It is a `Switch` underneath: `hold`, `cycle` and `cycle-offset` work as they do there, while
`style`, `direction` and `fade` do nothing here.
"""
from typing import List, Optional

from PySide6.QtGui import QTransform

from LevityDash.lib.stateful import StateProperty
from LevityDash.lib.ui import UILogger as guiLog
from LevityDash.lib.ui.frontends.PySide.Modules.Containers.Switch import Switch
from LevityDash.lib.ui.frontends.PySide.Modules.Panel import Panel
from LevityDash.lib.ui.frontends.PySide.Modules.condition import parseSeconds
from LevityDash.lib.ui.frontends.PySide.snapshot import renderSubtree
from LevityDash.lib.ui.frontends.PySide.tileturn import TileMove, TileMoves

__all__ = ['Spotlight']

log = guiLog.getChild(__name__)

SIDES = ('right', 'left', 'top', 'bottom')
SECONDS = 0.85


class Spotlight(Switch, tag='spotlight'):
	_side: str = 'right'
	_share: float = 0.68
	_gap: float = 0.01
	_slots: int = 4
	_bounce: float = 0.35
	_hold: float = 5.0
	_shape: float = 0.0
	_late: bool = False

	def __init__(self, *args, **kwargs):
		self._order: List[Panel] = []     # the big one first, then the small ones as they will come up
		self._cells = 0                   # how many small tiles share the strip now
		super().__init__(*args, **kwargs)

	# section who is big

	def _isSticky(self, child: Panel) -> bool:
		sticky = child.__dict__.get('_stickyCondition')
		return sticky is not None and sticky.holds

	def _here(self) -> List[Panel]:
		"""The items that take part, in turn order; new ones join at the end."""
		here = [child for child in self.choices if child.condition.holds or self._isSticky(child)]
		order = [child for child in self._order if child in here]
		return order + [child for child in here if child not in order]

	def _matches(self) -> List[Panel]:
		"""Who may be big: the sticky ones while there are any, else everybody."""
		here = self._here()
		return [child for child in here if self._isSticky(child)] or here

	def _target(self, matches: List[Panel]) -> Optional[Panel]:
		if self._active in matches:
			return self._active
		return matches[0] if matches else None

	def _show(self, target: Optional[Panel]) -> None:
		self._endTurn()
		before = self._places()
		wasBig = self._active
		order = self._here()
		if target in order:
			order.remove(target)
			if wasBig in order:
				order.append(order.pop(order.index(wasBig)))
			order.insert(0, target)
		pictures = self._pictures(before) if wasBig is not None and target is not None and wasBig is not target else None
		self._active, self._order = target, order
		self._place()
		if pictures is not None:
			self._play(before, pictures)

	def _applyVisibility(self) -> None:
		"""Nobody new is big, but somebody may have come or gone among the small ones."""
		if self._turn is not None:
			self._late = True      # placed when the change is over
			return
		self._late = False
		self._order = self._here()
		if self._active in self._order:
			self._order.insert(0, self._order.pop(self._order.index(self._active)))
		self._place()

	# section where they stand

	@property
	def _across(self) -> bool:
		"""The big one and the strip stand side by side."""
		return self._side in ('right', 'left')

	def _rects(self, cells: int) -> tuple:
		"""The big place and the first small one, as shares (x, y, width, height), and the step from one small one to the next."""
		w, h = max(1.0, self.rect().width()), max(1.0, self.rect().height())
		long, short = (w, h) if self._across else (h, w)
		gap, cross = self._gap, self._gap * long / short       # the same distance both ways
		strip = 1 - self._share - gap
		cell = (1 - (cells - 1) * cross) / max(1, cells)
		bigAt, stripAt = (0.0, self._share + gap) if self._side in ('right', 'bottom') else (strip + gap, 0.0)
		turn = (lambda along, off, length, width: (along, off, length, width)) if self._across else (lambda along, off, length, width: (off, along, width, length))
		return turn(bigAt, 0.0, self._share, 1.0), turn(stripAt, 0.0, strip, cell), cell + cross

	def _face(self, child: Panel, name: str) -> Optional[Panel]:
		return next((face for face in child.childItems() if isinstance(face, Panel) and face.stateName == name), None)

	def _layoutFaces(self, cells: int) -> None:
		"""Give every face its size. Only needed when the number of small tiles changes; a resize follows by itself."""
		big, small, _ = self._rects(cells)
		for child in self.choices:
			for name, (x, y, w, h) in (('big', big), ('small', small)):
				face = self._face(child, name)
				if face is None:
					continue
				# not through `face.state`: that would reset everything the mapping leaves out, the name included
				try:
					face.geometry.state = {'x': f'{x * 100:.4f}%', 'y': f'{y * 100:.4f}%', 'width': f'{w * 100:.4f}%', 'height': f'{h * 100:.4f}%'}
					face.geometry.updateSurface()
				except Exception:
					log.exception('spotlight could not place an item')

	def _offset(self, slot: int, cells: int) -> tuple:
		"""How far the small tile in `slot` stands from the first one, in scene units."""
		step = self._rects(cells)[2] * (self.rect().height() if self._across else self.rect().width())
		return (0.0, slot * step) if self._across else (slot * step, 0.0)

	def _place(self) -> None:
		waiting = [child for child in self._order if child is not self._active and self._face(child, 'small') is not None]
		cells = max(1, min(self._slots, len(waiting)))
		if cells != self._cells:
			self._cells = cells
			self._layoutFaces(cells)
		for child in self.choices:
			big, small = self._face(child, 'big'), self._face(child, 'small')
			slot = waiting.index(child) if child in waiting else None
			shown = child is self._active or (slot is not None and slot < cells)
			child.setVisible(shown)
			if big is not None:
				big.setVisible(child is self._active)
			if small is not None:
				small.setVisible(child is not self._active and shown)
				if slot is not None:
					small.setTransform(QTransform.fromTranslate(*self._offset(slot, cells)))

	def setRect(self, *args, **kwargs):
		result = super().setRect(*args, **kwargs)
		if getattr(self, '_order', None):
			rect = self.rect()
			shape = round(rect.width() / max(1.0, rect.height()), 3)
			if shape != self._shape:
				self._shape, self._cells = shape, 0     # the gap across is a share of the length, so the cells follow the shape
			self._place()
		return result

	# section a change, as pictures

	def _places(self) -> dict:
		"""Every tile on show: its face and the rectangle it covers here."""
		out = {}
		for child in self._order:
			for name in ('big', 'small'):
				face = self._face(child, name)
				if face is not None and child.isVisible() and face.isVisible():
					out[child] = (face, self.mapRectFromItem(face, face.rect()))
		return out

	def _pictures(self, places: dict) -> Optional[dict]:
		if self._transition == 0 or not self.isVisible() or self.scene() is None:
			return None
		scale = max((view.devicePixelRatioF() * view.transform().m11() for view in self.scene().views()), default=1.0) or 1.0
		out = {}
		try:
			for child, (face, _) in places.items():
				if (drawn := renderSubtree(face, scale, effects=True)) is None:
					return None
				out[child] = (drawn[0], self.mapRectFromItem(face, drawn[1]))
		except Exception:
			log.exception('spotlight could not draw an item for its change; swapping at once')
			return None
		return out

	def _play(self, before: dict, old: dict) -> None:
		after = self._places()
		new = self._pictures(after)
		if not new:
			return
		end = self._offset(self._cells, self._cells)      # one step past the last small place: where they come from and go to
		moves = []
		for child in {**before, **after}:
			if child in before and child in after:
				if before[child][0] is after[child][0]:
					old[child] = (new[child][0], old[child][1])
				moves.append((child, TileMove(old[child], before[child][1], new[child], after[child][1])))
			elif child in after:
				rect, last = after[child][1], self._offset(self._cells - 1, self._cells)
				moves.append((child, TileMove(new[child], rect.translated(end[0] - last[0], end[1] - last[1]), new[child], rect, appear=0.0)))
			elif (small := self._face(child, 'small')) is not None and child in self._order:
				moves.append((child, TileMove(old[child], before[child][1], *self._goneSmall(child, small, end), vanish=0.0)))
			else:
				moves.append((child, TileMove(old[child], before[child][1], old[child], before[child][1], vanish=0.0)))
		# The one stepping down goes under the rest, the one coming up over them.
		rank = lambda child: 2 if child is self._active else 0 if before.get(child, (None,))[0] is self._face(child, 'big') else 1
		moves = [move for child, move in sorted(moves, key=lambda pair: rank(pair[0]))]
		scale = next(iter(new.values()))[0].devicePixelRatio()
		self._turning = tuple((child, child.opacity()) for child in after)
		self._turn = TileMoves(self, self.rect(), moves, SECONDS if self._transition is None else self._transition, self._bounce, scale, done=self._endTurn)
		self._turn.setZValue(max((child.zValue() for child in self.choices), default=0) + 1)
		for child in after:
			child.setOpacity(0.0)
		self._turn.start()

	def _goneSmall(self, child: Panel, small: Panel, offset: tuple) -> tuple:
		"""The picture and place of a small tile that waits out of sight, for one that is on its way there."""
		small.setTransform(QTransform.fromTranslate(*offset))
		child.setVisible(True)
		small.setVisible(True)
		drawn = self._pictures({child: (small, None)})
		child.setVisible(False)
		small.setVisible(False)
		rect = self.mapRectFromItem(small, small.rect())
		return drawn[child], rect

	def _endTurn(self) -> None:
		turn, self._turn = self._turn, None
		children, self._turning = self._turning, ()
		if turn is None:
			return
		turn.remove()
		for child, opacity in children:
			try:
				child.setOpacity(opacity)
			except RuntimeError:
				pass  # deleted meanwhile
		if self._late and self.scene() is not None:
			self._applyVisibility()

	# section settings

	def _reset(self) -> None:
		self._endTurn()
		self._cells = 0
		if self._order:
			self._place()

	@StateProperty(default='right', allowNone=False, sortOrder=70)
	def side(self) -> str:
		"""Where the small tiles stand: `right`, `left`, `top` or `bottom` of the big one."""
		return self._side

	@side.setter
	def side(self, value: str):
		self._side = value
		self._reset()

	@side.decode
	def side(self, value) -> str:
		key = str(value).strip().casefold()
		if key not in SIDES:
			raise ValueError(f'side is {value!r}; it is one of {", ".join(SIDES)}')
		return key

	@StateProperty(default=0.68, allowNone=False, sortOrder=71)
	def share(self) -> float:
		"""How much of the length the big tile takes: `68%`."""
		return self._share

	@share.setter
	def share(self, value: float):
		self._share = value
		self._reset()

	@share.decode
	def share(self, value) -> float:
		return _part('share', value, 0.2, 0.95)

	@share.encode
	def share(self, value) -> str:
		return f'{value * 100:g}%'

	@StateProperty(default=0.01, allowNone=False, sortOrder=72)
	def gap(self) -> float:
		"""Space between tiles as a share of the spotlight's length: `1%`. The same distance both ways."""
		return self._gap

	@gap.setter
	def gap(self, value: float):
		self._gap = value
		self._reset()

	@gap.decode
	def gap(self, value) -> float:
		return _part('gap', value, 0.0, 0.2)

	@gap.encode
	def gap(self, value) -> str:
		return f'{value * 100:g}%'

	@StateProperty(default=4, allowNone=False, sortOrder=73)
	def slots(self) -> int:
		"""How many small tiles are in view at most. Fewer share the room between them; more wait out of sight."""
		return self._slots

	@slots.setter
	def slots(self, value: int):
		self._slots = value
		self._reset()

	@slots.decode
	def slots(self, value) -> int:
		number = int(value)
		if number < 1:
			raise ValueError('slots is at least 1')
		return number

	@StateProperty(default=0.35, allowNone=False, sortOrder=67)
	def bounce(self) -> float:
		"""How far a tile runs past its place before it settles, 0 to 1."""
		return self._bounce

	@bounce.setter
	def bounce(self, value: float):
		self._bounce = value

	@bounce.decode
	def bounce(self, value) -> float:
		return _part('bounce', value, 0.0, 1.0)

	@StateProperty(default=5.0, allowNone=False, sortOrder=60)
	def hold(self) -> float:
		"""Seconds a `sticky:` must last before its item takes the big place."""
		return self._hold

	@hold.setter
	def hold(self, value: float):
		self._hold = value

	@hold.decode
	def hold(self, value) -> float:
		return parseSeconds(value, 5.0)


def _part(name: str, value, low: float, high: float) -> float:
	text = str(value).strip()
	number = float(text[:-1]) / 100 if text.endswith('%') else float(text)
	if not low <= number <= high:
		raise ValueError(f'{name} is between {low:g} and {high:g}')
	return number
