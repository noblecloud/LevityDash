"""Temperature values as lava and ice on the Quick board (`quickboard.py`).

Opt-in twice over: the board must be the Quick one, and the label must have a ``lava-ice`` key (`lib/ui/lava_ice.py`). A reading at or
above ``lava-from`` is then drawn by `devtools/lava_quick/Lava.qml`, one at or below ``ice-until`` by `Ice.qml`; between them nothing
here touches the label. ``LEVITY_QUICK_THERMAL=0`` turns it all off.

The pictures of a number are baked by a process of its own (`lava_quick/bakery.py`), so the label (or the number before) stays up
until the new one is there. The QML side (`glass_quick/ThermalValue.qml`) loads them off the GUI thread and says when it shows them;
only then does the label's own picture go.
"""
from __future__ import annotations

import math
import os
import sys
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QCoreApplication, QObject, QRectF, QStandardPaths, Qt, QTimer, QUrl

from LevityDash.lib.ui.lava_ice import celsiusOf, read, Reading
from LevityDash.lib.ui.thermal_state import stateAt, iceEnd

from .glassquick import _Rows

__all__ = ['ThermalValues', 'place', 'enabled']

LAVA_QUICK = Path(__file__).resolve().parents[5] / 'devtools' / 'lava_quick'
ROLES = ('id', 'tx', 'ty', 'tw', 'th', 'shown', 'topacity', 'look', 'folder', 'props', 'inner', 'hang', 'floor', 'clipx', 'clipy', 'clipw', 'cliph', 'sdx', 'sdy', 'sdur', 'sser', 'px', 'py', 'pw', 'ph', 'state', 'from', 'hotblend', 'lava', 'seed', 'live', 'fps')
# The field the numbers are baked in (`bake.py`: FIELD, TALL and where `glyph` puts the baseline), in its units.
FIELD_W, FIELD_H, TALL, BASELINE = 2.5, 1.7, 0.75665, 1.15
SPARE = 1.04       # how much wider than the label the digits may get when it has no box
LINGER = 0.09       # seconds a number stays up after its label left the range, while the label's new text is painted under it
LANTERN = 0.55      # how much light ice gives off itself with a black sky behind it
SMALLEST = 34      # view pixels: digits smaller than this keep the label's own look, because lava or ice that small can't be read


def enabled() -> bool:
	return os.environ.get('LEVITY_QUICK_THERMAL', '1').lower() not in ('0', 'false', 'no')


def place(ink: QRectF, across, align: float = 0.5, room: float = math.inf) -> QRectF:
	"""Where the baked field goes so that its digits stand where the label's do: on the same line and as tall, or a little smaller where the
	heavy lava digits would run out of the label's box. ``ink`` is the label's outline, ``across`` where the baked digits begin and end in the
	field, ``align`` which part of the width stays put: 0 the left end, 1 the right, ``room`` the width of that box:
	a label may run over it with three digits, these don't."""
	left, right = across
	unit = min(ink.height() / TALL, (room if math.isfinite(room) else ink.width() * SPARE) / (right - left))
	x = ink.left() + ink.width() * align - (left + (right - left) * align) * unit
	return QRectF(x, ink.bottom() - BASELINE * unit, FIELD_W * unit, FIELD_H * unit)


