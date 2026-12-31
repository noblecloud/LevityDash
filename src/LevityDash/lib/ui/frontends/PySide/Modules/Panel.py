import os
import asyncio
import contextlib
import re
from abc import abstractmethod
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cached_property, partial, reduce, lru_cache
from numbers import Number
from operator import or_
from pathlib import Path
from pprint import pprint
from typing import (
	Any, Callable, ClassVar, Dict, ForwardRef, List, NamedTuple, Optional, overload, Set, Sized, Tuple, TYPE_CHECKING,
	TypeAlias, TypeVar, Union, Iterable, Protocol, runtime_checkable
)
from uuid import UUID, uuid4
from warnings import WarningMessage, warn

from math import prod
import time
from PySide6.QtCore import (
	QByteArray, QMargins, QMimeData, QPoint, QPointF, QRect, QRectF, QSize, QSizeF, Qt, QThread, QTimer, Signal, Slot
)
from PySide6.QtGui import QBrush, QColor, QDrag, QFocusEvent, QImage, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import (
	QAbstractGraphicsShapeItem, QApplication, QFileDialog, QGraphicsItem, QGraphicsItemGroup, QGraphicsPathItem, QGraphicsSceneDragDropEvent,
	QGraphicsSceneMouseEvent, QStyleOptionGraphicsItem
)
from shiboken6 import isValid
from rich.repr import auto

from LevityDash.lib.config import userConfig
from LevityDash.lib.EasyPath import EasyPathFile
from LevityDash.lib.log import debug
from LevityDash.lib.stateful import DefaultGroup, Stateful, StateProperty
from LevityDash.lib.ui import UILogger as log
from LevityDash.lib.layout.anchor import Anchor, INK_POINTS, place as place_anchor
from weakref import WeakSet
from LevityDash.lib.ui.Groups import SizeGroup
from LevityDash.lib.ui.bound_number import BoundNumber, NumberSlots, decodeNumber
from LevityDash.lib.ui.colors import Color
from LevityDash.lib.ui.glass import Glass
from LevityDash.lib.ui.raised import Raised, Sunken
from LevityDash.lib.ui import corners as cornerShapes
from LevityDash.lib.ui.Geometry import (
	AlignmentFlag, Dimension, DimensionType, Edge, Geometry, LocationFlag, Margins, Padding, parseSize, polygon_area, Position, Size,
	size_px, PositionLiteral
)
from LevityDash.lib.utils.shared import (
	_Panel, boolFilter, clearCacheAttr, connectSignal, defer, disconnectSignal, getItemsWithType, hasState, Numeric,
	SimilarValue, block_pools, callOnMainThread, now
)
from unitcorn import Length
from .Handles import Handle, HandleGroup
from LevityDash.lib.ui.locked import isLocked
from .Handles.Resize import ResizeHandles
from .Menus import BaseContextMenu
from .beam.item import PanelBeam
from .condition import PanelCondition
from .. import itemLifetime
from ..utils import colorPalette, GeometryManaged, GeometryManager, GraphicsItemSignals, itemLoader, selectionPen

if TYPE_CHECKING:
	from LevityDash.lib.ui.frontends.PySide.Modules.Displays.Text import Text


GLASS_DAY_STRENGTH = 0.66
GLASS_DAY_BLUR = 0.035  # by day the middle frosts (share of the short side), by night it clears
#: A glass card's tint from its fill: at least this lightness, and its saturation times this (Neal 12-07: cards read black).
GLASS_TINT_LIGHTNESS = 0.34
GLASS_TINT_SATURATE = 2.2


def _rgbaImage(pixels) -> QImage:
	"""A straight-alpha H x W x 4 uint8 array as a QImage (copied, so the array may go)."""
	h, w = pixels.shape[:2]
	return QImage(pixels.data, w, h, w*4, QImage.Format_RGBA8888).copy()


def rainIntensity() -> float:
	"""0..1 from the live rain rate (`rainglass.fromRate`), the reading the falling rain follows (lib/ui/weatherfeed.py)."""
	from LevityDash.lib.ui import rainglass, weatherfeed
	return rainglass.fromRate(weatherfeed.rainRate() or 0.0)


class _GlassFaces:
	"""One worker thread that builds glass faces (numpy, off the GUI thread) and hands each back on the GUI thread.

	One thread, so faces queue instead of taking every core from the display; a card that asks again while its last
	request is still waiting replaces it, so a burst of requests builds only the newest.
	"""

	def __init__(self):
		import threading
		from PySide6.QtCore import QObject, Signal

		class _Relay(QObject):
			done = Signal(object, object, object)

		self._relay = _Relay()  # made on the GUI thread, so `done` is delivered there
		self._relay.done.connect(self._deliver)
		self._lock = threading.Lock()
		self._pending = {}  # (border, tag) -> (key, job), newest wins
		self._wake = threading.Event()
		self.pausedUntil = 0.0  # monotonic: a band step under way; numpy here would take the GIL from its frames
		threading.Thread(target=self._run, name='glass-faces', daemon=True).start()

	def submit(self, border, key, job, tag=None) -> None:
		"""Queue a face. `tag` keeps a face built ahead (`Border.prepareFace(ahead=True)`) from replacing the one for
		where the card is now."""
		with self._lock:
			self._pending[(border, tag)] = (key, job)
		self._wake.set()

	def pause(self, seconds: float) -> None:
		"""Start no face for `seconds` (a band step): the build holds the GIL in stretches and the slide drops frames."""
		self.pausedUntil = max(self.pausedUntil, time.monotonic() + seconds)

	def resume(self) -> None:
		self.pausedUntil = 0.0

	def _run(self) -> None:
		from LevityDash.lib.ui import glass as glassFaces
		import numpy as np
		while True:
			self._wake.wait()
			while time.monotonic() < self.pausedUntil:
				time.sleep(0.02)
			with self._lock:
				if not self._pending:
					self._wake.clear()
					continue
				(border, _tag), (key, job) = next(iter(self._pending.items()))
				del self._pending[(border, _tag)]
			ground, x, y, w, h, radius, glass, squircle, scale = job
			started = time.perf_counter()
			try:
				pixels = np.ascontiguousarray((glassFaces.render(ground, x, y, w, h, radius, glass, squircle)*255 + .5).astype(np.uint8))
				if os.environ.get('LEVITY_GLASS_TIMES'):  # one line per face: size, ms, and whether the C kernels did it
					from LevityDash.lib import native
					print(f'[glass] face {w}x{h} {glass.style} {(time.perf_counter() - started)*1000:.0f} ms native={native.ready()}', flush=True)
				# Premultiplied here, off the GUI thread: a straight-alpha image is converted on every draw, which is
				# every frame of a slide for every card. (A QImage is safe off the GUI thread.)
				image = QImage(pixels.data, w, h, w*4, QImage.Format_RGBA8888).convertToFormat(QImage.Format_ARGB32_Premultiplied)
				image.setDevicePixelRatio(scale)
			except Exception as error:  # noqa: BLE001 - one bad face must not stop the worker
				log.warning(f'glass face failed: {error!r}')
				continue
			try:
				self._relay.done.emit(border, key, image)
			except RuntimeError:  # the application went away (tests make a new one): this worker is done
				return

	def _deliver(self, border, key, image) -> None:
		try:
			border._receiveFace(key, image)
		except RuntimeError:  # the card was deleted while its face was being built
			pass


_glassFacesWorker = None


def _glassFaces() -> _GlassFaces:
	global _glassFacesWorker
	import shiboken6
	if _glassFacesWorker is None or not shiboken6.isValid(_glassFacesWorker._relay):
		_glassFacesWorker = _GlassFaces()
	return _glassFacesWorker


#: The room `view: angled` leaves round a turned item, in 900ths of its height: for the sides and shadows of the outermost tiles.
VIEW_MARGIN = 30.0


@lru_cache(maxsize=None)
def _cardPictures() -> ThreadPoolExecutor:
	"""One worker for the ceramic cards' shadows and faces, started when the first one is wanted."""
	return ThreadPoolExecutor(1, thread_name_prefix='card-pictures')


