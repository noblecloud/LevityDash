
from PySide6.QtCore import QLineF, QObject, QPoint, QPointF, QRectF, QTimer, Signal, Slot
from PySide6.QtGui import QBrush, QColor, QFont, QFontInfo, QFontMetricsF, QPainter, QPainterPath, QPainterPathStroker, QPen, Qt, QTransform, QGradient
from PySide6.QtSvgWidgets import QGraphicsSvgItem
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem
from datetime import datetime, timedelta
from dateutil.parser import parser
from enum import Enum
from functools import cached_property, lru_cache
from rich.repr import rich_repr
from typing import Any, Callable, List, Optional, TYPE_CHECKING, Union, get_type_hints, Set

import re
from weakref import WeakSet
import unitcorn as wu
from LevityDash.lib.plugins import Container
from LevityDash.lib.plugins.observation import TimeHash
from LevityDash.lib.ui import Color
from LevityDash.lib.ui.colors import theme
from LevityDash.lib.ui.Geometry import Alignment, AlignmentFlag, Geometry, getDPI, Size
from LevityDash.lib.ui.Groups import SizeGroupItem
from LevityDash.lib.ui import numberalign
from LevityDash.lib.ui.fill_gradient import Fade
from LevityDash.lib.ui.follow import ValueFollower
from LevityDash.lib.ui.fonts import defaultFont, FontWeight, getFontFamily
from LevityDash.lib.ui.frontends.PySide.utils import addCrosshair, addRect, colorPalette, DebugPaint, addPath, move_shape_into_rect, rect_to_shape, add_corner_at_point
from LevityDash.lib.ui.frontends.PySide import itemLifetime
from LevityDash.lib.ui.frontends.PySide.texteffect import timed as _timed
from LevityDash.lib.ui.icons import fa as FontAwesome, Icon, placeholderIcon
from LevityDash.lib.utils.shared import _Panel, ActionPool, ClosestMatchEnumMeta, defer, now, TextFilter, block_pools
from LevityDash.lib.log import debug as DEBUG
from LevityDash.lib.ui.frontends.PySide.Modules.Displays.curvetext import WarpSpec, arcFit, warp_path

from LevityDash.lib.ui import UILogger as log
log = log.getChild(__name__)
_MISSING = object()

if TYPE_CHECKING:
	from LevityDash.lib.ui.frontends.PySide.app import LevityScene
	from LevityDash.lib.ui.frontends.PySide.Modules.Panel import SizeGroup


class TextItemSignals(QObject):
	changed = Signal()
	transformed = Signal(QTransform)


class ScaleType(str, Enum, metaclass=ClosestMatchEnumMeta):
	fill = 'fill'
	auto = 'auto'
	font = 'font'
	string = 'string'


