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

from PySide6.QtCore import QCoreApplication, QObject, QRectF, QStandardPaths, Qt, QUrl

from LevityDash.lib.ui.lava_ice import celsiusOf, read, Reading

from .glassquick import _Rows

__all__ = ['ThermalValues', 'place', 'enabled']

LAVA_QUICK = Path(__file__).resolve().parents[5] / 'devtools' / 'lava_quick'
ROLES = ('id', 'tx', 'ty', 'tw', 'th', 'shown', 'topacity', 'look', 'folder', 'props', 'inner', 'hang', 'floor', 'clipx', 'clipy', 'clipw', 'cliph', 'sdx', 'sdy', 'sdur', 'sser')
# The field the numbers are baked in (`bake.py`: FIELD, TALL and where `glyph` puts the baseline), in its units.
FIELD_W, FIELD_H, TALL, BASELINE = 2.5, 1.7, 0.75665, 1.15
SPARE = 1.04       # how much wider than the label the digits may get
LANTERN = 0.55      # how much light ice gives off itself with a black sky behind it
SMALLEST = 34      # view pixels: digits smaller than this keep the label's own look, because lava or ice that small can't be read


def enabled() -> bool:
	return os.environ.get('LEVITY_QUICK_THERMAL', '1').lower() not in ('0', 'false', 'no')


def place(ink: QRectF, across, align: float = 0.5, room: float = math.inf) -> QRectF:
	"""Where the baked field goes so that its digits stand where the label's do: on the same line and as tall, or a little smaller where the
	heavy lava digits would run into the neighbours. ``ink`` is the label's outline, ``across`` where the baked digits begin and end in the
	field, ``align`` which part of the width stays put: 0 the left end, 1 the right, ``room`` the width of the
	label's box: a label may run over it with three digits, these don't."""
	left, right = across
	unit = min(ink.height() / TALL, min(ink.width() * SPARE, room) / (right - left))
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
		self.baked: dict = {}      # id of the label -> what the bakery made (`Bakery.ready`) and its Reading's look
		self.showing: set = set()  # ids of the labels whose number is up in Quick: their own picture is not drawn
		self._dark: dict = {}      # id of the label -> (when, how much light its ice gives off)
		self._items, self._scanned, self._scans = [], -9.0, 0

	# -- what the labels ask for --

	def scan(self) -> list:
		"""The labels that have the key, looked for every few seconds (more often at start, while the board is still loading)."""
		now = time.monotonic()
		if now - self._scanned >= (0.5 if self._scans < 12 else 3.0):
			from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text
			self._scanned, self._scans = now, self._scans + 1
			self._items = [i for i in self.board.view.scene().items() if isinstance(i, Text) and i._lavaIce is not None]
		return self._items

	def targets(self) -> list:
		"""The labels that are lava or ice now: captured by themselves, so that their own picture can be left out."""
		return [i for i in self.scan() if str(id(i)) in self.asked] if enabled() else []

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
		if slot in self.asked:
			self.baked[slot] = made
			self.board.update()

	def _failed(self, slot: str, reason: str) -> None:
		from .quickboard import _Log
		# the label's own look, or the number before, stays; asked again when the reading changes
		_Log.write(f'thermal: {self.asked.get(slot)} failed: {reason}')

	def shown(self, slot: str, there: bool) -> None:
		"""QML has the number up (or has let go of it)."""
		if there and slot in self.asked:
			self.showing.add(slot)
		else:
			self.showing.discard(slot)
		self.board._lastKey = self.board._sigLast = None   # the faces are worked out again, without or with the label's own
		self.board.update()

	def hides(self, item) -> bool:
		return str(id(item)) in self.showing

	# -- where they are --

	def sync(self) -> None:
		if not enabled():
			return
		board, out, live = self.board, [], set()
		for item in self.scan():
			slot = str(id(item))
			try:
				reading = self._reading(item)
				if reading is None:
					continue
				live.add(slot)
				if self.asked.get(slot) != reading:
					self.asked[slot] = reading
					self._bakery().want(slot, reading.number, reading.unit, reading.look, sign=reading.sign)
				if (row := self._row(slot, item)) is not None:
					out.append(row)
			except RuntimeError:   # the label is being deleted
				continue
		for slot in [s for s in self.asked if s not in live]:
			del self.asked[slot]
			self.baked.pop(slot, None)
			self._dark.pop(slot, None)
			self._bakery().forget(slot)
			if slot in self.showing:
				self.shown(slot, False)
		if [r['id'] for r in out] != [r['id'] for r in self.rows.rows]:
			for slot in list(self.showing):   # QML builds them all again: the labels' own pictures stand in until each says it is up
				self.shown(slot, False)
		self.rows.update(out)
		lava = any(r['look'] == 'lava' and r['shown'] for r in out)
		if board.root.property('thermalLive') != lava:
			board.root.setProperty('thermalLive', lava)

	def _row(self, slot: str, item) -> Optional[dict]:
		made = self.baked.get(slot)
		if made is None:
			return None
		view, slide = self.board.view, self.board._slide
		ink = item.path().boundingRect()
		if ink.isEmpty():
			return None
		box = QRectF(view.mapFromScene(item.mapToScene(place(ink, made['ink'], self._align(item), self._room(item)))).boundingRect())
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
				moved = {'sdx': dx, 'sdy': dy, 'sdur': 0 if slide['hold'] else slide['duration'], 'sser': slide['serial']}
				opacity = opacity if slide['hold'] else 1.0
		reach = box.united(box.translated(moved['sdx'], moved['sdy']))
		width = max(1, round(box.width()))
		height = max(1, round(width * FIELD_H / FIELD_W))
		hang = [v for at in (made['hang'] + [[-9, 0], [-9, 0]])[:2] for v in at]
		return {'id': slot, 'tx': float(round(box.x())), 'ty': float(round(box.y())), 'tw': float(width), 'th': float(height),   # whole pixels, or what is behind the ice lands one off
			'shown': item.isVisible() and opacity > 0.002 and reach.intersects(clip), 'topacity': opacity,
			'look': made['look'], 'folder': QUrl.fromLocalFile(made['folder']).toString(), 'props': made['props'], 'inner': self._inner(slot, box) if made['look'] == 'ice' else 0.0, 'hang': hang,
			'floor': self._floor(item, box), 'clipx': clip.x(), 'clipy': clip.y(), 'clipw': max(0.0, clip.width()), 'cliph': max(0.0, clip.height()), **moved}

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