class Border(QGraphicsPathItem, Stateful, tag=...):
	_offset: Size.Height = Size.Height(0, absolute=True)

	edges: LocationFlag
	size: Size
	weight: float

	def __init__(self, parent: 'Panel', *args, **kwargs):
		super().__init__()
		self.parent = parent
		self.setParentItem(parent)
		self.setVisible(False)
		self.setEnabled(False)
		self.prep_init(args=args, kwargs=kwargs, stateful_parent=parent)
		self.add_defaults_to_state(kwargs)
		self.state = kwargs

	@cached_property
	def resize_signal(self) -> Signal | None:
		try:
			return self.parent.signals.resized
		except AttributeError:
			return None

	@Slot()
	async def _parentResized(self, *args):
		self.updatePath()

	def updatePath(self) -> None:
		rect = self.parent.rect()
		if o := self.offset_px:
			rect.adjust(-o, -o, o, o)
		path = self.path()
		path.clear()
		size = self.size
		edges = self.edges
		if edges == LocationFlag.Edges:
			cornerShapes.addCard(path, rect, self.radius_px(rect), self.corners)
		elif edges == LocationFlag.Center:
			pass
		else:
			if edges & LocationFlag.Vertical:
				top = rect.top()
				bottom = rect.bottom()
				if size < 1:
					diff = (rect.height() - rect.height()*float(size))/2
					top += diff
					bottom -= diff
				if edges & LocationFlag.Left:
					path.moveTo(rect.left(), top)
					path.lineTo(rect.left(), bottom)
				if edges & LocationFlag.Right:
					path.moveTo(rect.right(), top)
					path.lineTo(rect.right(), bottom)

			if edges & LocationFlag.Horizontal:
				left = rect.left()
				right = rect.right()
				if size < 1:
					diff = (rect.width() - rect.width()*float(size))/2
					left += diff
					right -= diff
				if edges & LocationFlag.Top:
					path.moveTo(left, rect.top())
					path.lineTo(right, rect.top())
				if edges & LocationFlag.Bottom:
					path.moveTo(left, rect.bottom())
					path.lineTo(right, rect.bottom())
		self.setPath(path)
		self.setEnabled(path.elementCount() > 0)
		if getattr(self, '_fill', None) is not None:
			self.updatePen()

	def updatePen(self) -> None:
		pen = self.pen()
		weight = self.weight
		color = self.color
		pen.setWidthF(weight)
		pen.setColor(color.QColor)
		fill = getattr(self, '_fill', None)
		glassed = self._glassed()
		filled = (fill is not None or glassed) and self.edges == LocationFlag.Edges
		self.setPen(Qt.NoPen if filled and weight <= 0 else pen)
		dressed = self._dressCard()
		self.setBrush(fill.QColor if fill is not None and not glassed and not dressed and self.edges == LocationFlag.Edges else Qt.NoBrush)
		# a fill sits behind what the parent holds; a line sits on top, as before
		self.setFlag(self.GraphicsItemFlag.ItemStacksBehindParent, filled)
		self._face = None
		self.update()

	def _glassed(self) -> bool:
		return getattr(self, '_glass', None) is not None and self.edges == LocationFlag.Edges

	_shapeEffect = None

	def _dressCard(self) -> bool:
		"""Dress the card's fill in `effect` (the text effects, `frontends/PySide/shapeeffect.py`): a picture of the card's shape instead of a flat fill.
		True when it does, so the plain fill is left off. Only a card with a fill, on all edges, and no glass."""
		effect = getattr(self, '_effect', None)
		fill = getattr(self, '_fill', None)
		if not effect or fill is None or self._glassed() or self.edges != LocationFlag.Edges or self.path().isEmpty():
			if self._shapeEffect is not None:
				self._shapeEffect.dispose()
				self._shapeEffect = None
			return False
		from LevityDash.lib.ui.frontends.PySide.shapeeffect import ShapeEffect
		if self._shapeEffect is None:
			self._shapeEffect = ShapeEffect(self)
			self._shapeEffect.setReveal(None)
		box = self.path().boundingRect()
		self._shapeEffect.set(effect, QPainterPath(self.path()), fill.QColor, max(min(box.width(), box.height()) * 0.2, 8.0))
		return True

	def _raised(self) -> bool:
		return getattr(self, '_raisedStyle', None) is not None and self.edges == LocationFlag.Edges and (getattr(self, '_fill', None) is not None or self._glassed())

	def _sunken(self) -> bool:
		return getattr(self, '_sunkenStyle', None) is not None and self.edges == LocationFlag.Edges and (getattr(self, '_fill', None) is not None or self._glassed())

	def _boardUnit(self) -> float:
		"""One board unit (1/900 of the dashboard's height, 1/1440 of its width, the smaller) in scene units; ceramic lengths are in these."""
		scene = self.scene()
		rect = scene.sceneRect() if scene is not None else QRectF()
		if rect.width() > 0 and rect.height() > 0:
			return min(rect.width() / 1440.0, rect.height() / 900.0)
		return min(self.path().boundingRect().width(), self.path().boundingRect().height()) / 260.0

	def _shadowReach(self, rect: QRectF) -> float:
		from LevityDash.lib.ui import raised as raisedFaces
		style = self._raisedStyle
		if isinstance(style, raisedFaces.Ceramic):
			side = self._backShift(style.thickness * style.lift) if style.thickness > 0 else None
			return raisedFaces.ceramicMargin(style, self._boardUnit()) + (max(abs(side.x()), abs(side.y())) if side is not None else 0.0)
		return raisedFaces.shadowMargin(rect.width(), rect.height(), style) if style.shadow > 0 else 0.0

	def boundingRect(self):
		rect = super().boundingRect()
		if self._raised():
			if reach := self._shadowReach(rect):
				rect = rect.adjusted(-reach, -reach, reach, reach)
		return rect

	def paint(self, painter, option, widget=None):
		# A paint for a window has a widget: its ceramic pictures are made on a worker. A render to a file waits for them.
		self._onScreen = widget is not None
		if widget is not None and self._paintWarped(painter, option, widget):
			return
		self._paintCard(painter, option, widget)

	def _paintCard(self, painter, option, widget):
		raised, sunken = self._raised(), self._sunken()
		if raised and not sunken:
			self._paintShadow(painter)
			if self._paintSide(painter):
				return    # a curved tile's picture has its face in it
		if self._glassed():
			self._paintGlass(painter)
		super().paint(painter, option, widget)
		if sunken:
			self._paintSunken(painter)
		elif raised:
			self._paintRaised(painter)

	def _paintWarped(self, painter, option, widget) -> bool:
		"""A ceramic card or a well on a turned board: painted once into a picture in the window's own pixels and blitted
		from there, because drawing its pictures through a perspective transform again at every repaint costs several
		times a flat board. False where that does not apply (the card is then painted as usual)."""
		from LevityDash.lib.ui import raised as raisedFaces
		transform = painter.worldTransform()
		sunken, ceramic = self._sunken(), self._raised() and isinstance(self._raisedStyle, raisedFaces.Ceramic)
		if transform.isAffine() or self._glassed() or not (sunken or ceramic):
			self._warped = None
			return False
		rect = transform.mapRect(self.boundingRect()).toAlignedRect()
		ratio = painter.device().devicePixelRatioF()
		if rect.isEmpty() or rect.width() * rect.height() * ratio * ratio > 8_000_000:
			return False
		style = self._sunkenStyle if sunken else self._raisedStyle
		key = (transform, rect, ratio, self.path().boundingRect(), self.corners, self.radius_px(self.path().boundingRect()), style, self._boardUnit(),
		       self.pen().color().rgba(), self.pen().widthF() if self.pen().style() != Qt.NoPen else 0, self.brush().color().rgba(),
		       self._themeColour(style.shade).rgba(), self._themeColour(style.shine).rgba(), self._lampKey(),
		       tuple(at for at, _ in self._neighbours(self.path().boundingRect())) if ceramic else (),
		       tuple((cache := getattr(self, slot, None)) and cache[0] for slot in ('_shadow', '_side', '_faceShade')))
		if (kept := getattr(self, '_warped', None)) is None or kept[0] != key:
			image = QImage(round(rect.width() * ratio), round(rect.height() * ratio), QImage.Format.Format_ARGB32_Premultiplied)
			image.setDevicePixelRatio(ratio)
			image.fill(0)
			inside = QPainter(image)
			inside.setRenderHints(painter.renderHints())
			inside.setWorldTransform(transform * QTransform.fromTranslate(-rect.x(), -rect.y()))
			self._paintCard(inside, option, widget)
			inside.end()
			# a picture still on its way changes the key when it lands (`_landPicture` repaints), and this is drawn again
			kept = self._warped = (key, image)
		painter.save()
		painter.setWorldTransform(QTransform())
		painter.drawImage(rect.topLeft(), kept[1])
		painter.restore()
		return True

	def _paintScale(self, painter) -> float:
		return round(painter.worldTransform().m11()*(painter.device().devicePixelRatioF() if painter.device() else 1.0), 2) or 1.0

	def _turned(self) -> 'Panel | None':
		"""The item with `view: angled` this card is in, if any."""
		item = self.parent
		while item is not None:
			if getattr(item, '_viewMode', 'flat') == 'angled':
				return item
			item = item.parentItem()
		return None

	def _backRect(self, depth: float) -> 'QRectF | None':
		"""Where the point `depth` board units behind this card's face is seen, in the card's own coordinates. None for a
		flat view. A negative depth is in front."""
		turned = self._turned()
		if turned is None or not depth:
			return None
		camera = turned.viewCamera()
		if camera is None:
			return None
		from LevityDash.lib.ui.frontends.PySide.Modules import angled
		inside, ok = self.itemTransform(turned)
		if not ok:
			return None
		back, ok = inside.inverted()
		if not ok:
			return None
		rect = self.path().boundingRect()
		behind = angled.depthTransform(camera, turned.rect().height(), depth * self._boardUnit())
		a, b, c, d = (back.map(behind.map(inside.map(p))) for p in (rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft()))
		return QRectF(QPointF((a.x() + d.x()) / 2, (a.y() + b.y()) / 2), QPointF((b.x() + c.x()) / 2, (c.y() + d.y()) / 2))

	def _backShift(self, depth: float) -> 'QPointF | None':
		back = self._backRect(depth)
		return None if back is None else back.center() - self.path().boundingRect().center()

	def _sideGeometry(self, depth: float) -> 'tuple | None':
		"""The back of the card as `(x, y, width, height)` from its face's top left, rounded so a picture is kept."""
		if (back := self._backRect(depth)) is None:
			return None
		rect = self.path().boundingRect()
		return tuple(round(v, 1) for v in (back.x() - rect.x(), back.y() - rect.y(), back.width(), back.height()))

	def _paintSide(self, painter) -> bool:
		"""The side of a ceramic tile in the angled view, down to the board. True when the picture is the whole tile, as
		one with a curved or flared edge is, so there is no face left to paint."""
		from LevityDash.lib.ui import raised as raisedFaces
		style = self._raisedStyle
		if not isinstance(style, raisedFaces.Ceramic) or (back := self._sideGeometry(style.thickness * style.lift)) is None:
			return False
		fill = getattr(self, '_fill', None)
		if fill is None:
			return False
		rect = self.path().boundingRect()
		scale, unit, lamp = self._paintScale(painter), self._boardUnit(), self._lampKey()
		face, shade, lip, glaze = fill.QColor, self._themeColour(style.shade), self._themeColour(style.lip), self._themeColour(style.glaze)
		curved = style.edge != 'crisp' and not self._glassed() and face.alphaF() == 1.0
		key = (rect.width(), rect.height(), back, scale, unit, style, face.rgba(), shade.rgba(), lip.rgba(), glaze.rgba(), self.radius_px(rect), self.corners, lamp)
		build = partial(raisedFaces.ceramicSide, rect.width(), rect.height(), self.radius_px(rect), back, face, shade, lip, scale, self.corners, lamp)
		if curved:
			build = partial(raisedFaces.plateau, rect.width(), rect.height(), self.radius_px(rect), back, face, shade, lip, glaze, unit * style.lift, scale, self.corners, lamp, style.edge, style.coat)
		if (cache := self._ceramicPicture('_side', key, lambda: (key, *build()))) is None:
			return False
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		painter.drawImage(cache[2].translated(rect.topLeft()), cache[1])
		painter.restore()
		return curved

	def _lampKey(self) -> tuple:
		from LevityDash.lib.ui import raised as raisedFaces
		return raisedFaces.currentLamp()

	@staticmethod
	def _themeColour(text: str) -> QColor:
		try:
			return Color.decode(text).QColor
		except Exception:  # noqa: BLE001 - a colour no theme has: draw nothing rather than fail the paint
			log.warning(f'{text!r} is not a colour; the card is drawn without it')
			return QColor(0, 0, 0, 0)

	def _neighbours(self, rect: QRectF) -> list[tuple[tuple, QPainterPath]]:
		"""The cards beside this one, which its shadow must not fall on because they lie on the same ground: (where, outline)
		of each near enough to be reached, from this card's top left."""
		from LevityDash.lib.ui import raised as raisedFaces
		holder = self.parent.parentItem()
		if holder is None:
			return []
		reach = self._shadowReach(rect)
		near, found = rect.adjusted(-reach, -reach, reach, reach), []
		for panel in holder.childItems():
			other = getattr(panel, '_border', None) if panel is not self.parent else None
			if not isinstance(other, Border) or not other.isVisible() or other.edges != LocationFlag.Edges:
				continue
			if getattr(other, '_fill', None) is None and not other._glassed():
				continue
			shape = self.mapFromItem(other, other.path())
			box = shape.boundingRect()
			if box.intersects(near):
				shape.translate(-rect.topLeft())
				at = (box.left() - rect.left(), box.top() - rect.top(), box.width(), box.height(), other.radius_px(other.path().boundingRect()))
				found.append((tuple(round(x, 1) for x in at), shape))
		return found

	def _paintShadow(self, painter) -> None:
		"""A soft shadow under the card, cached as one image (see `lib/ui/raised.py`)."""
		style = self._raisedStyle
		from LevityDash.lib.ui import raised as raisedFaces
		if isinstance(style, raisedFaces.Ceramic):
			self._paintCeramicShadow(painter, style)
			return
		if style.shadow <= 0:
			return
		from LevityDash.lib import light as lightlib, facing as facinglib
		rect = self.path().boundingRect()
		scale = round(painter.worldTransform().m11()*(painter.device().devicePixelRatioF() if painter.device() else 1.0), 2) or 1.0
		light = lightlib.current()
		try:
			bearing = facinglib.resolveFacing(default=None) if light.body != 'fixed' else None
		except facinglib.FacingError:
			bearing = None
		sun = raisedFaces.shadowKey(light, bearing)   # the stack leans away from the sun and stretches as it sinks
		others = self._neighbours(rect)
		key = (rect.width(), rect.height(), scale, style, self.radius_px(rect), self.corners, sun, tuple(at for at, _ in others))
		cache = getattr(self, '_shadow', None)
		if cache is None or cache[0] != key:
			image, bounds = raisedFaces.shadowImage(rect.width(), rect.height(), self.radius_px(rect), style, scale, self.corners, sun, [shape for _, shape in others])
			if cache is not None:
				QTimer.singleShot(0, lambda: isValid(self) and self.update())   # this repaint may cover only part of the card: show the new shadow whole
			cache = self._shadow = (key, image, bounds)
		strength = lightlib.shadowStrength(light)
		if strength <= 0:
			return
		painter.save()
		painter.setOpacity(painter.opacity()*min(1.0, strength))
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		painter.drawImage(cache[2].translated(rect.topLeft()), cache[1])
		painter.restore()

	def _ceramicPicture(self, slot: str, key: tuple, build: Callable[[], tuple]) -> 'tuple | None':
		"""The picture cached in `slot` for `key`, `(key, image, ...)`. When it has to be made and the paint is for a window,
		`build` runs on a worker and the old picture (None at first) is drawn until the new one lands; so a card's first show
		and a step of the lamp do not hold the window. A render to a file makes it at once."""
		cache = getattr(self, slot, None)
		if cache is not None and cache[0] == key:
			return cache
		wanted = self.__dict__.setdefault('_wanted', {})
		if not getattr(self, '_onScreen', False):
			wanted.pop(slot, None)
			picture = build()
			setattr(self, slot, picture)
			if cache is not None:
				QTimer.singleShot(0, lambda: isValid(self) and self.update())   # this repaint may cover only part of the card: show it whole
			return picture
		if wanted.get(slot) != key:
			wanted[slot] = key
			_cardPictures().submit(self._makePicture, slot, key, build)
		return cache

	def _makePicture(self, slot: str, key: tuple, build: Callable[[], tuple]) -> None:
		"""On the worker: images only, no scene reads."""
		if self._wanted.get(slot) != key:
			return    # a newer one was asked for while this waited
		try:
			picture = build()
		except Exception:  # noqa: BLE001 - the card is drawn without it
			log.exception('A card picture could not be made')
			return
		callOnMainThread(partial(self._landPicture, slot, key, picture))

	def _landPicture(self, slot: str, key: tuple, picture: tuple) -> None:
		if isValid(self) and self._wanted.get(slot) == key:
			del self._wanted[slot]
			setattr(self, slot, picture)
			self.update()

	def _paintCeramicShadow(self, painter, style) -> None:
		from LevityDash.lib.ui import raised as raisedFaces
		rect = self.path().boundingRect()
		scale, unit, lamp = self._paintScale(painter), self._boardUnit(), self._lampKey()
		others = self._neighbours(rect)
		shade, shine = self._themeColour(style.shade), self._themeColour(style.shine)
		# angled: the tile stands on its back, so the shadow starts there; the holes for the neighbours stay where they are
		back = self._sideGeometry(style.thickness * style.lift)
		moved = QPointF() if back is None else QPointF(round(back[0] + (back[2] - rect.width()) / 2, 1), round(back[1] + (back[3] - rect.height()) / 2, 1))
		holes = [shape.translated(-moved.x(), -moved.y()) for _, shape in others]
		key = (rect.width(), rect.height(), scale, unit, style, shade.rgba(), shine.rgba(), self.radius_px(rect), self.corners, lamp,
		       tuple(at for at, _ in others), moved.x(), moved.y())
		build = partial(raisedFaces.ceramicShadow, rect.width(), rect.height(), self.radius_px(rect), style, shade, shine, unit, scale, self.corners, lamp, holes)
		if (cache := self._ceramicPicture('_shadow', key, lambda: (key, *build()))) is None:
			return
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		painter.drawImage(cache[2].translated(rect.topLeft() + moved), cache[1])
		painter.restore()

	def _paintFaceImage(self, painter, build, style, first: str, second: str, **more) -> None:
		rect = self.path().boundingRect()
		scale, unit, lamp = self._paintScale(painter), self._boardUnit(), self._lampKey()
		a, b = self._themeColour(first), self._themeColour(second)
		key = (rect.width(), rect.height(), scale, unit, style, a.rgba(), b.rgba(), self.radius_px(rect), self.corners, lamp,
		       *(v.rgba() if isinstance(v, QColor) else v for v in more.values()))
		face = partial(build, rect.width(), rect.height(), self.radius_px(rect), style, a, b, unit, scale, self.corners, lamp, **more)
		if (cache := self._ceramicPicture('_faceShade', key, lambda: (key, face()))) is None:
			return
		painter.save()
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
		painter.drawImage(rect, cache[1])
		painter.restore()

	def _paintSunken(self, painter) -> None:
		from LevityDash.lib.ui import raised as raisedFaces
		style = self._sunkenStyle
		more = {}
		fill = getattr(self, '_fill', None)
		if fill is not None and (floor := self._sideGeometry(raisedFaces.WELL_DEPTH * style.depth)) is not None:
			rect = self.path().boundingRect()
			more = {'floor': (round(floor[0] + (floor[2] - rect.width()) / 2, 1), round(floor[1] + (floor[3] - rect.height()) / 2, 1)), 'fill': fill.QColor}
		self._paintFaceImage(painter, raisedFaces.sunkenFace, style, style.shade, style.shine, **more)

	def _paintRaised(self, painter) -> None:
		"""Over the fill: a lighter top fading to darker below, a bright line just inside the top edge, a hairline edge."""
		from LevityDash.lib.ui import raised as raisedFaces
		style = self._raisedStyle
		if isinstance(style, raisedFaces.Ceramic):
			self._paintFaceImage(painter, raisedFaces.ceramicFace, style, style.lip, style.glaze)
			return
		rect = self.path().boundingRect()
		raisedFaces.paintFace(painter, rect, self.radius_px(rect), style, self.corners)

	def _groundGeneration(self) -> int:
		"""Which look at the cloud sky this card has: the scene moves it on one card at a time (`LevityScene.skyChanged`)."""
		gen = getattr(self, '_groundGen', None)
		if gen is None:
			gen = self._groundGen = getattr(self.scene(), '_skyGeneration', 0)
		return gen

	_scatterAt = 0.0

	@staticmethod
	def _skyScatter() -> float:
		"""`light.hazeShare()` once the forecast has been read (re-read at most every 30 s; the text effects read it too)."""
		import time
		from LevityDash.lib import light as lightlib
		if time.monotonic() - Border._scatterAt > 30.0:
			Border._scatterAt = time.monotonic()
			try:
				from LevityDash.lib.ui.frontends.PySide import texteffect
				texteffect.readSky()
			except Exception:  # noqa: BLE001 - no data layer: clear sky
				pass
		return lightlib.hazeShare()

	def glassFace(self) -> 'Glass | None':
		"""The glass this card shows: its `glass:` block, lit by the real sun and stained with the card's own fill.

		- Tint: a `glass` written without `tint` takes the border's `fill` colour, and its alpha as `tint-amount`, so
		  turning a tinted card into glass keeps the tint.
		- Sun: the rim that shines is the one facing the sun (or the moon) on the screen, from `lib/light.py` and
		  `[Display] facing-direction`, as the text effects' shadows fall away from it (in steps of 15 degrees).
		- Night: as the light fades the pane clears (less tint, no haze, no blur) so the stars behind it come through,
		  the colour fringe comes in, and the rim shines less. Strength moves in steps of 0.05, since each step
		  rebuilds every card's face.
		"""
		glass = getattr(self, '_glass', None)
		if glass is None:
			return None
		import math
		from dataclasses import replace
		from LevityDash.lib import light as lightlib
		light = lightlib.current()
		# Full daylight counts as 0.66 (Neal's pick, 12-06): the pane never goes all the way to its daytime look.
		strength = round(max(0.0, min(GLASS_DAY_STRENGTH, light.strength)) * 20) / 20
		toward = glass.light
		if light.body != 'fixed':
			from LevityDash.lib import facing as facinglib
			try:
				bearing = facinglib.resolveFacing(default=None)
			except facinglib.FacingError:
				bearing = None
			dx, dy = lightlib.lean(light, bearing)  # where a shadow falls; the light is the other way
			angle = round(math.degrees(math.atan2(-dy, -dx)) / 15) * 15
			toward = (round(math.cos(math.radians(angle)), 3), round(math.sin(math.radians(angle)), 3))
		tint, amount = glass.tint, glass.tintAmount
		fill = getattr(self, '_fill', None)
		dim = 0.35 + 0.65 * min(1.0, strength / GLASS_DAY_STRENGTH)  # full colour by day; a stain that reads under a bright sky would glow at midnight
		if fill is not None and glass.tint == (1.0, 1.0, 1.0):
			color = fill.QColor
			# The card fills are dark and nearly grey (the surface with a touch of the card's accent): through glass that
			# reads as a black card, not a colour (Neal, 12-07). Lift it and bring its hue out, so each card is its colour.
			import colorsys
			hue, light_, sat = colorsys.rgb_to_hls(color.redF(), color.greenF(), color.blueF())
			r, g, b = colorsys.hls_to_rgb(hue, max(light_, GLASS_TINT_LIGHTNESS), min(1.0, sat * GLASS_TINT_SATURATE))
			tint = (r * dim, g * dim, b * dim)
			amount = glass.tintAmount if glass.tintAmount != 0.22 else color.alphaF()  # an explicit amount wins
		night = 1.0 - strength
		# The rim and haze take the colour of the sky's light, the same the clouds are lit with: orange with the sun
		# low, near white at noon, silver under the moon. A quarter white keeps noon's rim white. Steps of 1/15 (the
		# GPU path packs 4 bits a channel) keep the face cache from rebuilding for every shade.
		key = lightlib.sky(light).key
		color = tuple(round((1.0 - 0.75 * (1.0 - c)) * 15) / 15 for c in key)
		# Haze and cloud scatter the sun: the rim shines less and no side outshines the rest (Neal 12-23: a partly
		# cloudy, hazy sky had rims shining as in clear sun). Steps of 1/8 keep the face cache from rebuilding.
		scatter = round(self._skyScatter() * 8) / 8
		return replace(glass, tint=tint, color=color, tintAmount=amount * (1.0 - 0.55 * night), even=round(scatter * 0.85, 3),
		               shine=glass.shine * (0.4 + 0.6 * strength) * (1.0 - 0.55 * scatter), haze=glass.haze * strength, blur=(glass.blur + GLASS_DAY_BLUR) * strength / GLASS_DAY_STRENGTH,
		               dispersion=glass.dispersion * night, light=toward)

	#: After a band step lands, the carried face stays on top, whole, for `GLASS_HOLD_S` (the sky layer needs a poll and a
	#: frame to draw the card at its new place), then fades out over the rest of `GLASS_SETTLE_S` into the layer's glass.
	GLASS_HOLD_S = 0.6
	GLASS_SETTLE_S = 1.8

	def _glassSettling(self) -> bool:
		"""Whether a band this card sits in landed a step less than `GLASS_SETTLE_S` ago."""
		return self._settleShare() is not None

	def _settleShare(self) -> 'float | None':
		"""How much of the carried face still shows after a band step landed: 1 while it holds, falling to 0 at the end
		of the settle; None when no band around this card landed within `GLASS_SETTLE_S`."""
		if getattr(getattr(self, 'scene', lambda: None)(), 'quickGlass', None) is not None:
			return None
		parent = self.parentItem()
		while parent is not None:
			landed = getattr(parent, '_landedAt', None)
			if landed is not None:
				since = time.monotonic() - landed
				if since < self.GLASS_SETTLE_S:
					fade = max(1e-6, self.GLASS_SETTLE_S - self.GLASS_HOLD_S)
					return max(0.0, min(1.0, 1.0 - (since - self.GLASS_HOLD_S) / fade))
			parent = parent.parentItem()
		return None

	def glassHeld(self) -> bool:
		"""Whether a band this card sits in is mid-step, so its face has to travel with it.

		A liquid face drawn by the sky layer has to be drawn again wherever the card goes, and on the wall that is
		a whole-window composite (about 250 ms): a 0.9 s slide only got four frames and the display froze for
		seconds between them. While a step lasts the layer leaves this card's face alone and the border paints the
		picture it already has (`carriedFace`), which slides with the card at the cost of one blit.
		"""
		if getattr(getattr(self, 'scene', lambda: None)(), 'quickGlass', None) is not None:
			return False  # the Quick layer draws the lens live through a step
		parent = self.parentItem()
		while parent is not None:
			if getattr(parent, '_stepping', False):
				return True
			parent = parent.parentItem()
		return False

	def _faceKey(self, rect, origin, scale, glass):
		"""What a face is a picture of: the card's box, where it is, the scale, and the sky and glass it shows."""
		scale = round(scale * 8) / 8  # a face is a picture, not a measurement: 1.99 and 2.0 are one (lev rebuilt ~30 faces a minute on it)
		return (rect.width(), rect.height(), round(origin.x()), round(origin.y()), scale, glass.key(), self.radius_px(rect), self.corners,
		        getattr(self.scene(), 'groundVersion', 0), self._groundGeneration(), self._skyReady())

	def _skyReady(self) -> bool:
		"""Whether the cloud sky has handed over its picture. A face built before that is the bare gradient (brighter,
		no clouds); keyed on this, it is built again once the clouds arrive, while the card keeps showing it meanwhile
		(Neal 12-08: the cloud behind a card vanished on every slide; making the card wait instead left it with no
		glass at all before a slide)."""
		layer = (getattr(self.scene(), 'quickGlass', None) or getattr(self.scene(), 'skyLayer', None))
		return layer is None or not hasattr(layer, 'snapshot') or getattr(layer, '_grabbed', None) is not None

	def carriedFace(self) -> None:
		"""Ask the worker for the face this card would carry through a band step, unless it has one already.

		Only `[Sky] gpu-glass` needs this: the layer draws the face, so a card has no picture of its own to slide
		with. Built on a worker thread when the card's face key changes, and never shown while the layer is drawing
		the real face.
		"""
		try:
			scene = self.scene()
			if scene is None or not hasattr(scene, 'groundArray'):
				return
			rect = self.path().boundingRect()
			origin = self.mapToScene(rect.topLeft())
			view = (scene.views() or [None])[0]
			scale = round((view.transform().m11() if view is not None else 1.0) * (view.devicePixelRatioF() if view is not None else 1.0), 2) or 1.0
			glass = self.glassFace() or self._glass
			key = self._faceKey(rect, origin, scale, glass)
			# Kept fresh, not built once: a face from the load (another sky, another sun, the glass before a tint
			# change) slid in bright and snapped back to the layer's real face after every step (Neal 12-08). The key
			# moves with the sky's generation (every `glass-refresh`) and the light, so this is one build per change.
			# Not rebuilt for a new place: the carried face is a picture to slide, not the sky behind the card now. A
			# build per card after every step was most of the glass's CPU on the wall (Neal 12-09, "still too loud"):
			# it changes only with the card's size, the glass and light, and the sky's generation (every `glass-refresh`).
			face = getattr(self, '_face', None)
			wanted = getattr(self, '_faceWanted', None)
			if (face is not None and self._samePicture(face[0], key)) or (wanted is not None and self._samePicture(wanted[0], key)):
				return
			self._requestFace(key, rect, origin, scale, glass)
		except Exception:  # noqa: BLE001 - a face is a nicety, never take the card down
			pass

	@staticmethod
	def _samePicture(a, b) -> bool:
		"""Two face keys a carried face need not be rebuilt between: they differ at most in where the card is and in
		the scene's `groundVersion` (bumped by every backdrop refresh, stars and sun included, several times a minute;
		under the cloud sky a card looks at the sky's own picture, which moves on with `_groundGeneration`)."""
		return a[:2] == b[:2] and a[4:8] == b[4:8] and a[9:] == b[9:]

	FACE_CACHE = 12  # a band cycles each card through every slot: 4 faces thrashed (lev 12-09: ~29 rebuilds a minute, one per card per step)

	def _cachedFace(self, key):
		cache = getattr(self, '_faceCache', None)
		return None if cache is None else cache.get(key)

	def _keepFace(self, key, image) -> None:
		cache = getattr(self, '_faceCache', None)
		if cache is None:
			cache = self._faceCache = {}
		cache.pop(key, None)
		try:
			if any(k[8:10] > key[8:10] for k in cache):   # built for a sky that has gone by since: not worth keeping
				return
		except TypeError:
			pass
		for old in [k for k in cache if k[8:10] != key[8:10]]:   # the key carries the ground version and the sky's generation, and a card only looks up the current ones: faces of another sky are never found again
			del cache[old]
		cache[key] = image
		while len(cache) > self.FACE_CACHE:
			cache.pop(next(iter(cache)))

	def prepareFace(self, dropStale: bool = False, ahead: bool = False) -> None:
		"""Build the face for where this card is right now, at once (no settle wait): a band calls this with the card
		placed where a step will land it (`Band._prepareFaces`), so the face is ready when it gets there.

		`ahead`: built well before the step (`Band._prepareAhead`) and only kept (`_faceCache`): the card goes on
		showing the face for where it is until it lands, then picks this one up without waiting."""
		scene = self.scene()
		if scene is None or not hasattr(scene, 'groundArray') or not self.isVisible() or not self._glassed():
			return
		layer = (getattr(scene, 'quickGlass', None) or getattr(scene, 'skyLayer', None))
		if layer is not None and hasattr(layer, 'drawsGlass') and layer.drawsGlass(self._glass):
			return  # `[Sky] gpu-glass`: the layer draws the face wherever the card is
		rect = self.path().boundingRect()
		origin = self.mapToScene(rect.topLeft())
		view = (scene.views() or [None])[0]
		scale = round((view.transform().m11() if view is not None else 1.0) * (view.devicePixelRatioF() if view is not None else 1.0), 2) or 1.0
		glass = self.glassFace() or self._glass
		key = self._faceKey(rect, origin, scale, glass)
		face = getattr(self, '_face', None)
		if face is not None and face[0] == key or self._cachedFace(key) is not None:
			return
		if not self._onScene(scene, rect, origin):
			return  # not on show there (`_submitFace` would refuse it too)
		if ahead:
			self._submitFace((key, rect, origin, scale, glass), tag='ahead')
			return
		if dropStale and face is not None:
			self._face = None
		self._faceWanted = (key, rect, origin, scale, glass)
		self._submitFace()

	@staticmethod
	def _slidSideways(layer, old, new) -> bool:
		"""A card that moved along its row (only the x of the key changed) with no cloud layer: the ground behind it is a
		gradient and a few stars, the same at either end, so the face it has stays. Rebuilding on every band step was
		~25 faces a minute on lev (12-09); the face is made again at the next ground refresh, wherever the card is then."""
		if layer is not None:
			return False
		return tuple(i for i, (x, y) in enumerate(zip(old, new)) if x != y) == (2,)

	def _paintGlass(self, painter) -> None:
		"""The face of the card: the scene's ground behind it, blurred and bent (`lib/ui/glass.py`), drawn as one image.

		A face costs 50 to 650 ms of numpy (liquid at Retina scale is the slow end), so it is never built in a paint:
		the paint asks `_glassFaces` for one on a worker thread and draws the last face it has meanwhile. A card that
		is moving (a band step, a slide) keeps its old face until it has been still for `FACE_SETTLE_MS`, so a step
		costs no rebuilds at all, only one per card once it lands.
		"""
		scene = self.scene()
		if scene is None or not hasattr(scene, "groundArray"):
			return
		scene.glassBorders.add(self)
		layer = (getattr(scene, 'quickGlass', None) or getattr(scene, 'skyLayer', None))
		rect = self.path().boundingRect()
		scale = round(painter.worldTransform().m11()*(painter.device().devicePixelRatioF() if painter.device() else 1.0), 2) or 1.0
		# A grab (the screenshot server, the timelapse, a render) paints this item into a device of another scale. Asking
		# for a face at that scale rebuilt every card's face each time the grab and the window took turns (lev, 12-09:
		# 1.0 and 2.0 alternating, ~30 rebuilds a minute): the window's scale is the one a face is built for, and a grab
		# just draws it, a little soft.
		view = (scene.views() or [None])[0]
		if view is not None:
			primary = round(view.transform().m11() * view.devicePixelRatioF(), 2) or 1.0
			if abs(primary - scale) > 0.01:
				scale = primary
		origin = self.mapToScene(rect.topLeft())
		held = self.glassHeld()
		# Just landed: the sky layer draws the card's face at its new place only on its next frame (a whole-window
		# composite, ~250 ms on the wall, after polling the card rects), so keep painting the carried face over it
		# until it has, or the glass vanished for half a second after every step (Neal 12-08).
		share = self._settleShare()
		gpu = layer is not None and hasattr(layer, 'drawsGlass') and layer.drawsGlass(self._glass)
		if gpu and not held:
			if share is not None and (face := getattr(self, '_face', None)) is not None:
				# Just landed: the layer is drawing this card's glass at the new place underneath; the face it slid with
				# stays on top and fades into it, instead of a cut (Neal 12-09). Nothing is built for the new place.
				painter.save()
				painter.setOpacity(painter.opacity() * share)
				painter.drawImage(rect.topLeft(), face[1])
				painter.restore()
				if not getattr(self, '_settleTick', False):
					self._settleTick = True
					from PySide6.QtCore import QTimer
					QTimer.singleShot(100, self._settleRepaint)
			self._paintRain(painter, scene, rect, origin, scale)
			return  # `[Sky] gpu-glass`: the cloud sky layer under the view draws this card's face
		glass = self.glassFace() or self._glass
		key = self._faceKey(rect, origin, scale, glass)
		face = getattr(self, '_face', None)
		if (face is None or face[0] != key) and (kept := self._cachedFace(key)) is not None:
			face = self._face = (key, kept)  # built ahead for this place (a band step's landing)
		if face is None:
			# Nothing to carry yet: ask once. A held card's key changes every frame of the step, so ask only when
			# no build is already in flight, or the worker would be handed one job a frame.
			if not held or getattr(self, '_faceWanted', None) is None:
				self._requestFace(key, rect, origin, scale, glass)
		elif face[0] != key and not held and not self._slidSideways(layer, face[0], key):
			# A held card keeps the face it has for the length of the step: it is the same sky, a slide away.
			self._requestFace(key, rect, origin, scale, glass)
		if face is not None:
			# The last face is used even at a moved or changed key: a card that slides would otherwise drop to the
			# plain stand-in and its glass would blink out mid-step, then pop back when the new face landed. The
			# face carries the sky from where it was built, which for a step of a few hundred pixels is unnoticed,
			# and the real one replaces it as soon as it arrives (11-06, the band's glass blinking).
			fade = getattr(self, '_fadeFrom', None)
			if fade is not None:
				t = min(1.0, (time.monotonic() - fade[1]) / self.FACE_FADE_S)
				painter.drawImage(rect.topLeft(), fade[0])
				painter.save()
				painter.setOpacity(painter.opacity() * t)
				painter.drawImage(rect.topLeft(), face[1])
				painter.restore()
			else:
				painter.drawImage(rect.topLeft(), face[1])
		else:
			# No face yet at all: show the sky that is really behind it, blurred and stained, until the first lands.
			self._paintStandIn(painter, scene, rect, glass)
		self._paintRain(painter, scene, rect, origin, scale)

	def _settleRepaint(self) -> None:
		self._settleTick = False
		try:
			self.update()
		except RuntimeError:
			pass

	RAIN_TICK_MS = 400  # 2.5 fps: slow, cheap drops

	def _paintRain(self, painter, scene, rect, origin, scale) -> None:
		"""Rain on the pane (`glass: {rain: auto | 0..1}`, `lib/ui/rainglass.py`): drops that land, merge and run.

		Resting drops are drawn into one picture that is kept until one lands or merges (`Pane.restVersion`); only the
		runners and their wiped trails are drawn on every tick, so a card in steady rain costs a few ms a second."""
		glass = getattr(self, '_glass', None)
		if glass is None or glass.rain is None:
			return
		if getattr(scene, 'quickGlass', None) is not None:
			return  # the Quick layer rains on the pane itself; its picture of this card must not carry a second set of drops
		from LevityDash.lib.ui import rainglass
		import numpy as np
		intensity = rainIntensity() if glass.rain == 'auto' else float(glass.rain)
		w, h = rect.width(), rect.height()
		pane = getattr(self, '_rainPane', None)
		if intensity <= 0 and (pane is None or (not len(pane.drops) and not pane.trails)):
			self._rainPane = self._rainImages = self._rainStepped = None  # dry and nothing wet left: no pane, no timer, no cost
			return
		if pane is None or (pane.width, pane.height) != (w, h):
			pane = self._rainPane = rainglass.Pane(w, h, seed=id(self) & 0xffff)
			if intensity > 0:
				pane.warm(6, intensity, 0.4)
			self._rainImages = None
		now = time.monotonic()
		last = getattr(self, '_rainStepped', None)
		if last is None or now - last >= self.RAIN_TICK_MS / 1000:
			pane.step(0.0 if last is None else now - last, intensity)
			self._rainStepped = now
		if not len(pane.drops) and not pane.trails:
			return
		try:
			ground = scene.groundArray(scale)
		except Exception:  # noqa: BLE001
			return
		x, y = round((origin.x() - scene.sceneRect().x())*scale), round((origin.y() - scene.sceneRect().y())*scale)
		pw, ph = max(1, round(w*scale)), max(1, round(h*scale))
		behind = ground[max(0, y):max(0, y)+ph, max(0, x):max(0, x)+pw]
		if behind.shape[0] != ph or behind.shape[1] != pw:
			behind = np.pad(behind, ((0, ph - behind.shape[0]), (0, pw - behind.shape[1]), (0, 0)), mode='edge') if behind.size else np.zeros((ph, pw, 3), np.float32)
		images = getattr(self, '_rainImages', None)
		restKey = (pane.restVersion, pw, ph, x, y, getattr(scene, 'groundVersion', 0))
		if images is None or images[0] != restKey:
			images = self._rainImages = (restKey, _rgbaImage(rainglass.paint(pane, behind, scale, 'rest')))
		moving = _rgbaImage(rainglass.paint(pane, behind, scale, 'moving'))
		painter.save()
		painter.setClipPath(self.path(), Qt.ClipOperation.IntersectClip)
		painter.drawImage(rect, images[1])
		painter.drawImage(rect, moving)
		painter.restore()
		timer = getattr(self, '_rainTimer', None)
		if timer is None:
			from PySide6.QtCore import QTimer
			timer = self._rainTimer = QTimer()
			timer.setSingleShot(True)
			timer.timeout.connect(self.update)
		if not timer.isActive():
			timer.start(self.RAIN_TICK_MS)

	def _paintStandIn(self, painter, scene, rect, glass) -> None:
		try:
			image, gscale = scene.blurredGround()
		except Exception:  # noqa: BLE001 - nothing to show is better than a broken paint
			log.debug('glass stand-in failed', exc_info=True)
			return
		from PySide6.QtCore import QRectF
		sceneRect = self.mapRectToScene(rect)
		origin = scene.sceneRect().topLeft()
		source = QRectF((sceneRect.x() - origin.x())*gscale, (sceneRect.y() - origin.y())*gscale, sceneRect.width()*gscale, sceneRect.height()*gscale)
		painter.save()
		painter.setClipPath(self.path(), Qt.ClipOperation.IntersectClip)
		painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
		painter.drawImage(rect, image, source)
		r, g, b = (max(0, min(255, round(c*255))) for c in glass.tint)
		painter.fillRect(rect, QColor(r, g, b, max(0, min(255, round(glass.tintAmount*255)))))
		if glass.haze > 0:
			painter.fillRect(rect, QColor(158, 158, 158, max(0, min(255, round(glass.haze*.08*255)))))
		painter.restore()

	FACE_SETTLE_MS = 300

	def _requestFace(self, key, rect, origin, scale, glass) -> None:
		"""Build this card's face for `key` on the face worker, once the card has stopped moving."""
		if getattr(self, '_faceWanted', None) is not None and self._faceWanted[0] == key:
			return  # already asked for exactly this
		self._faceWanted = (key, rect, origin, scale, glass)
		timer = getattr(self, '_faceTimer', None)
		if timer is None:
			from PySide6.QtCore import QTimer
			timer = self._faceTimer = QTimer()
			timer.setSingleShot(True)
			timer.timeout.connect(self._submitFace)
		old = getattr(self, '_face', None)
		# Only the place changed (the card is moving): wait for it to settle. Anything else: build now.
		moved = old is not None and old[0][:2] == key[:2] and old[0][4:] == key[4:]
		timer.start(self.FACE_SETTLE_MS if moved else 0)

	#: Key fields that only say the ground behind the card was redrawn (`_faceKey`: groundVersion, generation, skyReady).
	_GROUND_FIELDS = frozenset({8, 9, 10})
	_faceWhy = {}  # LEVITY_GLASS_WHY: which key fields changed between two builds of a card, counted
	_faceWhyAt = 0.0

	def _faceTooSoon(self, scene, key) -> bool:
		"""Without a cloud layer nothing paces the faces (it moves the sky on every `glass-refresh`), so a ground that was
		redrawn (sun, stars, theme: `groundVersion`) remade every card's face each time (65% of a core on lev, 12-09).
		A face whose key differs from the last build only in the ground is held back until `glass-refresh` has passed;
		a card that moved, resized or changed its glass is built at once. `LEVITY_GLASS_WHY=1` counts what changed."""
		import os
		now = time.monotonic()
		last = getattr(self, '_lastBuild', None)
		if last is None:
			self._lastBuild = (key, now)
			return False
		diff = tuple(i for i, (x, y) in enumerate(zip(last[0], key)) if x != y)
		if diff and os.environ.get('LEVITY_GLASS_WHY'):
			Border._faceWhy[diff] = Border._faceWhy.get(diff, 0) + 1
			if 4 in diff and len(Border._faceWhy.setdefault('scales', [])) < 8:
				Border._faceWhy['scales'].append((last[0][4], key[4]))
			if now - Border._faceWhyAt > 60:
				Border._faceWhyAt = now
				print(f'glass faces by changed key fields (60 s): {dict(Border._faceWhy)}', flush=True)
				Border._faceWhy.clear()
		if diff and not getattr(scene, 'glassFollowsSky', False) and set(diff) <= self._GROUND_FIELDS:
			wait = last[1] + scene._glassPeriod() - now
			if wait > 0:
				timer = getattr(self, '_faceTimer', None)
				if timer is not None:
					timer.start(max(250, int(wait * 1000)))
				return True
		self._lastBuild = (key, now)
		return False

	def _submitFace(self, wanted=None, tag=None) -> None:
		ahead = wanted is not None
		wanted = wanted if ahead else getattr(self, '_faceWanted', None)
		scene = self.scene()
		if wanted is None or scene is None or not hasattr(scene, 'groundArray'):
			return
		key, rect, origin, scale, glass = wanted
		if not self._onScene(scene, rect, origin):
			# Off screen (a band card waiting its turn): the sky there is the edge of the picture smeared out, and a face
			# built from it came into view brighter or darker than its neighbours, then changed once it had landed.
			if not ahead:
				self._faceWanted = None
			return
		if not ahead and self._faceTooSoon(scene, key):
			return
		ground = scene.groundArray(scale)  # read here, on the GUI thread; the worker only gets plain numpy
		w, h = max(1, round(rect.width()*scale)), max(1, round(rect.height()*scale))
		x, y = round((origin.x() - scene.sceneRect().x())*scale), round((origin.y() - scene.sceneRect().y())*scale)
		job = (ground, x, y, w, h, self.radius_px(rect)*scale, glass, self.corners == 'squircle', scale)
		if ahead:
			self._aheadKeys = getattr(self, '_aheadKeys', set()) | {key}
		_glassFaces().submit(self, key, job, tag)

	@staticmethod
	def _onScene(scene, rect, origin) -> bool:
		"""Whether any of a card at `origin` (scene) is inside the scene. A card wholly off it (a band card waiting its
		turn) has no sky behind it to build a face from. A card partly off the edge does: it must keep getting faces,
		or with `[Sky] gpu-glass` it has no face to carry through a band step (the right-hand cards lost their glass
		for the length of every slide, Neal 12-06)."""
		from PySide6.QtCore import QRectF
		box = QRectF(origin, rect.size())
		inside = box.intersected(scene.sceneRect())
		return inside.width() > 0.5 and inside.height() > 0.5

	def _receiveFace(self, key, image) -> None:
		"""A face is ready (GUI thread). Keep it unless the card asked for another since."""
		self._keepFace(key, image)
		ahead = getattr(self, '_aheadKeys', None)
		if ahead and key in ahead:
			ahead.discard(key)
			return  # for a place the card is not at yet: `_paintGlass` picks it up there
		wanted = getattr(self, '_faceWanted', None)
		if wanted is not None and wanted[0] == key:
			self._faceWanted = None
		old = getattr(self, '_face', None)
		if old is not None and old[0][:5] == key[:5] and not self.glassHeld():
			# Same card, same place, a new look at the sky: fade over the old face rather than pop (Neal 12-08).
			self._fadeFrom = (old[1], time.monotonic())
			self._fadeTick()
		self._face = (key, image)
		self.update()

	FACE_FADE_S = 1.2

	def _fadeTick(self) -> None:
		fade = getattr(self, '_fadeFrom', None)
		if fade is None:
			return
		if time.monotonic() - fade[1] >= self.FACE_FADE_S:
			self._fadeFrom = None
			self.update()
			return
		self.update()
		from PySide6.QtCore import QTimer
		QTimer.singleShot(100, self._fadeTick)

	@StateProperty(default=LocationFlag.Edges, allowNone=False, after=updatePath)
	def edges(self) -> LocationFlag:
		"""
		The edges of the parent that the border is on.

		Returns
		-------
		`PositionLiteral` | `LevityDash.lib.ui.Geometry.LocationFlag`

		Decoding
		--------
		`str` : `left`, `right`, `top`, `bottom` or a combination of them along with `all` and `edges`

		int : The int value of the LocationFlag associated with the edge

		Encoding
		--------
		str : Comma separated list of the edges or `all` if all edges are selected

		Example Config
		--------------
		```yaml
		edges: top, left
		...
		edges: all
		...
		edges: top-left # same as 'top, left' but relies on fuzzy matching
		```
		"""
		return self._edges

	@edges.setter
	def edges(self, value: LocationFlag):
		self._edges = value

	@edges.decode
	def edges(self, value: PositionLiteral | int) -> LocationFlag:
		if isinstance(value, str):
			value = value.casefold()
			if value.startswith('all'):
				return LocationFlag.Edges
			elif value == 'none':
				return LocationFlag.Center
			location = LocationFlag(0)
			if 'left' in value:
				location |= LocationFlag.Left
			if 'right' in value:
				location |= LocationFlag.Right
			if 'top' in value:
				location |= LocationFlag.Top
			if 'bottom' in value:
				location |= LocationFlag.Bottom
			return location if int(location) else LocationFlag.Center
		return LocationFlag(value)

	@edges.encode
	def edges(self, value: LocationFlag) -> str:
		if value & LocationFlag.Edges == LocationFlag.Edges:
			return 'all'
		name = value.name
		if name is None:
			return ', '.join(str(x.name).lower() for x in LocationFlag.edges() if value & x)
		return name.lower()

	@StateProperty(default='0', allowNone=False, after=updatePath)
	def radius(self) -> str:
		"""How round the corners are when the border is on all edges.

		A number or `12px` is pixels; `8%` is a share of the shorter side, so `50%` makes a pill or a circle.
		It is held as written and read against the parent's size each time the path is built.

		Example Config
		--------------
		radius: 12px

		radius: 50%
		"""
		return getattr(self, '_radius', '0')

	@radius.setter
	def radius(self, value: str):
		self._radius = value

	@radius.decode
	def radius(self, value: str | int | float) -> str:
		text = str(value).strip().replace(' ', '')
		number = text[:-2] if text.endswith('px') else text[:-1] if text.endswith('%') else text
		try:
			if float(number) < 0:
				raise ValueError
		except ValueError:
			log.error(f'{value!r} is not a valid border radius (a number, 12px or 8%). Using 0.')
			return '0'
		return text

	@StateProperty(default='squircle', allowNone=False, after=updatePath)
	def corners(self) -> str:
		"""The shape of the corners when the border is on all edges and has a `radius`: `squircle` (continuous curvature, as on
		Apple's cards; the default) or `round` (a plain circular arc). Fill, glass, raised and the shadow all follow it.

		Example Config
		--------------
		corners: round
		"""
		return getattr(self, '_corners', 'squircle')

	@corners.setter
	def corners(self, value: str):
		self._corners = value

	@corners.decode
	def corners(self, value) -> str:
		try:
			return cornerShapes.decode(value)
		except ValueError as e:
			log.error(f'{e}. Using squircle.')
			return 'squircle'

	def radius_px(self, rect) -> float:
		"""The radius in pixels for `rect`, never more than half its shorter side."""
		text = self._radius if hasattr(self, '_radius') else '0'
		try:
			if text.endswith('%'):
				radius = min(rect.width(), rect.height())*float(text[:-1])/100
			else:
				radius = float(text[:-2] if text.endswith('px') else text)
		except ValueError:
			return 0.0
		return max(0.0, min(radius, rect.width()/2, rect.height()/2))

	@StateProperty(default=Dimension(0, absolute=True), after=updatePath)
	def offset(self) -> Dimension | Length:
		"""The offset of the border from the parent.

		Returns
		-----
		`LevityDash.lib.ui.Geometry.Dimension` | `unitcorn.Length`

		Decoding
		--------
		`str` : A string representation of a Dimension or Length

		> Example: '10px', '10%', '1mm', '0.1in'

		`int` | `float`: The offset in pixels

		Encoding
		--------
		str : A string representation of the offset

		Example Config
		--------------
		offset: 10px

		offset: 10%

		offset: 1mm
		"""

		return self._offset

	@offset.setter
	def offset(self, value: Dimension | Length):
		self._offset = value

	@offset.decode
	def offset(self, value: str | int) -> float:
		return parseSize(value, 0.0)

	@property
	def offset_px(self) -> float:
		return size_px(self.offset, self.parent.geometry)

	@StateProperty(default=Size.Height(1, absolute=False), allowNone=False, after=updatePath)
	def size(self) -> Size.Height | Size.Width:
		"""The size of the border.

		Value
		-----
		Size.Height | Size.Width

		Decoding
		--------
		str : A string representation of a absolute pixel value or a relative percentage.  Relative values are
		      relative to the parent's height or width depending on the value of the 'edges' property.
			Examples: '10px', '10%'
		int : The size in pixels

		Encoding
		--------
		str : A string representation of the size
		"""

		return self._size

	@size.setter
	def size(self, value: Size.Height | Size.Width):
		self._size = value

	@size.decode
	def size(self, value: str | int) -> Size.Height | Size.Width:
		return self.parseSize(value, Size.Height(1, relative=True))

	@size.encode
	def size(self, value: Size.Height | Size.Width) -> str:
		return str(value)

	def parseSize(self, value: str | float | int, default) -> Size.Height | Size.Width:
		match value:
			case str(value):
				unit = ''.join(re.findall(r'[^\d\.\,]+', value)).strip(' ')
				match unit:
					case 'pt' | 'px':
						return Size.Height(float(value.strip(unit)), absolute=True)
					case '%':
						return Size.Height(float(value.strip(unit))/100, relative=True)
					case _:
						try:
							value = float(value.strip(unit))
							return Size.Height(value)
						except ValueError:
							return default
			case float(value) | int(value):
				return Size.Height(value)
			case _:
				log.error(f'{value} is not a valid value for labelHeight.  Using default value of {default} for now.')
				return default

	@StateProperty(default=1.0, allowNone=False, after=updatePen)
	def weight(self) -> float:
		return getattr(self, '_weight', None)

	@weight.setter
	def weight(self, value: float):
		self._weight = value

	@weight.decode
	def weight(self, value: str | int) -> float:
		return float(value)

	@weight.encode
	def weight(self, value: float) -> float:
		return round(value, 2)

	@StateProperty(default=DefaultGroup(Color('#ffffff'), colorPalette.windowText().color(), '#ffffff', 'ffffff'), allowNone=False, after=updatePen)
	def color(self) -> Color:
		return getattr(self, '_color', None)

	@color.setter
	def color(self, value: Color):
		self._color = value

	@color.decode
	def color(self, value: str | QColor) -> Color:
		match value:
			case str(value):
				try:
					return Color(value)
				except Exception:
					log.error(f'{value} is not a valid value for Color.  Using default value of #ffffff for now.')
					return Color('#ffffff')
			case QColor():
				value: QColor
				return Color(value.toRgb().toTuple())
			case _:
				log.error(f'{value} is not a valid value for Color.  Using default value of #ffffff for now.')
				return Color('#ffffff')

	@StateProperty(default=None, allowNone=True, after=updatePen)
	def fill(self) -> Color | None:
		"""A colour that fills the inside of a border on all edges, following its `radius`.

		With `weight: 0` there is no line, only the fill. Colours take the usual forms, `$tokens` and `alpha` included.

		Example Config
		--------------
		```yaml
		border: {enabled: true, radius: 16px, fill: '#ffffff22', weight: 0}
		```
		"""
		return getattr(self, '_fill', None)

	@fill.setter
	def fill(self, value: Color | None):
		self._fill = value

	@fill.decode
	def fill(self, value) -> Color | None:
		if value is None:
			return None
		try:
			return Color.decode(value)
		except Exception:
			log.error(f'{value!r} is not a valid border fill. Using no fill.')
			return None

	@StateProperty(default=None, allowNone=True, after=updatePen)
	def effect(self) -> tuple | None:
		"""A text effect on the card's fill: `shadow`, `bevel`, `cloud`, `moss`, `mercury`... (the `text-effect` list; a list stacks them). The card's
		shape is dressed instead of filled flat. Needs a `fill`; a card with `glass` keeps its glass.

		Example Config
		--------------
		```yaml
		border: {enabled: true, radius: 14%, fill: '#3a7d44', weight: 0, effect: moss}
		```
		"""
		return getattr(self, '_effect', None)

	@effect.setter
	def effect(self, value):
		self._effect = value

	@effect.decode
	def effect(self, value):
		from LevityDash.lib.ui import text_effect
		return text_effect.parseAll(value) or None

	@effect.encode
	def effect(self, value):
		if isinstance(value, tuple):
			encoded = [e.encode() for e in value]
			return encoded[0] if len(encoded) == 1 else encoded
		return value

	@StateProperty(default=None, allowNone=True, after=updatePen)
	def glass(self) -> Glass | None:
		"""Makes the border a pane of glass over the dashboard's ground: `frost` or `liquid`, on all edges, following `radius`.

		`frost` blurs and stains the ground behind the card. `liquid` is Apple's liquid glass: a clear middle, saturated, and a rounded
		bevel at the rim that bends the ground through it as real glass would (most at the very edge), red, green and blue a little
		apart, with a thin rim lit from the top left. Only the ground (with `[Sky] clouds`, the clouds) is behind the glass, not other
		cards. Sizes are shares of the card's shorter side. A mapping takes `style`, `tint` (a colour), `tint-amount` (0 to 1), `blur`
		and `shine`; liquid also `depth` (bevel width, 0.35), `bend` (how hard the rim pulls, 0 to 1, 1), `dispersion` (0.6),
		`saturate` (1.5), `zoom` (the whole pane magnified, 1.06) and `haze` (a milky haze, thickest at the rim and the top and fading
		to clear in the middle, 0.5). The old `refraction` is read as a `bend`. With `weight: 0` there is no line.

		Example Config
		--------------
		```yaml
		border: {enabled: true, radius: 14%, weight: 0, glass: liquid}
		border: {enabled: true, radius: 14%, weight: 0, glass: {style: liquid, depth: 0.3, tint-amount: 0.05}}
		border: {enabled: true, radius: 14%, weight: 0, glass: {style: frost, tint: '#0a1a30', tint-amount: 0.35, blur: 0.06}}
		```
		"""
		return getattr(self, '_glass', None)

	@glass.setter
	def glass(self, value):
		self._glass = value
		# A glass card registers with the sky layer when it is made, not when it first paints: a card waiting off
		# screen (the next one on a slide) never painted, so it arrived without a glass face.
		self._registerGlass()

	def _registerGlass(self) -> None:
		if not self._glassed():
			return
		scene = self.scene()
		if scene is not None and hasattr(scene, 'glassBorders'):
			scene.glassBorders.add(self)

	@glass.decode
	def glass(self, value):
		from LevityDash.lib.ui import glass as glassFaces
		try:
			if isinstance(value, dict) and 'tint' in value and not (isinstance(value['tint'], str) and value['tint'].startswith('#')):
				# A theme token or a colour mapping ({color: $surface, mix: ...}), as a fill takes: resolve it here.
				value = {**value, 'tint': Color(value['tint']).QColor.name()}
			return glassFaces.decode(value)
		except (ValueError, TypeError) as error:
			log.error(f'{error}. Using no glass.')
			return None

	@glass.encode
	def glass(self, value):
		if value is None:
			return None
		from LevityDash.lib.ui import glass as glassFaces
		default = glassFaces.decode(value.style)
		changed = {k: v for k, v in (('tint', list(value.tint)), ('tint-amount', value.tintAmount), ('blur', value.blur), ('shine', value.shine),
		           ('depth', value.depth), ('bend', value.bend), ('dispersion', value.dispersion), ('saturate', value.saturate), ('zoom', value.zoom), ('haze', value.haze))
		           if getattr(default, {'tint-amount': 'tintAmount'}.get(k, k)) != (tuple(v) if k == 'tint' else v)}
		return value.style if not changed else {'style': value.style, **changed}

	@StateProperty(default=None, allowNone=True, after=updatePen)
	def raised(self) -> Raised | None:
		"""Lifts a card with a fill (or glass) off the ground: a soft shadow below, a lighter top fading to darker, a bright line inside the top edge and a hairline edge.

		`soft`, `classic` (all four, the look before macOS Big Sur) or `rim` (edge and top line, no shadow); or a mapping with `shadow`, `shadow-blur`,
		`shadow-offset`, `gradient`, `highlight` and `edge` (each 0 to 1 except the two shadow sizes, which are shares of the card's shorter side).
		`ceramic` (or `{style: ceramic, shade, shine, lip, glaze, lift}`) is a glazed tile: dark layers away from the light, light ones toward it.
		Only on a border on all edges that has a `fill` or `glass`.

		Example Config
		--------------
		```yaml
		border: {enabled: true, radius: 12%, weight: 0, fill: '#ffffff22', raised: classic}
		```
		"""
		return getattr(self, '_raisedStyle', None)

	@raised.setter
	def raised(self, value):
		self._raisedStyle = value

	@raised.decode
	def raised(self, value):
		from LevityDash.lib.ui import raised as raisedFaces
		try:
			return raisedFaces.decode(value)
		except (ValueError, TypeError) as error:
			log.error(f'{error}. Using no raised look.')
			return None

	@raised.encode
	def raised(self, value):
		from LevityDash.lib.ui import raised as raisedFaces
		return None if value is None else raisedFaces.encode(value)

	@StateProperty(default=None, allowNone=True, after=updatePen)
	def sunken(self) -> Sunken | None:
		"""Presses a card with a fill into the face it lies on: a dark inset shadow along the lit side and a bright one along the far side.

		`true`, or a mapping with `shade` and `shine` (colours, `$tokens` allowed, their alpha is the strength) and `depth` (1 a well,
		0.38 a small one). The direction follows the light as shadows do; at night a fixed lamp. Only on a border on all edges with a `fill`
		or `glass`. A card that says both `raised` and `sunken` is drawn sunken.

		Example Config
		--------------
		```yaml
		border: {enabled: true, radius: 50%, weight: 0, fill: $well, sunken: {shade: $shade, shine: $shine}}
		```
		"""
		return getattr(self, '_sunkenStyle', None)

	@sunken.setter
	def sunken(self, value):
		self._sunkenStyle = value

	@sunken.decode
	def sunken(self, value):
		from LevityDash.lib.ui import raised as raisedFaces
		try:
			return raisedFaces.decodeSunken(value)
		except (ValueError, TypeError) as error:
			log.error(f'{error}. Using no sunken look.')
			return None

	@sunken.encode
	def sunken(self, value):
		from LevityDash.lib.ui import raised as raisedFaces
		return None if value is None else raisedFaces.encodeSunken(value)

	@StateProperty(default=False, allowNone=False)
	def enabled(self) -> bool:
		# Its own switch, not the scene's: `isVisible()` is false for a border whose card is hidden (`when:`, a radar with
		# no rain), and a save then wrote the card without its border, so it came back flat after the next start.
		return self.isEnabled() and self.isVisibleTo(self.parentItem())

	@enabled.setter
	def enabled(self, value: bool):
		self.setEnabled(value)
		self.setVisible(value)

	@StateProperty(key='opacity', default=1.0)
	def _opacity(self) -> float:
		return self.opacity()

	@_opacity.setter
	def _opacity(self, value: float):
		self.setOpacity(value)

	@_opacity.decode
	def _opacity(self, value: str | int) -> float:
		if isinstance(value, int) and value > 1:
			value /= 256
		return sorted([float(value), 0.0, 1.0])[1]

	def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value: Any) -> Any:
		if change is self.GraphicsItemChange.ItemVisibleHasChanged:
			if (sig := self.resize_signal) is not None:
				if change:
					connectSignal(sig, self.updatePath)
				else:
					disconnectSignal(sig, self.updatePath)
		elif change is self.GraphicsItemChange.ItemScenePositionHasChanged and self._glassed():
			# With `[Sky] gpu-glass` the face is painted by the sky layer behind the scene: moving the card has to
			# redraw that layer, or the glass stays where the card was while the card slides out from under it.
			scene = self.scene()
			layer = (getattr(scene, 'quickGlass', None) or getattr(scene, 'skyLayer', None)) if scene is not None else None
			if layer is not None and layer.drawsGlass(self._glass):
				layer.update()
		return super().itemChange(change, value)