@DebugPaint
@rich_repr
class Text(QGraphicsPathItem):

	_format_value_func: Callable[[Any], str] = None

	_value: Container
	_parent: _Panel
	_textRect: QRectF = None

	__alignment: Alignment
	__modifier: Optional[dict]
	__defaultText = '-'

	_defaultIconFromParent: Icon | None
	_defaultTextFromParent: str | None

	scaleSelection = min
	minimumDisplayHeight = wu.Length.Millimeter(10)
	baseLabelRelativeHeight = 0.3

	_fixedFontSize: int | float = 0
	_scaleType: ScaleType = ScaleType.auto
	_height: Size.Height | None = None
	_relativeTo: Geometry | None = None
	_height_px_cache: Optional[int] = None
	_color: Color = Color.text
	_value: Container | str | int | float | datetime | timedelta | Icon | None = None

	_valueAccessor: Callable[[], Any] | None = None
	_textAccessor: Callable[[], str] | None = None
	_fontAccessor: Callable[[], QFont] | None = None

	_defaultIcon: Optional[Icon] = None
	_defaultText: Optional[str] = None

	enabledFilters: List[TextFilter]
	__enabledFilters: List[TextFilter]

	surface: Optional[QGraphicsItem]

	@cached_property
	def surface(self) -> QGraphicsItem:
		surface_type = get_type_hints(type(self)).get('surface', None)
		parent_item = self.parentItem()
		try:
			surface_type = surface_type.__args__
		except AttributeError:
			pass
		while parent_item is not None and not isinstance(parent_item, surface_type):
			parent_item = parent_item.parentItem()
		return parent_item

	@property
	def action_pool(self) -> ActionPool:
		try:
			return self.parent.action_pool
		except AttributeError:
			pass
		try:
			return self.surface.action_pool
		except AttributeError:
			pass

	if TYPE_CHECKING:
		from LevityDash.lib.ui.frontends.PySide.app import LevityScene
		def scene(self) -> LevityScene: ...

	# Section init
	def __init__(self, parent: _Panel,
		value: Optional[Any] = None,
		alignment: Union[Alignment, AlignmentFlag] = None,
		font: Union[QFont, str] = None,
		filters: Optional[List[str]] = None,
		modifier: Optional[dict] = None,
		color: QColor = None,
		**kwargs
	):
		self._font = None
		self.__enabledFilters = []
		self.__modifier = modifier or {}

		super(Text, self).__init__(parent=None)
		self.setPen(QPen(Qt.NoPen))
		# Glyph outlines are filled (and, with `font-axes: {corner}`, stroked with a wide round pen) by Qt's raster
		# engine on every repaint that touches them: on the wall display that was most of each frame. Cached at device
		# resolution, a repaint caused by something else is a blit; setPath/setPen/setBrush all drop the cache.
		from LevityDash.lib.ui.frontends.PySide.utils import cacheItem
		cacheItem(self)
		self.signals = TextItemSignals()

		self.signals.transformed.connect(self.__transformSlot)

		self._parent = parent
		if isinstance(parent, QGraphicsItem):
			self.setParentItem(parent)
		if filters is None:
			filters = list()

		if alignment is None:
			alignment = Alignment(AlignmentFlag.Center)
		elif isinstance(alignment, AlignmentFlag):
			alignment = Alignment(alignment)
		self.__alignment = alignment

		self.setFont(font)
		self.setFillBrush(color)
		self.value = value
		self.setAlignment(alignment)
		self.updateTransform(reason='init')

		for _filter in filters:
			self.setFilter(_filter, True)

		if hasattr(self.parent, 'signals') and hasattr(self.parent.signals, 'resized'):
			self.parent.signals.resized.connect(self.asyncUpdateTransform)

	@property
	def is_loading(self) -> bool:
		try:
			return self.parent.is_loading
		except AttributeError:
			return self.topLevelItem().is_loading

	@property
	def state_is_loading(self) -> bool:
		if self.parent is None:
			return self.is_loading or False
		return self.is_loading or self.parent.state_is_loading

	def __rich_repr__(self):
		yield 'text', self.text
		if (textRect := getattr(self, '_textRect', None)) is not None:
			textRect = self.mapRectToScene(textRect)
			yield 'textRect', textRect
		yield 'limitRect', self.limitRect
		yield 'fontSize', self.font().pointSizeF(), 16.0
		yield 'fontWeight', FontWeight.fromQt(self._font.weight()), FontWeight.Normal
		yield 'font', self.font()
		yield 'transform', (self.transform().m11(), self.transform().m22())

	def setRelativeHeight(self, height: Size.Height, relativeTo: Geometry):
		self._height = height
		self._height_px_cache = None
		self._relativeTo = relativeTo
		self.updateTransform(updatePath=True, updateShared=True, reason='setRelativeHeight')

	def setAbsoluteHeight(self, height: Size.Height):
		self._height = height
		self._relativeTo = None
		self._height_px_cache = None
		self.updateTransform(updatePath=True, updateShared=True, reason='setAbsoluteHeight')

	@property
	def height(self) -> Size.Height | wu.Length | None:
		return self._height

	@property
	def height_px(self) -> float | None:
		if self._height_px_cache is not None:
			return self._height_px_cache
		height: Size.Height = self._height
		match height:
			case None:
				return None
			case Size.Height(absolute=True):
				self._height_px_cache = v = height.value
				return v
			case Size.Height(relative=True):
				if self._relativeTo is None:
					raise ValueError('RelativeTo is not set')
				return height.toAbsolute(self._relativeTo.absoluteHeight)
			case wu.Length():
				dpi = getDPI(self.surface.scene().view.screen())
				value = float(height.inch) * dpi
				self._height_px_cache = value
				return value
			case _:
				return None

	@property
	def minimumFontSize(self) -> float:
		dpi = self.scene().view.physicalDpiX()
		return max(float(self.minimumDisplayHeight.inch*dpi), 5.0)

	@property
	def suggestedFontPixelSize(self) -> float:
		return round(max(self.height_limit, 5), 2)

	@property
	def fixedFontSize(self) -> float | int:
		return self._fixedFontSize

	@fixedFontSize.setter
	def fixedFontSize(self, size: float | int):
		self._fixedFontSize = size or 0.0
		if self._fixedFontSize:
			self._font.setPointSizeF(size)
		else:
			self._font.setPointSizeF(self.suggestedFontPixelSize)

	@property
	def fontSize(self) -> float | int:
		return self.fixedFontSize or self.suggestedFontPixelSize

	@property
	def align(self) -> Alignment:
		return self.__alignment

	@property
	def parent(self) -> _Panel:
		return self._parent

	def setAlignment(self, alignment: Alignment | AlignmentFlag):
		self.alignment = alignment

	def _setAlignment(self, alignment: Alignment):
		self.__alignment = alignment

	@property
	def alignment(self) -> Alignment:
		return self.__alignment

	@alignment.setter
	def alignment(self, value):
		if isinstance(value, AlignmentFlag):
			if value.isVertical:
				self.__alignment.vertical = value.asVertical
			if value.isHorizontal:
				self.__alignment.horizontal = value.asHorizontal
		else:
			if not isinstance(value, Alignment):
				if isinstance(value, AlignmentFlag):
					value = Alignment(value)
				elif isinstance(value, str):
					value = AlignmentFlag[value]
					value = Alignment(value)
				elif isinstance(value, dict):
					value = Alignment(**value)
				else:
					raise TypeError('Alignment must be of type Alignment or AlignmentFlag')
			self.__alignment = value
		self.updateTransform(reason='alignment-set')

	@property
	def enabledFilters(self) -> List[TextFilter]:
		return self.__enabledFilters

	@enabledFilters.setter
	def enabledFilters(self, value: List[TextFilter]):
		self.__enabledFilters = value

	def setFont(self, font: Union[QFont, str], update: bool = True):
		if font is None:
			font = QFont(defaultFont)
		elif isinstance(font, str):
			font = QFont(font)
		elif isinstance(font, QFont):
			font = QFont(font)
		else:
			font = QFont(font)
		self._font = font
		if self._value is not None and update:
			self.updateTransform(reason='setFont')

	def setFixedFontSize(self, size: float | int):
		self.fixedFontSize = size

	@property
	def _font(self):
		return self.__font

	@_font.setter
	def _font(self, value):
		self.__font = value

	def font(self, noIconFont: bool = False) -> QFont:
		font = QFont(self._font)
		# A vector glyph has no icon font: its box is sized from the item's own font.
		font = QFont(icon.font) if (icon := self.icon) is not None and not noIconFont and not getattr(icon, 'isVector', False) else font
		if g := getattr(self, '_sized', False):
			font.setPointSizeF(g.font_size_for(self))
		else:
			font.setPointSize(self.fontSize)
		if self._tabular or self._numberAlign or self._fontAxes is not None:
			self._enableTabular(font)
		if self._fontAxes is not None or self._thermalAxes is not None:
			self._applyAxes(font)
		if self._italic:
			font.setItalic(True)
		# The `corner` stroke widens every glyph by twice its radius into the gap, so the gap is opened by as much.
		tracking = self._tracking + (2 * self._cornerEm() if self._fontAxes is not None else 0.0)
		if tracking:
			# In em, as CSS letter-spacing: the gap grows with the text.
			font.setLetterSpacing(QFont.AbsoluteSpacing, tracking * QFontInfo(font).pixelSize())
		return font

	@staticmethod
	def _enableTabular(font: QFont):
		"""`font-variant-numeric: tabular-nums`. A font without the feature keeps the digits it has; the
		bundled Nunito, Roboto and Roboto Mono already set every digit to one width."""
		try:
			font.setFeature(QFont.Tag('tnum'), 1)
		except (AttributeError, TypeError, ValueError):
			pass

	#: The font axes (`ROND`, `wght`) a thermal goo asks for at its temperature (`TextEffectLayer._thermalApply`), laid over
	#: what `font-axes` set. None: the label's own. It changes the glyph outline itself, so every effect is built from it.
	_thermalAxes: Optional[dict] = None

	def _ownWeight(self) -> Optional[float]:
		"""The weight of the label's font when `font-axes` sets no `wght`: what a thermal weight eases from."""
		try:
			return float(int(self._font.weight()))
		except (AttributeError, TypeError, ValueError):
			return None

	def _axisSettings(self, own: bool = False) -> dict:
		"""What `font-axes` sets for the value now shown: `{tag: setting}` and `corner` (em). `own` leaves out the
		thermal roundness laid over it."""
		try:
			settings = self._fontAxes.resolve(self.value)
		except (AttributeError, TypeError, ValueError):
			settings = {}
		if self._thermalAxes is not None and not own:
			settings = {**settings, **self._thermalAxes}
		return settings

	def _applyAxes(self, font: QFont):
		"""The variable-font axes `font-axes` sets for the value now shown (`lib/ui/font_axes.py`). A static font
		ignores them. Reads the value, never the text, so a fit that measures other strings keeps this shape."""
		settings = self._axisSettings()
		for tag, setting in settings.items():
			if tag == 'corner':
				continue
			try:
				font.setVariableAxis(QFont.Tag(tag), setting)
			except (AttributeError, TypeError, ValueError):
				pass
		self._cornerWeight(font, settings)

	_stemRate: dict = {}
	_cornerLighten: float = 1.3

	def _cornerEm(self) -> float:
		return float(self._axisSettings().get('corner') or 0.0) if self._fontAxes is not None else 0.0

	@classmethod
	def _stemPerWeight(cls, font: QFont) -> float:
		"""How much a stem (em) thickens per unit of the font's `wght` axis, measured on a capital I; 0 for a font
		without the axis. Cached per family."""
		family = font.family()
		if (rate := cls._stemRate.get(family)) is None:
			rate = 0.0
			try:
				probe = QFont(font)
				probe.setPixelSize(200)
				widths = []
				for weight in (300, 700):
					probe.setVariableAxis(QFont.Tag('wght'), weight)
					widths.append(QFontMetricsF(probe).tightBoundingRect('I').width() / 200)
				rate = max(0.0, (widths[1] - widths[0]) / 400)
			except (AttributeError, TypeError, ValueError):
				pass
			cls._stemRate[family] = rate
		return rate

	def _cornerWeight(self, font: QFont, settings: dict):
		"""Make room for the rounding stroke: it fattens every stem by 2 x radius, so the font is lightened by as
		much and the weight `font-axes` asked for is what is drawn."""
		em = settings.get('corner') or 0.0
		weight = settings.get('wght')
		if em <= 0 or weight is None:
			return
		if rate := self._stemPerWeight(font):
			font.setVariableAxis(QFont.Tag('wght'), max(1.0, weight - self._cornerLighten * 2 * em / rate))

	def _applyCorner(self, font: QFont):
		"""`font-axes: {corner}`: round the convex corners of the outlines. The rounding is added to the glyph path
		itself (`_bakeCorner`), once per text change: a wide round pen on the item restroked every glyph outline on
		every repaint, which was most of a frame on the wall display. A font whose boolean fails keeps the pen
		(`_cornerBaked` stays False there)."""
		em = self._cornerEm()
		small_runs = em > 0 and (self._decimalRatio(font) is not None or self.tailRun() is not None)
		self._cornerBake = em if small_runs else 0.0
		width = 0.0 if small_runs else 2 * em * QFontInfo(font).pixelSize()
		if abs(width - self._cornerWidth) > 1e-6:
			self._cornerWidth = width
			self._applyInk()

	def _bakeCorner(self, path: QPainterPath) -> QPainterPath:
		"""The round-join outline of `path` united with it, at the corner width: what the pen drew, as a fill.

		The stroker's outline and the glyphs are added under `WindingFill`, so overlapping contours fill as one
		shape (the same trick `_addRun` uses for the small runs). A path boolean over some fonts is unreliable: when
		the union comes back empty or wild the pen is left to draw it, which is why the pen path still exists.
		"""
		try:
			stroker = QPainterPathStroker()
			stroker.setJoinStyle(Qt.RoundJoin)
			stroker.setCapStyle(Qt.RoundCap)
			stroker.setWidth(self._cornerWidth)
			outline = stroker.createStroke(path)
			if outline.isEmpty():
				raise ValueError('empty outline')
			baked = QPainterPath()
			baked.setFillRule(Qt.WindingFill)
			baked.addPath(path)
			baked.addPath(outline)
			box, plain = baked.boundingRect(), path.boundingRect()
			if not (box.isValid() and box.width() < plain.width() * 4 + 8 and box.height() < plain.height() * 4 + 8):
				raise ValueError(f'union {box} against {plain}')
		except Exception:  # noqa: BLE001 - a font that cannot be united keeps the pen
			self._cornerBaked = False
		else:
			self._cornerBaked = True
			path = baked
		self._applyInk()
		return path

	_cornerWidth: float = 0.0
	_cornerBake: float = 0.0
	#: True while the corner rounding is part of `path()`; the pen is then dropped, and a repaint fills one path.
	_cornerBaked: bool = False

	def _vectorGlyph(self):
		"""The item's icon when it is drawn from path data rather than a font character."""
		icon = self.icon
		return icon if getattr(icon, 'isVector', False) else None

	#: How a vector glyph's roles become colours. `themed` asks the pack (and the theme's override);
	#: `mono` draws every role in one colour; `native` keeps the pack's own per-part colours.
	_glyphColorMode: str = 'themed'

	@property
	def glyphColorMode(self) -> str:
		return self._glyphColorMode

	def setGlyphColorMode(self, value: str):
		mode = str(value or 'themed').strip().lower()
		if mode not in ('themed', 'mono', 'native'):
			mode = 'themed'
		if mode != self._glyphColorMode:
			self._glyphColorMode = mode
			self.updateTransform(reason='glyph-color')

	def _applyVectorParts(self, roles: dict, offset):
		"""Draw the roles that are not `body` as their own items, each with the pack's colour.

		A child item is the cheapest way to fill a second path with a second brush: it inherits
		the text item's transform, so it scales and rotates with the glyph, and it cannot extend
		the item's bounds (the body path already defines the box).
		"""
		for child in self.__dict__.pop('_partItems', ()):
			itemLifetime.dispose(child)
		if not roles or self._glyphColorMode == 'mono':
			return
		icon = self._vectorGlyph()
		if icon is None:
			return
		pack = icon.iconPack
		items = []
		for role, role_path in roles.items():
			colour = pack.roleColor(role)
			if colour is None:
				continue
			child = QGraphicsPathItem(self)
			child.setPath(role_path.translated(offset))
			child.setBrush(QBrush(colour.QColor))
			child.setPen(QPen(Qt.NoPen))
			child.setZValue({'shadow': -0.5, 'edge': 0.1, 'accent': 0.2}.get(role, 0.0))
			items.append(child)
		self._partItems = items

	def _applyAnimatedGlyph(self, glyph, box, offset):
		"""Host the glyph's own animated SVG in a child item and advance its frames.

		Qt renders SMIL `animateTransform` and CSS `@keyframes` itself, so the whole animation
		is a renderer plus a timer: no keyframe data, no second renderer tier. The colour is
		substituted into the file first, because the artwork says `black`.
		"""
		self._stopAnimatedGlyph()
		colour = None
		brush = self._gradientBrush or self._fillBrush
		if brush is not None:
			colour = brush.color().name()
		else:
			pack_colour = glyph.iconPack.roleColor('body')
			colour = pack_colour.QColor.name() if pack_colour is not None else None
		renderer = glyph.renderer(colour)
		if not renderer.isValid():
			log.warning(f'{glyph.iconPack.prefix}:{glyph.name} is not a valid SVG')
			return
		item = QGraphicsSvgItem(self)
		item.setSharedRenderer(renderer)
		width = renderer.defaultSize().width() or box.width()
		item.setScale(box.width() / width)
		item.setPos(offset)
		self._svgItem = item
		if not renderer.animated():
			return
		fps = renderer.framesPerSecond() or 30
		frames = max(2, round(renderer.animationDuration() / 1000.0 * fps))
		self._svgFrame = 0
		# No parent: a QGraphicsPathItem is not a QObject, so the timer is kept by reference below.
		timer = QTimer()
		timer.setInterval(max(16, int(1000.0 / fps)))

		def tick():
			self._svgFrame = (self._svgFrame + 1) % frames
			renderer.setCurrentFrame(self._svgFrame)
			item.update()

		timer.timeout.connect(tick)
		timer.start()
		self._svgTimer = timer

	def _stopAnimatedGlyph(self):
		if (timer := self.__dict__.pop('_svgTimer', None)) is not None:
			timer.stop()
			timer.deleteLater()
		if (item := self.__dict__.pop('_svgItem', None)) is not None:
			itemLifetime.dispose(item)

	def _glyphBox(self, font: QFont) -> QRectF:
		"""Where a vector glyph sits against the baseline: square, a cap height tall, above it."""
		metrics = QFontMetricsF(font)
		side = metrics.capHeight() or metrics.pixelSize() * 0.7
		return QRectF(0.0, -side, side, side)

	def _addRun(self, path: QPainterPath, pos: QPointF, font: QFont, text: str):
		"""`text` in `font` onto `path`. With small runs (decimals, a unit tail) `corner` is not a pen on the whole
		item, which would round every run by the main size's radius and fill the counters of the small digits: each run
		gets the stroke of its own size added to its outline instead (a winding fill makes it a union)."""
		if self._cornerBake <= 0:
			path.addText(pos, font, text)
			return
		run = QPainterPath()
		run.setFillRule(Qt.WindingFill)
		run.addText(pos, font, text)
		stroker = QPainterPathStroker()
		stroker.setJoinStyle(Qt.RoundJoin)
		stroker.setCapStyle(Qt.RoundCap)
		stroker.setWidth(2 * self._cornerBake * QFontInfo(font).pixelSize())
		run.addPath(stroker.createStroke(run))
		path.addPath(run)

	def setFontAxes(self, value):
		self._fontAxes = value
		self.updateTransform(reason='font-axes')

	_fontAxes = None
	_tabular: bool = False
	_italic: bool = False
	_tracking: float = 0.0
	_outline: Optional[dict] = None
	_fillBrush: Optional[QBrush] = None
	_numberAlign: Optional[str] = None
	_decimalScale: Optional[float | tuple[str, float]] = None  # a ratio, or ('px', n) / ('in', n) for an absolute size
	_fitScale: float = 1.0
	_decimalRefit: int = 0
	_decimalAlign: str = 'baseline'
	_numExtentKey: tuple = None
	_numExtent: tuple = (0.0, 0.0)

	def setItalic(self, value: bool):
		self._italic = bool(value)
		self.updateTransform(reason='italic')

	def setTracking(self, value: float):
		self._tracking = float(value or 0)
		self.updateTransform(reason='tracking')

	def setOutline(self, value: Optional[dict]):
		self._outline = value or None
		self._applyInk()

	# -- text-effect (lib/ui/text_effect.py, frontends/PySide/texteffect.py) --

	_textEffect = None
	_effectLayers = ()
	#: `lava-ice` (`lib/ui/lava_ice.py`): the Quick board draws a hot or freezing reading as lava or ice.
	_lavaIce = None
	_lavaIceUp = False   # the board has its lava or ice up: a new value is faded in there, so the text itself does not animate
	_lavaIceLabels = WeakSet()   # every text that has it, so the board need not search the scene

	#: A goo picture is the silhouette: the item stops painting its own glyphs (`_applyInk`) and the picture takes
	#: this ink, so no sharp letter can show beside or through a soft goo edge.
	_gooInk = False
	_orbitHolders = WeakSet()   # the colon's nodules on the Quick board: a card of their own (texteffect `_orbitHolder`)
	_gooTexts = WeakSet()   # every text that ever had one, so the Quick board need not search the scene
	_effectInk = None
	#: The same for a look (`cloud`, `water`...), but only while its picture is up: it is made on a worker, and the
	#: plain letters show until then (`frontends/PySide/lookpicture.py`).
	_lookInk = False
	#: `lava-ice` (`lib/ui/lava_ice.py`): a hot or freezing reading is drawn as lava or ice, by `thermalpicture.py` or the Quick board.
	_lavaIce = None
	_lavaIceUp = False   # the lava or ice is up: a new value is faded in there, so the text itself does not animate
	_lavaIceLabels = WeakSet()   # every text that has it, so the board need not search the scene

	def setTextEffect(self, effect):
		"""Lit looks for the letters (a sun-cast shadow, emboss, bevel, extrude, goo; a tuple stacks them), or `None`."""
		if isinstance(effect, tuple) and not effect:
			effect = None
		self._textEffect = effect
		self._applyTextEffect()

	def _applyTextEffect(self):
		from LevityDash.lib.ui.frontends.PySide.texteffect import TextEffectLayer
		effects = self._textEffect or ()
		if not isinstance(effects, tuple):
			effects = (effects,)
		layers = list(self._effectLayers)
		while len(layers) > len(effects):
			layers.pop().set(None)
		while len(layers) < len(effects):
			layers.append(TextEffectLayer(self))
		self._effectLayers = tuple(layers)
		goo = next((e for e in effects if e.style == 'goo'), None)
		if (goo is not None) != self._gooInk:
			self._gooInk = goo is not None
			if goo is not None:
				self._gooTexts.add(self)
			self._applyInk()
		for layer, effect in zip(layers, effects):
			layer.stack = effects
			layer.set(effect)

	# -- change-animation (lib/ui/value_change.py, frontends/PySide/valuechange.py) --

	_changeSpec = None
	#: True once a dashboard wrote `change-animation:` (even `none`): the theme's `motion.change` then does not apply.
	_changeExplicit = False
	_changeAnimator = None
	_builtText: Optional[str] = None
	_shownTransform: Optional[QTransform] = None
	#: Texts that stand for "no value yet": changing from or to one of them never animates.
	_PLACEHOLDERS = frozenset({'', '-', '\u2013', '\u2014', '...', '\u2026', '?'})

	def setChangeAnimation(self, spec):
		"""How the text moves when the value it shows changes: a `ChangeSpec`, or `None` to replace it at once."""
		self._changeSpec = spec
		self._changeExplicit = True
		if spec is None and (animator := self._changeAnimator) is not None:
			animator.stop()

	def _effectiveChange(self):
		"""The change animation in force: the text's own, or the theme's `motion.change` when the text says nothing."""
		if self._changeSpec is not None or self._changeExplicit:
			return self._changeSpec
		from LevityDash.lib.ui import motion
		return motion.defaultChange()

	def _lookReplacesLetters(self) -> bool:
		"""True when a look (`text-effect: cloud`, `neon`...) draws the letters as a picture.

		Such a picture stays up until the new one is made (`lookpicture.py`); a change animation would instead take
		the picture down and roll plain letters without the look."""
		effects = self._textEffect or ()
		if not isinstance(effects, tuple):
			effects = (effects,)
		return any(effect.isLook and not effect.isOverlay for effect in effects)

	def _changeBefore(self):
		"""The look to animate away from, or `None` when a change now should not animate."""
		from LevityDash.lib.ui.frontends.PySide.valuechange import ChangeAnimator, enabled
		if (animator := self._changeAnimator) is not None and animator.running:
			# a rebuild during a change (a new value, a size group refit): end it first, so the outline and
			# opacity captured are the finished ones
			animator.stop()
		if self._lookReplacesLetters():
			return None
		old = self._builtText
		if self._lavaIceUp or old is None or old in self._PLACEHOLDERS or self.path().isEmpty() or self.scene() is None or not self.isVisible():
			return None
		if not enabled():
			return None
		self._changePending = True  # the effect rebuild that follows may then be made on a worker (`texteffect.rebuild`)
		return ChangeAnimator.capture(self, old, self._shownTransform)

	_changePending = False

	def _changeAfter(self, before, text):
		self._changePending = False
		self._builtText = text if self.icon is None else None
		if before is None or text == before.text or self._builtText is None or text in self._PLACEHOLDERS:
			return
		# started at the end of updateTransform, once the new outline has its final place
		self._pendingChange = (before, text)

	_pendingChange = None

	def _startPendingChange(self):
		pending, self._pendingChange = self._pendingChange, None
		if pending is None:
			return
		spec = self._effectiveChange()
		if spec is None:
			return
		from LevityDash.lib.ui.frontends.PySide.valuechange import ChangeAnimator
		if (animator := self._changeAnimator) is None:
			animator = self._changeAnimator = ChangeAnimator(self)
		animator.start(spec, *pending)

	def _applyInk(self):
		"""Brush and pen from the fill colour and `outline`. With no outline the glyphs are filled and
		there is no pen, as before. Under a goo the item paints nothing: the goo picture draws the letters."""
		brush = self._gradientBrush or self._fillBrush
		if brush is None:
			# A vector pack may name the theme token its glyphs are drawn in (`[pack.colors] body = "$accent"`);
			# a font glyph, and any pack that names nothing, takes the theme's text colour.
			token = None
			if (glyph := self._vectorGlyph()) is not None:
				token = glyph.iconPack.roleToken('body')
			brush = QBrush(Color.role(token).QColor if token else Color.text.QColor)
		if isinstance(self._fillGradient, Fade):
			brush = self._fillGradient.brush(brush)
		outline = self._outline
		if not outline:
			pen = QPen(brush, self._cornerWidth, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin) if self._cornerWidth > 0 and not self._cornerBaked else QPen(Qt.NoPen)
			fill = brush
		else:
			color = outline.get('color')
			pen = QPen(color.QColor if color is not None else brush.color(), float(outline.get('weight', 1.5)))
			# Device pixels: the path is scaled to fit its box, and the line must not scale with it.
			pen.setCosmetic(True)
			pen.setJoinStyle(Qt.RoundJoin)
			fill = brush if outline.get('fill', False) else QBrush(Qt.NoBrush)
		if self._gooInk or self._lookInk:
			self._effectInk = fill.color() if fill.style() != Qt.BrushStyle.NoBrush else pen.color()
			self.setPen(QPen(Qt.NoPen))
			self.setBrush(QBrush(Qt.NoBrush))
		else:
			self._effectInk = None
			self.setPen(pen)
			self.setBrush(fill)
		if any(layer.effect is not None and layer.effect.isLook for layer in self._effectLayers):
			from LevityDash.lib.ui.frontends.PySide import lookpicture
			for layer in self._effectLayers:
				lookpicture.inkChanged(layer)

	def setTabular(self, value: bool):
		self._tabular = bool(value)
		self.updateTransform(reason='tabular')

	def _decimalRatio(self, font: QFont) -> Optional[float]:
		"""The small digits' size as a share of `font`, or None when small decimals are off. An absolute size (`12px`,
		`3mm`) is the em size the digits end up at on screen, so it is divided by the main font's size and by the scale the
		fit last gave the text (the path is built at the font size and scaled to its box afterwards)."""
		spec = self._decimalScale
		if not spec:
			return None
		if not isinstance(spec, tuple):
			return spec
		unit, amount = spec
		if unit == 'px':
			target = amount
		else:
			try:
				dpi = getDPI(self.surface.scene().view.screen())
			except (AttributeError, RuntimeError):
				dpi = 96.0
			target = amount * dpi
		main = QFontInfo(font).pixelSize() * (self._fitScale or 1.0)
		if main <= 0:
			return None
		return min(1.0, max(0.05, target / main))

	def setDecimalScale(self, value: Optional[float | tuple[str, float]]):
		self._decimalScale = value or None
		self.updateTransform(reason='decimal-scale')

	def setDecimalAlign(self, value: str):
		value = str(value or 'baseline').lower()
		self._decimalAlign = {'bottom': 'baseline', 'super': 'top', 'superscript': 'top', 'middle': 'center'}.get(value, value)
		self.updateTransform(reason='decimal-align')

	_DECIMALS = re.compile(r'\.\d+')

	def _decimalRuns(self, string: str, font: QFont) -> Optional[list[tuple[str, QFont, float, bool]]]:
		"""`string` as runs `(text, font, dy, small)` with the fractional digits (and their point) in a smaller font, or
		None when small decimals are off or the string has no fraction. `dy` lifts a run off the baseline
		(Qt y is down, so it is zero or negative): `baseline` keeps it at 0, `top` puts the top of its digits on
		the top of the whole digits' cap height, `center` halfway. The integer part, and any unit or sign after the
		fraction, keep the full size."""
		scale = self._decimalRatio(font)
		if not scale or scale >= 1 or not string:
			return None
		match = self._DECIMALS.search(string)
		if match is None:
			return None
		small = self._tailFont(font, scale)
		if font.letterSpacing():
			# `tracking` is an absolute spacing in the main font's pixels: the smaller digits take their share of it
			small.setLetterSpacing(QFont.AbsoluteSpacing, font.letterSpacing() * scale)
		lift = QFontMetricsF(font).capHeight() - QFontMetricsF(small).capHeight()
		dy = {'top': -lift, 'center': -lift / 2}.get(self._decimalAlign, 0.0)
		runs = [(string[:match.start()], font, 0.0, False), (match.group(), small, dy, True), (string[match.end():], font, 0.0, False)]
		return [run for run in runs if run[0]]

	def _layoutRuns(self, runs: list[tuple[str, QFont, float, bool]]) -> tuple[list[tuple[str, QFont, float, float]], float]:
		"""`runs` as `(text, font, x, dy)` plus the total advance. A mark after the small decimals (a degree sign) is
		placed by ink and not by advance, so 67.7° reads as one number whatever the font's side bearings:
		- clear above the fraction's ink (it ends above the digits' top): it tucks in over the fraction, from the middle of it;
		- anywhere it would touch the digits: it sits just right of the fraction's ink, a small gap off it.
		Either way it never lands on the fraction's ink."""
		placed: list[tuple[str, QFont, float, float]] = []
		x = 0.0
		small_ink: Optional[QRectF] = None
		for text, run_font, dy, small in runs:
			fm = QFontMetricsF(run_font)
			if small_ink is not None and not small:
				ink = self._glyphInk(text, run_font)
				ink.translate(0, dy)
				# only a bare mark (°, %, ′) is placed by ink; a unit word after a space keeps its space
				if self._isMark(text) and ink.height() > 0 and ink.width() > 0:
					gap = QFontInfo(run_font).pixelSize() * 0.04
					# the mark's own left bearing is in `ink.left()`: aim its ink, not its origin
					if ink.bottom() <= small_ink.top() - gap:
						left = small_ink.left() + small_ink.width() * 0.55
					else:
						left = small_ink.right() + gap
					x = left - ink.left()
				small_ink = None
			placed.append((text, run_font, x, dy))
			if small:
				small_ink = self._glyphInk(text, run_font).translated(x, dy)
			x += fm.horizontalAdvance(text)
		return placed, x

	@staticmethod
	def _isMark(text: str) -> bool:
		return bool(text) and not text[0].isspace() and not any(c.isalnum() for c in text)

	@staticmethod
	def _glyphInk(text: str, font: QFont) -> QRectF:
		"""The ink of `text` from its outline. `tightBoundingRect` reports a mark such as the degree sign as reaching the
		baseline, which would hide that it sits clear above the small digits."""
		path = QPainterPath()
		path.addText(QPointF(0, 0), font, text)
		return path.boundingRect()

	def _decimalLayout(self, string: str, font: QFont):
		runs = self._decimalRuns(string, font)
		return None if runs is None else self._layoutRuns(runs)

	def _runPath(self, string: str, font: QFont) -> QPainterPath:
		"""The glyph outlines of `string` with the baseline origin at (0, 0), small decimals applied."""
		path = QPainterPath()
		path.setFillRule(Qt.WindingFill)
		layout = self._decimalLayout(string, font)
		if layout is None:
			self._addRun(path, QPointF(0, 0), font, string)
		else:
			gap = self._cornerBake * QFontInfo(font).pixelSize()  # the stroke widens the main digits into the point
			for n, (text, run_font, x, dy) in enumerate(layout[0]):
				self._addRun(path, QPointF(x + (gap if n else 0.0), dy), run_font, text)
		return path

	def _advance(self, string: str, font: QFont) -> float:
		if not string and self._vectorGlyph() is not None:
			return self._glyphBox(font).width()
		layout = self._decimalLayout(string, font)
		if layout is None:
			return QFontMetricsF(font).horizontalAdvance(string)
		return layout[1]

	def contentAspect(self) -> Optional[float]:
		"""Width over height of the widest text this can show (the format hint), measured as this text draws it.

		Uses the real font: axes, `corner`, tracking. A `fill` text fills its box with the hint's ink, so its shape is the
		hint's ink box; any other scale fits a line of the font, so its shape is the advance over the line height.
		A text effect that grows the ink (goo) adds its outset on every side. None when there is nothing to measure.
		"""
		hint = getattr(self, '_formatHint', None) or self.text
		if not hint:
			return None
		font = self.font()
		if self._fontAxes is not None:
			self._applyCorner(font)
		if self._scaleType is ScaleType.fill and not self.isIcon:
			rect = self._inkRect(hint, font)
			width, height = rect.width(), rect.height()
		else:
			metrics = QFontMetricsF(font)
			width, height = metrics.horizontalAdvance(hint), metrics.height()
		if height <= 0 or width <= 0:
			return None
		grow = 2 * self.inkOutset() * height
		return (width + grow) / (height + grow)

	def inkOutset(self) -> float:
		"""How far a text effect grows the ink past the glyphs, as a share of the text's height (goo `spread`)."""
		effects = self._textEffect or ()
		if not isinstance(effects, tuple):
			effects = (effects,)
		return max((float(e.gooReach) for e in effects if getattr(e, 'style', None) == 'goo'), default=0.0)

	def _inkRect(self, string: str, font: QFont) -> QRectF:
		"""`tightBoundingRect` of `string`, small decimals applied."""
		if not string and self._vectorGlyph() is not None:
			return self._glyphBox(font)
		if self._decimalRuns(string, font) is None:
			return QFontMetricsF(font).tightBoundingRect(string)
		return self._runPath(string, font).boundingRect()

	def _leftBearing(self, string: str, font: QFont) -> float:
		if not string and self._vectorGlyph() is not None:
			return 0.0
		if self._decimalRuns(string, font) is None:
			return QFontMetricsF(font).leftBearing(string[0] if string else ' ')
		return self._runPath(string, font).boundingRect().left()

	def setNumberAlign(self, value: Optional[str]):
		self._numberAlign = value or None
		self.updateTransform(reason='number-align')

	def _numberExtents(self) -> Optional[tuple[float, float]]:
		"""Width of this item's head and tail, over its text and its format hint, in its own font."""
		mode = self._numberAlign
		if not mode or self.icon is not None:
			return None
		text = self.text or ''
		hint = getattr(self, '_formatHint', None) or ''
		if not (numberalign.anchored(text, mode) or numberalign.anchored(hint, mode)):
			# a compass point, a name or a placeholder is not a number: it keeps its plain placement and
			# adds nothing to the column
			return None
		font = self.font()
		run = self.tailRun()
		key = (text, hint, mode, font.key(), run, self._decimalRatio(font), self._decimalAlign)
		if self._numExtentKey != key:
			fm = QFontMetricsF(font)
			head = tail = 0.0
			for string in (text, hint):
				h, t = numberalign.split(string, mode)
				head = max(head, self._advance(h, font))
				tail = max(tail, self._advance(t, font))
			# a unit on the baseline follows the number, so it is part of the tail: the column leaves room for the
			# widest unit and the cut still lines up when the units differ
			tail += self._tailWidth(font, run)[0]
			self._numExtentKey, self._numExtent = key, (head, tail)
		return self._numExtent

	def _columnEdge(self) -> Optional[float]:
		"""The x, in the scene, of the edge this item's column lines up on: the right of its box for Right, the left
		for Left, the middle for Center."""
		# the parent's box and not sceneLimitRect, which maps through this item's own scale and so moves while it fits
		try:
			parent = self.parentItem()
			rect = parent.mapRectToScene(self.parent.marginRect)
		except (AttributeError, RuntimeError):
			return None
		match self.alignment.horizontal:
			case AlignmentFlag.Left:
				return rect.left()
			case AlignmentFlag.Right:
				return rect.right()
			case _:
				return rect.center().x()

	def _numberColumn(self) -> Optional[tuple[float, float]]:
		"""The shared column: the widest head and tail among the members of this item's size group that sit in its
		tier (so, at its font size) and in its column (their boxes line up on the same edge). With no group it is the
		item's own.

		The column is the edge and not the whole group because a dashboard-wide group holds values in many columns:
		sharing one width across all of them pushes a short value in a narrow cell off its edge to make room for the
		widest number elsewhere on the dashboard.
		"""
		own = self._numberExtents()
		if own is None:
			return None
		head, tail = own
		if (group := getattr(self, '_sized', None)) is not None:
			try:
				tier = group.make_size_key(self)
				edge = self._columnEdge()
				for other in tuple(group.items):
					if other is self or getattr(other, '_numberAlign', None) is None:
						continue
					if group.make_size_key(other) != tier or (extent := other._numberExtents()) is None:
						continue
					if edge is not None and (theirs := other._columnEdge()) is not None and abs(theirs - edge) > 0.5:
						continue
					head, tail = max(head, extent[0]), max(tail, extent[1])
			except (AttributeError, RuntimeError):
				pass
		return head, tail

	def setFontFamily(self, family: str, update: bool=True):
		if theme.is_token(family):
			family = getFontFamily(family)
		self._font.setFamily(family)
		if update: self.updateTransform(reason='setFontFamily')

	def setFontWeight(self, weight: int, update: bool=True):
		self._font.setWeight(weight)
		if weight != 50:
			self._font: QFont
		if update: self.updateTransform(reason='setFontWeight')

	def setFontAccessor(self, accessor: Callable):
		self._fontAccessor = accessor

	@property
	def hasDynamicFontFamily(self) -> bool:
		return self._fontAccessor is not type(self)._fontAccessor

	@property
	def limitRect(self) -> QRectF:
		"""
		The limitRect is the area in which the text is allowed to be drawn.
		Typically, this is the parent's marginRect, but it can be overridden.

		Must NOT depend on this item's own transform. mapRectFromItem divides
		by the item's current scale, so reading limitRect while a scale is
		applied distorts it and corrupts the fit (this was the resize/refresh
		regression vs. main). The item is a direct child of its parent, so it
		translates the parent's marginRect by -pos gives it in this item's
		coordinate space at identity scale.
		"""
		rect = self.parent.marginRect
		if (slot := getattr(self, '_boxFractions', None)) is not None:
			x0, y0, x1, y1 = slot
			rect = QRectF(rect.x() + rect.width() * x0, rect.y() + rect.height() * y0,
				rect.width() * (x1 - x0), rect.height() * (y1 - y0))
		rect = rect.translated(-self.pos())
		# `text-height` narrows the band to a fixed height, centred in the box. It lives
		# here, not in updateTransform, so a size group's tier and fit read it too.
		if (height := self.height_px) is not None and 0 < height < rect.height():
			centre = rect.center()
			rect.setHeight(height)
			rect.moveCenter(centre)
		# A goo grows the ink past the letters by its reach (a share of the letters' height) on every side. Fit the
		# letters inside that, so the liquid's edge, not the bare glyph, meets the box: a moon or a rule lined up on
		# the box then lines up on what is seen.
		if (outset := self.inkOutset()) > 0 and rect.height() > 0:
			inset = outset * rect.height() / (1 + 2 * outset)
			rect.adjust(inset, inset, -inset, -inset)
		return rect

	@property
	def sceneLimitRect(self) -> QRectF:
		return self.mapRectToScene(self.limitRect)

	_boxFractions = None

	def setBoxFractions(self, fractions):
		"""Draw into a share of the parent's marginRect, `(x0, y0, x1, y1)` as fractions of it, or None for all of it."""
		if fractions == getattr(self, '_boxFractions', None):
			return
		self._boxFractions = fractions
		self.updateTransform(updatePath=True, updateShared=True, reason='box-fractions')

	@property
	def unmapped_limit_rect(self) -> QRectF:
		return self.parent.marginRect

	@property
	def height_limit(self) -> float:
		return self.limitRect.height()

	@property
	def containingRect(self) -> QRectF:
		return self.mapRectFromItem(self.parent, self.parent.rect())

	@property
	def size_group(self) -> Optional['SizeGroup']:
		return getattr(self, '_sized', None)

	@Slot(QRectF)
	def asyncUpdateTransform(self, rect: QRectF):
		# The parent resized; the group's fit is stale. Invalidate it, then
		# re-apply this item - updateTransform pulls a fresh fit (which recomputes
		# the whole group once). Sibling items re-apply through their own
		# parent-resized connections.
		if (group := self.size_group) is not None:
			group.mark_dirty()
		self.updateTransform(updatePath=True, updateShared=False, reason='asyncUpdateTransform')

	@Slot(QTransform)
	def __transformSlot(self, t: QTransform):
		self.setTransform(t)

	# Section Transform
	@defer(pool_attr='action_pool')
	@_timed('text-update', lambda self: f'{self.text}')
	def updateTransform(self, rect: QRectF = None, updateShared: bool = True, updatePath: bool = True, reason: str = None, *args):
		transform = QTransform()
		self.setTransform(transform)

		if (group := getattr(self, '_sized', None)) and getattr(log, 'wants', lambda *_: False)():
			log.verbose(f'Updating transform for {self.value} with reason: {reason}')

		if updatePath:
			self._update_path(update_others=updateShared)
			self.setTransform(transform)

		limitRect = self.limitRect

		rect = self.currentTextRect()
		self.setTransformOriginPoint(0, 0)
		# thread the one (height-adjusted) limitRect through both helpers so
		# position and scale are computed against the same rect
		x, y = self.getTextPosition(limitRect).toTuple()
		fit = None
		if (group := getattr(self, '_sized', None)) is not None:
			group: 'SizeGroup'
			fit = group.fit_for(self)
			# baseline alignment: share the group's scene-y (computed at identity
			# here, since the transform is reset - same hygiene as limitRect)
			if fit.baseline_y is not None:
				y = self.mapFromScene(QPointF(0, fit.baseline_y)).y()
		transform.translate(x, y)
		if not self._fixedFontSize:
			scale = fit.scale if fit is not None else self.getTextScale(rect, limitRect)
			transform.scale(scale, scale)

		if DEBUG:
			font = self.font()
			if not self.isIcon:
				tool_tip_text = [
					'font:',
					f'  family: {font.family()}',
					f'  size: {font.pointSizeF():.2f}',
					'transform:',
				]
			else:
				tool_tip_text = [
					'font:',
					f'  family: {font.family()}',
					f'  size: {font.pointSizeF():.2f}',
					f'  icon: {self.icon.name}',
					'transform:',
				]

			if transform.isScaling():
				tool_tip_text.append(f'  scale: {transform.m11():.2f}')
			if transform.isRotating():
				tool_tip_text.append(f'  rotation: {transform.rotation():.2f}')
			if transform.isTranslating():
				tool_tip_text.append(f'  translate:\n    x: {transform.dx():.2f}\n    y: {transform.dy():.2f}')
			if tool_tip_text[-1] == 'transform:':
				tool_tip_text.append('  none')
			if (group := locals().get('group', None)) is not None and fit is not None:
				group: 'SizeGroup'
				group_name = f'{getattr(group.parent, "__tag__", "?")}.{group.key}'
				tool_tip_text.extend((
					f'group: {group_name} ({len(group.items)})',
					f'  scale: {fit.scale:.2f}',
					f'  font_size: {fit.font_size:.2f}')
				)
			self.setToolTip('\n'.join(tool_tip_text))

		self.setTransform(transform)
		self._applyWarp()
		# the ink is placed now: items lined up on it (`align-to: {y: ink-top}`) follow
		if getattr(self.parent, '_farAligned', None) or getattr(getattr(self.parent, 'parentItem', lambda: None)(), '_alignChildren', False):
			(getattr(self.parent, 'inkChanged', None) or (lambda: None))()
		if self._effectiveChange() is not None:
			# updateTransform starts from identity, so the look a change animates away from is kept here
			self._shownTransform = QTransform(self.transform())
			if self._pendingChange is not None:
				self._startPendingChange()
		if not self._fixedFontSize and (scale := transform.m11()) > 0:
			before, self._fitScale = self._decimalRatio(self.font()), scale
			after = self._decimalRatio(self.font())
			# an absolute decimal size depends on the scale the fit gave, which depends on it: a few passes settle it
			if isinstance(self._decimalScale, tuple) and self._decimalRefit < 6 and before and after and abs(after - before) > 0.002:
				self._decimalRefit += 1
				try:
					self.updateTransform(rect, updateShared, True, 'decimal-size')
				finally:
					self._decimalRefit -= 1
		if self._lavaIce is not None:
			from LevityDash.lib.ui.frontends.PySide import thermalpicture
			thermalpicture.changed(self)

	_warp: Optional[WarpSpec] = None
	_warpActive: bool = False

	@property
	def warp(self) -> Optional[WarpSpec]:
		return self._warp

	def setWarp(self, spec: Optional[WarpSpec]):
		"""Pin this text's middle to a circle and bend it along it, or (None) lay it flat again."""
		if spec == self._warp:
			return
		self._warp = spec
		self.updateTransform(updatePath=True, updateShared=True, reason='warp')

	def _warpFrame(self) -> tuple[QRectF, Optional[tuple]]:
		"""
		The card's box and, inside a gauge, the dial's `(centre, radius)`, both in this
		item's own frame at identity transform (the parent's coordinates less `pos()`).
		"""
		parentItem = self.parentItem()
		owner = self.parent
		gauge = getattr(owner, 'gauge', None)
		if gauge is not None and hasattr(gauge, 'radius') and hasattr(gauge, 'center'):
			card = gauge.parentItem() or gauge
			cardRect = card.mapRectToScene(card.rect() if hasattr(card, 'rect') else card.boundingRect())
			centre = gauge.mapToScene(gauge.center)
			edge = gauge.mapToScene(gauge.center + QPointF(gauge.radius, 0))
			dial = (parentItem.mapFromScene(centre) - self.pos(), QLineF(parentItem.mapFromScene(centre), parentItem.mapFromScene(edge)).length())
		else:
			card = owner.parentItem() or owner
			cardRect = card.mapRectToScene(card.rect() if hasattr(card, 'rect') else card.boundingRect())
			dial = None
		box = parentItem.mapRectFromScene(cardRect).translated(-self.pos())
		return box, dial

	def _applyWarp(self):
		"""
		Swap the flat outline for one bent along the warp circle. Fitting already
		happened on the flat box (width = the arc length at that radius), so sizes do not
		move when warp turns on. Builds from text and font, never from the current path.
		"""
		spec = self._warp
		self._warpActive = False
		if spec is None or self.icon is not None:
			return
		text = self.text
		if not text:
			return
		try:
			card, dial = self._warpFrame()
			place = spec.resolve(card, dial)
		except Exception as e:  # noqa: BLE001 - one bad spec must not abort a dashboard load
			log.warning(f'warp skipped for {text!r}: {e!r}')
			return
		font = self.font()
		scale = self.transform().m11() or 1.0
		fm = QFontMetricsF(font)
		scale *= arcFit(fm.horizontalAdvance(text), fm.ascent() + fm.descent(), scale, place.radius)
		view = getattr(self.scene(), 'viewScale', None)
		epsilon = 0.25 / ((getattr(view, 'x', 1) or 1) if view is not None else 1)
		path = warp_path(text, font, scale, place.radius, place.side, spec.mode, epsilon, spec.amount)
		transform = QTransform()
		transform.translate(place.point.x(), place.point.y())
		transform.rotate(place.rotation)
		transform.scale(scale, scale)
		self.setTransform(transform)
		self.prepareGeometryChange()
		self.setPath(path)
		self._shapePath = path
		self._warpActive = True

	def find_character_bounding_rect(
		self,
		index: int = None,
		font: QFont = None,
		font_metrics: QFontMetricsF = None,
		string: str = None,
	) -> QRectF:

		string = string or self.text
		if len(string) <= 1:
			return self.path().boundingRect()

		if index is None:
			h_align = self.alignment.horizontal
			text_len = len(self.text)
			if h_align.isLeft:
				index = 0
			elif h_align.isRight:
				index = text_len - 1
			elif h_align.isCenter:
				if text_len == 2:
					return self.path().boundingRect()
				index = text_len / 2 if (text_len % 2 == 0) else text_len // 2
			else:
				raise ValueError(f'Invalid alignment: {self.alignment.horizontal}')

		font = font or self.font()
		font_metrics = font_metrics or QFontMetricsF(font)

		if isinstance(index, float):
			index = int(index)
			character = string[index:index + 1]
		else:
			index = int(index)
			character = string[index]

		text_rect = self.path().boundingRect()

		left_text, right_text = string[:index], string[index + len(character):]

		bounding_rect = font_metrics.boundingRect(string)
		bounding_rect.moveCenter(text_rect.center())

		left_width = font_metrics.horizontalAdvance(left_text)

		char_rect = font_metrics.boundingRectChar(character)
		char_rect.moveCenter(text_rect.center())
		char_rect.moveLeft(text_rect.left() + left_width)

		return char_rect

	def setScenePosition(self, position: QPointF):
		self.setPos(self.mapFromScene(position))

	def getTextScale(self, textRect: QRectF = None, limitRect: QRectF = None) -> float:
		# Pure: never mutates the transform. limitRect is transform-independent,
		# so no reset is needed; leaving the transform alone means computing one
		# item's scale (e.g. during a group's shared-size pass) can't corrupt
		# another item's transform.
		textRect = textRect or self.currentTextRect()
		limitRect = limitRect if limitRect is not None else self.limitRect

		width = (textRect.width()) or 1
		height = (textRect.height()) or 1

		rotation = abs(self.rotation() or self.parent.rotation())
		if rotation < 45:
			wScale = limitRect.width()/width
			hScale = limitRect.height()/height
		else:
			wScale = limitRect.width()/height
			hScale = limitRect.height()/width
		return round(self.scaleSelection(wScale, hScale), 4)

	def getTextPosition(self, limitRect: QRectF = None) -> QPointF:
		# Pure: takes the caller's limitRect (e.g. the height-adjusted one from
		# updateTransform) and never touches the transform.
		limitRect = limitRect if limitRect is not None else self.limitRect
		m = QPointF(*self.align.multipliersAlt)
		x, y = limitRect.topLeft().toTuple()
		x += m.x()*limitRect.width()
		y += m.y()*limitRect.height()
		return QPointF(x, y)

	def getTextScenePosition(self) -> QPointF:
		t = self.transform()
		self.resetTransform()
		limitRect = self.mapRectToScene(self.limitRect)
		m = QPointF(*self.align.multipliersAlt)
		x, y = limitRect.topLeft().toTuple()
		x += m.x()*limitRect.width()
		y += m.y()*limitRect.height()
		self.setTransform(t)
		return QPointF(x, y)

	def scenePath(self) -> QPainterPath:
		return self.mapToScene(self.path())

	def getRelativeTextPosition(self, item: QGraphicsItem) -> QPointF:
		pos = self.getTextPosition()
		return self.mapToItem(item, pos)

	# Two labels in a row have boxes that meet at an edge, often to within a hundredth of a pixel.
	# Whether such boxes "intersect" came down to float noise in the mapped coordinates, and flipped from one process to the next,
	# so the same dashboard fitted its labels as one cluster on one start and two on the next. Growing each box by this much makes
	# boxes that meet count as touching every time. `reach` is still not applied here: a gap of a few pixels is a gap.
	TOUCH_TOLERANCE = 0.5

	@lru_cache(maxsize=1)
	def overlap_shape(self, reach: float) -> QPainterPath:
		rect = self.containingRect.adjusted(-self.TOUCH_TOLERANCE, -self.TOUCH_TOLERANCE, self.TOUCH_TOLERANCE, self.TOUCH_TOLERANCE)
		return rect_to_shape(rect)

	def scene_overlap_shape(self, reach: float) -> QPainterPath:
		return self.mapToScene(self.overlap_shape(reach))

	def get_neighbors(self, reach: int, from_items: Set['Text'] = None, exclude: Set['Text'] = None) -> Set['Text']:
		if from_items is None and (size_group := getattr(self, '_sized', None)) is not None:
			size_group: 'SizeGroup'
			from_items = set(size_group.items)

		neighbors = set()

		if exclude is None:
			exclude = set()

		exclude.add(self)

		own_shape = self.scene_overlap_shape(reach)
		from_items = sorted(from_items, key=lambda item: abs(item.scenePos().manhattanLength() - self.scenePos().manhattanLength()))

		# return {item for item in from_items if item.scene_overlap_shape(reach).intersects(own_shape)}

		# first_collision = next((item for item in from_items if item.scene_overlap_shape(reach).intersects(own_shape)), None)
		first_collision, index = next(
			(
				(item, i) for i, item in enumerate(from_items)
				if item not in exclude
				and item.scene_overlap_shape(reach).intersects(own_shape)
			),
			(None, None)
		)

		if first_collision is None:
			return neighbors

		neighbors.add(first_collision)
		from_items = from_items[index:]
		neighbors |= first_collision.get_neighbors(reach, from_items, exclude)
		return neighbors

		own_shape = own_shape.united(first_collision.scene_overlap_shape(reach))

		while from_items:
			item = from_items.pop(0)
			if item.scene_overlap_shape(reach).intersects(own_shape):
				own_shape = own_shape.united(item.scene_overlap_shape(reach))
				neighbors.add(item)

		return neighbors

	_builtSignature = None

	def tailRun(self) -> tuple[str, float] | None:
		"""A smaller run drawn after the text on its baseline: `(text, size as a share of this font)`, or None.

		A value with `unitPosition: baseline` uses it for its unit. The run is part of the text, so it counts in the
		fit, the alignment and the size group.
		"""
		return None

	def _tailWidth(self, font: QFont, run: tuple[str, float] | None) -> tuple[float, float, float, QFont | None]:
		"""`(width, gap, left bearing, font)` of a tail run after text in `font`; all zero with no run."""
		if not run or not run[0]:
			return 0.0, 0.0, 0.0, None
		tail_font = self._tailFont(font, run[1])
		tail_rect = QFontMetricsF(tail_font).tightBoundingRect(run[0])
		gap = QFontMetricsF(font).horizontalAdvance(' ') * 0.2
		return gap + tail_rect.width() + tail_rect.left(), gap, tail_rect.left(), tail_font

	def _tailFont(self, font: QFont, ratio: float) -> QFont:
		tail = QFont(font)
		if font.pixelSize() > 0:
			tail.setPixelSize(max(1, round(font.pixelSize() * ratio)))
		else:
			tail.setPointSizeF(max(0.5, font.pointSizeF() * ratio))
		return tail

	def currentTextRect(self) -> QRectF:
		"""The text rect for the item as it is now, rebuilt if its inputs moved.

		The cached rect is built from the font, which a size group sets from its
		whole tier, so a sibling's change moves this item's font without anyone
		telling it. Fitting against that stale rect made a group's scale depend on
		which items had been rebuilt by the time it was read, i.e. on paint and
		event order. Comparing the signature makes the fit a function of current
		state only.
		"""
		if self._textRect is not None and self._layoutSignature() == self._builtSignature:
			return self._textRect
		transform = self.transform()
		try:
			return self._update_path(update_others=False)
		finally:
			self.setTransform(transform)

	def _layoutSignature(self) -> tuple:
		# Everything _update_path reads. Two equal signatures build the same path.
		text = self.text if self.icon is None else str(self.icon)
		# _update_path reads limitRect at identity transform, and some subclasses
		# (the gauge value label) derive it from the item's own transform, so
		# read it at identity here too or the two never compare equal.
		transform = self.transform()
		if transform.isIdentity():
			r = self.limitRect
		else:
			self.resetTransform()
			r = self.limitRect
			self.setTransform(transform)
		align = self.alignment
		return (
			text,
			self.font().key(),
			(r.x(), r.y(), r.width(), r.height()),
			(align.horizontal, align.vertical),
			self._scaleType,
			getattr(self, '_formatHint', None),
			self.height_px,
			self._warp,
			self._wrapLines,
			self.tailRun(),
			self._tracking,
			self._italic,
			self._tabular,
			self._numberAlign,
			self._decimalRatio(self.font()),
			self._decimalAlign,
			self._numberColumn() if self._numberAlign else None,
			tuple(sorted(self._thermalAxes.items())) if self._thermalAxes else None,
		)

	def refresh(self):
		# refresh() is the value-arrival path (a container update calls it), so
		# the displayed text may have changed: rebuild this item's path with
		# updatePath=True - otherwise a late-arriving value never replaces the
		# '...' placeholder. If grouped, re-fit the whole group afterwards so
		# the shared size/baseline pick up the new text.
		#
		# Skip the rebuild and refit when nothing that shapes the path moved
		# since the last build (same text, font, box, alignment, scale type).
		# Colour is a brush, not part of the path, so it never needs a rebuild.
		if self._layoutSignature() == self._builtSignature:
			return
		self.updateTransform(reason='refresh', updatePath=True, updateShared=False)
		if (group := getattr(self, '_sized', None)) is not None:
			group.apply()
		# value = getattr(self.value, 'value', self.value)
		# if isinstance(value, wu.Time) and userConfig.getOrSet('Display', 'liveUpdateTimedeltas', True, userConfig.getboolean):
		# 	refreshTask = getattr(self, 'refreshTask', None)
		# 	if refreshTask is not None:
		# 		refreshTask.cancel()
			# TODO: change this to properly use abs once unitcorn has it implemented
			# if wu.Time.Minute(abs(value.minute)) < wu.Time.Minute(1):
			# 	self.refreshTask = loop.call_later(1, self.refresh)
			# elif wu.Time.Hour(abs(value.hour)) < wu.Time.Hour(1):
			# 	self.refreshTask = loop.call_later(60, self.refresh)

	def _debug_paint(self, painter: QPainter, option, widget):
		if self.path().isEmpty():
			return self._normal_paint(painter, option, widget)
		size = 10
		debug_colors = self._debug_paint_alt_colors
		# addRect(painter, self.find_character_bounding_rect(), color=QColor(Qt.yellow), label_text=f'char_rect: {self.text}')
		if (dbug_shap := getattr(self, '_debug_paint_shape', None)) is not None:
			c = QColor(self._debug_paint_color)
			c.setAlphaF(.3)
			# addRect(painter, dbug_shap.boundingRect(), color=c, label_text='fmt_hint_text_path')
			addPath(painter, dbug_shap, fill=c, color=c, weight=3)
		if (tr := getattr(self, '_textRect', None)) is not None:
			label_text = 'text_rect'
			if (fmt_rect := getattr(self, 'fmt_rect_hint', None)) is not None:
				if fmt_rect == tr:
					label_text = 'fmt_rect == text_rect'
					addRect(painter, fmt_rect.adjusted(-2, -2, 2, 2), color=debug_colors[1])
				else:
					addRect(painter, fmt_rect, color=debug_colors[2], label_text='fmt_rect')
			addRect(painter, tr, color=debug_colors[1], label_text=label_text)

		addRect(painter, self.limitRect, color=debug_colors[3], label_text='limit_rect')
		self._normal_paint(painter, option, widget)
		addCrosshair(painter, size=size, pos=QPoint(0, 0), weight=1, color=self._debug_paint_color)
		add_corner_at_point(painter, self._text_pos, color=debug_colors[1])

		# addCrosshair(painter, size=size, pos=self.path().boundingRect().center(), weight=2, color=debug_colors[2])

	@property
	def physicalDisplaySize(self) -> tuple[wu.Length.Centimeter, wu.Length.Centimeter]:
		window = self.scene().views()[0]
		# t = self.worldTransform()
		rect = self.path().boundingRect()
		physicalHeight = wu.Length.Inch(rect.height()/window.physicalDpiY()).cm
		physicalWidth = wu.Length.Inch(rect.width()/window.physicalDpiX()).cm
		return physicalWidth, physicalHeight

	_gradientBrush: Optional[QBrush] = None
	_fillGradient = None
	_gradientFollower = None

	def setFillGradient(self, spec):
		"""`fill-gradient` (`lib/ui/fill_gradient.py`): fill the glyphs with a scale's gradient around a followed value."""
		if (follower := self._gradientFollower) is not None:
			self._gradientFollower = None
			follower.close()
		self._fillGradient = spec
		self._gradientBrush = None
		if spec is not None and not isinstance(spec, Fade):
			if spec.fallback is not None:
				self._gradientBrush = QBrush(spec.fallback.QColor)

			def apply(brush):
				self._gradientBrush = QBrush(brush.QColor) if isinstance(brush, Color) else brush
				self._applyInk()

			self._gradientFollower = ValueFollower(spec, apply, f'{type(self).__name__} fill-gradient')
		self._applyInk()

	def setFillBrush(self, value: QBrush):
		if value is None:
			value = QBrush(Color.text.QColor)
		self._fillBrush = QBrush(value)
		self._applyInk()

	@property
	def fill_brush(self) -> QBrush:
		return self._fillBrush if self._fillBrush is not None else self.brush()

	@fill_brush.setter
	def fill_brush(self, value: QBrush):
		self.setFillBrush(value)

	def estimateTextSize(self, font: QFont | float | int) -> tuple[float, float]:
		"""
		Estimates the height and width of a string provided a font
		:rtype: float, float
		:param font:
		:return: height and width of text
		"""
		if isinstance(font, (float, int)):
			font = QFont(self.font())
			font.setPointSizeF(font)
		p = QPainterPath()
		p.addText(QPoint(0, 0), font, self.text)
		rect = p.boundingRect()
		return rect.width(), rect.height()

	def setFilter(self, filter: str, value: bool = None):
		rawString = str(self.text)
		if value is None:
			value = not filter in self.enabledFilters
		if value:
			self.enabledFilters.add(filter)
		else:
			self.enabledFilters.discard(filter)
		# if rawString == self.text:
		# 	self.enabledFilters.discard(filter)
		# 	self.log.warning(f'Filter {filter[1:]} is not applicable to "{rawString}"')
		self._update_path()

	@property
	def modifiers(self):
		return self.__modifier

	@modifiers.setter
	def modifiers(self, value):
		if value is None:
			self.__modifier.clear()
			return
		self.__modifier = value

	def setTextAccessor(self, accessor: Callable[[], Any] | None):
		self._textAccessor = accessor
		if accessor is not None:
			self._value = None
		self.updateText()

	@property
	def hasDynamicText(self) -> bool:
		# !Note: Note the same as .hasDynamicValue
		return self._textAccessor is not None and self._value is None

	@cached_property
	def _defaultIconFromParent(self) -> Icon | None:
		return getattr(self.parentItem(), 'defaultIcon', None)

	@classmethod
	def placeholder(cls) -> Icon:
		"""The glyph shown while there is no value. Override in a subclass, or set `[Icons] placeholder`."""
		return placeholderIcon()

	@cached_property
	def _defaultTextFromParent(self) -> str | None:
		return getattr(self.parentItem(), 'defaultText', None)

	@property
	def default(self) -> str | Icon:
		return (self._defaultTextFromParent or
		        self._defaultIconFromParent or
		        self._defaultText or
		        self._defaultIcon or
		        self.__defaultText or
		        self.placeholder())

	def set_formatting_func(self, func: Callable[[Any], str]):
		self._format_value_func = func

	@property
	def text(self) -> str | None:
		value = self.value if (func := self._textAccessor) is None else func()
		if value is None:
			return None

		text = self._format_value_func(value) if self._format_value_func is not None else str(value)

		for filterFunc in self.enabledFilters:
			text = filterFunc(text)
		return text

	@text.setter
	def text(self, value):
		self.value = value

	@property
	def value(self) -> Container | str | int | float | datetime | timedelta | Icon | None:
		if self._valueAccessor is not None:
			try:
				return self._valueAccessor()
			except Exception as e:
				log.error(f'Error getting value from accessor: {e}')

		if self._value is None:
			return self.default
		if self._alternates and isinstance(self._value, str):
			return self._alternates[self._alternateIndex]
		if isinstance(self._value, (str, int, float, datetime, timedelta, Icon)):
			value = self._value
		else:
			value = self._value.value
			if self.__modifier:
				# if self.__modifier['type'] == 'attribute' and hasattr(value, f'@{self.__modifier["key"]}'):
				# 	value = getattr(value, f'@{self.__modifier["key"]}')
				if time := self.__modifier.get('atTime', None):
					value = value.source.source[value.key]
					if time == 'today':
						time = now()
						time = time.replace(hour=0, minute=0, second=0, microsecond=0)
					elif time == 'tomorrow':
						time = now()
						time = time.replace(hour=0, minute=0, second=0, microsecond=0)
						time += timedelta(days=1)
					elif time == 'yesterday':
						time = now()
						time = time.replace(hour=0, minute=0, second=0, microsecond=0)
						time -= timedelta(days=1)
					else:
						time = parser.parse(time)
					value = value.getFromTime(time, timehash=TimeHash.Minutely)

		return value

	@value.setter
	def value(self, value):
		if isinstance(value, (list, tuple)) and value and all(isinstance(v, str) for v in value):
			self.setAlternates(value)
			value = self._alternates[0]
		elif self._alternates and not isinstance(value, Icon):
			self._alternates = ()
		if str(value) != self.text:
			self._value = value
			self.updateTransform(reason='value-set', updatePath=True, updateShared=True)

	@property
	def icon(self) -> None | Icon:
		value = self.value
		value = subValue if (subValue := getattr(value, 'value', None)) is not None else value
		if value is None and self.text is None and self._defaultText is None:
			return self._defaultIcon or self.placeholder()
		return icon if isinstance(icon := value, Icon) and self._textAccessor is None else None

	@property
	def isIcon(self) -> bool:
		value = self.icon
		return (value is not self.placeholder() or self.text is None) and isinstance(value, Icon)

	def setValueAccessor(self, accessor: Callable[[], Any] | None):
		self._valueAccessor = accessor
		if accessor is not None:
			self._value = None
		self.updateTransform(reason='setValueAccessor')

	@property
	def hasDynamicValue(self) -> bool:
		return (self._valueAccessor is not None and self._textAccessor is not None) and self._value is None

	@property
	def hasStaticValue(self) -> bool:
		return (self._valueAccessor is None and self._textAccessor is None) and self._value is not None

	@property
	def allow_dynamic_value(self) -> bool:
		return getattr(self, '_value', None) is None

	@property
	def textScaleType(self) -> ScaleType:
		return self._scaleType

	@textScaleType.setter
	def textScaleType(self, value: ScaleType):
		if value != self._scaleType:
			self._scaleType = value
			self.updateTransform(reason='textScaleType')

	def setScaleType(self, value: ScaleType):
		self._scaleType = value
		self.updateTransform(reason='setScaleType')

	_alternates: tuple[str, ...] = ()
	_alternateIndex: int = 0
	_condense: float = 0.85

	#: `wrap: 2` on a label: a long line shrinks to `wrapFloor` of the height the box allows, then breaks to
	#: two lines down to `wrappedFloor`, then the last line is elided with an ellipsis. 0 turns it off.
	_wrapLines: int = 0
	wrapFloor: float = 0.55
	wrappedFloor: float = 0.40
	_wrapUsed: int = 0
	_wrapElided: bool = False

	def setWrapLines(self, value):
		lines = 0 if value in (None, False, 0, 'none', 'off') else int(value)
		if lines != self._wrapLines:
			self._wrapLines = max(0, min(4, lines))
			# Run now, not through the loading pool: the box and words are often set in the same load, and a
			# queued rebuild could see the old layout.
			self.updateTransform.__wrapped__(self, updatePath=True, updateShared=True, reason='wrap')

	@property
	def alternates(self) -> tuple[str, ...]:
		"""The texts this item may show, longest first; empty when it has one text."""
		return self._alternates

	def setAlternates(self, texts, condense: float | None = None):
		texts = tuple(str(t) for t in texts)
		if condense is not None:
			self._condense = float(condense)
		if texts == self._alternates and condense is None:
			return
		self._alternates = texts if len(texts) > 1 else ()
		self._alternateIndex = 0
		self._value = texts[0] if texts else None

	def _pickAlternate(self) -> None:
		"""Show the longest text that does not have to shrink much to fit the box.

		A text is too long when fitting its width asks for less than `condense` of the size the box's
		height allows; the next, shorter text is tried then, and the last is used whatever it takes.
		Both limits are ratios, so the choice is the same at any font size and a size group, which sets
		the size, cannot move it: the choice depends on the box and the font family alone.
		"""
		if not self._alternates:
			return
		limit = self.limitRect
		index = len(self._alternates) - 1
		if limit.width() > 0 and limit.height() > 0:
			font = QFont(self.font())
			font.setPixelSize(100)
			metrics = QFontMetricsF(font)
			band = metrics.tightBoundingRect('|').height() or metrics.height()
			heightScale = limit.height() / band
			for i, candidate in enumerate(self._alternates):
				width = metrics.tightBoundingRect(candidate).width() or 1
				if limit.width() / width >= self._condense * heightScale:
					index = i
					break
		if index != self._alternateIndex:
			self._alternateIndex = index
			if (group := getattr(self, '_sized', None)) is not None:
				group.mark_dirty()

	@staticmethod
	def _elideLine(text: str, font: QFont, max_width: float) -> tuple[str, bool]:
		"""`text` cut down to `max_width` with an ellipsis, and whether anything was cut."""
		fm = QFontMetricsF(font)
		if fm.horizontalAdvance(text) <= max_width:
			return text, False
		ellipsis = '\u2026'
		if fm.horizontalAdvance(ellipsis) > max_width:
			return '', True
		candidate = text
		while candidate and fm.horizontalAdvance(candidate.rstrip() + ellipsis) > max_width:
			candidate = candidate[:-1]
		candidate = candidate.rstrip()
		return (candidate + ellipsis) if candidate else ellipsis, True

	def _wrapPath(self, font: QFont, text: str, limit: QRectF) -> Optional[QPainterPath]:
		"""The two-line path for a long line (`wrap: 2`), or None when one line fits at `wrapFloor`.

		A line that would shrink below `wrapFloor` of the box height breaks at the word boundary that
		balances the two lines. If both lines still need less than `wrappedFloor`, the last line is elided.
		"""
		self._wrapUsed = 0
		self._wrapElided = False
		if self._wrapLines < 2 or self.icon is not None or self.tailRun() is not None:
			return None
		if self._decimalScale is not None or self._numberAlign is not None or self._warp is not None or self._fontAxes is not None:
			return None
		if not text or not text.strip() or limit.width() <= 1 or limit.height() <= 1:
			return None
		fm = QFontMetricsF(font)
		line_height = fm.lineSpacing() or fm.height()
		height_scale = limit.height() / max(fm.height(), 1.0)
		single_width = fm.horizontalAdvance(text)
		single_scale = min(limit.width() / max(single_width, 1.0), height_scale)
		if single_scale >= self.wrapFloor * height_scale:
			return None

		words = text.split()
		elided = False
		if len(words) < 2:
			floor = max(self.wrapFloor * height_scale, 1e-6)
			line, elided = self._elideLine(text, font, limit.width() / floor)
			lines = [line]
		else:
			floor = max(self.wrappedFloor * height_scale, 1e-6)
			max_width = limit.width() / floor
			best = None
			for index in range(1, len(words)):
				first, second = ' '.join(words[:index]), ' '.join(words[index:])
				w1, w2 = fm.horizontalAdvance(first), fm.horizontalAdvance(second)
				score = max(w1, w2) + (max(0.0, w1 - max_width) * 4)
				if best is None or score < best[0]:
					best = (score, first, second, w1)
			_, first, second, _ = best
			if self._wrapLines >= 3:
				# Three or more lines: balance the words into that many rows, then elide the last row if needed.
				count = self._wrapLines
				per_line = fm.horizontalAdvance(text) / count
				lines, current = [], []
				for word in words:
					candidate = ' '.join([*current, word])
					if current and fm.horizontalAdvance(candidate) > per_line * 1.15:
						lines.append(' '.join(current))
						current = [word]
					else:
						current.append(word)
				if current:
					lines.append(' '.join(current))
				lines = lines[:count]
				last, elided = self._elideLine(lines[-1], font, max_width)
				lines[-1] = last
			else:
				lines = [first, second]
				if fm.horizontalAdvance(first) > max_width:
					lines[0], _ = self._elideLine(first, font, max_width)
					elided = True
				lines[1], cut = self._elideLine(second, font, max_width)
				elided = elided or cut

		path = QPainterPath()
		path.setFillRule(Qt.WindingFill)
		align = self.alignment
		y = 0.0
		for line in lines:
			width = fm.horizontalAdvance(line)
			match align.horizontal:
				case AlignmentFlag.Left:
					x = 0.0
				case AlignmentFlag.Right:
					x = -width
				case _:
					x = -width / 2
			path.addPath(self._runPath(line, font).translated(QPointF(x, y + fm.ascent())))
			y += line_height
		band = path.boundingRect()
		if band.height() > 0:
			match align.vertical:
				case AlignmentFlag.Top:
					shift = -band.top()
				case AlignmentFlag.Bottom:
					shift = -band.bottom()
				case _:
					shift = -band.center().y()
			if shift:
				path.translate(0, shift)
		self._wrapUsed = len(lines)
		self._wrapElided = elided
		return path

	def _update_path(self, /, update_others: bool = False) -> QRectF:
		speculative = self._specText is not None
		before = self._changeBefore() if not speculative and self._effectiveChange() is not None else None
		if not speculative:
			self.resetTransform()
			self._pickAlternate()
		font = self.font()
		if self._fontAxes is not None:
			self._applyCorner(font)
		fm = QFontMetricsF(font)

		text = (self._specText if speculative else self.text) if self.icon is None else str(self.icon)

		path = QPainterPath()  # The actual path of the text
		path.setFillRule(Qt.WindingFill)

		fmt_hint_text_path = QPainterPath()  # The path of the text used to calculate the size of the text
		fmt_hint_text_path.setFillRule(Qt.WindingFill)

		path_size_hint = QPainterPath()
		path_size_hint.setFillRule(Qt.WindingFill)  # The path of the text used to calculate the fixed height of the text based on scale type

		limit_rect = self.limitRect  # The area in which the text is allowed to be drawn

		if (wrapped := self._wrapPath(font, text, limit_rect)) is not None:
			# A long line wrapped to two (or more) lines instead of shrinking further than its floor.
			newTextRect = wrapped.boundingRect()
			self._shapePath = wrapped
			self.fmt_rect_hint = newTextRect
			self._debug_paint_shape = wrapped
			self._textRect = newTextRect
			self._builtSignature = self._layoutSignature()
			self._sizeHintRect = newTextRect
			self._fmt_rect = newTextRect
			self._text_pos = QPointF(0.0, fm.ascent())
			self._fmt_text_pos = QPointF(0.0, fm.ascent())
			self._cornerBaked = False
			if self._outline:
				wrapped = wrapped.simplified()
			if self._cornerWidth > 0:
				wrapped = self._bakeCorner(wrapped)
			if speculative:
				return wrapped
			self.setPath(wrapped)
			if self._textEffect is not None:
				self._applyTextEffect()
			self._changeAfter(before, text)
			if update_others and (group := getattr(self, '_sized', None)) is not None:
				group.mark_dirty()
			return newTextRect

		font_height = fm.height()

		fmt_hint_rect = self._inkRect(fmt_hint_text := getattr(self, '_formatHint', None) or text, font)
		fmt_hint_rect |= self._inkRect(text, font)

		fmt_hint_bearing = QPointF(self._leftBearing(fmt_hint_text, font), 0)

		text_rect = self._inkRect(text, font)

		# A tail (the unit of a value) sits after the text on its baseline, so it widens the text and the format hint by
		# its own width and a small gap; the hint's tail is the same, so the value's size does not follow the unit.
		tail_run = self.tailRun()
		tail_width, tail_gap, tail_bearing, tail_font = self._tailWidth(font, tail_run)
		main_width = text_rect.width()
		hint_width = fmt_hint_rect.width()
		if tail_font:
			text_rect.setWidth(main_width + tail_width)
			fmt_hint_rect.setWidth(hint_width + tail_width)
		text_bearing = QPointF(self._leftBearing(text, font), 0)

		pipe_rect = fm.tightBoundingRect('|')
		pipe_bearing = QPointF(fm.leftBearing('|'), 0)

		scaleType = self._scaleType

		if scaleType is ScaleType.auto:
			if fmt_hint_text != text:
				scaleType = ScaleType.string
			elif pipe_rect.isEmpty():
				scaleType = ScaleType.font

		# fmt_hint_rect.moveCenter(QPoint(0, fm.strikeOutPos()))
		# text_rect.moveCenter(QPoint(0, fm.strikeOutPos()))

		align = self.alignment

		match align.horizontal:
			case AlignmentFlag.Left:
				fmt_hint_rect.moveLeft(0)
				text_rect.moveLeft(fmt_hint_rect.left())
				# path_size_hint.translate(fmt_hint_rect.left() - path_size_hint.boundingRect().left(), 0)
			case AlignmentFlag.Right:
				fmt_hint_rect.moveRight(0)
				text_rect.moveRight(fmt_hint_rect.right())
				# path_size_hint.translate(fmt_hint_rect.right() - path_size_hint.boundingRect().right(), 0)
			case AlignmentFlag.HorizontalCenter:
				fmt_hint_rect.moveCenter(QPoint(0, fmt_hint_rect.center().y()))
				text_rect.moveCenter(QPoint(fmt_hint_rect.center().x(), text_rect.center().y()))
				# path_size_hint.translate(fmt_hint_rect.center().x() - path_size_hint.boundingRect().center().x(), 0)

		match align.vertical:
			case AlignmentFlag.Top:
				fmt_hint_rect.moveTop(0)
				top_diff = fmt_hint_rect.top() - text_rect.top()
				text_rect.moveTop(fmt_hint_rect.top())
				# path_size_hint.translate(0, top_diff)
			case AlignmentFlag.Bottom:
				fmt_hint_rect.moveBottom(0)
				text_rect.moveBottom(fmt_hint_rect.bottom())
				# path_size_hint.translate(0, fmt_hint_rect.bottom() - path_size_hint.boundingRect().bottom())
			case AlignmentFlag.VerticalCenter:
				# fmt_hint_rect.moveCenter(QPoint(fmt_hint_rect.center().x(), fmt_hint_rect.center().y() - y_diff))
				fmt_hint_rect.moveCenter(QPoint(fmt_hint_rect.center().x(), 0))
				# fmt_hint_rect.moveCenter(QPoint(fmt_hint_rect.center().x(), fmt
				# fmt_hint_rect.moveCenter(QPoint(fmt_hint_rect.center().x(), -strikeout_pos_y))
				# fmt_hint_rect.moveCenter(QPoint(fmt_hint_rect.center().x(), -(fm.ascent() - fm.xHeight())))
				# fmt_hint_rect.moveCenter(QPoint(0, -fm.strikeOutPos()))
				text_rect.moveCenter(QPoint(text_rect.center().x(), fmt_hint_rect.center().y()))
				# path_size_hint.translate(0, fmt_hint_rect.center().y() - path_size_hint.boundingRect().center().y())

		column = self._numberColumn() if not self.isIcon else None
		if column is not None:
			# Number alignment replaces the horizontal placement above. The block (widest head + widest tail)
			# takes the box edge or centre; the alignment edge sits `head` in from its left, and each string is
			# drawn so its own cut lands on it.
			col_head, col_tail = column
			match align.horizontal:
				case AlignmentFlag.Left:
					block_left = 0.0
				case AlignmentFlag.Right:
					block_left = -(col_head + col_tail)
				case _:
					block_left = -(col_head + col_tail) / 2
			edge = block_left + col_head
			mode = self._numberAlign
			text_x = edge - self._advance(numberalign.split(text, mode)[0], font)
			hint_x = edge - self._advance(numberalign.split(fmt_hint_text, mode)[0], font)
			ink = self._inkRect(text, font)
			hint_ink = self._inkRect(fmt_hint_text, font)
			text_rect = QRectF(text_x + ink.left(), text_rect.top(), ink.width() + tail_width, text_rect.height())
			hint_placed = QRectF(hint_x + hint_ink.left(), fmt_hint_rect.top(), hint_ink.width() + tail_width, fmt_hint_rect.height())
			fmt_hint_rect = hint_placed | text_rect

		self._text_pos = text_pos = text_rect.bottomLeft() - text_bearing
		self._fmt_text_pos = fmt_text_pos = fmt_hint_rect.bottomLeft() - fmt_hint_bearing
		if column is not None:
			text_pos.setX(text_x)
			fmt_text_pos.setX(hint_x)

		# `addText` takes the BASELINE origin, and the rects above are ink
		# extents from tightBoundingRect - they hug the glyphs, so '12p' has a
		# lower bottom and a taller height than '6a' purely because of the
		# descender. Deriving the baseline from them makes vertical placement
		# depend on which glyphs a string happens to contain, which is why the
		# graph's hour labels sat at two different heights: '12p'/'6p' ~3.8px
		# above '6a'/'12a' at 32pt.
		#
		# Font metrics are the fix - ascent/descent are constant for a given
		# font and size, so every string lands on the same baseline. Ink
		# extents are still right for *fitting* text into a box (below), just
		# not for aligning it. These are the provisional baselines: the band
		# step further down puts the fitted band on the box edge.
		match align.vertical:
			case AlignmentFlag.Top:
				# rects were moved to top=0, so the baseline sits one ascent down
				text_pos.setY(fm.ascent())
				fmt_text_pos.setY(fm.ascent())
			case AlignmentFlag.Bottom:
				# rects were moved to bottom=0; the descender line is the bottom
				text_pos.setY(-fm.descent())
				fmt_text_pos.setY(-fm.descent())
			case _:
				# Centring already cancels the per-string height - the rect is
				# centred on 0, so bottom is h/2 and the h/2 term below removes
				# it, leaving strikeOutPos for every string. Left exactly as it
				# was rather than rewritten, since it was never the bug.
				text_pos.setY(text_pos.y() - (text_rect.height() / 2 - fm.strikeOutPos()))
				fmt_text_pos.setY(fmt_text_pos.y() - (fmt_hint_rect.height() / 2 - fm.strikeOutPos()))

		# Draw the value and format hint text
		fmt_hint_text_path.addPath(self._runPath(fmt_hint_text, font).translated(fmt_text_pos))
		if (glyph := self._vectorGlyph()) is not None:
			# A vector glyph is a path, not a character: it fills the box `_glyphBox` reserved.
			# `body` stays in the item's own path; every other role gets its own brush.
			box = self._glyphBox(font)
			offset = QPointF(text_pos.x(), text_pos.y() + box.top())
			parts = {}
			if getattr(glyph, 'isAnimated', False):
				# Animated artwork is drawn by a renderer in a child item, not by this path.
				self._pendingAnimated = (glyph, box, offset)
			else:
				roles = glyph.rolePaths(box.width())
				if self._glyphColorMode == 'mono':
					merged = QPainterPath()
					merged.setFillRule(Qt.WindingFill)
					for role_path in roles.values():
						merged.addPath(role_path)
					path.addPath(merged.translated(offset))
				else:
					path.addPath(roles.get('body', QPainterPath()).translated(offset))
					parts = {role: role_path for role, role_path in roles.items() if role != 'body'}
			self._pendingParts = (parts, offset)
		else:
			path.addPath(self._runPath(text, font).translated(text_pos))
		if tail_font:
			# ink right edge of the text, then the gap; the tail's own left bearing is taken off so its ink starts there
			self._addRun(path, QPointF(text_rect.left() + main_width + tail_gap - tail_bearing, text_pos.y()), tail_font, tail_run[0])
			fmt_hint_text_path.addText(QPointF(fmt_hint_rect.left() + hint_width + tail_gap - tail_bearing, fmt_text_pos.y()), tail_font, tail_run[0])

		# Determine the scale type and add the path to the size hint path
		match scaleType:

			# Use the size of the format hint text as the size of the text
			case ScaleType.string if text != fmt_hint_text:
				path_size_hint.addPath(fmt_hint_text_path)

			case ScaleType.auto:
				if self.isIcon:
					# Use average of capHeight and xHeight as the height of the text
					height = (fm.capHeight() + fm.xHeight()) / 2
					path_size_hint.addRect(QRectF(*fmt_hint_rect.bottomLeft().toTuple(), fmt_hint_rect.width(), -height))
				else:
					path_size_hint.addText(QPointF(fmt_hint_rect.center().x(), fmt_text_pos.y()), font, '|')
					# A zero-width line over the vertical extent of the font's tallest and lowest letters. Where the
					# '|' is shorter than them (Roboto's is), the band this fits and aligns by would be shorter than
					# the text and the ink would leave the box. It adds no width, so the fit width is unchanged.
					envelope = fm.tightBoundingRect('Hbdgjpy|')
					x = fmt_hint_rect.center().x()
					path_size_hint.moveTo(QPointF(x, fmt_text_pos.y() + envelope.top()))
					path_size_hint.lineTo(QPointF(x, fmt_text_pos.y() + envelope.bottom()))

			# Use the size of the font as the size of the text
			case ScaleType.font:
				path_size_hint.moveTo(QPointF(fmt_hint_rect.center().x(), text_pos.y()) - QPointF(0, fm.capHeight()))
				path_size_hint.lineTo(QPointF(fmt_hint_rect.center().x(), text_pos.y()) + QPointF(0, fm.descent()))

			case ScaleType.fill:
				if self.isIcon:
					path_size_hint.addRect(QRectF(*fmt_hint_rect.bottomLeft().toTuple(), fmt_hint_rect.width(), -(fm.capHeight() + fm.xHeight())/2))
				else:
					path_size_hint.moveTo(QPointF(fmt_hint_rect.center().x(), text_pos.y()) - QPointF(0, fmt_hint_rect.bottom()))
					path_size_hint.lineTo(QPointF(fmt_hint_rect.center().x(), text_pos.y()) + QPointF(0, fmt_hint_rect.top()))
			case _:
				pass

		# # Add strikeout line to the size hint path
		# path_size_hint.moveTo(QPointF(fmt_hint_rect.left(), fmt_text_pos.y() - fm.strikeOutPos()))
		# path_size_hint.lineTo(QPointF(fmt_hint_rect.right(), fmt_text_pos.y() - fm.strikeOutPos()))
		#
		# # Add capHeight line to the size hint path
		# path_size_hint.moveTo(QPointF(fmt_hint_rect.left(), fmt_text_pos.y() - fm.capHeight()))
		# path_size_hint.lineTo(QPointF(fmt_hint_rect.right(), fmt_text_pos.y() - fm.capHeight()))
		#
		# # Add decent line to the size hint path
		# path_size_hint.moveTo(QPointF(fmt_hint_rect.left(), fmt_text_pos.y() + fm.descent()))
		# path_size_hint.lineTo(QPointF(fmt_hint_rect.right(), fmt_text_pos.y() + fm.descent()))

		# The baselines above are font metrics, so the lines they put on the box edge (the ascent line for Top, the
		# descent line for Bottom, the strikeout line for Center) are not the edges of what the fit measured. The fit
		# fills the limit rect with the size hint's band (the '|' from top to bottom, say), so on a box the text
		# fills, an ascent-line `Top` lands that band a whole ascent-to-cap gap too low and the glyphs hang out of
		# the bottom of the box, and `Bottom` and `Center` do the same the other way. Put the band itself on the
		# edge instead. It is a property of the font and the hint, never of the string, so a descender still does
		# not move a baseline.
		if column is not None:
			# the whole column is part of the fit width, so a short value beside a long one fits the same box
			path_size_hint.moveTo(QPointF(block_left, fmt_text_pos.y()))
			path_size_hint.lineTo(QPointF(block_left + col_head + col_tail, fmt_text_pos.y()))

		band = path_size_hint.boundingRect()
		if band.height() > 0:
			match align.vertical:
				case AlignmentFlag.Top:
					shift = -band.top()
				case AlignmentFlag.Bottom:
					shift = -band.bottom()
				case _:
					shift = -band.center().y()
			if shift:
				for shifted in (path, fmt_hint_text_path, path_size_hint):
					shifted.translate(0, shift)
				fmt_hint_rect.translate(0, shift)
				text_pos.setY(text_pos.y() + shift)
				fmt_text_pos.setY(fmt_text_pos.y() + shift)
				self._text_pos, self._fmt_text_pos = text_pos, fmt_text_pos

		fmt_hint_text_path.addPath(path_size_hint)

		fmt_hint_rect |= path_size_hint.boundingRect()

		# if scaleType is ScaleType.fill:
		# 	reach = 10
		# 	if align.vertical is AlignmentFlag.VerticalCenter:
		# 		y = limit_rect.center().y()
		# 		if not y - reach < fmt_hint_rect.center().y() < y + reach:
		# 			y_diff = fmt_hint_rect.center().y() - y
		# 			fmt_hint_rect.translate(0, y_diff)
		# 			path.translate(0, y_diff)
		# 			fmt_hint_text_path.translate(0, y_diff)

		self._shapePath = fmt_hint_text_path

		size_hint_rect = fmt_hint_text_path.boundingRect()
		self.fmt_rect_hint = fmt_hint_rect
		self._debug_paint_shape = fmt_hint_text_path

		# rotation = self.rotation() or self.parent.rotation()
		newTextRect = size_hint_rect #if not abs(rotation) else QTransform().rotate(rotation).map(pathSizeHint).boundingRect()

		# a value that changes (97° to 98°) is fitted against the format hint, so its rectangle is the same one and the size group has
		# nothing to work out again: the group's fit reads this rectangle, the item's own place and size, and nothing else of the text
		shapeMoved = self._textRect is None or newTextRect != self._textRect
		self._textRect = newTextRect
		self._builtSignature = self._layoutSignature()
		self._sizeHintRect = newTextRect
		self._fmt_rect = fmt_hint_rect
		# An outline follows every contour, and a font may build a glyph from overlapping ones: merge them first.
		if self._outline:
			path = path.simplified()
		# `font-axes: {corner}`: the rounding is part of the path from here, so painting is a fill and never a
		# restroked outline; a failed union leaves `_cornerBaked` False and the pen draws it as before.
		self._cornerBaked = False
		if self._cornerWidth > 0:
			path = self._bakeCorner(path)
		if speculative:
			return path
		self.setPath(path)
		parts, offset = self.__dict__.pop('_pendingParts', ({}, None))
		self._applyVectorParts(parts, offset)
		if self._textEffect is not None:
			self._applyTextEffect()
		if (animated := self.__dict__.pop('_pendingAnimated', None)) is not None:
			self._applyAnimatedGlyph(*animated)
		else:
			self._stopAnimatedGlyph()
		self._changeAfter(before, text)

		if update_others and shapeMoved and (group := getattr(self, '_sized', None)) is not None:
			group: 'SizeGroup'
			# this item's text/size changed; the group's shared fit is stale.
			# Mark it dirty so the next fit pull recomputes for all members.
			group.mark_dirty()

		return newTextRect

	_specText: Optional[str] = None

	def prebakeChange(self, text: str) -> bool:
		"""Make the geometry of the change to `text` ahead of it, on a worker (`TextEffectLayer.prebakeTransition`), when
		this text melts: the clock's next minute is known a minute early. The change that follows finds it and has
		only the lighting left to do. False when there is nothing to make ahead."""
		from LevityDash.lib.ui.frontends.PySide import valuechange
		spec = self._effectiveChange()
		if spec is None or spec.stagger or not valuechange.enabled() or self.scene() is None or not self.isVisible() or self.path().isEmpty():
			return False
		layer = next((l for l in self._effectLayers if l.effect is not None and l.effect.style == 'goo'), None)
		if layer is None:
			return False
		if (animator := self._changeAnimator) is None:
			animator = self._changeAnimator = valuechange.ChangeAnimator(self)
		cls = valuechange.EFFECTS.get(animator.plan(spec))
		if cls is None or not issubclass(cls, valuechange._Goo):
			return False
		new = self.speculativePath(text)
		if new is None or new.isEmpty():
			return False
		frames = max(8, min(16, int(spec.duration * 24)))
		if (previous := self.__dict__.pop('_melt', None)) is not None:
			previous.stop.set()
		melt = layer.prebakeTransition(QPainterPath(self.path()), new, frames, cls.BLUR, cls.MORPH)
		if melt is None:
			return False
		self._melt = melt
		return True

	def speculativePath(self, text: str) -> Optional[QPainterPath]:
		"""The outline `text` would have in this item's own coordinates (what `path()` would hold after the next
		`updateText`, before the fit's transform), made without changing the item: nothing is set, shown or refitted,
		and what the layout stored on the way is put back. For work that is done ahead of a change (`prebakeChange`)."""
		if self.icon is not None:
			return None
		saved = dict(self.__dict__)
		self._specText = text
		try:
			return self._update_path()
		except Exception:  # noqa: BLE001 - nothing to bake ahead; the change is made when it comes
			return None
		finally:
			now = self.__dict__
			for key in [k for k in now if k not in saved]:
				del now[key]
			for key, value in saved.items():
				if now.get(key, _MISSING) is not value:
					now[key] = value

	def updateText(self, *_ignored):
		# Tolerates extra positional args from both call conventions that reach
		# it: statekit's schedule_after_func direct-call branch passes the owner
		# (the deferred ActionPool branch calls with no args), and Label.py:65's
		# marginHandles 'action(QRectF,PyObject)' signal connection passes its
		# signal args.
		self.updateTransform(updatePath=True, updateShared=True, reason='updateText')

	_shapePath: QPainterPath = QPainterPath()

	def shape(self) -> QPainterPath:
		return self._shapePath


class TextHelper(Text):
	"""
	This class does not have its own stored value, instead it is provided a value by the parent Text item.
	Example: Displaying the parent text item's unit
	"""

	def __init__(self, parent, reference: Text, font: QFont = None, alignment: Alignment = None, enabledFilters: set = None, *args, **kwargs):
		self.reference = reference
		super().__init__(parent, '', font, alignment, enabledFilters, *args, **kwargs)

	@property
	def value(self):
		return getattr(self.reference.value, '@unit', '')

	@value.setter
	def value(self, value):
		pass

	def __dir__(self):
		return set(super().__dir__()) - set(dir(QGraphicsItem))