class ThermalValues(QObject):
	"""The Quick board's lava and ice numbers: which labels have one, which pictures it shows and where it is."""

	def __init__(self, board):
		super().__init__(board)
		if (app := QCoreApplication.instance()) is not None:
			app.aboutToQuit.connect(self.close)
		self.board = board
		self.rows = _Rows(ROLES)
		self.bakery = None
		self.asked: dict = {}      # id of the label -> the Reading last asked for
		self.known: set = set()    # ids of the labels that ever had one
		self.baked: dict = {}      # id of the label -> what the bakery made (`Bakery.ready`) and its Reading's look
		self.spots: dict = {}      # id of the label -> [where its number stands, where the one before stood], in the label's parent
		self.showing: set = set()  # ids of the labels whose number is up in Quick: their own picture is not drawn
		self._dark: dict = {}      # id of the label -> (when, how much light its ice gives off)
		self._boxes: list = []     # scene rects of the labels, as of the last pass
		self._leaving: dict = {}   # id of the label -> when its reading left the range
		self._lastLook: dict = {}  # id of the label -> previous look
		self._lastState: dict = {}  # id of the label -> previous target state
		self._from: dict = {}      # id of the label -> state to glide from
		self._changed: dict = {}   # id of the label -> when its reading last changed
		self.bakedLava: dict = {}  # id of the label -> the lava pictures for the hot hand-over
		self._due, self._at, self._step = True, -9.0, None

	# -- what the labels ask for --

	def scan(self) -> list:
		"""The labels on this board that have the key."""
		from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
		scene, found = self.board.view.scene(), []
		for item in list(Text._lavaIceLabels):
			try:
				if item._lavaIce is not None and item.scene() is scene:
					found.append(item)
			except RuntimeError:   # deleted
				Text._lavaIceLabels.discard(item)
		return found

	def targets(self) -> list:
		"""The labels that are lava or ice, or were: captured by themselves, so that their own picture can be left out. It stays that way in the
		mild range, or the number would be gone for the half second in which the tiles take it back."""
		return [i for i in self.scan() if str(id(i)) in self.known] if self.known and enabled() else []

	def _reading(self, item) -> Optional[Reading]:
		if item._lavaIce is None or item.scene() is None or not item.isVisible():
			return None
		ink = item.path().boundingRect()
		if item.mapRectToScene(ink).height() * self.board.view.transform().m22() < SMALLEST:
			return None
		return read(item.text, celsiusOf(item.value), item._lavaIce)

	def _bakery(self):
		if self.bakery is None:
			if str(LAVA_QUICK) not in sys.path:
				sys.path.append(str(LAVA_QUICK))
			from bakery import Bakery
			cache = os.environ.get('LEVITY_THERMAL_CACHE') or QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
			self.bakery = Bakery(Path(cache) / 'thermal-numbers', self)
			self.bakery.ready.connect(self._ready)
			self.bakery.failed.connect(self._failed)
		return self.bakery

	def _ready(self, slot: str, made: dict) -> None:
		if slot.endswith('#lava'):
			main = slot[:-5]
			if main in self.asked:
				self.bakedLava[main] = made
				self._due = True
				self.board.update()
			return
		if slot in self.asked:
			self.baked[slot] = made
			if spots := self.spots.get(slot):   # the number on show stays where it is until the new one covers it
				self.spots[slot] = [None, spots[0] or spots[1]]
			self._due = True
			self.board.update()

	def _failed(self, slot: str, reason: str) -> None:
		from .quickboard import _Log
		# the label's own look, or the number before, stays; asked again when the reading changes
		_Log.write(f'thermal: {self.asked.get(slot)} failed: {reason}')
		import logging
		logging.getLogger('LevityDash').warning(f'quick board: lava/ice number {self.asked.get(slot)} could not be made: {reason}')

	def shown(self, slot: str, there: bool) -> None:
		"""QML has the number up (or has let go of it)."""
		if there and slot in self.asked:
			if not self.showing and not getattr(self, '_said', False):
				self._said = True
				import logging
				logging.getLogger('LevityDash').warning(f'quick board: first lava/ice number is up ({self.asked.get(slot)})')
			self.showing.add(slot)
		else:
			self.showing.discard(slot)
		for item in self.scan():
			if str(id(item)) == slot:
				item._lavaIceUp = slot in self.showing
		self._due = True
		self.board._lastKey = self.board._sigLast = None   # the faces are worked out again, without or with the label's own
		self.board.update()

	def hides(self, item) -> bool:
		return str(id(item)) in self.showing

	# -- where they are --

	def touched(self, rects) -> None:
		"""Something changed in the scene: the labels are only looked at again when it was at one of them."""
		if not self._due and any(box.intersects(rect) for box in self._boxes for rect in rects):
			self._due = True

	def sync(self, moved: bool = False) -> None:
		"""``moved``: cards were worked out again. Otherwise the pass runs when a label or a band step changed, and once a second: most of the
		board's syncs are an animation somewhere else."""
		if not enabled():
			return
		now, slide = time.monotonic(), self.board._slide
		step = None if slide is None else (slide['serial'], slide['hold'])
		if not (moved or self._due or step != self._step or now - self._at > 1.0):
			return
		self._due, self._at, self._step, self._boxes = False, now, step, []
		board, out, live = self.board, [], set()
		for item in self.scan():
			slot = str(id(item))
			try:
				self._boxes.append(item.sceneBoundingRect())
				reading = self._reading(item)
				if reading is None and slot in self.showing and item.scene() is not None and item.isVisible() and now - self._leaving.setdefault(slot, now) < LINGER:
					live.add(slot)
					self._due = True
					QTimer.singleShot(int(LINGER * 1000) + 5, self.board.update)
					if (row := self._row(slot, item, False)) is not None:
						out.append(row)
					continue
				self._leaving.pop(slot, None)
				if reading is None:
					continue
				live.add(slot)
				if self.asked.get(slot) != reading:
					self.asked[slot] = reading
					if slot not in self.known:
						self.known.add(slot)
						self.board._lastKey = None   # captured by itself from now on
					spec = item._lavaIce
					span = spec.span
					cold = reading.number if reading.unit == 'c' else (reading.number - 32) / 1.8
					previous = self._lastLook.get(slot)
					if self._lastState.get(slot) is not None:
						self._from[slot] = self._lastState[slot]
					elif previous == 'lava':
						self._from[slot] = list(stateAt(spec.lavaFrom, span).values())
					elif previous == 'ice':
						self._from[slot] = list(stateAt((iceEnd(span) - 32) / 1.8, span).values())
					else:
						self._from[slot] = None
					self._lastLook[slot] = reading.look
					self._lastState[slot] = list(stateAt(cold, span).values())
					self._changed[slot] = now
					self._bakery().want(slot, reading.number, reading.unit, reading.look, sign=reading.sign)
					if reading.look == 'stone':
						celsius = reading.number if reading.unit == 'c' else (reading.number - 32) / 1.8
						hot_f = spec.lavaFrom * 1.8 + 32
						if celsius * 1.8 + 32 > hot_f - 4.0:
							self._bakery().want(slot + '#lava', reading.number, reading.unit, 'lava', sign=reading.sign)
						else:
							self._bakery().forget(slot + '#lava')
							self.bakedLava.pop(slot, None)
					else:
						self._bakery().forget(slot + '#lava')
						self.bakedLava.pop(slot, None)
				if (row := self._row(slot, item)) is not None:
					out.append(row)
			except RuntimeError:   # the label is being deleted
				continue
		for slot in [s for s in self.asked if s not in live]:
			del self.asked[slot]
			self.baked.pop(slot, None)
			self.bakedLava.pop(slot, None)
			self.spots.pop(slot, None)
			self._dark.pop(slot, None)
			self._lastLook.pop(slot, None)
			self._lastState.pop(slot, None)
			self._from.pop(slot, None)
			self._changed.pop(slot, None)
			self._bakery().forget(slot)
			self._bakery().forget(slot + '#lava')
			if slot in self.showing:
				self.shown(slot, False)
		if [r['id'] for r in out] != [r['id'] for r in self.rows.rows]:
			for slot in list(self.showing):   # QML builds them all again: the labels' own pictures stand in until each says it is up
				self.shown(slot, False)
		self.rows.update(out)
		lava = any(r['look'] == 'lava' and r['shown'] for r in out)
		stone = any(r['look'] == 'stone' and r['shown'] and r['live'] for r in out)
		if board.root.property('thermalLava') != lava:
			board.root.setProperty('thermalLava', lava)
		if board.root.property('thermalLive') != (lava or stone):
			board.root.setProperty('thermalLive', lava or stone)
		stone_fps = max([r['fps'] for r in out if r['look'] == 'stone' and r['shown']] + [0.0])
		if board.root.property('thermalStoneFps') != stone_fps:
			board.root.setProperty('thermalStoneFps', stone_fps)

	def _row(self, slot: str, item, fresh: bool = True) -> Optional[dict]:
		made = self.baked.get(slot)
		if made is None:
			return None
		view, slide = self.board.view, self.board._slide
		spot = self._spot(slot, item, made, fresh)
		if spot is None:
			return None
		holder = item.parentItem()
		box, before = (QRectF(view.mapFromScene(holder.mapToScene(r) if holder is not None else r).boundingRect()) for r in spot)
		clip = self.board.clipOf(item, QRectF(view.viewport().rect()))
		opacity = item.effectiveOpacity()
		moved = {'sdx': 0.0, 'sdy': 0.0, 'sdur': 0, 'sser': 0}
		if slide is not None:
			card = item
			while card is not None and id(card) not in slide['cards']:
				card = card.parentItem()
			if card is not None:
				dx, dy, clip, ox, oy = slide['cards'][id(card)]
				box.translate(ox, oy)
				before.translate(ox, oy)
				moved = {'sdx': dx, 'sdy': dy, 'sdur': 0 if slide['hold'] else slide['duration'], 'sser': slide['serial']}
				opacity = opacity if slide['hold'] else 1.0
		reach = box.united(box.translated(moved['sdx'], moved['sdy']))
		width = max(1, round(box.width()))
		height = max(1, round(width * FIELD_H / FIELD_W))
		hang = [v for at in (made['hang'] + [[-9, 0], [-9, 0]])[:2] for v in at]
		look = made['look']
		stone = {}
		if look == 'stone':
			spec = item._lavaIce
			span = spec.span
			state = list(stateAt(made.get('celsius', 0.0), span).values())
			now = time.monotonic()
			settling = now - self._changed.get(slot, -9.0) < 2.6
			live = settling or state[0] > 0.05 or state[5] > 0.05 or state[6] > 0.05
			fps = 30.0 if settling else 20.0 if state[0] > 0.05 else 15.0 if state[5] > 0.05 else 10.0 if state[6] > 0.05 else 0.0
			f = made.get('celsius', 0.0) * 1.8 + 32.0
			hot_f = spec.lavaFrom * 1.8 + 32.0
			t = max(0.0, min(1.0, (f - (hot_f - 4.0)) / 4.0))
			hot_blend = t * t * (3.0 - 2.0 * t)
			lava = self.bakedLava.get(slot) if hot_blend > 0.01 else None
			stone = {'state': state, 'from': self._from.get(slot), 'hotblend': hot_blend,
				'lava': {'folder': lava['folder'], 'hang': lava['hang'], 'props': lava['props']} if lava else None,
				'seed': int(made.get('seed', 1)), 'live': bool(live), 'fps': fps}
		return {'id': slot, 'tx': float(round(box.x())), 'ty': float(round(box.y())), 'tw': float(width), 'th': float(height),   # whole pixels, or what is behind the ice lands one off
			'shown': item.isVisible() and opacity > 0.002 and reach.intersects(clip), 'topacity': opacity,
			'look': look, 'folder': QUrl.fromLocalFile(made['folder']).toString(), 'props': made['props'], 'inner': self._inner(slot, box) if look in ('ice', 'stone') else 0.0, 'hang': hang,
			'floor': self._floor(item, box), 'clipx': clip.x(), 'clipy': clip.y(), 'clipw': max(0.0, clip.width()), 'cliph': max(0.0, clip.height()), **moved,
			**{role: float(round(v)) for role, v in zip(('px', 'py', 'pw', 'ph'), (before.x(), before.y(), before.width(), before.height()))},
			'state': stone.get('state'), 'from': stone.get('from'), 'hotblend': stone.get('hotblend', 0.0), 'lava': stone.get('lava'),
			'seed': stone.get('seed', 1), 'live': stone.get('live', False), 'fps': stone.get('fps', 0.0)}

	def _spot(self, slot: str, item, made: dict, fresh: bool = True) -> Optional[tuple]:
		"""Where the number stands and where the one before it stood, in the coordinates of the label's parent. Worked out from the label's outline
		only while that is the outline of this very number at rest: with a new value it is already the next one's, and in a change animation a piece."""
		now, before = self.spots.get(slot, (None, None))
		reading, animator = self.asked.get(slot), item._changeAnimator
		same = fresh and reading is not None and (made['look'], made['text']) == (reading.look, f'{reading.number}{reading.sign}')
		if same and not (animator is not None and animator.running) and not (ink := item.path().boundingRect()).isEmpty():
			now = item.mapRectToParent(place(ink, made['ink'], self._align(item), self._room(item)))
			self.spots[slot] = [now, before]
		if now is None:
			return None if before is None else (before, before)
		return now, before or now

	def _inner(self, slot: str, box: QRectF) -> float:
		"""Clear ice is as dark as what is behind it, so the darker the sky there, the more light it gets of its own. Looked at every few seconds."""
		now = time.monotonic()
		seen = self._dark.get(slot)
		if seen is not None and now - seen[0] < 5.0:
			return seen[1]
		sky, where = self.board.ground.image, self.board.sceneRectInView()
		inner = 0.0
		if sky is not None and not sky.isNull() and where.width() > 0:
			scale = sky.width() / where.width()
			part = QRectF((box.x() - where.x()) * scale, (box.y() - where.y()) * scale, box.width() * scale, box.height() * scale).toRect().intersected(sky.rect())
			if not part.isEmpty():
				bright = sky.copy(part).scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation).pixelColor(0, 0).lightnessF()
				inner = round(LANTERN * max(0.0, min(1.0, (0.40 - bright) / 0.32)), 2)
		self._dark[slot] = (now, inner)
		return inner

	@staticmethod
	def _room(item) -> float:
		holder = item.parentItem()
		width = item.mapRectFromScene(holder.sceneBoundingRect()).width() if holder is not None else 0
		return width if width > 0 else math.inf

	@staticmethod
	def _align(item) -> float:
		flags = item.align.asQtAlignment
		return 0.0 if flags & Qt.AlignmentFlag.AlignLeft else 1.0 if flags & Qt.AlignmentFlag.AlignRight else 0.5

	def _floor(self, item, box: QRectF) -> float:
		"""Where a falling drop has burnt out, in field units: the bottom of the card it is on."""
		card = next((e.target for e in self.board._effects.values() if e.target is not item and e.target.isAncestorOf(item)), None)
		if card is None:
			return FIELD_H
		bottom = self.board.view.mapFromScene(card.sceneBoundingRect()).boundingRect().bottom()
		return max(BASELINE + 0.05, min(FIELD_H, (bottom - box.y()) / box.height() * FIELD_H))

	def close(self) -> None:
		bakery, self.bakery = self.bakery, None
		if bakery is not None:
			bakery.stop()