PanelType = ForwardRef('Panel', is_class=True, module='Panel')
Panel: TypeAlias = TypeVar('Panel', bound=PanelType)


@auto
class Panel(_Panel, Stateful, tag='group'):
	#: Items whose `align-to` names an item that is not their sibling; it tells them when it moves (`inkChanged`).
	_farAligned: 'WeakSet[Panel]' = WeakSet()
	collisionThreshold: ClassVar[float] = 0.5
	onlyAddChildrenOnRelease: ClassVar[bool] = False
	_acceptsChildren: ClassVar[bool] = True
	savable: ClassVar[bool] = True
	placesChildren: ClassVar[bool] = False  # True where the parent sizes and places its children itself (SplitPanel): their lock, move and resize state is not saved
	_keepInFrame: ClassVar[bool] = True
	#: `view:` and `turn:` as written, None where the file says nothing; so a written `flat` or `10` (or the `$name` of
	#: one) is still there after a save.
	_viewMode: 'str | None' = None
	_viewTurn: 'float | None' = None
	acceptsWheelEvents: ClassVar[bool] = False
	__exclude__: ClassVar[Set[str]] = set()
	__match_args__ = ('geometry',)
	deletable: ClassVar[bool] = True

	signals: GraphicsItemSignals
	filePath: Optional[EasyPathFile]
	_childIsMoving: bool
	_attrGroups: None | Dict[str, SizeGroup] = None

	__groups__: Dict[str, 'Panel'] = {}

	__defaults__ = {
		'resizable': True,
		'movable':   True,
		'frozen':    False,
		'locked':    False,
		'margins': (0, 0, 0, 0)
	}

	# section Panel init
	def __init__(self, parent: _Panel, *args, **kwargs):
		# !setting the parent through the QGraphicsItem __init__ causes early
		# !isinstance checks to fail, so we do it manually later
		super(Panel, self).__init__()
		if debug:
			self.debugColor = Color.random(min=50, max=200).QColor
			self.debugColor.setAlpha(200)
			self.debugPen = QPen(self.debugColor)
			brush = QBrush(self.debugColor)
			self.debugPen.setBrush(brush)
		self.prep_init(args=args, kwargs=kwargs, stateful_parent=parent)
		self._parent = parent
		self._init_defaults_()

		self.setParentItem(parent)
		self.previousParent = self.parent
		self.add_defaults_to_state(kwargs)
		self._init_args_(*args, **kwargs)
		self.setFlag(self.GraphicsItemFlag.ItemClipsChildrenToShape, getattr(self, '_overflow', 'visible') != 'visible')
		self.setFlag(self.GraphicsItemFlag.ItemClipsToShape, False)

	def _init_args_(self, *args, **kwargs) -> None:
		self.setAcceptedMouseButtons(Qt.AllButtons if kwargs.get('clickable', None) or kwargs.get('intractable', True) else Qt.NoButton)
		self.state = kwargs

	def _init_defaults_(self):
		self._childIsMoving = False
		self._contextMenuOpen = False
		self.uuidShort = self.uuid.hex[-4:]
		self.__hold = False
		self.signals = GraphicsItemSignals()
		self._fillParent = False
		self.filePath = None
		self._locked = False
		self.startingParent = None
		self.previousParent = None
		self.maxRect = None
		self._frozen = False
		self._name = None

		self.resizeHandles.setEnabled(True)

		self.hideTimer = QTimer(interval=1000*5, singleShot=True, timeout=self.hideHandles)

		# A locked dashboard is display-only: nothing to hover, drag, drop, select or focus (see lib/ui/locked.py).
		editable = not isLocked()
		self.setAcceptHoverEvents(editable)
		self.setAcceptDrops(editable)
		self.setFlag(QGraphicsItem.ItemIsSelectable, editable)
		self.setFlag(QGraphicsItem.ItemSendsGeometryChanges, editable)
		self.setFlag(QGraphicsItem.ItemSendsScenePositionChanges, False)
		self.setFlag(QGraphicsItem.ItemIsFocusable, editable)

		self.setBrush(Qt.NoBrush)
		self.setPen(QColor(Qt.transparent))
		self.setFlag(QGraphicsItem.ItemStopsClickFocusPropagation)
		self.setFlag(QGraphicsItem.ItemStopsFocusHandling)

	def __eq__(self, other):
		if isinstance(other, Panel):
			return self.uuid == other.uuid
		return False

	@cached_property
	def uuid(self) -> UUID:
		return uuid4()

	def __hash__(self):
		return hash(self.uuid)

	@classmethod
	def validate(cls, item: dict, context=None):
		context = context or {}
		if (parent := context.get('parent', type)) is not type:
			if isinstance(parent, GeometryManager):
				return True
		geometry = Geometry.validate(item.get('geometry', {'fillParent': True}))
		return geometry

	@property
	def childIsMoving(self):
		return self._childIsMoving

	@childIsMoving.setter
	def childIsMoving(self, value):
		if self._childIsMoving != value:
			self._childIsMoving = value

	def debugBreak(self):
		state = self.state
		print(pprint(self.state))

	def isValid(self) -> bool:
		return self.rect().isValid()

	def size(self) -> QSizeF:
		return self.rect().size()

	@property
	def name(self):
		if self._name is None:
			if hasattr(self, 'title'):
				title = self.title
				if hasattr(title, 'text'):
					title = title.text
				if isinstance(title, Callable):
					title = title()
				self._name = str(title)
				return self._name
			if hasattr(self, 'text'):
				name = self.text
				if isinstance(name, Callable):
					name = name()
				self._name = str(name)
				return self._name

			if self.childPanels:
				# find the largest child with a 'text' attribute
				textAttrs = [child for child in self.childItems() if hasattr(child, 'text')]
				if textAttrs:
					textAttrs.sort(key=lambda child: child.geometry.size, reverse=True)
					self._name = textAttrs[0].text
					return self._name
				# find the largest panel with a linkedValue
				linkedValues = [child for child in self.childItems() if hasattr(child, 'linkedValue')]
			else:
				self._name = f'{self.__class__.__name__}-0x{self.uuidShort}'
				return self._name

	@name.setter
	def name(self, name):
		self._name = name

	def hideHandles(self):
		self.clearFocus()

	def setAcceptDrops(self, on: bool):
		super().setAcceptDrops(on and not isLocked())

	_EDIT_FLAGS = (QGraphicsItem.ItemIsMovable, QGraphicsItem.ItemIsSelectable, QGraphicsItem.ItemIsFocusable)

	def setFlag(self, flag, enabled: bool = True):
		# Locked: whatever a dashboard file or a subclass asks for, an item never becomes movable, selectable or focusable.
		if enabled and flag in self._EDIT_FLAGS and isLocked():
			enabled = False
		super().setFlag(flag, enabled)

	def setSize(self, *args):
		if len(args) == 1 and isinstance(args[0], QSizeF):
			size = args[0]
		elif len(args) == 2:
			size = QSizeF(*args)
		else:
			raise ValueError('Invalid arguments')
		self.setRect(self.rect().adjusted(0, 0, size.width(), size.height()))

	@property
	def acceptsChildren(self) -> bool:
		return self._acceptsChildren

	@acceptsChildren.setter
	def acceptsChildren(self, value: bool):
		self._acceptsChildren = value

	def __rich_repr__(self, **kwargs):
		# Section .repr
		if name := self.stateName is not None:
			yield 'name', name
		yield 'rect', Size(*self.rect().size().toTuple(), absolute=True)
		if getattr(self, '_geometry', None):
			yield 'geometry', self.geometry
			yield 'position', self.geometry.position
			yield 'size', self.geometry.size
		yield 'hierarchy', self.hierarchyString
		yield from Stateful.__rich_repr__(self, exclude={'geometry', 'name'})

	@property
	def snapping(self) -> bool:
		return self.geometry.snapping

	@snapping.setter
	def snapping(self, value):
		pass

	def updateSizePosition(self, recursive: bool = False):
		# if self.geometry.size.snapping:
		# 	self.setRect(self.geometry.rect())
		# if self.geometry.size:
		# 	w = self.sizeRatio.width * self.parent.containingRect.width()
		# 	h = self.sizeRatio.height * self.parent.containingRect.height()
		# 	self.setRect(QRectF(0, 0, w, h))
		#
		# if self.geometry.position.snapping:
		# 	self.setPos(self.geometry.pos())
		# elif self.positionRatio:
		# 	y = self.positionRatio.x * self.parent.containingRect.height()
		# 	x = self.positionRatio.y * self.parent.containingRect.width()
		# 	self.setPos(QPointF(x, y))
		# QGraphicsRectItem.setRect(self, self.geometry.rect())
		# QGraphicsRectItem.setPos(self, self.geometry.pos())
		self.signals.resized.emit(self.geometry.absoluteRect())
		if recursive:
			items = [item for item in self.childItems() if isinstance(item, Panel)]
			for item in items:
				item.updateSizePosition()

	def updateRatios(self):
		rect = self.parent.containingRect
		width = max(1, rect.width())
		height = max(1, rect.height())

		if self.geometry.relative:
			self.geometry.size.width = self.rect().width()/width
			self.geometry.size.height = self.rect().height()/height
			self.geometry.position.x = self.pos().x()/width
			self.geometry.position.y = self.pos().y()/height
		else:
			pass

	@cached_property
	def resizeHandles(self):
		clearCacheAttr(self, 'allHandles')
		handles = ResizeHandles(self)
		return handles

	@cached_property
	def marginHandles(self):
		clearCacheAttr(self, 'allHandles')
		from .Handles.MarginHandles import MarginHandles
		if existing := next((handle for handle in self.allHandles if isinstance(handle, MarginHandles)), None):
			return existing
		handles: MarginHandles = MarginHandles(self)
		# handles.signals.action.connect(self.refreshMargins)
		return handles

	@cached_property
	def allHandles(self):
		return [handleGroup for handleGroup in self.childItems() if isinstance(handleGroup, (Handle, HandleGroup))]

	@StateProperty(default=Geometry(width=1, height=1, x=0, y=0), match=True, allowNone=False)
	def geometry(self) -> Geometry:
		return self._geometry

	@geometry.setter
	def geometry(self, geometry):
		self._geometry = geometry

	@geometry.decode
	def geometry(self, value: dict | None) -> dict:
		match value:
			case None:
				return {'surface': self}
			case dict():
				return {'surface': self, **value}
			case tuple():
				x, y, w, h = value
				return dict(surface=self, x=x, y=y, width=w, height=h)
			case _:
				raise ValueError('Invalid geometry', value)

	@geometry.encode
	def geometry(self, value: Geometry) -> dict:
		return value.state

	@geometry.factory
	def geometry(self) -> Geometry:
		return Geometry(surface=self)

	@geometry.after
	def geometry(self):
		self.geometry.updateSurface()

	@geometry.condition(method='get')
	def geometry(self) -> bool:
		return not isinstance(self.parent, GeometryManager)

	@geometry.score
	def geometry(self, value) -> float:
		g: Geometry = self.geometry
		if isinstance(value, dict):
			value = Geometry(**value)
		g.scoreSimilarity(value)

	@StateProperty(key='align-to', default=None, allowNone=True, sortOrder=1)
	def alignTo(self) -> Optional[Anchor]:
		"""Put a point of this item on a point of a named sibling: `align-to: temp`, or `{to, x, y, self-x, self-y, offset}`.

		Overrides `geometry`'s position on the axes it names; the size is still the geometry's. See `lib/layout/anchor.py`."""
		return getattr(self, '_alignTo', None)

	@alignTo.setter
	def alignTo(self, value: Optional[Anchor]):
		self._alignTo = value
		if value is not None and (value.y in INK_POINTS or value.x in INK_POINTS):
			Panel._farAligned.add(self)  # its target's text may change shape without its box moving
		if value is not None and (parent := self.parentItem()) is not None:
			parent._alignChildren = True
			self.applyAlignTo()

	@alignTo.decode
	def alignTo(self, value) -> Optional[Anchor]:
		return None if value is None else Anchor.decode(value)

	@alignTo.encode
	def alignTo(value: Optional[Anchor]):
		return None if value is None else value.encode()

	@StateProperty(key='time-axis', default=None, allowNone=True, sortOrder=1)
	def timeAxis(self) -> Optional[dict]:
		"""Centre this item on a time of a named graph: `time-axis: {graph: temps, at: 3h}`.

		`at` is the distance from now (`3h`, `-90min`, `0h`). The item keeps its size and follows the graph's x axis as the
		graph scrolls or resizes, so a column of readings stays under the graph's line at that time. Only x is set."""
		return getattr(self, '_timeAxis', None)

	@timeAxis.setter
	def timeAxis(self, value: Optional[dict]):
		self._timeAxis = value
		self._axisGraph = None
		if value is not None:
			self.applyTimeAxis()

	@timeAxis.decode
	def timeAxis(self, value) -> Optional[dict]:
		if value is None:
			return None
		if isinstance(value, str):
			# `time-axis: main-graph` on a timeline shares that graph's whole axis; elsewhere it centres on now.
			name = value.strip()
			if not name:
				raise ValueError('time-axis is {graph: <name of a graph>, at: <hours from now>}, not an empty name')
			return {'graph': name, 'at': 0}
		if not isinstance(value, dict) or set(value) - {'graph', 'at'} or not value.get('graph'):
			raise ValueError(f'time-axis is {{graph: <name of a graph>, at: <hours from now>}}, not {value!r}')
		from LevityDash.lib.hourly import spanHours
		spanHours(value.get('at', 0), 'time-axis at')  # fail at load, not on the first draw
		return {'graph': str(value['graph']), 'at': value.get('at', 0)}

	@timeAxis.encode
	def timeAxis(value: Optional[dict]):
		return None if value is None else {'graph': value['graph'], 'at': value['at']}

	def applyTimeAxis(self):
		"""Put the centre of this item on the graph's x for `now + at`. Quiet while the graph has not placed its axis."""
		spec = getattr(self, '_timeAxis', None)
		scene = self.scene()
		if spec is None or scene is None:
			return
		graph = getattr(self, '_axisGraph', None)
		if graph is None:
			graph = next((i for i in scene.items() if hasattr(i, 'timeToX') and getattr(i, 'stateName', None) == spec['graph']), None)
			if graph is None:
				if not getattr(self, '_axisWarned', False):
					self._axisWarned = True
					log.warning(f'time-axis: no graph named {spec["graph"]!r}')
				return
			self._axisGraph = graph
			graph.watchAxis(self.applyTimeAxis)
		if graph.leftTime is None:
			return
		from datetime import timedelta
		from LevityDash.lib.hourly import spanHours
		x = graph.timeToX(now() + timedelta(hours=spanHours(spec['at'], 'time-axis at')))
		centre = self.mapFromScene(graph.mapToScene(QPointF(x, 0))).x()
		mine = self.rect()
		# An item that would hang over the graph's edge is not on the graph's time any more: hide it, show it again when it fits
		edge = self.mapFromScene(graph.mapToScene(QPointF(graph.rect().width(), 0))).x()
		start = self.mapFromScene(graph.mapToScene(QPointF(0, 0))).x()
		self.setVisible(centre - mine.width() / 2 >= start - 1 and centre + mine.width() / 2 <= edge + 1)
		shift = centre - (mine.x() + mine.width() / 2)
		if abs(shift) > 1e-6:
			self.setPos(self.pos() + QPointF(shift, 0))

	def _alignLength(self, value, vertical: bool) -> float:
		if value in (None, 0, '0'):
			return 0.0
		parsed = parseSize(value, None, dimension=DimensionType.height if vertical else DimensionType.width)
		if parsed is None:
			raise ValueError(f'align-to offset {value!r} is not a size')
		return float(size_px(parsed, self.parent.geometry, DimensionType.height if vertical else DimensionType.width))

	def applyAlignTo(self, _chain: tuple = ()):
		"""Move this item so its `align-to` point sits on the sibling's. Quiet when there is no such sibling yet."""
		anchor = getattr(self, '_alignTo', None)
		parent = self.parentItem()
		if anchor is None or parent is None or self in _chain:
			return
		target = next((c for c in parent.childItems() if c is not self and getattr(c, 'stateName', None) == anchor.to), None)
		if target is None:
			target = self._alignTarget(anchor.to)
		if target is None:
			if not getattr(self, '_alignWarned', False):
				self._alignWarned = True
				log.warning(f'align-to: no sibling named {anchor.to!r} next to {self.stateName or type(self).__name__}')
			return
		if getattr(target, '_alignTo', None) is not None:
			target.applyAlignTo((*_chain, self))  # an item that is itself aligned settles first
		box = parent.mapRectFromItem(target, target.rect())
		if anchor.y == 'baseline' and (line := target.baselineSceneY()) is not None:
			box.setBottom(parent.mapFromScene(QPointF(0, line)).y())
		elif anchor.y in INK_POINTS and (ink := target.inkSceneRect()) is not None:
			ink = parent.mapRectFromScene(ink)
			box.setTop(ink.top())
			box.setBottom(ink.bottom())
		if anchor.x in INK_POINTS and (ink := target.inkSceneRect()) is not None:
			ink = parent.mapRectFromScene(ink)
			box.setLeft(ink.left())
			box.setRight(ink.right())
		mine = parent.mapRectFromItem(self, self.rect())
		try:
			offset = (self._alignLength(anchor.offset_x, False), self._alignLength(anchor.offset_y, True))
		except ValueError as error:
			log.warning(str(error))
			return
		shiftY = 0.0
		if anchor.self_y == 'baseline' and (line := self.baselineSceneY()) is not None:
			shiftY = parent.mapFromScene(QPointF(0, line)).y() - mine.bottom()
		elif anchor.self_y in INK_POINTS and (own := self.inkSceneRect()) is not None:
			# this item's own ink edge, not its box edge, goes on the point (an am/pm's letters on the digits' baseline)
			own = parent.mapRectFromScene(own)
			edge = own.top() if anchor.self_y == 'ink-top' else own.bottom()
			shiftY = edge - (mine.top() if anchor.self_y == 'ink-top' else mine.bottom())
		x, y = place_anchor(anchor, (box.x(), box.y(), box.width(), box.height()), (mine.width(), mine.height()), (mine.x(), mine.y()), offset)
		if anchor.y is not None:
			y -= shiftY
		if abs(x - mine.x()) > 1e-6 or abs(y - mine.y()) > 1e-6:
			self.setPos(self.pos() + QPointF(x - mine.x(), y - mine.y()))

	def _alignTarget(self, name: str):
		"""A named item that is not a sibling: the nearest one under an ancestor (a moon in a column of a stack lined up on
		the time beside the column). Searched up to the dashboard, nearest ancestor first."""
		up = self.parentItem()
		while up is not None and up.parentItem() is not None:
			up = up.parentItem()
			found = self._findNamed(up, name)
			if found is not None:
				Panel._farAligned.add(self)
				return found
		return None

	@staticmethod
	def _findNamed(root, name: str):
		queue = list(root.childItems())
		while queue:
			item = queue.pop(0)
			if getattr(item, 'stateName', None) == name:
				return item
			queue.extend(item.childItems())
		return None

	def inkSceneRect(self):
		"""The scene rect of the text this item draws (glyphs plus a goo's reach), or None for an item with no text."""
		textBox = getattr(self, 'textBox', None)
		if textBox is None or not hasattr(textBox, 'inkOutset'):
			return None
		rect = textBox.sceneBoundingRect()
		if rect.isEmpty():  # a goo picture took the glyphs' place: the text rect is where they are
			try:
				rect = textBox.mapRectToScene(textBox.currentTextRect())
			except Exception:  # noqa: BLE001
				return None
			if rect.isEmpty():
				return None
		grow = textBox.inkOutset() * rect.height()  # the reach is a share of the letters' height
		return rect.adjusted(-grow, -grow, grow, grow)

	def baselineSceneY(self):
		"""The scene y of the line the text this item draws stands on, or None for an item with no text."""
		textBox = getattr(self, 'textBox', None)
		pos = getattr(textBox, '_text_pos', None)
		if pos is None:
			return None
		return textBox.mapToScene(QPointF(0, pos.y())).y()

	def inkChanged(self):
		"""The text this item draws moved or changed shape: items lined up on its ink follow."""
		name = getattr(self, 'stateName', None)
		if name is None:
			return
		for item in list(Panel._farAligned):
			if getattr(getattr(item, '_alignTo', None), 'to', None) == name and item.scene() is not None:
				item.applyAlignTo()
		parent = self.parentItem()
		if parent is not None and getattr(parent, '_alignChildren', False):
			for sibling in parent.childItems():
				if sibling is not self and getattr(getattr(sibling, '_alignTo', None), 'to', None) == name:
					sibling.applyAlignTo()

	def afterSurface(self):
		"""Called at the end of `Geometry.updateSurface`: settle this item's `align-to`, and the siblings aligned to it."""
		if getattr(self, '_alignTo', None) is not None:
			self.applyAlignTo()
		if getattr(self, '_timeAxis', None) is not None:
			self.applyTimeAxis()
		parent = self.parentItem()
		if parent is not None and getattr(parent, '_alignChildren', False):
			name = getattr(self, 'stateName', None)
			if name is not None:
				for sibling in parent.childItems():
					if sibling is not self and getattr(getattr(sibling, '_alignTo', None), 'to', None) == name:
						sibling.applyAlignTo()
		if Panel._farAligned and (name := getattr(self, 'stateName', None)) is not None:
			for item in list(Panel._farAligned):
				if getattr(getattr(item, '_alignTo', None), 'to', None) == name and item.scene() is not None:
					item.applyAlignTo()

	@StateProperty(default=Margins.default(), allowNone=False, dependencies={'geometry'}, decoder=Margins.decode)
	def margins(self) -> Margins:
		return self._margins

	@margins.setter
	def margins(self, value: Margins):
		value.surface = self
		self._margins = value
		self._configuredMargins = None

	@margins.condition(method='get')
	def margins(self, value: Margins) -> bool:
		# A layout may have moved the margins since they loaded; judge the loaded ones.
		configured = getattr(self, '_configuredMargins', None)
		return configured is None or tuple(configured) != tuple(Margins.default())

	@margins.factory
	def margins(self) -> Margins:
		return Margins(self, 0.1, 0.1, 0.1, 0.1)

	@margins.after
	def margins(self):
		clearCacheAttr(self, 'marginRect')

	@StateProperty(
		key='padding',
		default=Padding.default(),
		dependencies={'geometry'},
		sortOrder=3,
		decoder=Padding.decode
	)
	def padding(self) -> Padding:
		"""
		The padding around the panel.
		"""
		return self._padding

	@padding.setter
	def padding(self, value: Padding):
		value.surface = self
		self._padding = value

	@padding.factory
	def padding(self) -> Padding:
		return Padding(self)

	@StateProperty(key='border', default=Stateful, allowNone=True, dependencies={'geometry'})
	def borderProp(self) -> Border:
		return getattr(self, '_border', None)

	@borderProp.setter
	def borderProp(self, value: Border):
		self._border = value

	@borderProp.factory
	def borderProp(self) -> Border:
		return Border(self)

	@borderProp.condition(method='get')
	def borderProp(self) -> bool:
		return (border := self.borderProp) is not None and border.enabled

	@property
	def condition(self) -> PanelCondition:
		"""The `when:` condition. It holds when the panel has none."""
		if (condition := self.__dict__.get('_whenCondition')) is None:
			condition = self.__dict__['_whenCondition'] = PanelCondition(self, self._conditionChanged)
		return condition

	@property
	def stickyCondition(self) -> PanelCondition:
		"""The `sticky:` condition. It holds only when the panel has one and it is true."""
		if (condition := self.__dict__.get('_stickyCondition')) is None:
			condition = self.__dict__['_stickyCondition'] = PanelCondition(self, self._stickyChanged, default=False)
		return condition

	def _stickyChanged(self) -> None:
		if (hook := getattr(self.parentItem(), 'childConditionChanged', None)) is not None:
			hook(self)

	def _conditionChanged(self) -> None:
		# A switch picks among its children; a panel on its own just shows or hides.
		if (hook := getattr(self.parentItem(), 'childConditionChanged', None)) is not None:
			hook(self)
		elif self.__dict__.get('_whenCondition') is not None:
			self.setVisible(self.condition.holds)
			# A stack closes up around an item that is not shown.
			if (relayout := getattr(self.parentItem(), '_reflowShown', None)) is not None:
				relayout()

	@StateProperty(key='opacity', default=1.0, allowNone=False, sortOrder=52)
	def itemOpacity(self) -> float:
		"""How opaque the item and everything in it is, 0 to 1. A mapping `{of, from, to}` makes it follow a value (see `ui/bound_number.py`)."""
		return self.savedOpacity()

	def savedOpacity(self) -> float:
		"""The opacity a save should write, which is not always the one the item is drawn with.

		A band slides a picture of a card while the real card waits behind it at opacity 0. That 0 belongs to the
		move, not to the card: written into a dashboard it would bring the card back invisible on the next load.
		The container holding the card may know the value to save instead, so ask it first.
		"""
		if (hook := getattr(self.parentItem(), 'opacityToSave', None)) is not None:
			return hook(self)
		return self.opacity()

	@itemOpacity.state
	def itemOpacity(self):
		return self.numbers.current(self, 'opacity', self.savedOpacity())

	@itemOpacity.setter
	def itemOpacity(self, value: float | BoundNumber):
		self.numbers.assign(self, 'opacity', value, self._setOpacityClamped)

	@itemOpacity.decode
	def itemOpacity(self, value: int | float | str | dict) -> float | BoundNumber:
		return decodeNumber(value, float)

	@itemOpacity.encode
	def itemOpacity(self, value) -> float | dict:
		return self.numbers.spec(value)

	def _setOpacityClamped(self, value: float) -> None:
		self.setOpacity(min(1.0, max(0.0, value)))

	@property
	def numbers(self) -> NumberSlots:
		"""The settings of this item that follow a value (`ui/bound_number.py`)."""
		if (slots := self.__dict__.get('_numberSlots')) is None:
			slots = self._numberSlots = NumberSlots(type(self).__name__)
		return slots

	@StateProperty(key='when', default=None, allowNone=True, sortOrder=51)
	def when(self) -> Optional[str | bool]:
		"""Show this item only while the condition holds. A key, an expression, or a bool; a missing value counts as false. A `switch` picks among its children by this."""
		return self.condition.spec if '_whenCondition' in self.__dict__ else None

	@when.setter
	def when(self, value: Optional[str | bool]):
		self.condition.spec = value

	@StateProperty(key='sticky', default=None, allowNone=True, sortOrder=51)
	def sticky(self) -> Optional[str | bool]:
		"""In a `band`: pin this item at the band's `sticky-slot` while the condition holds (a key, an expression or a bool), and show it even when `when:` does not. The other items keep cycling through the remaining slots."""
		return self.stickyCondition.spec if '_stickyCondition' in self.__dict__ else None

	@sticky.setter
	def sticky(self, value: Optional[str | bool]):
		self.stickyCondition.spec = value

	@StateProperty(key='beam', default=Stateful, allowNone=True, sortOrder=50)
	def beamProp(self) -> Optional[PanelBeam]:
		"""A travelling or breathing glow around the panel. Off unless the file has a `beam:` section that turns it on."""
		return getattr(self, '_beam', None)

	@beamProp.setter
	def beamProp(self, value: PanelBeam):
		self._beam = value

	@beamProp.factory
	def beamProp(self) -> PanelBeam:
		return PanelBeam(self)

	@cached_property
	def localGroup(self) -> 'Panel':
		if (up := self.parentItem()) is None:
			return self
		elif self.__tag__ is not ...:
			return self
		return up.localGroup

	@cached_property
	def parentLocalGroup(self) -> Panel | None:
		parent = self.localGroup.parentItem()
		if parent is None:
			return None
		return parent.localGroup

	@property
	def hierarchy(self) -> List['Panel']:
		if (parent := self.parentItem()) is None:
			return [self]

		while parentHierarchy := getattr(parent, 'hierarchy', None) is None and isinstance(parent, QGraphicsItem):
			parent = parent.parentItem()

		if parentHierarchy is None:
			return [self]

		return parent.hierarchy + [self]

	@property
	def hierarchyString(self) -> str:
		hierarchy = []
		for i in self.hierarchy:
			if (name := i.stateName) is not None:
				name = f'{type(i).__name__}({name})'
				hierarchy.append(name)
			elif i.__tag__ is ...:
				if hierarchy and hierarchy[-1] != '...':
					hierarchy.append('...')
			else:
				hierarchy.append(i.__tag__)

		return ' -> '.join(reversed(hierarchy))

	@cached_property
	def attrGroups(self) -> Dict[str, SizeGroup]:
		return {}

	def get_tagged_ancestor(self, tag: str) -> 'Panel':
		"""
		Gets the first ancestor Panel with the given tag.

    Parameters
    ----------
    tag : str
        The tag to search for.

    Returns
    -------
    Panel
        The first ancestor Panel that has the provided tag,
        or self if no ancestor has the given tag."""
		tagged_group = self
		while (t := getattr(tagged_group, '__tag__', None)) != tag and t is not None:
			try:
				tagged_group = tagged_group.parentItem()
			except AttributeError:
				break
		return tagged_group

	def get_named_ancestor(self, name: str, strict: bool = False) -> Optional['Panel']:
		"""
		Gets a named Panel group.

    Checks Panel.__groups__ for the given name, and caches the group there
    if not found. If no match is found, returns self.localGroup.

    Parameters
    ----------
    name : str
        The name of the group to retrieve.

    Returns
    -------
    Panel
        The cached named group if found, otherwise the first
        ancestor in the hierarchy with matching stateName, or
        self.localGroup if no match is found.

		__groups__ is a class-level cache shared by every Panel, and is never
		cleared on reload - so a name can point at a panel that reload already
		tore down. Checked here rather than at teardown time because nothing
		at delete-time knows every name a panel might be cached under; a stale
		hit is cheap to detect on the read side (membership in `self.hierarchy`,
		a real ancestor of *this* panel) and correct itself.
		"""
		cached = Panel.__groups__.get(name, None)
		if cached is not None:
			try:
				stillLive = cached in self.hierarchy
			except RuntimeError:
				# the underlying Qt object was deleted outright, not just
				# removed from the scene
				stillLive = False
			if stillLive:
				return cached
			Panel.__groups__.pop(name, None)

		named_ancestor = next((group for group in self.hierarchy if group.stateName == name), None)
		if named_ancestor is None:
			return None if strict else self.localGroup
		Panel.__groups__[name] = named_ancestor
		return named_ancestor

	def getAttrGroup(self, group: str | _Panel, matchAll: bool = False) -> SizeGroup:
		"""
		Retrieves an attribute group based on the provided group parameter.

		The group parameter, if it is a string, can be in two formats:

		- Using the format {key}@{named_group}: This format indicates a named group. The string is split by '@' and the attribute group is set to the named group.
		- Using the format {relation}.{key}: This format indicates accessing an attribute group based on its relationship to the current item. The string is split by '.' and matched against different cases to determine the attribute group. Here, 'relation' could be 'local', 'parent', 'group', or any valid panel type tag. Please note that 'somePanelType' is used here as a placeholder, and it should be replaced with one of the valid panel type tags in actual use. 'group' and any valid panel type tag both find the earliest ancestor with that panel type or tag.

		If the group parameter is an instance of _Panel, it is directly passed to the match cases.

		Parameters
		----------
		group : str | _Panel
		    The group parameter.
		matchAll : bool, optional
		    Specifies whether all matches should be considered. Defaults to False.

		Returns
		-------
		SizeGroup
		    The attribute group that matches the provided group parameter.

		Raises
		------
		ValueError
		    If the group parameter does not match any of the defined cases.

		Examples
		--------
		>>> getAttrGroup('local.key') # Get the local attribute group
		>>> getAttrGroup('global.key') # Get the global attribute group
		>>> getAttrGroup('parent.key') # Get the parent attribute group
		>>> getAttrGroup('group.key') # Get the group tagged 'group'
		>>> getAttrGroup('somePanelType.key') # Get the keyed group from the first ancestor with somePanelType
		>>> getAttrGroup('key@namedGroup') # Get a named group. '@' is used to indicate a named group.
		"""
		kwargs = {}
		missing = None
		match group.split('.') if isinstance(group, str) else group:
			case 'local', str(key):
				group = self.localGroup
			case 'global', str(key):
				group = self.scene().base
			case 'parent', str(key):
				group = (self.parentLocalGroup or self.localGroup)
			case 'group', str(key):
				group = self.get_tagged_ancestor('group')
			case str(tag), str(key):
				group = self.get_tagged_ancestor(tag)
			case [str(named)] if '@' in named:
				key, group = named.split('@')
				kwargs['tag'] = group
				if (found := self.get_named_ancestor(group, strict=True)) is None:
					# No ancestor has that name: the label gets a group nobody else joins. Say so, and mark the group so a tool can show it.
					missing = group
					log.warning(f'Size group {named!r} on {self!r} matches no panel named {missing!r}; it is a group of its own')
					found = self.localGroup
				group = found
			case _:
				raise ValueError(f'invalid group {group}')

		attrGroups = group.attrGroups
		if (attrGroup := attrGroups.get(key, None)) is None:
			attrGroups[key] = attrGroup = SizeGroup(parent=group, key=key, matchAll=matchAll)
		if missing is not None:
			attrGroup.unresolvedScope = missing
		return attrGroup

	@property
	def titledName(self) -> str | None:
		title = getattr(self, 'title', None)
		if title is None:
			return None
		if isinstance(title, str):
			return title
		if titleText := getattr(title, 'textBox', None):
			return str(titleText.text)
		if titleText := getattr(title, 'text', None):
			return str(titleText)
		return None

	@StateProperty(key='name', default=None, sortOrder=0)
	def stateName(self) -> str | None:
		if name := getattr(self, '_stateName', None):
			return name
		return title if (title := self.titledName) not in {'', 'Na', 'None', '. . .', '⋯'} else None

	@stateName.setter
	def stateName(self, value: str):
		existing = getattr(self, '_stateName', None)
		self._stateName = value
		if existing != value:
			Panel.__groups__.pop(existing, None)
		Panel.__groups__[value] = self

	@stateName.condition(method='get')
	def stateName(self) -> bool:
		return getattr(self, '_stateName', None) is not None

	def show(self):
		self.updateFromGeometry()
		# if not all(self.rect().size().toTuple()):
		# 	self.setRect(self.geometry.rect())
		# 	self.setPos(self.gridItem.pos())
		super(Panel, self).show()

	def scene(self) -> 'LevityScene':
		return super(Panel, self).scene()

	# Not sorted: the order of the children is their stacking order, so sorting them by
	# position on a save made a later item that overlaps an earlier one change layers.
	@StateProperty(
		default=DefaultGroup(None, []),
		dependencies={'geometry', 'margins'},
		sortOrder=-1,
	)
	def items(self) -> List['Panel']:
		return [child for child in self.childItems() if isinstance(child, _Panel) and hasState(child)]

	@items.setter
	def items(self, value: List[dict]):
		self.geometry.updateSurface()
		existing = self.items
		itemLoader(self, value, existing=existing)
		# What the file listed, so a later edit that drops `items:` can take them away again (`retireListedItems`).
		self._listedItems = list(self.items)

	def retireListedItems(self) -> None:
		"""A reload gave this panel no `items:`: the children an earlier `items:` listed are gone from the file.

		The `items` setter only runs for a non-empty list, so an edit that empties a container (or reuses it for
		something else) used to leave its old children on the board. Only children that came from a listed
		`items:` go, never the parts a display builds for itself. Called by the loaders when they reuse a live item.
		"""
		if listed := self.__dict__.pop('_listedItems', None):
			for child in listed:
				if child.parentItem() is self and child.scene() is not None:
					itemLifetime.dispose(child)


	@items.condition(method='get')
	def items(owner: 'Panel') -> bool:
		return owner.hasChildren

	@items.condition(method={'get', 'set'})
	def items(value: List['Panel']) -> bool:
		if isinstance(value, Sized):
			return len(value) > 0
		return False

	def addItem(self, item: dict | _Panel, position: Position | QPoint | Tuple[float | int, float | int] = None):
		if isinstance(item, dict):
			item = itemLoader(self, [item])[0]
		else:
			item.setParentItem(self)
		item.updateSizePosition()
		item.geometry.relative = True

		# For whatever reason this prevents the item from jumping to the top left corner
		# when the item is first moved
		if position is not None:
			position = Position(position)
		else:
			position = item.geometry.position
		rect = item.rect()
		rect.moveTo(position.asQPointF())
		item.geometry.setGeometry(rect)

	@property
	def initArgs(self):
		return self.__initAgs__

	@cached_property
	def contextMenu(self):
		menu = BaseContextMenu(self)
		return menu

	def contextMenuEvent(self, event):
		if isLocked():
			event.ignore()
			return
		if self.canFocus and self.hasFocus():
			event.accept()
		else:
			event.ignore()
			return
		self.contextMenu.position = event.pos()
		self.setSelected(True)
		self.contextMenu.exec_(event.screenPos())
		self.setFocus(Qt.MouseFocusReason)
		self.setSelected(True)

	def underMouse(self):
		return self.scene().underMouse()

	def dragEnterEvent(self, event: QGraphicsSceneDragDropEvent):
		if isLocked():
			event.ignore()
			return
		if self.acceptsChildren:
			if {*event.mimeData().formats()} & {'text/plain', 'text/yaml', 'text/x-yaml', 'application/x-yaml', 'application/yaml'}:
				event.acceptProposedAction()
				return
		event.ignore()
		super().dragEnterEvent(event)

	def dragMoveEvent(self, event: QGraphicsSceneDragDropEvent):
		super(Panel, self).dragMoveEvent(event)

	def dragLeaveEvent(self, event: QGraphicsSceneDragDropEvent):
		self.clearFocus()
		super(Panel, self).dragLeaveEvent(event)

	def dropEvent(self, event: QGraphicsSceneDragDropEvent):
		fmt = {*event.mimeData().formats()} & {'text/plain', 'text/yaml', 'text/x-yaml', 'application/x-yaml', 'application/yaml'}
		invalidFormats = []
		loader = type(self).__loader__
		for fmt in fmt:
			data = event.mimeData().data(fmt)
			try:
				data = data.data().decode('utf-8')
				data = loader(data).get_data()
				break
			except Exception as e:
				invalidFormats.append((fmt, data, e))
		else:
			raise ValueError('Invalid data', invalidFormats)

		self.addItem(data, position=Position(event.pos()))

	def clone(self):
		item = self
		state = item.state
		stateString = self.__dumper__(state)
		info = QMimeData()
		if hasattr(item, 'text'):
			info.setText(str(item.text))
		else:
			info.setText(repr(item))
		info.setData('text/yaml', QByteArray(stateString.encode('utf-8')))
		drag = QDrag(self.scene().views()[0].parent())
		drag.setPixmap(item.pix)
		drag.setHotSpot(item.rect().center().toPoint())
		# drag.setParent(child)
		drag.setMimeData(info)

	def groupItems(self):
		items = self.scene().selectedItems()
		parent = self.findCommonAncestor(*items)

		# combine all the rects
		rect = reduce(or_, (item.mapRectToScene(item.rect()) for item in items))
		rect = parent.mapRectFromScene(rect)
		newParent = Panel(parent=parent)
		newParent.geometry.setGeometry(rect)
		newRects = [i.mapRectToItem(newParent, i.rect()) for i in items]
		self.scene().clearSelection()
		for item, rect in zip(items, newRects):
			item.setParentItem(newParent)
			item.geometry.setGeometry(rect)
			item.update()

		newParent.setFocus(Qt.MouseFocusReason)

	def findCommonAncestor(self, *items) -> 'Panel':
		item = self.parentItem() or self.scene().base()
		while not all(item.isAncestorOf(i) for i in items):
			item = item.parentItem() or item.scene().base()
		return item

	def focusInEvent(self, event: QFocusEvent) -> None:
		if QApplication.queryKeyboardModifiers() & Qt.ShiftModifier or len(self.scene().selectedItems()) > 1:
			pass
		else:
			self.refreshHandles()
		super(Panel, self).focusInEvent(event)

	def refreshHandles(self):
		for handleGroup in self.allHandles:
			if handleGroup.isEnabled() and handleGroup.surface is self:
				handleGroup.show()
				handleGroup.updatePosition(self.rect())
				handleGroup.setZValue(self.zValue() + 1000)
			else:
				handleGroup.hide()

	def focusOutEvent(self, event: QFocusEvent) -> None:
		for handleGroup in self.allHandles:
			handleGroup.hide()
			handleGroup.setZValue(self.zValue() + 100)
		if QApplication.queryKeyboardModifiers() & Qt.ShiftModifier or len(self.scene().selectedItems()) > 1:
			pass
		else:
			self.setSelected(False)
		super(Panel, self).focusOutEvent(event)

	def stackOnTop(self, *above, recursive: bool = False):
		maxZ = max([item.z for item in above], default=0)
		if recursive:
			if parentFunc := getattr(self.parentItem(), 'stackOnTop', None):
				parentFunc(recursive=True)
		siblings = getattr(self.parentItem(), 'childPanels', [])
		for z, sibling in enumerate(sorted(filter(lambda x: x is not self and x.z >= maxZ, siblings), key=lambda x: x.z)):
			sibling.z = z
		self.z = len(siblings)

	def stackBelow(self, recursive: bool = False):
		if recursive:
			if parentFunc := getattr(self.parentItem(), 'stackBelow', None):
				parentFunc(recursive=True)
		siblings = getattr(self.parentItem(), 'childPanels', [])
		for z, sibling in enumerate(sorted(filter(lambda x: x is not self and x.z < self.z, siblings), key=lambda x: x.z)):
			sibling.z = z
		self.z = 0

	@property
	def z(self):
		return self.zValue()

	@z.setter
	def z(self, value):
		self.setZValue(value)

	@property
	def level(self):
		return getattr(self.parentItem(), 'level', -1) + 1

	def moveToTop(self):
		items = self.scene().items()
		if items:
			highestZValue = max([item.zValue() for item in items])
			self.setZValue(highestZValue + 1)

	@property
	def neighbors(self):
		n = 10
		rect = self.boundingRect()
		rect.adjust(-n, -n, n, n)
		rect = self.mapToScene(rect).boundingRect()
		path = QPainterPath()
		path.addRect(rect)
		neighbors = [item for item in self.parent.childPanels if item is not self and item.sceneShape().intersects(path)]

		return neighbors

	def childHasFocus(self):
		return any(item.hasFocus() or item.childHasFocus() for item in self.childPanels)

	def siblingHasFocus(self):
		return self.parent.childHasFocus()

	def mousePressEvent(self, mouseEvent: QGraphicsSceneMouseEvent):
		if isLocked():
			mouseEvent.ignore()
			return
		self.hideTimer.stop()
		if mouseEvent.buttons() == Qt.LeftButton | Qt.RightButton:
			mouseEvent.setButtons(Qt.LeftButton)
			mouseEvent.setButton(Qt.LeftButton)
			return self.mousePressEvent(mouseEvent)
		elif mouseEvent.button() == Qt.RightButton and mouseEvent.buttons() ^ Qt.RightButton:
			mouseEvent.accept()
			return super(Panel, self).mousePressEvent(mouseEvent)
		elif mouseEvent.button() == Qt.MouseButton.LeftButton:
			if (self.scene().focusItem() is self.apparentParent
			    or self.parent is self.scene().base
			    or self.hasFocus()
			    or self.siblingHasFocus()) and self.canFocus:
				if bool(mouseEvent.modifiers() & Qt.KeyboardModifier.ShiftModifier):
					self.setSelected(not self.isSelected())
				else:
					self.scene().clearSelection()
					self.setSelected(True)
				mouseEvent.accept()
				self.setFocus(Qt.FocusReason.MouseFocusReason)
				self.stackOnTop(recursive=True)
				self.startingParent = self.parent
				if self.maxRect is None:
					self.maxRect = self.rect().size()
			else:
				mouseEvent.ignore()

	@property
	def canFocus(self) -> bool:
		parentIsFrozen = isinstance(self.parent, Panel) and self.parent.frozen
		return bool(int((self.flags() & QGraphicsItem.ItemIsFocusable).value)) and not parentIsFrozen

	def hold(self):
		self.setFlag(QGraphicsItem.ItemIsMovable, False)
		self.__hold = True

	def release(self):
		self.setFlag(QGraphicsItem.ItemIsMovable, True)
		self.__hold = False

	def mouseMoveEvent(self, mouseEvent: QGraphicsSceneMouseEvent):
		if self.__hold:
			return
		filledParent = self.rect().size().toSize() == self.parent.rect().size().toSize()
		if (filledParent or self.parent.hasFocus()) and isinstance(self.parent, (QGraphicsItemGroup, Panel)):
			mouseEvent.ignore()
			self.parent.mouseMoveEvent(mouseEvent)
		if not self.movable and isinstance(self.parent, Panel) and self.parent.movable and self.parent.childHasFocus() and self.parent is not self.scene():
			mouseEvent.ignore()
			self.parent.mouseMoveEvent(mouseEvent)
			self.parent.setFocus(Qt.FocusReason.MouseFocusReason)
		else:
			if hasattr(self.parent, 'childIsMoving'):
				self.parent.childIsMoving = True
			return super(Panel, self).mouseMoveEvent(mouseEvent)

	def mouseReleaseEvent(self, mouseEvent: QGraphicsSceneMouseEvent) -> None:
		# self.hideTimer.start()
		if wasMoving := getattr(self.parent, 'childIsMoving', False):
			self.parent.childIsMoving = False

			if wasMoving:
				releaseParents = [item for item in self.scene().items(mouseEvent.scenePos())
					if item is not self
					   and not item.isAncestorOf(self)
					   and self.parent is not item
					   and isinstance(item, Panel)
					   and item.onlyAddChildrenOnRelease]

				sorted(releaseParents, key=lambda item: item.zValue(), reverse=True)
				if releaseParents:
					releaseParent = releaseParents[0]
					self.setParentItem(releaseParent)
					self.updateFromGeometry()
		if self.scene().focusItem() is not self:
			self.setFocus(Qt.FocusReason.MouseFocusReason)
		if QApplication.queryKeyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
			pass
		else:
			super().mouseReleaseEvent(mouseEvent)
		self.previousParent = None
		self.maxRect = None
		self.startingParent = self.parent

	def mouseDoubleClickEvent(self, mouseEvent: QGraphicsSceneMouseEvent):
		if isLocked():
			mouseEvent.ignore()
			return
		if not self.parent in [self.scene(), self.scene().base]:
			self._fillParent = not self._fillParent
			if self._fillParent:
				self.fillParent()
			else:
				self.geometry.updateSurface()

	def fillParent(self, setGeometry: bool = False):
		if self.parent is None:
			log.warning('No parent to fill')
			return QRect(0, 0, 0, 0)
		area = self.parent.fillArea(self)
		if area:
			rect = area[0]
			pos = rect.topLeft()
			rect.moveTo(0, 0)
			self.setRect(rect)
			self.setPos(pos)
			if setGeometry:
				self.geometry.setAbsolutePosition(pos)
				self.geometry.setAbsoluteRect(rect)

	def fillArea(self, *exclude) -> List[QRectF]:
		spots = []
		mappedVisibleArea = self.mapFromScene(self.visibleArea(*exclude))
		polygons = mappedVisibleArea.toFillPolygons()
		for spot in polygons:
			rect = spot.boundingRect()
			if rect.width() > 20 and rect.height() > 20:
				spots.append(rect)
		spots.sort(key=lambda x: x.width()*x.height(), reverse=True)
		return spots

	def findNewParent(self, position: QPointF):
		items = self.scene().items(position)
		items = getItemsWithType(items, Panel)
		items = [item for item in items if item is not self and item.acceptDrops()]
		items.sort(key=lambda item: item.zValue(), reverse=True)
		if items:
			return items[0]
		else:
			return None

	def similarEdges(self, other: 'Panel', rect: QRectF = None, singleEdge: LocationFlag = None):
		if singleEdge is None:
			edges = LocationFlag.edges()
		else:
			edges = [singleEdge]

		if rect is None:
			rect = self.rect()

		otherRect = self.parent.mapRectFromScene(other.sceneRect())

		matchedEdges = []
		for edge in edges:
			e = edge.fromRect(rect)
			for oEdge in [i for i in LocationFlag.edges() if i.sharesDirection(edge)]:
				o = oEdge.fromRect(otherRect)
				distance = abs(o - e)
				if distance <= 10:
					eX = Edge(self, edge, e)
					oX = Edge(other, oEdge, o)
					s = SimilarValue(eX, oX, distance)
					matchedEdges.append(s)
		matchedEdges.sort(key=lambda x: x.differance)
		return matchedEdges

	@cached_property
	def marginRect(self) -> QRectF:
		rect = getattr(self, 'contentsRect', self.rect())
		margins = rect.marginsRemoved(self.margins.asQMarginF())
		return margins

	@property
	def sceneMarginRect(self) -> QRectF:
		return self.mapRectToScene(self.marginRect)

	@property
	def margin_path(self) -> QPainterPath:
		path = QPainterPath()
		path.addRect(self.marginRect)
		return path

	@property
	def scene_margin_path(self):
		return self.mapToScene(self.margin_path)

	# def shape(self):
	# 	path = QPainterPath()
	# 	path.addRect(self.rect())
	# 	if self.hasFocus() and self.resizeHandles.isEnabled():
	# 		for handle in self.resizeHandles.childItems():
	# 			path += self.mapFromItem(handle, handle.shape())
	# 	return path.simplified()

	@cached_property
	def _focusedBoundingRect(self) -> QRectF:
		# `clipPath()` asks this item's own `boundingRect()`, which asks for this very property while it is still being made: endless
		# recursion on the first click on a panel (and a resize drag after it gave a 4000 px panel). While it is made, the plain rect answers.
		self._makingFocusedRect = True
		try:
			path = self.clipPath()
			for handle in self.resizeHandles.childItems():
				path += self.mapFromItem(handle, handle.shape())
			return path.boundingRect()
		finally:
			self._makingFocusedRect = False

	def boundingRect(self) -> QRectF:
		if self.hasFocus() and self.resizeHandles.isEnabled() and not self.__dict__.get('_makingFocusedRect'):
			return self._focusedBoundingRect
		return super().boundingRect()

	def grandChildren(self) -> list['Panel']:
		if self._frozen:
			return [self]
		children = [i.grandChildren() for i in self.childPanels]
		# flatten children list
		children = [i for j in children for i in j]
		children.insert(0, self)
		return children

	def visibleArea(self, *exclude: 'Panel') -> QRectF:
		children = self.childPanels
		path = self.sceneShape()
		for child in children:
			if child.hasFocus() or child in exclude or not child.isVisible() or not child.isEnabled():
				continue
			path -= child.sceneShape()
		return path

	def setHighlighted(self, highlighted: bool):
		self._childIsMoving = highlighted

	# section itemChange

	def _handleParentChangeFromPositionChange(self, shape: QPainterPath, area: float):
		siblings = []
		areas = []
		collidingItems = [i for i in self.scene().items(shape) if
		                  i is not self and
		                  isinstance(i, Panel) and
		                  not self.isAncestorOf(i) and
		                  i.acceptsChildren and
		                  not i.onlyAddChildrenOnRelease and
		                  not i._frozen]

		for item in collidingItems:
			itemShape = shape.intersected(item.visibleArea())
			overlap = round(polygon_area(itemShape) / area, 5)
			if item.isUnderMouse():
				overlap *= 1.5
			if overlap:
				siblings.append(item)
				areas.append(overlap)

		collisions = [(item, area) for item, area in zip(siblings, areas) if item.acceptsChildren and area > item.collisionThreshold]
		collisions.sort(key=lambda x: (x[0].zValue(), x[1]), reverse=True)

		if collisions and any([i[1] for i in collisions]):
			p = self.parent
			newParent = collisions[0][0]
			if newParent is not p:
				p.setHighlighted(False)
				p.update()
				newParent.setHighlighted(True)
				self.setParentItem(newParent)
				newParent.update()

	def _handleKeepInFrame(self, area: float, value: QPoint | QPointF):
		intersection = self.parent.shape().intersected(self.shape().translated(*value.toTuple()))
		overlap = prod(intersection.boundingRect().size().toTuple()) / area
		if overlap >= 0.75:
			frame = self.parent.rect()
			maxX = frame.width() - min(self.rect().width(), frame.width())
			maxY = frame.height() - min(self.rect().height(), frame.height())

			x = min(max(value.x(), 0), maxX)
			y = min(max(value.y(), 0), maxY)
			value.setX(x)
			value.setY(y)

	def _handleItemSpecificPositionChange(self, value: QPoint | QPointF) -> Tuple[bool, QPoint | QPointF]:
		return False, value

	def _handlePositionChange(self, value: QPointF | QPoint) -> QPointF | QPoint:
		if isinstance(self, GeometryManaged):
			override, value, = self._geometryManagerPositionChange(value)
			if override:
				return value

		area = polygon_area(self.shape())
		diff = value - self.pos()

		rect = self.rect()
		rect.moveTo(value)

		value = self._handleEdgeSnapping(value, rect)

		translated = self.sceneShape().translated(*diff.toTuple())

		if self.startingParent is not self.parent:
			translated = self.parent.mapFromItem(self.startingParent, translated)

		self._handleParentChangeFromPositionChange(translated, area)

		# else:
		# 	collisions = [i for i in collisions if i[0] is not self.scene().base]
		# 	if collisions:
		#
		#
		# 		# 	# collisionItem = self.mapFromParent(collisions[0].shape()).boundingRect()
		# 		collisionItem = collisions[0][0].shape().boundingRect()
		# 		# if self.startingParent is not self.parent:
		#
		# 			# collisionItem = collisions[0][0].mapRectToScene(collisionItem)
		# 		# collisionItem = collisions[0][0].mapToScene(collisionItem).boundingRect()
		#
		#
		# 		# innerRect = QRectF(collisionItem)
		# 		panel = collisions.pop(0)
		# 		# n = 20
		# 		# innerRect.adjust(n, n, -n, -n)
		# 		# if innerRect.contains(value):
		# 		# 	# panel.resizeHandles.show()
		# 		# 	collisions = False
		# 		# 	self.setParentItem(panel)
		# 		# 	break
		#
		# 		x, y = value.x(), value.y()
		#
		# 		shape = shape.boundingRect()
		#
		# 		f = [abs(collisionItem.top() - shape.center().y()), abs(collisionItem.bottom() - shape.center().y()), abs(collisionItem.left() - shape.center().x()), abs(collisionItem.right() - shape.center().x())]
		# 		closestEdge = min(f)
		# 		if closestEdge == abs(collisionItem.top() - shape.center().y()):
		# 			y = collisionItem.top() - shape.height()
		# 			if y < 0:
		# 				y = collisionItem.bottom()
		# 		elif closestEdge == abs(collisionItem.bottom() - shape.center().y()):
		# 			y = collisionItem.bottom()
		# 			if y + shape.height() > self.parent.containingRect.height():
		# 				y = collisionItem.top() - shape.height()
		# 		elif closestEdge == abs(collisionItem.left() - shape.center().x()):
		# 			x = collisionItem.left() - shape.width()
		# 			if x < 0:
		# 				x = collisionItem.right()
		# 		elif closestEdge == abs(collisionItem.right() - shape.center().x()):
		# 			x = collisionItem.right()
		# 		value = QPointF(x, y)
		# else:
		#
		# 	self.indicator.colors = Qt.green
		# 	if self.parentItem() is not self.scene().base:
		# 		self.setParentItem(self.scene().base)

		if self.startingParent is not None and self.startingParent is not self.parent:
			destination = self.parent
			start = self.startingParent
			value = destination.mapFromItem(start, value)

		if self._keepInFrame:
			self._handleKeepInFrame(area, value)

		self._geometry.setPos(value)
		return value

	def _handleEdgeSnapping(self, value, rect):
		similarEdges = [item for sublist in [self.similarEdges(n, rect=rect) for n in self.neighbors] for item in sublist]
		for s in similarEdges:
			loc = s.value.location
			oLoc = s.otherValue.location
			snapValue = s.otherValue.pix
			if loc.isRight:
				rect.moveRight(snapValue)
			elif loc.isLeft:
				rect.moveLeft(snapValue)
			elif loc.isTop:
				rect.moveTop(snapValue)
			elif loc.isBottom:
				rect.moveBottom(snapValue)
		if similarEdges:
			value = rect.topLeft()
		return value

	def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value: Any) -> Any:
		if change == QGraphicsItem.ItemSceneChange:
			if value is None and (condition := self.__dict__.get('_whenCondition')) is not None:
				condition.detach()
			if value is None and (condition := self.__dict__.get('_stickyCondition')) is not None:
				condition.detach()
		elif change == QGraphicsItem.ItemSceneHasChanged:
			clearCacheAttr(value, 'panels')
			if (register := getattr(self, '_registerGlass', None)) is not None:
				register()  # a container has no glass of its own
			if value is not None and (condition := self.__dict__.get('_whenCondition')) is not None:
				condition.attach()
			if value is not None and (condition := self.__dict__.get('_stickyCondition')) is not None:
				condition.attach()

		elif change == QGraphicsItem.ItemPositionChange:
			if QApplication.mouseButtons() & Qt.LeftButton and self.isSelected() and not self.focusProxy():
				value = self._handlePositionChange(value)

		# section Child Added
		elif change == QGraphicsItem.ItemChildAddedChange:
			# Whenever a Panel is added
			if (resizedFunc := getattr(value, 'parentResized', None)) is not None:
				self.signals.resized.connect(resizedFunc)
				if isinstance(value, Panel):
					clearCacheAttr(self, 'childPanels')
					self.signals.childAdded.emit()

			# Whenever Handles are added
			elif isinstance(value, HandleGroup):
				clearCacheAttr(self, 'allHandles')
			elif isinstance(value, Handle):
				self.signals.resized.connect(value.updatePosition)

		# section Child Removed
		elif change == QGraphicsItem.ItemChildRemovedChange:
			# Removing Panel
			if (resizedFunc := getattr(value, 'parentResized', None)) is not None:
				disconnectSignal(self.signals.resized, resizedFunc)
				if isinstance(value, Panel):
					clearCacheAttr(self, 'childPanels')
					self.signals.childRemoved.emit()

			# Removing Handle
			elif isinstance(value, HandleGroup):
				clearCacheAttr(self, 'allHandles')
				disconnectSignal(self.signals.resized, value.updatePosition)
				disconnectSignal(value.signals.action, self.updateFromGeometry)
			elif isinstance(value, Handle):
				disconnectSignal(self.signals.resized, value.updatePosition)

		# section Parent Changed
		elif change == QGraphicsItem.ItemParentChange:
			clearCacheAttr(self, 'localGroup', 'parentLocalGroup')
			if value != self.parent and None not in (value, self.previousParent):
				if self.geometry.size.relative and value is not None:
					g = self.geometry.absoluteSize()/value.geometry.absoluteSize()
					self.geometry.setRelativeSize(g)
				self.previousParent = self.parent
			self.parent = value

		elif change == QGraphicsItem.ItemParentHasChanged:
			if hasattr(self.previousParent, 'childIsMoving'):
				self.previousParent.childIsMoving = False
			self.parent = value
			self.stackOnTop()

			if hasattr(value, 'childIsMoving') and QApplication.mouseButtons() & Qt.LeftButton:
				value.childIsMoving = True

			if value is not None:
				self.signals.parentChanged.emit()

		return super(Panel, self).itemChange(change, value)

	@property
	def parent(self) -> Union['Panel', 'LevityScene']:
		if (parent := getattr(self, '_parent', None)) is None:
			parent = self.parentItem() or self.scene()
			self._parent = parent
		return parent

	@parent.setter
	def parent(self, value: Union['Panel', 'LevityScene']):
		if getattr(self, '_parent', None) is not value:
			self._parent = value
			clearCacheAttr(self, 'nonStackParent')

	@property
	def apparentParent(self) -> 'Panel':
		p = self.parentItem()
		while p is not None and isinstance(p, NonInteractivePanel):
			p = p.parentItem()
		return p

	def updateFromGeometry(self):
		self.setRect(self.geometry.absoluteRect())
		self.setPos(self.geometry.absolutePosition().asQPointF())

	def setGeometry(self, rect: Optional[QRectF], position: Optional[QPointF]):
		if rect is not None:
			self.geometry.setAbsoluteRect(rect)
			if self.geometry.size.snapping or self.geometry.size.relative:
				rect = self.geometry.absoluteRect()
			self.setRect(rect)
		if position is not None:
			self.geometry.setAbsolutePosition(position)
			if self.geometry.position.snapping or self.geometry.position.relative:
				position = self.geometry.absolutePosition()
			self.setPos(position)

	@overload
	def setRect(self, pos: 'Position', size: 'Size'): ...

	@overload
	def setRect(self, args: tuple[Numeric, Numeric, Numeric, Numeric]): ...

	def setRect(self, rect: QRectF | QRect) -> bool:
		emit = self.rect().size() != rect.size()
		super(Panel, self).setRect(rect)
		if emit and self._viewMode == 'angled':
			self._placeView()
		if emit:
			clearCacheAttr(self, 'marginRect', '_focusedBoundingRect', 'marginRect')
			if attr_groups := self.attrGroups:
				with self.action_pool:
					self.signals.resized.emit(rect)
			else:
				self.signals.resized.emit(rect)
		return True

	def updateRect(self, parentRect: QRectF = None):
		self.setRect(self.geometry.absoluteRect())

	# -- the angled view --

	def viewCamera(self):
		"""The camera of `view: angled`, or None for a flat view."""
		if self._viewMode != 'angled':
			return None
		from LevityDash.lib.ui.frontends.PySide.Modules import angled
		rect = self.rect()
		return angled.camera(rect.width(), rect.height(), 10.0 if self._viewTurn is None else self._viewTurn, margin=VIEW_MARGIN)

	def _placeView(self):
		"""Turn this item and everything in it with the camera, or set it flat again."""
		from LevityDash.lib.ui.frontends.PySide.Modules import angled
		camera = self.viewCamera()
		turn = QTransform() if camera is None else angled.turnTransform(camera, self.rect().height())
		if turn == self.transform():
			return
		self.setTransform(turn)
		pending = list(self.childItems())
		while pending:      # the borders draw their sides (or stop): their bounds and pictures change
			item = pending.pop()
			pending.extend(item.childItems())
			if isinstance(item, Border):
				item.prepareGeometryChange()
				item.update()

	@StateProperty(key='view', default=None, allowNone=True, after=_placeView)
	def view(self) -> str | None:
		"""`flat`, or `angled`: this item and everything in it seen from one side, ceramic tiles and wells showing their thickness."""
		return self._viewMode

	@view.setter
	def view(self, value: str):
		if value is None:
			self._viewMode = None
			return
		text = str(value).strip().lower()
		if text not in ('flat', 'angled'):
			log.error(f'view is flat or angled, not {value!r}. Using flat.')
			text = 'flat'
		self._viewMode = text

	@StateProperty(key='turn', default=None, allowNone=True, after=_placeView)
	def turn(self) -> float | None:
		"""The angled view's degrees to one side, -35 to 35 (10 if left out); positive shows the left and lower sides."""
		return self._viewTurn

	@turn.setter
	def turn(self, value: float):
		self._viewTurn = None if value is None else min(35.0, max(-35.0, float(value)))

	def setMovable(self, value: bool = None):
		if value is None:
			value = not self.movable
		self.movable = value

	@StateProperty(default=True, allowNone=False)
	def movable(self) -> bool:
		return bool(self.flags() & QGraphicsItem.ItemIsMovable)

	@movable.setter
	def movable(self, value: bool):
		self.setFlag(QGraphicsItem.ItemIsMovable, boolFilter(value))

	@movable.condition
	def movable(self) -> bool:
		return not getattr(self.parent, 'frozen', False)

	@movable.condition
	def movable(self) -> bool:
		return not self.frozen or not self.locked

	@movable.condition(method='get')
	def movable(self) -> bool:
		return not getattr(self.parent, 'placesChildren', False)

	def setResizable(self, value: bool = None):
		if value is None:
			value = not self.resizable
		self.resizable = value

	@StateProperty(default=True)
	def resizable(self) -> bool:
		return self.resizeHandles.isEnabled()

	@resizable.setter
	def resizable(self, value):
		self.resizeHandles.setEnabled(boolFilter(value))

	@resizable.condition
	def resizable(self) -> bool:
		return not getattr(self.parent, 'frozen', False)

	@resizable.condition
	def resizable(self) -> bool:
		return not self.frozen or not self.locked

	@resizable.condition(method='get')
	def resizable(self) -> bool:
		return not getattr(self.parent, 'placesChildren', False)

	def setClipping(self, value: bool = None):
		if value is None:
			value = not self.clipping
		self.clipping = value

	@property
	def clipping(self) -> bool:
		return bool(self.flags() & QGraphicsItem.ItemClipsChildrenToShape)

	@clipping.setter
	def clipping(self, value: bool):
		self.setFlag(QGraphicsItem.ItemClipsChildrenToShape, boolFilter(value))

	def setKeepInFrame(self, value: bool = None):
		if value is None:
			value = not self._keepInFrame
		self._keepInFrame = value

	@property
	def keepInFrame(self) -> bool:
		return self._keepInFrame

	@keepInFrame.setter
	def keepInFrame(self, value: bool):
		self._keepInFrame = value
		self.updateFromGeometry()

	def sceneShape(self):
		# for panel in self.childPanels:
		# 	shape = shape.subtracted(panel.mappedShape())
		return self.mapToScene(self.shape())

	def sceneRect(self):
		return self.mapRectToScene(self.rect())

	def sceneShapePunched(self):
		return self.sceneShape() - self.childrenShape()

	def childrenShape(self):
		path = QPainterPath()
		for panel in self.childPanels:
			path += panel.sceneShape()
		return path

	def mappedShape(self) -> QPainterPath:
		return self.mapToParent(self.shape())

	def shouldShowGrid(self) -> bool:
		return any([self.isSelected(), *[panel.hasFocus() for panel in self.childPanels]]) and self.childPanels

	@property
	def isEmpty(self):
		return all(childPanel.isEmpty for childPanel in self.childPanels)

	def _isShaped(self) -> bool:
		"""A card that is a ceramic tile or a well draws itself, so an empty one is not marked as waiting for items."""
		border = getattr(self, '_border', None)
		if not isinstance(border, Border) or not border.isVisible():
			return False
		from LevityDash.lib.ui.raised import Ceramic
		return border._sunken() or (border._raised() and isinstance(border.raised, Ceramic))

	# section paint
	def setPen(self, *args):
		# A plain panel's own outline/fill is cached for the canvas walk; any setter call asks for it again.
		self.__dict__['_blankOwn'] = None
		return super().setPen(*args)

	def setBrush(self, *args):
		self.__dict__['_blankOwn'] = None
		return super().setBrush(*args)

	def _blankOwnPaint(self) -> bool:
		"""True when the item's own pen and brush paint nothing (a transparent outline, no fill)."""
		blank = self.__dict__.get('_blankOwn')
		if blank is None:
			pen = QAbstractGraphicsShapeItem.pen(self)
			brush = QAbstractGraphicsShapeItem.brush(self)
			penBlank = pen.style() == Qt.PenStyle.NoPen or (pen.brush().style() == Qt.BrushStyle.SolidPattern and pen.color().alpha() == 0)
			style = brush.style()
			brushBlank = style == Qt.BrushStyle.NoBrush or (style == Qt.BrushStyle.SolidPattern and brush.color().alpha() == 0)
			blank = self.__dict__['_blankOwn'] = penBlank and brushBlank
		return blank

	def _canvasPaintEmpty(self) -> bool:
		"""True when `Panel.paint` and the item's selection/placeholder outline would draw nothing: the canvas walk
		skips this item's whole walk step (a plain label, stack or panel with children draws nothing of its own)."""
		if type(self).paint is not Panel.paint:
			return False
		if self.isSelected() or self.childIsMoving or (self.isEmpty and not self._isShaped()):
			return False
		return self._blankOwnPaint()

	def paint(self, painter, option, widget):
		# if debug:
		# 	pen = painter.pen()
		# 	brush = painter.brush()
		# 	painter.setPen(self.debugPen)
		# 	painter.setBrush(self.debugColor)
		# 	painter.drawRect(self.rect())
		# 	painter.setPen(pen)
		# 	painter.setBrush(brush)
		if self.isSelected() or self.childIsMoving or (self.isEmpty and not self._isShaped()):
			painter.setPen(selectionPen)
			painter.setBrush(Qt.NoBrush)
			painter.drawRect(self.rect())
			return
		# A plain panel/label with no outline and a transparent fill draws nothing: skip `_nativePaint`'s item setup and path.
		if self._blankOwnPaint():
			return
		super().paint(painter, option, widget)

	@cached_property
	def sharedFontSize(self):
		raise DeprecationWarning('sharedFontSize is deprecated')
		labels = [x for x in self.childPanels if hasattr(x, 'text')]
		return min([x.fontSize for x in labels])

	@Slot(QPointF, QSizeF, QRectF)
	def parentResized(self, arg: Union[QPointF, QSizeF, QRectF]):
		if isinstance(arg, (QRect, QRectF, QSize, QSizeF)):
			pool = self._action_pool
			if pool.can_execute:
				self.geometry.updateSurface(arg)
			else:
				pool.add(self.geometry.updateSurface, caller=type(self).parentResized, args=(arg))

	@property
	def containingRect(self):
		return self.rect()

	@property
	def globalTransform(self):
		return self.scene().views()[0].viewportTransform()

	@property
	def pix(self) -> QPixmap:
		pix = QPixmap(self.containingRect.size().toSize())
		pix.fill(Qt.transparent)
		painter = QPainter(pix)
		pix.initPainter(painter)
		painter.setRenderHint(QPainter.Antialiasing)
		opt = QStyleOptionGraphicsItem()
		self.paint(painter, opt, None)
		for child in self.childItems():
			child.paint(painter, opt, None)
		return pix

	def recursivePaint(self, painter: QPainter):
		t = QTransform.fromTranslate(*self.scenePos().toPoint().toTuple())
		painter.setTransform(t)
		self.paint(painter, QStyleOptionGraphicsItem(), None)
		for child in self.childItems():
			if hasattr(child, 'collapse'):
				continue
			if hasattr(child, 'recursivePaint'):
				child.recursivePaint(painter)
			else:
				child.paint(painter, QStyleOptionGraphicsItem(), None)

	def height(self):
		return self.rect().height()

	def width(self):
		return self.rect().width()

	@StateProperty(default=False)
	def locked(self) -> bool:
		return self._locked

	@locked.setter
	def locked(self, value):
		if value != self._locked:
			self.setFlag(QGraphicsItem.ItemIsMovable, not value)
			self.setFlag(QGraphicsItem.ItemStopsClickFocusPropagation, not value)
			for handle in self.allHandles:
				if not value and self.isSelected():
					handle.setVisible(not value)
				handle.setEnabled(not value)
				handle.update()
		self._locked = value
		self.update()

	@locked.condition
	def locked(self) -> bool:
		return not getattr(self.parent, 'frozen', False)

	@locked.condition(method='get')
	def locked(self) -> bool:
		return not getattr(self.parent, 'placesChildren', False)

	def setLocked(self, value: bool = None):
		if value is None:
			value = not self._locked
		self.locked = value

	_occludesStars: bool | None = None
	#: What an item does about stars in a sky background when it does not say (a moon blocks them, anything else lets them show).
	occludesStarsDefault = False

	@StateProperty(key='occludes-stars', default=None, allowNone=True)
	def occludesStars(self) -> bool | None:
		"""Stars in a `background: {sky: true, stars: true}` are not drawn behind this item. Unset, an item lets them show (a `moon` blocks them)."""
		return self._occludesStars

	@occludesStars.setter
	def occludesStars(self, value: bool | None):
		self._occludesStars = value
		if scene := self.scene():
			scene.refreshBackdrop()

	def blocksStars(self) -> bool:
		return self.occludesStarsDefault if self._occludesStars is None else bool(self._occludesStars)

	def starOcclusion(self) -> QPainterPath:
		"""The area of the scene this item hides stars behind (default: its whole box)."""
		path = QPainterPath()
		path.addRect(self.sceneBoundingRect())
		return path

	@StateProperty(default=False)
	def frozen(self) -> bool:
		return self._frozen

	@frozen.setter
	def frozen(self, value: bool):
		self.freeze(value)

	def freeze(self, value: bool = None):
		if self._frozen == value:
			return
		if value is None:
			value = not self._frozen
		self._frozen = value
		for child in self.childPanels:
			child.setLocked(value)
		# self.setHandlesChildEvents(value)
		# self.setFiltersChildEvents(value)
		self.setFlag(QGraphicsItem.ItemStopsClickFocusPropagation, value)
		self.setFlag(QGraphicsItem.ItemStopsFocusHandling, value)
		# self.setHandlesChildEvents(value)
		self.setAcceptDrops(not value)

	@cached_property
	def childPanels(self) -> List['Panel']:
		items = [child for child in self.childItems() if isinstance(child, Panel)]
		items.sort(key=lambda x: (x.pos().y(), x.pos().x()))
		return items

	@property
	def hasChildren(self) -> bool:
		return len(self.items) > 0 and getattr(self, 'includeChildrenInState', True)

	def _save(self, path: Path = None, fileName: str = None):
		raise log.warning('Single panel save not implemented')

	def _saveAs(self):
		path = userConfig.userPath.joinpath('saves', 'panels')

		path = path.joinpath(self.__class__.__name__)
		dialog = QFileDialog(self.parentWidget(), 'Save Dashboard As...', str(path))
		dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
		dialog.setNameFilter("Dashboard Files (*.levity)")
		dialog.setViewMode(QFileDialog.ViewMode.Detail)
		if dialog.exec_():
			fileName = Path(dialog.selectedFiles()[0])
			path = fileName.parent
			fileName = dialog.selectedFiles()[0].split('/')[-1]
			self._save(path, fileName)

	def save(self):
		if self.filePath is not None:
			self._save(*self.filePath.asTuple)
		else:
			self._saveAs()

	def delete(self):
		if (slots := self.__dict__.get('_numberSlots')) is not None:
			slots.releaseAll()
		# Nothing here may drop the last reference to a child directly: a
		# Python-owned item is deleted the instant it does, and delete() runs
		# from paint-driven work (a display rebuilding itself) as well as from
		# menus. `dispose` takes each item out of the scene now and frees it on
		# the next event-loop turn - see itemLifetime.
		for item in self.childItems():
			if hasattr(item, 'delete'):
				item.delete()
			else:
				itemLifetime.dispose(item)
		itemLifetime.dispose(self)

	def wheelEvent(self, event) -> None:
		if self.acceptsWheelEvents:
			event.accept()
		else:
			event.ignore()
		super(Panel, self).wheelEvent(event)

	def editMargins(self, toggle: bool = True):
		self.parent.clearFocus()
		self.parent.parent.clearFocus()

		self.marginHandles.scene().clearFocus()
		self.marginHandles.setEnabled(True)
		self.marginHandles.show()
		self.marginHandles.updatePosition(self.marginRect)
		self.marginHandles.setFocus()

	def clear(self):
		# `dispose`, not `removeItem`: the child is dropped by this method's
		# caller, and a Python-owned item must not be freed while a paint may
		# still be walking the scene (see itemLifetime).
		for item in list(self.childPanels):
			itemLifetime.dispose(item)


class NonInteractivePanel(Panel):

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		self.setFlag(self.GraphicsItemFlag.ItemIsMovable, False)
		self.setFlag(self.GraphicsItemFlag.ItemIsSelectable, False)
		self.setFlag(self.GraphicsItemFlag.ItemIsFocusable, False)
		self.setAcceptedMouseButtons(Qt.NoButton)
		self.setAcceptDrops(False)
		self.setHandlesChildEvents(False)
		self.setFiltersChildEvents(False)
		self.setAcceptTouchEvents(False)
		self.setFlag(self.GraphicsItemFlag.ItemHasNoContents)

	def mousePressEvent(self, mouseEvent: QGraphicsSceneMouseEvent):
		mouseEvent.ignore()
		return

	def mouseMoveEvent(self, mouseEvent: QGraphicsSceneMouseEvent):
		mouseEvent.ignore()
		return

	def mouseReleaseEvent(self, mouseEvent):
		mouseEvent.ignore()
		return


class PanelFromFile:

	def __new__(cls, parent: Panel, filePath: Path, position: QPointF = None):
		raise NotImplementedError


__all__ = ['Panel', 'NonInteractivePanel', 'PanelFromFile', 'Border']
